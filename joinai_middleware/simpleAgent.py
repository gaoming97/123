import os
from pathlib import Path
from typing import Literal
from tavily import TavilyClient
from deepagents import create_deep_agent
from deepagents.backends import CompositeBackend, StateBackend, FilesystemBackend
from deepagents.backends.protocol import (
    BackendProtocol,
    EditResult,
    FileDownloadResponse,
    FileInfo,
    FileUploadResponse,
    GrepMatch,
    WriteResult,
)
from langchain.agents.middleware import ShellToolMiddleware, HostExecutionPolicy, HumanInTheLoopMiddleware
from langgraph.checkpoint.memory import InMemorySaver
from dotenv import load_dotenv
from langchain_openai import ChatOpenAI
from middleware.skills.skills_middleware import SkillsMiddleware
from middleware.logger import LoggerMiddleware, LogLevel, JSONFormatter
from middleware.mcp import MCPToolsMiddleware
import httpx
import urllib.parse

load_dotenv()

tavily_client = TavilyClient(api_key=os.getenv("TAVILY_API_KEY"))
jina_api_key = os.getenv("JINA_API_KEY", "")

def internet_search(query: str, max_results: int = 5, topic: Literal["general", "news", "finance"] = "general", include_raw_content: bool = False):
    """
    Run a web search
    """
    return tavily_client.search(query, max_results=max_results, include_raw_content=include_raw_content, topic=topic)

async def jina_search(query: str, max_results: int = 5) -> str:
    """
    使用 Jina AI Search API 进行网页搜索
    
    Args:
        query: 搜索查询
        max_results: 返回的最大结果数（默认5）
    
    Returns:
        搜索结果的 Markdown 格式文本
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
    使用 Jina AI Reader API 从 URL 提取内容
    
    Args:
        url: 要提取内容的目标 URL
        timeout: 超时时间（秒）
    
    Returns:
        提取的内容（Markdown 格式）
    """
    reader_url = f"https://r.jina.ai/{url}"
    headers = {}
    if jina_api_key:
        headers["Authorization"] = f"Bearer {jina_api_key}"
    
    async with httpx.AsyncClient(timeout=float(timeout)) as client:
        response = await client.get(reader_url, headers=headers)
        response.raise_for_status()
        return response.text


research_prompt = """
You are an expert researcher. Your job is to conduct thorough research, and then write a polished report.
You have access to an internet search tool as your primary means of gathering information.
"""

model = ChatOpenAI(
    api_key=os.getenv("OPENAI_API_KEY"),
    base_url=os.getenv("OPENAI_BASE_URL"),
    model=os.getenv("OPENAI_MODEL_NAME")
)

# === Skills、Logger 配置 ===
CURRENT_DIR = Path(__file__).parent.resolve()
USER_SKILLS_DIR = CURRENT_DIR / "user_skills"
PROJECT_SKILLS_DIR = CURRENT_DIR / "project_skills"
FS_ROOT = CURRENT_DIR / "fs"
LOGS_DIR = CURRENT_DIR / "logs"

_fs_filesystem_backend = FilesystemBackend(root_dir=str(FS_ROOT), virtual_mode=True)

# 日志目录会在 LoggerMiddleware 中自动创建
# === Logger 配置 ===
logger_middleware = LoggerMiddleware(
    level=LogLevel.DEBUG,  # 设置为 INFO 级别，记录关键事件
    formatter=JSONFormatter(),  # 使用 JSON 格式，便于日志分析
    log_dir=str(LOGS_DIR),  # 日志目录，每次执行创建新文件（文件名为 trace_id）
    enable_console=False,  # 不输出到控制台
    agent_name="agent",  # Agent 名称
)

class ReadOnlyBackend(BackendProtocol):
    def __init__(self, inner: BackendProtocol) -> None:
        self.inner = inner

    def ls_info(self, path: str) -> list[FileInfo]:
        return self.inner.ls_info(path)

    def read(self, file_path: str, offset: int = 0, limit: int = 2000) -> str:
        return self.inner.read(file_path, offset=offset, limit=limit)

    def grep_raw(self, pattern: str, path: str | None = None, glob: str | None = None) -> list[GrepMatch] | str:
        return self.inner.grep_raw(pattern, path=path, glob=glob)

    def glob_info(self, pattern: str, path: str = "/") -> list[FileInfo]:
        return self.inner.glob_info(pattern, path=path)

    def write(self, file_path: str, content: str) -> WriteResult:
        return WriteResult(error=f"Writes are not allowed: {file_path}")

    def edit(self, file_path: str, old_string: str, new_string: str, replace_all: bool = False) -> EditResult:
        return EditResult(error=f"Edits are not allowed: {file_path}")

    def upload_files(self, files: list[tuple[str, bytes]]) -> list[FileUploadResponse]:
        return [FileUploadResponse(path=path, error="permission_denied") for path, _ in files]

    def download_files(self, paths: list[str]) -> list[FileDownloadResponse]:
        return self.inner.download_files(paths)


_user_skills_backend = ReadOnlyBackend(FilesystemBackend(root_dir=str(USER_SKILLS_DIR), virtual_mode=True))
_project_skills_backend = ReadOnlyBackend(FilesystemBackend(root_dir=str(PROJECT_SKILLS_DIR), virtual_mode=True))


def make_backend(runtime):
    """
    创建复合后端：
    - 默认：StateBackend（仅线程内内存，不触达磁盘）
    - /fs/：可读写（映射到本地 fs 目录，使用 virtual_mode）
    
    注意：FilesystemBackend 实例在模块级别创建，避免在异步上下文中初始化。
    """
    return CompositeBackend(
        default=StateBackend(runtime),
        routes={
            "/fs/": _fs_filesystem_backend,
            "/user_skills/": _user_skills_backend,
            "/project_skills/": _project_skills_backend,
        }
    )

def make_skills_backend(runtime):
    """为 skills middleware 创建专用 backend"""
    return CompositeBackend(
        default=StateBackend(runtime),
        routes={
            "/user_skills/": _user_skills_backend,
            "/project_skills/": _project_skills_backend,
        }
    )

skills_middleware = SkillsMiddleware(
    backend=make_skills_backend,
    sources=[
        "/user_skills/",
        "/project_skills/",
    ],
)

# MCP Tools Middleware
mcp_middleware = MCPToolsMiddleware(
    config_path=Path("config/mcp_server.json"),
    auto_inject=True
)

shell_middleware = ShellToolMiddleware(
    workspace_root = str(CURRENT_DIR),
    execution_policy=HostExecutionPolicy(),
)

human_in_the_loop_middleware = HumanInTheLoopMiddleware(
    interrupt_on={
        "internet_search": {"allowed_decisions": ["approve", "edit", "reject"],},
    },
)

# import sys

# _agent_kwargs = {
#     "model": model,
#     "tools": [internet_search],
#     "middleware": [human_in_the_loop_middleware],
#     "system_prompt": research_prompt,
# }

# if "langgraph_api" not in sys.modules:
#     _agent_kwargs["checkpointer"] = InMemorySaver()

# agent = create_deep_agent(**_agent_kwargs)

agent = create_deep_agent(
    model=model,
    tools=[internet_search],
    # middleware=[human_in_the_loop_middleware],
    middleware=[logger_middleware, skills_middleware, mcp_middleware],
    system_prompt=research_prompt,
    backend=make_backend,
)
