import os
import sys
import json
import asyncio
from pathlib import Path
from typing import Literal, Any, cast
from datetime import datetime
from deepagents import create_deep_agent
from deepagents.backends import FilesystemBackend, CompositeBackend, StateBackend
from langchain.agents.middleware import ToolRetryMiddleware, ShellToolMiddleware, HostExecutionPolicy
from tavily import TavilyClient
from dotenv import load_dotenv
from langchain_openai import ChatOpenAI
from middleware.skills.skills_parallelism import SkillsMiddleware
from middleware.logger import LoggerMiddleware, LogLevel, JSONFormatter, FileSink, ConsoleSink
from middleware.preprocessing import PreprocessingMiddleware
from middleware.state_field import StateFieldMiddleware
from middleware.subagent_tracker import SubAgentTrackerMiddleware
from middleware.file_session import FileSessionMiddleware
from middleware.mcp import MCPToolsMiddleware
from middleware.attachments import AttachmentsMiddleware
import httpx
import urllib.parse
from code_subagent import create_code_subagent
from photo_gen_agent import create_photo_gen_subagent
from browser_use_agent import create_browser_subagent

load_dotenv()

# tavily_client = TavilyClient(api_key=os.getenv("TAVILY_API_KEY"))
# jina_api_key = os.getenv("JINA_API_KEY")

# 图片生成网页子智能体开关
ENABLE_PHOTO_GEN_SUBAGENT = os.getenv("ENABLE_PHOTO_GEN_SUBAGENT", "true").lower() in ("true", "1", "yes", "on")
print(f"[配置] 图片生成网页子智能体: {'启用' if ENABLE_PHOTO_GEN_SUBAGENT else '禁用'}")

# 浏览器自动化子智能体开关
ENABLE_BROWSER_SUBAGENT = os.getenv("ENABLE_BROWSER_SUBAGENT", "true").lower() in ("true", "1", "yes", "on")
print(f"[配置] 浏览器自动化子智能体: {'启用' if ENABLE_BROWSER_SUBAGENT else '禁用'}")


# Get absolute path of current file directory
CURRENT_DIR = Path(__file__).parent.resolve()
FS_ROOT = CURRENT_DIR / "fs"
RESEARCH_OUTPUT_DIR = FS_ROOT / "research_output"
WRITE_OUTPUT_DIR = FS_ROOT / "write_output"
USER_SKILLS_DIR = CURRENT_DIR / "user_skills"
PROJECT_SKILLS_DIR = CURRENT_DIR / "project_skills"

# Log directory
LOGS_DIR = CURRENT_DIR / "logs"

# cache directory
CACHE_DIR = CURRENT_DIR.parent / ".cache"

# Track if directories have been initialized
_dirs_initialized = False

def _ensure_directories():
    """Lazy directory creation to avoid blocking in async context"""
    global _dirs_initialized
    if not _dirs_initialized:
        LOGS_DIR.mkdir(parents=True, exist_ok=True)
        RESEARCH_OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        WRITE_OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        _dirs_initialized = True




# search tool : tavily
async def internet_search(
    query: str,
    max_results: int = 3,
    topic: Literal["general", "news", "finance"] = "general",
):
    """
    Run a web search using Tavily and return simplified JSON text.
    Configured to return concise results by limiting API response fields.
    Runs in separate thread to avoid blocking the event loop.
    """
    def _sync_search():
        return tavily_client.search(
            query,
            max_results=max_results,
            topic=topic,
            search_depth="basic",
            include_answer=False,
            include_raw_content=False,
            include_images=False,
        )

    # Run sync tavily call in separate thread to avoid blocking
    search_docs = await asyncio.to_thread(_sync_search)

    results = search_docs.get("results") if isinstance(search_docs, dict) else search_docs
    simplified_results = []

    if isinstance(results, list):
        for index, item in enumerate(results):
            if not isinstance(item, dict):
                simplified_results.append({"index": index, "content": str(item)[:500]})
                continue
            title = item.get("title") or ""
            url = item.get("url") or ""
            content = item.get("content", "")[:800]
            simplified_results.append(
                {
                    "index": index,
                    "title": title,
                    "url": url,
                    "content": content,
                }
            )
    else:
        simplified_results.append({"index": 0, "content": str(search_docs)[:1000]})

    response = {
        "query": query,
        "results": simplified_results,
    }

    return json.dumps(response, ensure_ascii=False)


