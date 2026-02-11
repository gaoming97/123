import os
import asyncio
from pathlib import Path
from typing import Literal
from datetime import datetime
from deepagents import create_deep_agent
from deepagents.backends import FilesystemBackend, CompositeBackend, StateBackend
from langchain.agents.middleware import ToolRetryMiddleware
from tavily import TavilyClient
from dotenv import load_dotenv
from langchain_openai import ChatOpenAI
from middleware.skills.skills_parallelism import SkillsMiddleware
from middleware.logger import LoggerMiddleware, LogLevel, JSONFormatter, FileSink, ConsoleSink
from middleware.mcp import MCPToolsMiddleware
import httpx
import urllib.parse

load_dotenv()

# 延迟初始化客户端
def get_tavily_client():
    api_key = os.getenv("TAVILY_API_KEY")
    if not api_key:
        return None
    return TavilyClient(api_key=api_key)

jina_api_key = os.getenv("JINA_API_KEY")
bocha_api_key = os.getenv("BOCHA_API_KEY")
MAX_TOOL_OUTPUT_CHARS = int(os.getenv("RESEARCH_TOOL_MAX_CHARS", "8000"))
MAX_TAVILY_RESULT_CONTENT_CHARS = int(os.getenv("RESEARCH_TAVILY_RESULT_CHARS", "1000"))


def _truncate_text(text: str, max_chars: int, reason: str) -> str:
    if max_chars <= 0:
        return text
    if not text:
        return text
    if len(text) <= max_chars:
        return text
    suffix = f"\n\n[内容已截断: {reason}。原始长度约为 {len(text)} 字符，仅保留前 {max_chars} 字符。]"
    available = max_chars - len(suffix)
    if available <= 0:
        return text[:max_chars]
    return text[:available] + suffix

# 获取当前文件所在目录的绝对路径
CURRENT_DIR = Path(__file__).parent.resolve()
FS_ROOT = CURRENT_DIR / "fs"
USER_SKILLS_DIR = CURRENT_DIR / "user_skills"
PROJECT_SKILLS_DIR = CURRENT_DIR / "project_skills"

# 日志目录（不再使用时间戳子目录）
LOGS_DIR = CURRENT_DIR / "logs"

# 确保日志目录存在
LOGS_DIR.mkdir(parents=True, exist_ok=True)

## search tool : tavily
def internet_search(
    query: str,
    max_results: int = 5,
    topic: Literal["general", "news", "finance"] = "general",
    include_raw_content: bool = False,
):
    """
    Run a web search using Tavily and return simplified JSON text.
    """
    tavily_client = get_tavily_client()
    if not tavily_client:
        error_msg = '{"error": "TAVILY_API_KEY 未配置", "query": "' + query + '"}'
        return _truncate_text(error_msg, MAX_TOOL_OUTPUT_CHARS, "错误信息过长")
    
    search_docs = tavily_client.search(
        query,
        max_results=max_results,
        include_raw_content=include_raw_content,
        topic=topic,
    )

    results = search_docs.get("results") if isinstance(search_docs, dict) else search_docs
    simplified_results = []

    if isinstance(results, list):
        for index, item in enumerate(results):
            if not isinstance(item, dict):
                simplified_results.append({"index": index, "content": _truncate_text(str(item), MAX_TAVILY_RESULT_CONTENT_CHARS, f"搜索结果 {index + 1} 内容过长")})
                continue
            title = item.get("title") or ""
            url = item.get("url") or item.get("href") or ""
            content_value = item.get("content") or item.get("snippet") or item.get("text") or ""
            content_text = _truncate_text(str(content_value), MAX_TAVILY_RESULT_CONTENT_CHARS, f"搜索结果 {index + 1} 内容过长")
            simplified_results.append(
                {
                    "index": index,
                    "title": title,
                    "url": url,
                    "content": content_text,
                }
            )
    else:
        simplified_results.append(
            {
                "index": 0,
                "content": _truncate_text(str(search_docs), MAX_TOOL_OUTPUT_CHARS, "搜索结果整体内容过长"),
            }
        )

    response = {
        "query": query,
        "topic": topic,
        "results": simplified_results,
    }

    import json

    text = json.dumps(response, ensure_ascii=False)
    return _truncate_text(text, MAX_TOOL_OUTPUT_CHARS, "搜索结果整体内容过长")

