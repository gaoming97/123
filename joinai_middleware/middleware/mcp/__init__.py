"""MCP Tools Middleware Package.

This package provides middleware for automatic discovery and registration
of MCP (Model Control Protocol) tools from configuration files.

Modules:
    - mcp_parser: Configuration parsing and tool discovery utilities
    - mcp_middleware: Main middleware implementation

Example usage:
    >>> from middleware.mcp import MCPToolsMiddleware
    >>> 
    >>> middleware = MCPToolsMiddleware(
    ...     config_path="mcp_server.json",
    ...     auto_inject=True
    ... )
"""

from .mcp_parser import (
    MCPConfigParser,
    MCPServerConfig,
    MCPToolInfo,
    load_and_parse_mcp_config,
    get_mcp_tools_for_prompt
)

from .mcp_middleware import (
    MCPToolsMiddleware,
    MCPToolsState,
    MCPToolsStateUpdate,
    create_mcp_middleware,
    get_mcp_system_prompt_addition
)

__all__ = [
    # Parser components
    "MCPConfigParser",
    "MCPServerConfig", 
    "MCPToolInfo",
    "load_and_parse_mcp_config",
    "get_mcp_tools_for_prompt",
    
    # Middleware components
    "MCPToolsMiddleware",
    "MCPToolsState",
    "MCPToolsStateUpdate",
    "create_mcp_middleware",
    "get_mcp_system_prompt_addition",
]

# Version info
__version__ = "1.0.0"
__author__ = "JoinAI Development Team"