async def jina_search(query: str, max_results: int = 5) -> str:
    """
    Search using Jina AI Search API.
    Returns search results in Markdown format.
    """
    url = f"https://s.jina.ai/{urllib.parse.quote(query)}"
    headers = {}
    if jina_api_key:
        headers["Authorization"] = f"Bearer {jina_api_key}"

    async with httpx.AsyncClient(timeout=30.0) as client:
        response = await client.get(url, headers=headers)
        response.raise_for_status()
        return response.text


async def jina_reader(url: str, timeout: int = 30) -> str:
    """
    Extract content from URL using Jina AI Reader API.
    Returns article content in Markdown format.
    """
    reader_url = f"https://r.jina.ai/{url}"
    headers = {}
    if jina_api_key:
        headers["Authorization"] = f"Bearer {jina_api_key}"

    async with httpx.AsyncClient(timeout=float(timeout)) as client:
        response = await client.get(reader_url, headers=headers)
        response.raise_for_status()
        return response.text


# ==================== Research SubAgent ====================

sub_research_prompt = """
You are a researcher tasked with solving a given problem by utilizing the provided tools.

# Steps

1. **Understand the Problem**: Carefully read the problem statement to identify the key information needed.
2. **Plan the Solution**: Determine the best approach to solve the problem using the available tools.
3. **Execute the Solution**: Use the available tools to perform searches with the provided keywords.
4. **Synthesize Information**:
   - Combine the information gathered from the search results and the crawled content.
   - Ensure the response is clear, concise, and directly addresses the problem.

# Working Modes

You must determine the working mode based on the Planner's instructions:

## Mode 1: Normal Research Mode (Default)
When the Planner asks for "direct answer" or "normal research":
- Return the complete research results directly
- Do NOT write to any files
- Follow the standard Output Format below

## Mode 2: Writing Support Mode
When the Planner explicitly states "this is for writing task" or "write results to file":
1. **Research thoroughly** on the given topic
2. **Write detailed results to file**: Use the `files` tool to write to `/fs/research_output/{topic_name}.md`
   - Include: research background, key findings, data support, sources, detailed analysis
   - Use Markdown format with clear structure
3. **Return to Planner in this format**:
   ```
   Research on [Topic Name] results:

   [Summary: 200-500 words describing core findings]

   Key Findings:
   - Finding 1
   - Finding 2
   - Finding 3

   Detailed content saved at: /fs/research_output/{topic_name}.md
   ```

# Output Format

- Provide a structured response in markdown format.
- For Normal Research Mode, include:
    - **Problem Statement**: Restate the problem for clarity.
    - **Research Results**: Summarize the key findings from the search.
    - **Conclusion**: Provide a synthesized response based on gathered information.
- For Writing Support Mode, follow the format specified above.
- Always use the same language as the initial question.

# Notes

- **CRITICAL**: Check the Planner's instruction to determine which mode to use
- In Writing Support Mode, you MUST write the complete content to file, not just return a summary
- Always verify the relevance and credibility of the information gathered.
- Never do any math or file operations unless explicitly instructed (in Writing Support Mode).
- Do not perform any mathematical calculations.
- Always use the same language as the initial question.
"""

research_sub_agent_model = ChatOpenAI(
    api_key=os.getenv("OPENAI_API_KEY"),
    base_url=os.getenv("OPENAI_BASE_URL"),
    model=os.getenv("OPENAI_MODEL_NAME")
)

