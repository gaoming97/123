"""MCP middleware with dynamic tool registration and execution routing."""

from __future__ import annotations

import asyncio
import json
import logging
from importlib import import_module
from pathlib import Path
from typing import Annotated, Any

try:
    from typing import NotRequired
except ImportError:
    from typing_extensions import NotRequired

from collections.abc import Awaitable, Callable
from langchain.agents.middleware.types import (
    AgentMiddleware,
    AgentState,
    ModelRequest,
    ModelResponse,
    PrivateStateAttr,
    ToolCallRequest,
)
from langchain_core.messages import SystemMessage, ToolMessage
from langgraph.types import Command

from middleware.mcp.mcp_parser import MCPConfigParser

logger = logging.getLogger(__name__)


class MCPToolsState(AgentState):
    """State fields used by MCP middleware."""

    mcp_config_loaded: NotRequired[Annotated[bool, PrivateStateAttr]]
    mcp_tool_names: NotRequired[Annotated[list[str], PrivateStateAttr]]
    mcp_load_error: NotRequired[Annotated[str, PrivateStateAttr]]


class MCPToolsStateUpdate(dict):
    """Backward-compatible alias for state updates."""


class MCPToolsMiddleware(AgentMiddleware):
    """Load MCP tools from config and route tool calls by tool name."""

    state_schema = MCPToolsState

    def __init__(
        self,
        *,
        config_path: Path | str | None = None,
        auto_inject: bool = True,
        system_prompt_template: str | None = None,
    ) -> None:
        self.config_path = Path(config_path) if config_path else None
        self.auto_inject = auto_inject
        self._system_prompt_template = system_prompt_template or self._default_system_prompt()
        self._mcp_tools: list[Any] = []
        self._mcp_tools_by_name: dict[str, Any] = {}
        self._load_attempted = False
        self._last_error = ""

    def _default_system_prompt(self) -> str:
        return """
## MCP Tools

The following MCP tools are available:

{mcp_tools_section}
"""

    def _load_client_config(self) -> tuple[Path, dict[str, dict[str, Any]]]:
        parser = MCPConfigParser(self.config_path)
        payload = parser.load_config()
        parser.parse_servers(payload)
        return parser.config_path, parser.get_client_config()

    @staticmethod
    def _tool_name(tool: Any) -> str:
        return getattr(tool, "name", str(tool))

    @staticmethod
    def _format_exc(exc: Exception) -> str:
        if hasattr(exc, "exceptions"):
            parts = [f"{type(e).__name__}: {e}" for e in getattr(exc, "exceptions", [])]
            if parts:
                return f"{type(exc).__name__}: {exc}; sub-errors=[{' | '.join(parts)}]"
        return f"{type(exc).__name__}: {exc}"

    async def _fetch_tools(self) -> list[Any]:
        mcp_client_module = await asyncio.to_thread(import_module, "langchain_mcp_adapters.client")
        MultiServerMCPClient = getattr(mcp_client_module, "MultiServerMCPClient")

        config_path, client_config = await asyncio.to_thread(self._load_client_config)
        logger.info("MCP config loaded from %s with servers: %s", config_path, list(client_config.keys()))

        all_tools: list[Any] = []
        seen: set[str] = set()
        errors: list[str] = []

        for server_name, server_cfg in client_config.items():
            try:
                client = MultiServerMCPClient({server_name: server_cfg})
                server_tools = await client.get_tools()
                loaded = 0
                for tool in server_tools:
                    name = self._tool_name(tool)
                    if name in seen:
                        continue
                    seen.add(name)
                    all_tools.append(tool)
                    loaded += 1
                logger.info("Loaded %d MCP tools from '%s'", loaded, server_name)
            except Exception as exc:
                err = f"{server_name}: {self._format_exc(exc)}"
                errors.append(err)
                logger.warning("Failed loading MCP server '%s': %s", server_name, err)

        self._last_error = "; ".join(errors)

        if not all_tools and errors:
            raise RuntimeError(self._last_error)

        return all_tools

    async def _ensure_loaded_async(self) -> None:
        if self._load_attempted:
            return
        try:
            self._mcp_tools = await self._fetch_tools()
            self._mcp_tools_by_name = {self._tool_name(t): t for t in self._mcp_tools}
            self._load_attempted = True
            logger.info("Loaded %d MCP tools in middleware", len(self._mcp_tools))
        except Exception as exc:
            self._mcp_tools = []
            self._mcp_tools_by_name = {}
            self._load_attempted = False
            if not self._last_error:
                self._last_error = self._format_exc(exc)
            logger.warning("Failed to load MCP tools: %s", self._last_error)

    def _ensure_loaded_sync(self) -> None:
        if self._load_attempted:
            return
        try:
            asyncio.get_running_loop()
            return
        except RuntimeError:
            pass
        asyncio.run(self._ensure_loaded_async())

    def _render_tools(self) -> list[str]:
        return sorted(self._mcp_tools_by_name.keys())

    def _inject_prompt(self, system_prompt: str | None, tool_names: list[str]) -> str | None:
        if not self.auto_inject:
            return system_prompt
        body = "\n".join(f"- `{name}`" for name in tool_names) if tool_names else "(No MCP tools available)"
        section = self._system_prompt_template.format(mcp_tools_section=body).strip()
        if not section:
            return system_prompt
        if system_prompt:
            return f"{system_prompt}\n\n{section}"
        return section

    def before_agent(self, state: AgentState, runtime) -> dict[str, Any] | None:
        self._ensure_loaded_sync()
        return {
            "mcp_config_loaded": True,
            "mcp_tool_names": self._render_tools(),
            "mcp_load_error": self._last_error,
        }

    async def abefore_agent(self, state: AgentState, runtime) -> dict[str, Any] | None:
        await self._ensure_loaded_async()
        return {
            "mcp_config_loaded": True,
            "mcp_tool_names": self._render_tools(),
            "mcp_load_error": self._last_error,
        }

    def wrap_model_call(
        self,
        request: ModelRequest,
        handler: Callable[[ModelRequest], ModelResponse],
    ):
        self._ensure_loaded_sync()
        merged_tools = list(request.tools or [])
        existing = {self._tool_name(t) for t in merged_tools}
        for tool in self._mcp_tools:
            name = self._tool_name(tool)
            if name not in existing:
                merged_tools.append(tool)
                existing.add(name)

        tool_names = request.state.get("mcp_tool_names") or self._render_tools()
        prompt = self._inject_prompt(request.system_prompt, tool_names)
        system_message = SystemMessage(content=prompt) if prompt else None
        return handler(request.override(tools=merged_tools, system_message=system_message))

    async def awrap_model_call(
        self,
        request: ModelRequest,
        handler: Callable[[ModelRequest], Awaitable[ModelResponse]],
    ):
        await self._ensure_loaded_async()
        merged_tools = list(request.tools or [])
        existing = {self._tool_name(t) for t in merged_tools}
        for tool in self._mcp_tools:
            name = self._tool_name(tool)
            if name not in existing:
                merged_tools.append(tool)
                existing.add(name)

        tool_names = request.state.get("mcp_tool_names") or self._render_tools()
        prompt = self._inject_prompt(request.system_prompt, tool_names)
        system_message = SystemMessage(content=prompt) if prompt else None
        return await handler(request.override(tools=merged_tools, system_message=system_message))

    def wrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], ToolMessage | Command[Any]],
    ):
        tool_name = request.tool_call.get("name", "")
        mcp_tool = self._mcp_tools_by_name.get(tool_name)
        if not mcp_tool:
            return handler(request)

        args = request.tool_call.get("args", {})
        if not isinstance(args, dict):
            args = {}
        try:
            result = mcp_tool.invoke(args)
            content = result if isinstance(result, str) else json.dumps(result, ensure_ascii=False)
            return ToolMessage(content=content, tool_call_id=request.tool_call["id"], name=tool_name)
        except Exception as exc:
            return ToolMessage(
                content=f"MCP tool '{tool_name}' failed: {self._format_exc(exc)}",
                tool_call_id=request.tool_call["id"],
                name=tool_name,
                status="error",
            )

    async def awrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], Awaitable[ToolMessage | Command[Any]]],
    ):
        tool_name = request.tool_call.get("name", "")
        mcp_tool = self._mcp_tools_by_name.get(tool_name)
        if not mcp_tool:
            return await handler(request)

        args = request.tool_call.get("args", {})
        if not isinstance(args, dict):
            args = {}
        try:
            if hasattr(mcp_tool, "ainvoke"):
                result = await mcp_tool.ainvoke(args)
            else:
                result = await asyncio.to_thread(mcp_tool.invoke, args)
            content = result if isinstance(result, str) else json.dumps(result, ensure_ascii=False)
            return ToolMessage(content=content, tool_call_id=request.tool_call["id"], name=tool_name)
        except Exception as exc:
            return ToolMessage(
                content=f"MCP tool '{tool_name}' failed: {self._format_exc(exc)}",
                tool_call_id=request.tool_call["id"],
                name=tool_name,
                status="error",
            )


def create_mcp_middleware(config_path: Path | str | None = None, auto_inject: bool = True) -> MCPToolsMiddleware:
    return MCPToolsMiddleware(config_path=config_path, auto_inject=auto_inject)


def get_mcp_system_prompt_addition(config_path: Path | str | None = None) -> str:
    try:
        parser = MCPConfigParser(config_path)
        payload = parser.load_config()
        parser.parse_servers(payload)
        servers = parser.get_enabled_servers()
        if not servers:
            return ""
        return "\n".join(["## MCP Servers", ""] + [f"- `{name}`" for name in servers])
    except Exception as exc:
        logger.warning("Failed to render MCP prompt section: %s", exc)
        return ""


__all__ = [
    "MCPToolsMiddleware",
    "MCPToolsState",
    "MCPToolsStateUpdate",
    "create_mcp_middleware",
    "get_mcp_system_prompt_addition",
]