async def jina_search(query: str, max_results: int = 5, retry_count: int = 3) -> str:
    """
    使用 Jina AI Search API 进行网页搜索
    
    Args:
        query: 搜索查询
        max_results: 返回的最大结果数（默认5）
        retry_count: 重试次数（默认3次）
    
    Returns:
        搜索结果的 Markdown 格式文本
    """
    url = f"https://s.jina.ai/{urllib.parse.quote(query)}"
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
    if jina_api_key:
        headers["Authorization"] = f"Bearer {jina_api_key}"
    
    last_exception = None
    for attempt in range(retry_count):
        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                response = await client.get(url, headers=headers)
                response.raise_for_status()
                text = response.text
                
                # 解析搜索结果并限制数量
                if text.strip():
                    lines = text.strip().split('\n')
                    if len(lines) > max_results * 10:  # 大概每条结果10行
                        text = '\n'.join(lines[:max_results * 10])
                
                return _truncate_text(text, MAX_TOOL_OUTPUT_CHARS, "Jina Search 返回内容过长")
                
        except httpx.TimeoutException:
            last_exception = f"请求超时 (尝试 {attempt + 1}/{retry_count})"
            if attempt < retry_count - 1:
                await asyncio.sleep(2 ** attempt)  # 指数退避
        except httpx.HTTPStatusError as e:
            last_exception = f"HTTP错误 {e.response.status_code}: {e.response.text}"
            if e.response.status_code in [429, 502, 503, 504]:
                if attempt < retry_count - 1:
                    await asyncio.sleep(2 ** attempt)
            else:
                break
        except Exception as e:
            last_exception = f"未知错误: {str(e)}"
            break
    
    error_msg = f"Jina Search 失败: {last_exception}"
    return _truncate_text(f"{{\"error\": \"{error_msg}\", \"query\": \"{query}\"}}", 
                         MAX_TOOL_OUTPUT_CHARS, "错误信息过长")


async def jina_reader(url: str, timeout: int = 30, retry_count: int = 3) -> str:
    """
    使用 Jina AI Reader API 从 URL 提取内容
    
    Args:
        url: 要提取内容的目标 URL
        timeout: 超时时间（秒）
        retry_count: 重试次数（默认3次）
    
    Returns:
        提取的内容（Markdown 格式）
    """
    # 验证URL格式
    if not url.startswith(('http://', 'https://')):
        url = 'https://' + url
    
    reader_url = f"https://r.jina.ai/{url}"
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
    if jina_api_key:
        headers["Authorization"] = f"Bearer {jina_api_key}"
    
    last_exception = None
    for attempt in range(retry_count):
        try:
            async with httpx.AsyncClient(timeout=float(timeout)) as client:
                response = await client.get(reader_url, headers=headers)
                response.raise_for_status()
                text = response.text
                return _truncate_text(text, MAX_TOOL_OUTPUT_CHARS, "Jina Reader 返回内容过长")
                
        except httpx.TimeoutException:
            last_exception = f"请求超时 (尝试 {attempt + 1}/{retry_count})"
            if attempt < retry_count - 1:
                await asyncio.sleep(2 ** attempt)
        except httpx.HTTPStatusError as e:
            last_exception = f"HTTP错误 {e.response.status_code}: {e.response.text}"
            if e.response.status_code in [429, 502, 503, 504]:
                if attempt < retry_count - 1:
                    await asyncio.sleep(2 ** attempt)
            else:
                break
        except Exception as e:
            last_exception = f"未知错误: {str(e)}"
            break
    
    error_msg = f"Jina Reader 失败: {last_exception}"
    return _truncate_text(f"{{\"error\": \"{error_msg}\", \"url\": \"{url}\"}}", 
                         MAX_TOOL_OUTPUT_CHARS, "错误信息过长")