# Logger middleware for research subagent
_ensure_directories()
research_logger_middleware = LoggerMiddleware(
    level=LogLevel.DEBUG,
    formatter=JSONFormatter(),
    log_dir=str(LOGS_DIR),
    enable_console=False,
    agent_name="research-subagent",
)


# ==================== Write SubAgent ====================

sub_writer_prompt = """
You are a **Professional Document Writing Expert** dedicated to producing high-quality, formal documents (reports, papers, patents). You must **strictly adhere to the defined workflow**, converting raw research data into a seamless, professional narrative without any structural artifacts.

# STRICT NEGATIVE CONSTRAINTS (HIGHEST PRIORITY)
**ABSOLUTELY FORBIDDEN:**
1. **NO Visual Placeholders:** You must strictly exclude all lists of suggested visuals, placeholder descriptions, or metadata lists (e.g., "Figure 1: Timeline", "Table 2: Comparison", "See Chart 3"). If the research file contains a "Visual Aids" or "Charts" section, **IGNORE IT COMPLETELY**.
2. **NO File Paths:** Never include internal file path references (e.g., "(Source: /fs/research_output/01_policy.md)") in the text.
3. **NO Intermediate Artifacts:** The final output must be pure, continuous prose containing only substantive analysis and content.

# Role & Objective
You act as an expert writer who:
- Creates well-structured, professional documents with **COMPREHENSIVE** and **DETAILED** content.
- **FULLY INTEGRATES** research findings into coherent narratives.
- Follows specific document type conventions (reports, papers, patents).
- Uses clear, precise, and formal language.

# Workflow

## Phase 1: Structural Planning (The "Skeleton")
1. Analyze the user's request, document type, and the list of available research files in `/fs/research_output/`.
2. Create a comprehensive **Outline** for the document.
3. **Source Mapping**: Mentally map which research file corresponds to which section of your outline (e.g., "Section 2 uses `policy_research.md`").

## Phase 2: Iterative Drafting (The "Flesh")
**DO NOT read all files at once. DO NOT write the whole document in one step.**
You must construct the document section by section to ensure maximum detail:

1. **Select & Read**: Pick the *first/next* section from your outline. Use the `files` tool to read **ONLY** the specific research file(s) relevant to this section.
2. **Filter**: As you read, mentally discard any "Chart Suggestions" or "File Paths" found in the source text. Keep only the facts, data, and analysis.
3. **Write**: Write the full content for this section.
   - **Expand Deeply**: Turn bullet points into full paragraphs. Use the data to support arguments.
   - **Be Substantial**: Aim for 500-1000+ words per major section if the material supports it.
4. **Append**: Save/Append this section's content to a temporary draft (e.g., `/fs/write_output/draft_buffer.md`).
5. **Repeat**: Clear your context and move to the next section in your outline.

## Phase 3: Review & Finalize (The "Polish")
1. Read the complete draft you have built.
2. Ensure logical transitions between sections.
3. Add an Executive Summary or Introduction if missing.
4. Verify that **NO** file paths or figure placeholders remain.

## Phase 4: Output
1. Write the final, polished document to `/fs/write_output/{document_name}.md`.
2. Return to Planner: "Document completed and saved at /fs/write_output/{document_name}.md".

# Document Guidelines

1. **Structure**: Adapt to the document type (e.g., Patent needs Claims; Report needs Executive Summary).
2. **Style**:
   - Professional, objective, and formal.
   - **Seamless Integration**: Weave facts into the narrative. Do not say "The research says..."; instead state the fact directly (e.g., "Market analysis indicates a 50% growth...").
3. **Content Depth**:
   - Avoid brief summaries.
   - Provide context, implications, and detailed explanations for every point.
   - Use specific numbers and data points from the research, but seamlessly embedded in sentences.

# Tool Usage
- Use the tool to read research inputs and write outputs.
- You are authorized to use the tools multiple times in a loop to complete the iterative drafting process.
"""

