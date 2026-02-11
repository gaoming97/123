"""JoinAI Middleware Package.

This package contains various middleware components for enhancing
LangChain agents with additional capabilities.

Available Middleware:
    - Logger: Comprehensive logging for agent execution
    - Skills: Agent skills management and progressive disclosure
    - MCP: MCP server tools discovery and registration

Example usage:
    >>> from middleware import LoggerMiddleware, SkillsMiddleware, MCPToolsMiddleware
    >>> 
    >>> # Combine multiple middleware
    >>> middleware_stack = [
    ...     LoggerMiddleware(level=LogLevel.INFO),
    ...     SkillsMiddleware(backend=my_backend, sources=["/skills/"]),
    ...     MCPToolsMiddleware(config_path="mcp_server.json")
    ... ]
"""

# Import core middleware components
from .logger import LoggerMiddleware, LogLevel, JSONFormatter, TextFormatter
from .skills import SkillsMiddleware, SkillMetadata
from .mcp import MCPToolsMiddleware, MCPToolInfo

# Type exports
from .logger.log_entry import LogEntry, EventType
from .logger.sinks import LogSink, ConsoleSink, FileSink
from .skills.skills_middleware import SkillsState, SkillsStateUpdate
from .mcp.mcp_middleware import MCPToolsState, MCPToolsStateUpdate

__all__ = [
    # Logger middleware
    "LoggerMiddleware",
    "LogLevel",
    "JSONFormatter", 
    "TextFormatter",
    "LogEntry",
    "EventType",
    "LogSink",
    "ConsoleSink",
    "FileSink",
    
    # Skills middleware
    "SkillsMiddleware",
    "SkillMetadata",
    "SkillsState",
    "SkillsStateUpdate",
    
    # MCP middleware
    "MCPToolsMiddleware",
    "MCPToolInfo",
    "MCPToolsState",
    "MCPToolsStateUpdate",
]

# Package metadata
__version__ = "1.0.0"
__author__ = "JoinAI Development Team"