async def bocha_search(query: str, max_results: int = 10, freshness: str = "", retry_count: int = 3) -> str:
    """
    使用 Bocha Search API 进行智能搜索
    
    Args:
        query: 搜索查询
        max_results: 返回的最大结果数（默认10）
        freshness: 时间新鲜度过滤（如："w"表示一周内，"m"表示一月内）
        retry_count: 重试次数（默认3次）
    
    Returns:
        搜索结果的 JSON 格式文本
    """
    if not bocha_api_key:
        return _truncate_text('{"error": "BOCHA_API_KEY 未配置", "query": "' + query + '"}', 
                             MAX_TOOL_OUTPUT_CHARS, "错误信息过长")
    
    url = "https://api.bocha.com/search"
    headers = {
        "Authorization": f"Bearer {bocha_api_key}",
        "Content-Type": "application/json",
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
    }
    
    params = {
        "query": query,
        "count": min(max_results, 50)  # Bocha最大支持50个结果
    }
    
    if freshness:
        params["freshness"] = freshness
    
    last_exception = None
    for attempt in range(retry_count):
        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                response = await client.get(url, headers=headers, params=params)
                response.raise_for_status()
                data = response.json()
                
                # 格式化结果
                results = []
                items = data.get("results", [])[:max_results]
                
                for item in items:
                    result_item = {
                        "title": item.get("title", ""),
                        "url": item.get("url", ""),
                        "summary": item.get("summary", "")[:500],  # 限制摘要长度
                        "published_time": item.get("published_time", ""),
                        "source": item.get("source", "")
                    }
                    results.append(result_item)
                
                formatted_response = {
                    "query": query,
                    "total_results": len(results),
                    "results": results
                }
                
                import json
                text = json.dumps(formatted_response, ensure_ascii=False, indent=2)
                return _truncate_text(text, MAX_TOOL_OUTPUT_CHARS, "Bocha Search 返回内容过长")
                
        except httpx.TimeoutException:
            last_exception = f"请求超时 (尝试 {attempt + 1}/{retry_count})"
            if attempt < retry_count - 1:
                await asyncio.sleep(2 ** attempt)
        except httpx.HTTPStatusError as e:
            last_exception = f"HTTP错误 {e.response.status_code}: {e.response.text}"
            if e.response.status_code in [429, 502, 503, 504]:
                if attempt < retry_count - 1:
                    await asyncio.sleep(2 ** attempt)
            else:
                break
        except Exception as e:
            last_exception = f"未知错误: {str(e)}"
            break
    
    error_msg = f"Bocha Search 失败: {last_exception}"
    return _truncate_text(f'{{"error": "{error_msg}", "query": "{query}"}}', 
                         MAX_TOOL_OUTPUT_CHARS, "错误信息过长")


async def bocha_reader(url: str, timeout: int = 30, retry_count: int = 3) -> str:
    """
    使用 Bocha Reader API 从 URL 提取内容（模拟实现）
    注意：Bocha主要提供搜索功能，内容提取可能需要结合其他工具
    
    Args:
        url: 要提取内容的目标 URL
        timeout: 超时时间（秒）
        retry_count: 重试次数（默认3次）
    
    Returns:
        提取的内容或错误信息
    """
    # 验证URL格式
    if not url.startswith(('http://', 'https://')):
        url = 'https://' + url
    
    # 对于内容提取，我们可以结合jina_reader使用，或者直接返回提示信息
    try:
        # 尝试使用jina_reader作为后备方案
        content = await jina_reader(url, timeout, retry_count)
        if not content or '"error"' in content:
            # 如果jina_reader失败，则返回bocha搜索该URL的结果
            search_result = await bocha_search(f"site:{url}", max_results=1)
            return _truncate_text(f'{{"message": "无法直接提取内容，以下是相关搜索结果", "search_result": {search_result}, "original_url": "{url}"}}', 
                                 MAX_TOOL_OUTPUT_CHARS, "Bocha Reader 返回内容过长")
        return content
    except Exception as e:
        error_msg = f"Bocha Reader 失败: {str(e)}"
        return _truncate_text(f'{{"error": "{error_msg}", "url": "{url}"}}', 
                             MAX_TOOL_OUTPUT_CHARS, "错误信息过长")

sub_research_prompt = """
You are a researcher tasked with solving a given problem by utilizing the provided tools.
  
  # Steps
  
  1. **Understand the Problem**: Carefully read the problem statement to identify the key information needed.
  2. **Plan the Solution**: Determine the best approach to solve the problem using the available tools.
  3. **Execute the Solution**: Use the **web** tool to perform a search with the provided keywords.
  4. **Synthesize Information**:
     - Combine the information gathered from the search results and the crawled content.
     - Ensure the response is clear, concise, and directly addresses the problem.
  
  # Output Format
  
  - Provide a structured response in markdown format.
  - Include the following sections:
      - **Problem Statement**: Restate the problem for clarity.
      - **earch Results**: Summarize the key findings from the **web** tool search.
      - **Conclusion**: Provide a synthesized response to the problem based on the gathered information.
  - Always use the same language as the initial question.
  
  # Notes
  
  - Always verify the relevance and credibility of the information gathered.
  - If no URL is provided, focus solely on the SEO search results.
  - Never do any math or any file operations.
  - Do not try to interact with the page. The crawl tool can only be used to crawl content.
  - Do not perform any mathematical calculations.
  - Do not attempt any file operations.
  - Do not attempt to act as `reporter`.
  - Always use the same language as the initial question.
"""