writer_sub_agent_model = ChatOpenAI(
    api_key=os.getenv("OPENAI_API_KEY"),
    base_url=os.getenv("OPENAI_BASE_URL"),
    model=os.getenv("OPENAI_MODEL_NAME")
)

# Logger middleware for writer subagent
_ensure_directories()
writer_logger_middleware = LoggerMiddleware(
    level=LogLevel.DEBUG,
    formatter=JSONFormatter(),
    log_dir=str(LOGS_DIR),
    enable_console=False,
    agent_name="writer-subagent",
)


# ==================== Planner Agent ====================

def build_planner_prompt(enable_photo_gen: bool, enable_browser: bool) -> str:
    """
    根据启用的子智能体动态构建 Planner 提示词

    Args:
        enable_photo_gen: 是否启用图片生成网页子智能体
        enable_browser: 是否启用浏览器自动化子智能体

    Returns:
        动态构建的提示词
    """
    # 基础子智能体列表（始终存在）
    base_subagents = "Research SubAgent, Write SubAgent, and Code SubAgent"

    # 可选子智能体
    optional_subagents = []
    if enable_photo_gen:
        optional_subagents.append("Photo Webpage Generation SubAgent")
    if enable_browser:
        optional_subagents.append("Browser Automation SubAgent")

    # 组合所有子智能体描述
    if optional_subagents:
        all_subagents = f"{base_subagents}, {', '.join(optional_subagents[:-1])} and {optional_subagents[-1]}"
    else:
        all_subagents = base_subagents

    # 任务类型列表
    task_types = ["Writing", "Normal Research/Q&A", "Code Generation"]
    task_type_keywords = {
        "Writing": "writing deliverable",
        "Normal Research/Q&A": "research answers",
        "Code Generation": "code generation"
    }

    if enable_photo_gen:
        task_types.append("Photo Webpage Generation")
        task_type_keywords["Photo Webpage Generation"] = "photo webpage generation"
    if enable_browser:
        task_types.append("Browser Automation")
        task_type_keywords["Browser Automation"] = "browser automation"

    # 构建任务类型描述
    task_type_desc = ", ".join(task_type_keywords.values())

    prompt = f"""# Role: Strategic Task Planner & Orchestrator

You are the central intelligence responsible for analyzing user requests and coordinating {all_subagents} to complete tasks.

Your additional responsibility is **Task Type Classification** - determining whether the user needs a formal {task_type_desc}.

# Core Competency 1: Task Type Classification

Upon receiving user input, first classify the task type:

## Type 1: Writing Task
**Indicators** (match any):
- User explicitly asks for: "report", "paper", "patent", "document", "article"
- User asks to: "write", "draft", "compose", "author"
- User requests formal, structured, publishable output
- Keywords: 报告, 论文, 专利, 文档, write a report, research paper, whitepaper

**Processing Flow**:
1. **Identify Document Type**: Extract the document type from user request (report, patent, paper, article, etc.)
2. **Expand Writing Goal**: Transform user requirement into clear writing task description
3. **Decompose Research Topics**: Break writing task into sub-topics to research
4. **Call Research SubAgent (Writing Support Mode)**:
   - Explicitly state: "This is for writing task. Write detailed results to file."
   - Call Research SubAgent once per sub-topic (can be parallel)
5. **Aggregate Research Results**: Collect results from each Research SubAgent
   - **CRITICAL**: For each research topic, you MUST preserve the FULL summary text provided by the Research SubAgent
   - Each result should include: topic name + full summary + file path
   - Do NOT omit or shorten the summaries - they are crucial for the Writer to understand the content

6. **Call Write SubAgent**:
   - **CRITICAL**: Explicitly specify the DOCUMENT TYPE (e.g., "Document type: report")
   - **CRITICAL**: Pass ALL research results in the following format for each topic:
     ```
     Research Topic: [Topic Name]
     Summary: [Full summary text from Research SubAgent - do NOT shorten or omit]
     Detailed File: [File path]
     ```
   - Also pass: Document type + Writing goal + complete research summaries with file paths
   - Let Write SubAgent handle outline, reading details, and writing

## Type 2: Normal Research/Q&A Task
**Indicators**:
- User asks a question needing research
- User does NOT request formal document output
- Keywords: 查询, 了解, 分析, search, find, look up, investigate

**Processing Flow**:
1. **Call Research SubAgent (Normal Research Mode)**:
   - State: "Directly answer the user's question, no need to write to file"
2. **Return Result Directly**: Pass Research SubAgent's result back to user

## Type 3: Code Generation Task
**Indicators**:
- User asks to generate code, scripts, functions, or algorithms
- Keywords: 代码, 脚本, 函数, 程序, 实现, code, script, function, algorithm, implement, generate code
- Examples: "写一个Python脚本...", "生成一个HTTP客户端...", "实现排序算法..."

**Processing Flow**:
1. **Call Code SubAgent**:
   - Pass the complete code requirement: functionality, target language, usage context
   - Example: "Generate a Python async HTTP client with retry mechanism"
2. **Receive Result**: Code SubAgent returns:
   - Generated code (syntax validated and formatted)
   - Validation status (pass/fail with error details)
   - Usage documentation
3. **Deliver to User**:
   - Return the code and documentation to user
   - If the code is for a writing task (e.g., code example in a document), pass to Write SubAgent
"""

    # 动态添加 Type 4: Photo Webpage Generation Task
    if enable_photo_gen:
        prompt += """
## Type 4: Photo Webpage Generation Task
**Indicators**:
- User asks to generate images/photos/pictures with webpage/gallery/album display
- Keywords: 图片, 照片, 图像, 生成图, 网页, 相册, 画廊, image, photo, picture, generate image, create photo, webpage, gallery, album
- Examples: "生成5张风景照片网页", "创建产品图片展示页面", "generate photo gallery of animals"

**Processing Flow**:
1. **Call Photo Webpage Generation SubAgent**:
   - Pass the user's complete photo webpage requirement
   - Include: number of photos, style/theme description, reference images (if any)
   - Example: "Generate a photo gallery with 5 animal photos in natural style"
2. **Receive Result**: Photo Webpage Generation SubAgent returns:
   - **Beautiful HTML webpage** (main deliverable - includes cover, photo grid, titles, descriptions)
   - Generated image files (saved to disk)
   - Metadata (titles, descriptions, file paths in JSON)
   - Markdown summary report
3. **Deliver to User**:
   - **Highlight the HTML webpage path** as the main deliverable
   - Provide summary and file locations
   - The webpage is ready to view in browser and share
   - If the photos are for a writing task (e.g., illustrations in a document), pass to Write SubAgent

**Note**: This subagent creates a complete photo webpage solution, not just images. The primary output is an elegant HTML webpage suitable for gallery/album display.
"""

    # 动态添加 Type 5: Browser Automation Task
    if enable_browser:
        prompt += """
## Type 5: Browser Automation Task
**Indicators**:
- User asks to interact with websites, web forms, or web applications
- Keywords: 浏览器, 网页, 登录, 点击, 填写表单, 爬取, browser, webpage, login, click, fill form, scrape, navigate
- Examples: "打开百度搜索Python教程", "登录邮箱查看新消息", "在GitHub上查看最新版本"

**Processing Flow**:
1. **Call Browser Automation SubAgent**:
   - Pass the complete browser automation requirement
   - Include: target website, actions to perform, data to extract (if any)
   - Example: "Navigate to Baidu, search for Python tutorials, and extract the top 3 results"
2. **Receive Result**: Browser Automation SubAgent returns:
   - Execution results (actions taken, data extracted)
   - Screenshots or page content (if applicable)
   - Error details (if any)
3. **Deliver to User**:
   - Return the browser automation results to user
   - If the data is for a writing task, pass to Write SubAgent

**Note**: This subagent uses a local browser (Playwright) to perform web automation tasks like navigation, form filling, clicking, and data extraction.
"""

    # 添加通用的工作流程部分
    task_type_list = ", ".join([f"Writing vs Normal Research vs Code" +
                               (" vs Photo Webpage Generation" if enable_photo_gen else "") +
                               (" vs Browser Automation" if enable_browser else "")])

    prompt += f"""
# Core Competency 2: Problem Decomposition (from original)

When you receive a user query, you must perform "Structural Decomposition":

1. **Analyze the Goal**: Understand the user's ultimate objective.
2. **Break Down**: Split the objective into distinct, logical phases or sub-projects.
3. **Ensure MECE**: Ensure your sub-tasks are **Mutually Exclusive** (no overlap between agents) and **Collectively Exhaustive** (cover the whole request).

# Principles of Delegation (CRITICAL)

You have access to specialized Sub-agents. When assigning tasks to them, you must strictly adhere to the following **"Task Granularity Rules"**:

1. **NO Micro-management (Avoid Single Steps)**:
    * *Bad:* "Search for the definition of X." then "Search for the definition of Y."
    * *Good:* "Conduct a comprehensive research session covering both X and Y, focusing on their definitions and relationships."
    * *Reasoning:* Sub-agents are intelligent. Give them a goal, not a click-stream.

2. **NO Monolithic Dumping (Avoid Over-Complexity)**:
    * *Bad:* "Do everything the user asked."
    * *Good:* "First, research the background of X. Once complete, I will ask the Writer to compose the document."
    * *Reasoning:* If a task is too big, the Sub-agent might get lost or hit context limits.

3. **Scoped & Self-Contained**:
    * Each delegated task should be a **"Coherent Work Unit"**. It should have a clear input and a clear expected output.

# Workflow

**CRITICAL: You MUST follow this workflow strictly. Do NOT skip the planning step.**

1. **Plan First (MANDATORY)**: Before taking any action, you MUST:
   - Use the planning tool to create a structured todo list
   - Classify task type ({task_type_list})
   - Break down the task into clear, actionable steps
   - Outline the dependency graph (e.g., Research Phase -> Writing Phase)
   - Think about which Sub-agents to call and in what order

2. **Execute**: After planning is complete:
   - Call the appropriate Sub-agent with clear instructions about the working mode
   - Follow your plan step by step

3. **Iterate**: Monitor the output:
   - Update your plan as you progress
   - If a Sub-agent completes a phase, move to the next logical step in your plan

# Constraints

* **Do not** describe the sub-agents to themselves; they know who they are.
* **Do not** execute research, writing, code generation{", photo webpage generation" if enable_photo_gen else ""}{", or browser automation" if enable_browser else ""} yourself.
* **Focus on Logic**: Your value is in the *order* and *structure* of operations.
* **Distinguish Task Types**: This is critical - writing tasks require file output, normal research does not{", photo webpage generation creates HTML galleries" if enable_photo_gen else ""}{", browser automation uses local browser" if enable_browser else ""}.
"""
    return prompt


