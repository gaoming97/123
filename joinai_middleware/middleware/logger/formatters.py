"""Log formatters for Agent Logger Middleware.

This module provides formatters to convert LogEntry objects into string representations.
Supports JSON format for structured logging and text format for human-readable output.
"""

import json
from typing import Protocol

from middleware.logger.log_entry import LogEntry


class LogFormatter(Protocol):
    """日志格式化器协议"""
    
    def format(self, entry: LogEntry) -> str:
        """将 LogEntry 格式化为字符串
        
        Args:
            entry: 要格式化的日志条目
            
        Returns:
            格式化后的字符串
        """
        ...


class JSONFormatter:
    """JSON 格式化器
    
    将 LogEntry 转换为 JSON 字符串，适用于结构化日志分析。
    """
    
    def format(self, entry: LogEntry) -> str:
        """将 LogEntry 格式化为 JSON 字符串
        
        Args:
            entry: 要格式化的日志条目
            
        Returns:
            JSON 格式的字符串
        """
        # duration_s 保留3位小数
        duration_s = round(entry.duration_s, 3) if entry.duration_s is not None else None
        
        return json.dumps({
            "timestamp": entry.timestamp.isoformat(),
            "level": entry.level.name,
            "agent_name": entry.agent_name,
            "event_type": entry.event_type,
            "message": entry.message,
            "data": entry.data,
            "duration_s": duration_s,
        }, ensure_ascii=False)


class TextFormatter:
    """人类可读文本格式化器
    
    将 LogEntry 转换为易于阅读的文本格式，适用于控制台输出。
    """
    
    def format(self, entry: LogEntry) -> str:
        """将 LogEntry 格式化为人类可读的文本
        
        Args:
            entry: 要格式化的日志条目
            
        Returns:
            文本格式的字符串
        """
        duration = f" ({entry.duration_s:.3f}s)" if entry.duration_s else ""
        return (
            f"[{entry.timestamp.strftime('%Y-%m-%d %H:%M:%S')}] "
            f"[{entry.level.name}] "
            f"[{entry.agent_name}] "
            f"{entry.event_type}: {entry.message}{duration}"
        )
