"""Agent Logger Middleware module.

This module provides logging capabilities for LangChain agents, capturing and
recording agent execution events including model calls, tool calls, and
lifecycle events.

Main Components:
    - LoggerMiddleware: The main middleware class for logging agent execution
    - LogLevel: Enumeration of log levels (DEBUG, INFO, WARNING, ERROR)
    - LogEntry: Data class representing a single log entry
    - EventType: Constants for log event types

Formatters:
    - LogFormatter: Protocol for log formatters
    - JSONFormatter: Formats log entries as JSON strings
    - TextFormatter: Formats log entries as human-readable text

Sinks:
    - LogSink: Protocol for log output destinations
    - ConsoleSink: Outputs logs to console (stderr)
    - FileSink: Outputs logs to a file with thread-safe writes

State:
    - LoggerState: TypedDict for logger middleware state

Example:
    >>> from middleware.logger import (
    ...     LoggerMiddleware,
    ...     LogLevel,
    ...     JSONFormatter,
    ...     FileSink,
    ...     ConsoleSink,
    ... )
    >>> 
    >>> # Create middleware with custom configuration
    >>> middleware = LoggerMiddleware(
    ...     level=LogLevel.DEBUG,
    ...     formatter=JSONFormatter(),
    ...     sinks=[ConsoleSink(), FileSink("agent.log")],
    ... )
"""

from middleware.logger.log_entry import LogEntry, LogLevel, EventType
from middleware.logger.formatters import LogFormatter, JSONFormatter, TextFormatter
from middleware.logger.sinks import LogSink, ConsoleSink, FileSink
from middleware.logger.logger_middleware import LoggerMiddleware

__all__ = [
    # Core data structures
    "LogEntry",
    "LogLevel",
    "EventType",
    # Formatters
    "LogFormatter",
    "JSONFormatter",
    "TextFormatter",
    # Sinks
    "LogSink",
    "ConsoleSink",
    "FileSink",
    # Middleware
    "LoggerMiddleware",
]