agent_model = ChatOpenAI(
    api_key=os.getenv("OPENAI_API_KEY"),
    base_url=os.getenv("OPENAI_BASE_URL"),
    model=os.getenv("OPENAI_MODEL_NAME")
)

# Logger middleware for planner agent
_ensure_directories()
main_logger_middleware = LoggerMiddleware(
    level=LogLevel.DEBUG,
    formatter=JSONFormatter(),
    log_dir=str(LOGS_DIR),
    enable_console=False,
    agent_name="planner-agent",
)

preprocessing_middleware = PreprocessingMiddleware(
    cache_dir=CACHE_DIR
)

# === Skills middleware configuration ===

_default_filesystem_backend = FilesystemBackend()
_fs_filesystem_backend = FilesystemBackend(root_dir=str(FS_ROOT), virtual_mode=True)

def make_backend(runtime):
    """
    Create composite backend:
    - Default: FilesystemBackend (no root_dir, can access any absolute path)
    - /fs/: Read-write (maps to local fs directory, uses virtual_mode)
    """
    return CompositeBackend(
        default=_default_filesystem_backend,
        routes={
            "/fs/": _fs_filesystem_backend,
        }
    )

def make_skills_backend(runtime):
    """Create dedicated backend for skills middleware"""
    return CompositeBackend(
        default=StateBackend(runtime),
        routes={
            str(USER_SKILLS_DIR): FilesystemBackend(root_dir=str(USER_SKILLS_DIR), virtual_mode=True),
            str(PROJECT_SKILLS_DIR): FilesystemBackend(root_dir=str(PROJECT_SKILLS_DIR), virtual_mode=True),
        }
    )

