"""MCP configuration parser used by the MCP tools middleware."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


@dataclass
class MCPServerConfig:
    """Normalized configuration for one MCP server."""

    name: str
    transport: str
    enabled: bool = True
    command: str | None = None
    args: list[str] = field(default_factory=list)
    url: str | None = None
    headers: dict[str, str] | None = None
    env: dict[str, str] | None = None
    description: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)

    def to_client_config(self) -> dict[str, Any]:
        """Convert normalized config to MultiServerMCPClient server config."""
        payload: dict[str, Any] = {"transport": self.transport}
        if self.command:
            payload["command"] = self.command
        if self.args:
            payload["args"] = self.args
        if self.url:
            payload["url"] = self.url
        if self.headers:
            payload["headers"] = self.headers
        if self.env:
            payload["env"] = self.env
        return payload


@dataclass
class MCPToolInfo:
    """Tool info exposed for prompt rendering and compatibility."""

    server_name: str
    tool_name: str
    description: str | None = None
    prefix: str | None = None


class MCPConfigParser:
    """Parse and normalize MCP config JSON."""

    def __init__(self, config_path: Path | str | None = None) -> None:
        self.config_path = Path(config_path) if config_path else self._find_default_config_path()
        self.servers: dict[str, MCPServerConfig] = {}
        self.tools: list[MCPToolInfo] = []

    def _find_default_config_path(self) -> Path:
        candidates = [
            Path.cwd() / "config" / "mcp_server.json",
            Path.cwd() / "mcp_server.json",
            Path(__file__).resolve().parents[2] / "config" / "mcp_server.json",
            Path(__file__).resolve().parents[2] / "mcp_server.json",
            Path(__file__).resolve().parents[3] / "config" / "mcp_server.json",
        ]
        for path in candidates:
            if path.exists():
                return path
        return candidates[0]

    def load_config(self) -> dict[str, Any]:
        if not self.config_path.exists():
            raise FileNotFoundError(f"MCP configuration file not found: {self.config_path}")
        with open(self.config_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            raise ValueError("MCP configuration must be a JSON object")
        return data

    def parse_servers(self, config_data: dict[str, Any]) -> dict[str, MCPServerConfig]:
        source = config_data.get("mcpServers") if "mcpServers" in config_data else config_data
        if not isinstance(source, dict):
            raise ValueError("MCP config must be a mapping of server_name -> config")

        parsed: dict[str, MCPServerConfig] = {}
        for name, raw in source.items():
            if not isinstance(raw, dict):
                logger.warning("Skip invalid MCP server config for '%s': expected object", name)
                continue

            enabled = bool(raw.get("enabled", True))
            transport = self._normalize_transport(raw)
            server = MCPServerConfig(
                name=name,
                transport=transport,
                enabled=enabled,
                command=raw.get("command"),
                args=list(raw.get("args", [])) if isinstance(raw.get("args", []), list) else [],
                url=raw.get("url"),
                headers=raw.get("headers") if isinstance(raw.get("headers"), dict) else None,
                env=raw.get("env") if isinstance(raw.get("env"), dict) else None,
                description=raw.get("description"),
                raw=raw,
            )
            parsed[name] = server

        self.servers = parsed
        return parsed

    def _normalize_transport(self, raw: dict[str, Any]) -> str:
        transport = str(raw.get("transport", "")).strip().lower()
        if transport in {"http", "streamable-http", "streamable_http"}:
            return "streamable_http"
        if transport:
            return transport
        if raw.get("url"):
            return "streamable_http"
        return "stdio"

    def get_enabled_servers(self) -> dict[str, MCPServerConfig]:
        return {k: v for k, v in self.servers.items() if v.enabled}

    def get_client_config(self) -> dict[str, dict[str, Any]]:
        return {name: server.to_client_config() for name, server in self.get_enabled_servers().items()}

    def generate_tool_listings(self) -> list[MCPToolInfo]:
        return self.tools

    def get_system_prompt_addition(self) -> str:
        if not self.tools:
            return ""
        lines = ["## Available MCP Tools", ""]
        for tool in self.tools:
            label = f"- `{tool.tool_name}`"
            if tool.description:
                label += f": {tool.description}"
            lines.append(label)
        return "\n".join(lines)


def load_and_parse_mcp_config(config_path: Path | str | None = None) -> MCPConfigParser:
    parser = MCPConfigParser(config_path)
    payload = parser.load_config()
    parser.parse_servers(payload)
    return parser


def get_mcp_tools_for_prompt(config_path: Path | str | None = None) -> str:
    parser = load_and_parse_mcp_config(config_path)
    return parser.get_system_prompt_addition()
