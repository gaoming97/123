"""Log sinks for Agent Logger Middleware.

This module provides output destinations for log messages.
Supports console output and file output with thread-safe writes.
"""

import asyncio
import sys
import threading
from pathlib import Path
from typing import Protocol


class LogSink(Protocol):
    """日志输出目标协议
    
    定义日志输出目标必须实现的接口。
    """
    
    def write(self, formatted_message: str) -> None:
        """写入格式化后的日志
        
        Args:
            formatted_message: 已格式化的日志消息
        """
        ...
    
    async def awrite(self, formatted_message: str) -> None:
        """异步写入格式化后的日志
        
        Args:
            formatted_message: 已格式化的日志消息
        """
        ...
    
    def close(self) -> None:
        """关闭资源"""
        ...
    
    async def aclose(self) -> None:
        """异步关闭资源"""
        ...


class ConsoleSink:
    """控制台输出
    
    将日志消息输出到标准错误流（stderr）。
    """
    
    def write(self, formatted_message: str) -> None:
        """写入格式化后的日志到控制台
        
        Args:
            formatted_message: 已格式化的日志消息
        """
        print(formatted_message, file=sys.stderr)
    
    async def awrite(self, formatted_message: str) -> None:
        """异步写入格式化后的日志到控制台
        
        Args:
            formatted_message: 已格式化的日志消息
        """
        await asyncio.to_thread(print, formatted_message, file=sys.stderr)
    
    def close(self) -> None:
        """关闭资源（控制台无需关闭）"""
        pass
    
    async def aclose(self) -> None:
        """异步关闭资源（控制台无需关闭）"""
        pass


class FileSink:
    """文件输出
    
    将日志消息写入文件，支持线程安全的并发写入。
    
    Attributes:
        file_path: 日志文件路径
    """
    
    def __init__(self, file_path: str | Path, lazy_init: bool = False):
        """初始化文件输出
        
        Args:
            file_path: 日志文件路径
            lazy_init: 是否延迟初始化（用于异步环境）
        """
        # 保存原始路径，延迟 Path 转换以避免在异步上下文中调用 os.getcwd()
        self._raw_file_path = file_path
        self._file_path: Path | None = None
        self._lock = threading.Lock()
        self._file = None
        self._initialized = False
        
        if not lazy_init:
            self._init_sync()
    
    @property
    def file_path(self) -> Path:
        """获取文件路径（延迟转换为 Path）"""
        if self._file_path is None:
            self._file_path = Path(self._raw_file_path)
        return self._file_path
    
    def _init_sync(self) -> None:
        """同步初始化文件"""
        if self._initialized:
            return
        # Ensure parent directory exists
        self.file_path.parent.mkdir(parents=True, exist_ok=True)
        self._file = open(self.file_path, "a", encoding="utf-8")
        self._initialized = True
    
    async def _init_async(self) -> None:
        """异步初始化文件"""
        if self._initialized:
            return
        # 使用 asyncio.to_thread 来执行阻塞的文件操作
        await asyncio.to_thread(self._init_sync)
    
    def write(self, formatted_message: str) -> None:
        """写入格式化后的日志到文件
        
        使用线程锁确保并发写入的安全性。
        
        Args:
            formatted_message: 已格式化的日志消息
        """
        if not self._initialized:
            self._init_sync()
        
        with self._lock:
            self._file.write(formatted_message + "\n")
            self._file.flush()
    
    async def awrite(self, formatted_message: str) -> None:
        """异步写入格式化后的日志到文件
        
        Args:
            formatted_message: 已格式化的日志消息
        """
        if not self._initialized:
            await self._init_async()
        
        # 使用 asyncio.to_thread 来执行阻塞的文件写入
        await asyncio.to_thread(self._write_sync, formatted_message)
    
    def _write_sync(self, formatted_message: str) -> None:
        """同步写入（供 asyncio.to_thread 调用）"""
        with self._lock:
            self._file.write(formatted_message + "\n")
            self._file.flush()
    
    def close(self) -> None:
        """关闭文件资源"""
        if self._file and not self._file.closed:
            with self._lock:
                self._file.close()
    
    async def aclose(self) -> None:
        """异步关闭文件资源"""
        await asyncio.to_thread(self.close)