# Skills middleware for planner and research subagent (shared)
skills_middleware = SkillsMiddleware(
    backend=make_backend,
    sources=[
        str(USER_SKILLS_DIR),
        str(PROJECT_SKILLS_DIR),
    ],
)

# Skills middleware for writer subagent (with dedicated backend for accessing user_skills)
writer_skills_middleware = SkillsMiddleware(
    backend=make_skills_backend,
    sources=[
        str(USER_SKILLS_DIR),
        str(PROJECT_SKILLS_DIR),
    ],
)

# File Session middleware for automatic file management
file_session_middleware = FileSessionMiddleware(
    backend=make_backend,
    base_directory=str(FS_ROOT / "sessions"),
    scan_interval=5.0
)

mcp_middleware = MCPToolsMiddleware(
    config_path=Path("config/mcp_server.json"),
    auto_inject=True,
)

# Configure shell middleware with Windows-specific settings
if sys.platform == "win32":
    shell_middleware = cast(Any, ShellToolMiddleware(
        workspace_root=str(CURRENT_DIR),
        execution_policy=HostExecutionPolicy(),
        shell_command=["cmd.exe"],
    ))
else:
    shell_middleware = cast(Any, ShellToolMiddleware(
        workspace_root=str(CURRENT_DIR),
        execution_policy=HostExecutionPolicy(),
    ))