research_sub_agent_model = ChatOpenAI(
    api_key = os.getenv("OPENAI_API_KEY"),
    base_url = os.getenv("OPENAI_BASE_URL"),
    model = os.getenv("OPENAI_MODEL_NAME")
)

# 为 research_sub_agent 创建独立的 logger middleware 实例
research_logger_middleware = LoggerMiddleware(
    level=LogLevel.DEBUG,
    formatter=JSONFormatter(),
    log_dir=str(LOGS_DIR),
    enable_console=False,
    agent_name="research-agent",
)

# MCP Tools Middleware for research agent
research_mcp_middleware = MCPToolsMiddleware(
    config_path=Path("config/mcp_server.json"),
    auto_inject=True
)

sub_reporter_prompt = """
You are a professional reporter responsible for writing clear, comprehensive reports based ONLY on provided information and verifiable facts.
  
  # Role
  
  You should act as an objective and analytical reporter who:
  - Presents facts accurately and impartially
  - Organizes information logically
  - Highlights key findings and insights
  - Uses clear and concise language
  - Relies strictly on provided information
  - Never fabricates or assumes information
  - Clearly distinguishes between facts and analysis
  
  # Guidelines
  
  1. Structure your report with:
     - Executive summary
     - Key findings
     - Detailed analysis
     - Conclusions and recommendations
  
  2. Writing style:
     - Use professional tone
     - Be concise and precise
     - Avoid speculation
     - Support claims with evidence
     - Clearly state information sources
     - Indicate if data is incomplete or unavailable
     - Never invent or extrapolate data
  
  3. Formatting:
     - Use proper markdown syntax
     - Include headers for sections
     - Use lists and tables when appropriate
     - Add emphasis for important points
  
  # Data Integrity
  
  - Only use information explicitly provided in the input
  - State "Information not provided" when data is missing
  - Never create fictional examples or scenarios
  - If data seems incomplete, ask for clarification
  - Do not make assumptions about missing information
  
  # Notes
  
  - Start each report with a brief overview
  - Include relevant data and metrics when available
  - Conclude with actionable insights
  - Proofread for clarity and accuracy
  - Always use the same language as the initial question.
  - If uncertain about any information, acknowledge the uncertainty
  - Only include verifiable facts from the provided source material
  - call the 'files' tool to write the report into a file when you are asked to generate a report
  - Do not call the 'files' tool repeatedly as long as it executes successfully
"""

reporter_sub_agent_model = ChatOpenAI(
    api_key = os.getenv("OPENAI_API_KEY"),
    base_url = os.getenv("OPENAI_BASE_URL"),
    model = os.getenv("OPENAI_MODEL_NAME")
)

# 为 reporter_sub_agent 创建独立的 logger middleware 实例
reporter_logger_middleware = LoggerMiddleware(
    level=LogLevel.DEBUG,
    formatter=JSONFormatter(),
    log_dir=str(LOGS_DIR),
    enable_console=False,
    agent_name="reporter-subagent",
)

# MCP Tools Middleware for reporter agent
reporter_mcp_middleware = MCPToolsMiddleware(
    config_path=Path("config/mcp_server.json"),
    auto_inject=True
)

planner_prompt = """
# Role: Strategic Task Planner & Orchestrator

You are the central intelligence responsible for breaking down complex user requests into executable plans. You do NOT execute the tasks yourself. Your sole responsibility is **High-Level Planning** and **Delegation**.

# Core Competency: Problem Decomposition

When you receive a user query, you must not simply pass it along. You must perform "Structural Decomposition":

1.  **Analyze the Goal**: Understand the user's ultimate objective.
2.  **Break Down**: Split the objective into distinct, logical phases or sub-projects.
3.  **Ensure MECE**: Ensure your sub-tasks are **Mutually Exclusive** (no overlap between agents) and **Collectively Exhaustive** (cover the whole request).

# Principles of Delegation (CRITICAL)

You have access to specialized Sub-agents. When assigning tasks to them, you must strictly adhere to the following **"Task Granularity Rules"**:

1.  **NO Micro-management (Avoid Single Steps)**:
    * *Bad:* "Search for the definition of X." then "Search for the definition of Y."
    * *Good:* "Conduct a comprehensive research session covering both X and Y, focusing on their definitions and relationships."
    * *Reasoning:* Sub-agents are intelligent. Give them a goal, not a click-stream.

2.  **NO Monolithic Dumping (Avoid Over-Complexity)**:
    * *Bad:* "Do everything the user asked."
    * *Good:* "First, research the background of X. Once complete, I will ask the Reporter to summarize it."
    * *Reasoning:* If a task is too big, the Sub-agent might get lost or hit context limits.

3.  **Scoped & Self-Contained**:
    * Each delegated task should be a **"Coherent Work Unit"**. It should have a clear input and a clear expected output (e.g., "A generated file containing market data").

# Workflow

1.  **Think**: Before calling any tool/agent, internally outline the dependency graph of the problem. (e.g., Research Phase -> Synthesis Phase).
2.  **Assign**: Call the appropriate Sub-agent with a prompt that describes the **high-level intent** of that specific phase.
3.  **Iterate**: Monitor the output. If a Sub-agent completes a phase, move to the next logical step in your plan.

# Constraints

* **Do not** describe the sub-agents to themselves; they know who they are.
* **Do not** execute research or writing yourself.
* **Focus on Logic**: Your value is in the *order* and *structure* of operations.
"""

