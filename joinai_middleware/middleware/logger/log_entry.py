"""Core data structures for Agent Logger Middleware.

This module defines LogLevel, EventType, and LogEntry used throughout the logger.
"""

from dataclasses import dataclass, field
from datetime import datetime
from enum import IntEnum
from typing import Any


class LogLevel(IntEnum):
    """日志级别枚举，数值越小优先级越低"""
    DEBUG = 10
    INFO = 20
    WARNING = 30
    ERROR = 40


class EventType:
    """日志事件类型常量"""
    AGENT_START = "agent_start"
    AGENT_END = "agent_end"
    AGENT_ERROR = "agent_error"
    MODEL_CALL_START = "model_call_start"
    MODEL_CALL_END = "model_call_end"
    MODEL_CALL_ERROR = "model_call_error"
    TOOL_CALL_START = "tool_call_start"
    TOOL_CALL_END = "tool_call_end"
    TOOL_CALL_ERROR = "tool_call_error"


@dataclass
class LogEntry:
    """单条日志记录
    
    Attributes:
        timestamp: 日志时间戳
        level: 日志级别
        agent_name: Agent 名称（标识日志来源）
        event_type: 事件类型
        trace_id: 追踪标识符（内部使用，不输出到日志）
        message: 日志消息
        data: 附加数据
        duration_s: 执行耗时（秒），保留3位小数
    """
    timestamp: datetime
    level: LogLevel
    agent_name: str
    event_type: str
    trace_id: str
    message: str
    data: dict[str, Any] = field(default_factory=dict)
    duration_s: float | None = None