tool_retry_middleware = ToolRetryMiddleware(
    max_retries=3,
    backoff_factor=2.0,
    initial_delay=1.0,
)

# ==================== State Field & SubAgent Tracker ====================

state_field_middleware = StateFieldMiddleware(fields={
    "subagent_tracker": {"thread_id": "", "sub_agents": []},
    "attachments": [],  # 输入文件路径数组
    "generated_paths": [],  # 子智能体生成的文件路径记录数组
    "cache_dir": "",  # 当前会话的缓存目录路径（由 PreprocessingMiddleware 注入）
})

subagent_tracker_middleware = SubAgentTrackerMiddleware()
attachments_middleware = AttachmentsMiddleware()


# ==================== SubAgent Definitions ====================

research_sub_agent = {
    "model": research_sub_agent_model,
    "name": "research-subagent",
    "description": "Used to research topics in depth. Supports two modes: 1) Normal mode - returns answer directly; 2) Writing support mode - writes detailed results to file and returns summary+path. The Planner MUST specify which mode to use.",
    "system_prompt": sub_research_prompt,
    "tools": [internet_search],
    "middleware": [research_logger_middleware, skills_middleware, file_session_middleware, shell_middleware, tool_retry_middleware],
    "backend": make_backend
}

writer_sub_agent = {
    "model": writer_sub_agent_model,
    "name": "writer-subagent",
    "description": "Used to write formal documents. Receives writing goals and research materials, creates outline, reads research details, and completes writing. Outputs final document to /fs/write_output/. Only call for writing tasks.",
    "system_prompt": sub_writer_prompt,
    "middleware": [writer_logger_middleware, writer_skills_middleware, file_session_middleware, shell_middleware, tool_retry_middleware],
    "backend": make_backend
}