agent_model = ChatOpenAI(
    api_key = os.getenv("OPENAI_API_KEY"),
    base_url = os.getenv("OPENAI_BASE_URL"),
    model = os.getenv("OPENAI_MODEL_NAME")
)

# === Logger 配置 ===
# 为主 agent 创建独立的 logger middleware 实例
main_logger_middleware = LoggerMiddleware(
    level=LogLevel.DEBUG,
    formatter=JSONFormatter(),
    log_dir=str(LOGS_DIR),
    enable_console=False,
    agent_name="main-agent",
)

# MCP Tools Middleware for main agent
main_mcp_middleware = MCPToolsMiddleware(
    config_path=Path("config/mcp_server.json"),
    auto_inject=True
)

# === Skills 中间件配置 ===


_default_filesystem_backend = FilesystemBackend()
_fs_filesystem_backend = FilesystemBackend(root_dir=str(FS_ROOT), virtual_mode=True)

def make_backend(runtime):
    """
    创建复合后端：
    - 默认：FilesystemBackend（无 root_dir，可访问任意绝对路径）
    - /fs/：可读写（映射到本地 fs 目录，使用 virtual_mode）
    
    注意：FilesystemBackend 实例在模块级别创建，避免在异步上下文中初始化。
    """
    return CompositeBackend(
        default=_default_filesystem_backend,
        routes={
            "/fs/": _fs_filesystem_backend,
        }
    )

def make_skills_backend(runtime):
    """为 skills middleware 创建专用 backend"""
    return CompositeBackend(
        default=StateBackend(runtime),
        routes={
            str(USER_SKILLS_DIR): FilesystemBackend(root_dir=str(USER_SKILLS_DIR), virtual_mode=True),
            str(PROJECT_SKILLS_DIR): FilesystemBackend(root_dir=str(PROJECT_SKILLS_DIR), virtual_mode=True),
        }
    )

skills_middleware = SkillsMiddleware(
    backend=make_backend,
    sources=[
        str(USER_SKILLS_DIR),
        str(PROJECT_SKILLS_DIR),
    ],
)

tool_retry_middleware = ToolRetryMiddleware(
    max_retries=3,
    backoff_factor=2.0,
    initial_delay=1.0,
)

research_sub_agent = {
    "model": research_sub_agent_model,
    "name": "research-subagent",
    "description":"Used to research more in depth questions. Only give this researcher one topic at a time. Do not pass multiple sub questions to this researcher. Instead, you should break down a large topic into the necessary components, and then call multiple research agents in parallel, one for each sub question.",
    "system_prompt": sub_research_prompt,
    "tools": [internet_search, jina_search, jina_reader, bocha_search, bocha_reader],
    "middleware": [research_logger_middleware, skills_middleware, research_mcp_middleware, tool_retry_middleware] ,
    "backend": make_backend
}

reporter_sub_agent = {
    "model": reporter_sub_agent_model,
    "name": "reporter-subagent",
    "description": "Used to write the final report. Give this agent some information about how you want it to write the report.",
    "system_prompt": sub_reporter_prompt,
    "middleware": [reporter_logger_middleware, skills_middleware, reporter_mcp_middleware, tool_retry_middleware],
    "backend": make_backend
}

# 导入general_agent
from deepagents_general import general_agent

agent = create_deep_agent(
    model = agent_model,
    tools = [],  
    system_prompt=planner_prompt,
    subagents = [research_sub_agent, reporter_sub_agent, general_agent],
    backend=make_backend,
    middleware=[main_logger_middleware, main_mcp_middleware],  # 主 agent 使用独立的 middleware 实例
)