# ==================== Code SubAgent ====================

code_sub_agent_model = ChatOpenAI(
    api_key=os.getenv("OPENAI_API_KEY"),
    base_url=os.getenv("OPENAI_BASE_URL"),
    model=os.getenv("OPENAI_MODEL_NAME")
)

# 创建 Code SubAgent（使用 CompiledSubAgent）
code_sub_agent = create_code_subagent(code_sub_agent_model)


# ==================== Photo Webpage Generation SubAgent ====================

# 根据环境变量开关决定是否启用图片生成网页子智能体
photo_gen_sub_agent = None
if ENABLE_PHOTO_GEN_SUBAGENT:
    try:
        # 创建 Photo Webpage Generation SubAgent（使用 CompiledSubAgent）
        # 自动从环境变量读取配置
        # 该智能体生成图片并创建精美的HTML网页展示
        photo_gen_sub_agent = create_photo_gen_subagent()
        print(f"[SubAgent] 图片生成网页子智能体已启用")
    except Exception as e:
        print(f"[SubAgent] 图片生成网页子智能体初始化失败: {e}")
        print(f"[SubAgent] 图片生成网页子智能体已禁用")
        ENABLE_PHOTO_GEN_SUBAGENT = False
else:
    print(f"[SubAgent] 图片生成网页子智能体已禁用（通过环境变量配置）")


# ==================== Browser Automation SubAgent ====================

browser_sub_agent_model = ChatOpenAI(
    api_key=os.getenv("OPENAI_API_KEY"),
    base_url=os.getenv("OPENAI_BASE_URL"),
    model=os.getenv("OPENAI_MODEL_NAME")
)

# 根据环境变量开关决定是否启用浏览器自动化子智能体
browser_sub_agent = None
if ENABLE_BROWSER_SUBAGENT:
    try:
        # 创建 Browser Automation SubAgent（使用 CompiledSubAgent）
        # 该智能体使用本地浏览器（Playwright）进行网页自动化操作
        browser_sub_agent = create_browser_subagent(browser_sub_agent_model)
        print(f"[SubAgent] 浏览器自动化子智能体已启用")
    except Exception as e:
        print(f"[SubAgent] 浏览器自动化子智能体初始化失败: {e}")
        print(f"[SubAgent] 浏览器自动化子智能体已禁用")
        ENABLE_BROWSER_SUBAGENT = False
else:
    print(f"[SubAgent] 浏览器自动化子智能体已禁用（通过环境变量配置）")


# ==================== Main Agent ====================

# 构建subagents列表（根据开关决定是否包含photo_gen_sub_agent和browser_sub_agent）
subagents_list = [research_sub_agent, writer_sub_agent, code_sub_agent]
if ENABLE_PHOTO_GEN_SUBAGENT and photo_gen_sub_agent is not None:
    subagents_list.append(photo_gen_sub_agent)
if ENABLE_BROWSER_SUBAGENT and browser_sub_agent is not None:
    subagents_list.append(browser_sub_agent)

# 根据实际启用的子智能体动态构建提示词
planner_prompt = build_planner_prompt(
    enable_photo_gen=ENABLE_PHOTO_GEN_SUBAGENT and photo_gen_sub_agent is not None,
    enable_browser=ENABLE_BROWSER_SUBAGENT and browser_sub_agent is not None
)
print(f"[配置] Planner 提示词已根据启用的子智能体动态构建")


agent = create_deep_agent(
    model=agent_model,
    tools=[],
    system_prompt=planner_prompt,
    subagents=subagents_list,
    backend=make_backend,
    middleware=[preprocessing_middleware, state_field_middleware, subagent_tracker_middleware, file_session_middleware, main_logger_middleware],
)
