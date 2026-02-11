"""Logger Middleware for Agent execution logging.

This module provides the LoggerMiddleware class that captures and logs
agent execution events including model calls, tool calls, and lifecycle events.
"""

import asyncio
import sys
import threading
import time
import uuid
from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from datetime import datetime
from pathlib import Path
from typing import Any, NotRequired, TypedDict, TYPE_CHECKING

from langchain.agents.middleware import AgentMiddleware
from langgraph.runtime import Runtime

from middleware.logger.formatters import LogFormatter, TextFormatter
from middleware.logger.log_entry import EventType, LogEntry, LogLevel
from middleware.logger.sinks import ConsoleSink, LogSink, FileSink

if TYPE_CHECKING:
    from langchain.agents.middleware import ModelRequest, ModelResponse
    from langchain.tools.tool_node import ToolCallRequest
    from langchain.messages import ToolMessage
    from langgraph.types import Command


class LoggerMiddleware(AgentMiddleware):
    """Agent 日志记录中间件
    
    基于 LangChain middleware 架构的日志记录组件，用于捕获和记录
    Agent 执行过程中的关键事件。
    
    IMPORTANT: 此 middleware 不修改 agent state，所有状态通过
    contextvars 管理，避免并发冲突。
    
    并发安全设计：
    - trace_id 使用 ContextVar 存储，每个 asyncio task 独立
    - sinks 使用字典存储，以 trace_id 为 key，避免并发任务间的干扰
    - 使用 threading.Lock 保护字典操作
    
    Attributes:
        level: 日志级别，低于此级别的日志将被过滤
        formatter: 日志格式化器
        sinks: 日志输出目标列表
    
    Example:
        >>> from middleware.logger import LoggerMiddleware, LogLevel, JSONFormatter, FileSink
        >>> middleware = LoggerMiddleware(
        ...     level=LogLevel.DEBUG,
        ...     formatter=JSONFormatter(),
        ...     sinks=[ConsoleSink(), FileSink("agent.log")],
        ... )
    """
    
    # Context Variables for per-execution state isolation
    # trace_id 仍然使用 ContextVar，因为它在每个 asyncio task 中是独立的
    _context_trace_id: ContextVar[str | None] = ContextVar('logger_trace_id', default=None)
    _context_start_time: ContextVar[float | None] = ContextVar('logger_start_time', default=None)
    _context_model_call_start_time: ContextVar[float | None] = ContextVar('logger_model_call_start_time', default=None)
    
    def __init__(
        self,
        *,
        level: LogLevel = LogLevel.INFO,
        formatter: LogFormatter | None = None,
        sinks: list[LogSink] | None = None,
        log_dir: str | None = None,
        enable_console: bool = False,
        agent_name: str = "agent",
    ) -> None:
        """初始化 LoggerMiddleware
        
        Args:
            level: 日志级别，默认为 INFO。低于此级别的日志将被过滤。
            formatter: 日志格式化器，默认为 TextFormatter。
            sinks: 日志输出目标列表。如果提供，将忽略 log_dir 和 enable_console。
            log_dir: 日志目录路径。如果提供，每次 Agent 执行会创建新的日志文件（文件名为 trace_id）。
            enable_console: 是否输出到控制台，默认为 False。
            agent_name: Agent 名称，用于标识日志来源，默认为 "agent"。
        """
        self.level = level
        self.formatter = formatter or TextFormatter()
        self.agent_name = agent_name
        # 保存原始路径字符串，延迟 Path 转换以避免在异步上下文中调用 os.getcwd()
        self._raw_log_dir = log_dir
        self._log_dir: Path | None = None
        self.enable_console = enable_console
        
        # 基础 sinks（所有上下文共享的 sinks）
        self._base_sinks: list[LogSink] = []
        
        # 如果用户提供了自定义 sinks，使用它们
        if sinks is not None:
            self._base_sinks = list(sinks)
            self._use_custom_sinks = True
        else:
            # 否则使用动态 sinks（在 before_agent 中创建）
            self._use_custom_sinks = False
            
            # 如果启用控制台，添加 ConsoleSink
            if self.enable_console:
                self._base_sinks.append(ConsoleSink())
        
        # 使用字典存储每个 trace_id 对应的 sinks，避免并发任务间的干扰
        # 这是解决 LangGraph 并行 subagent 问题的关键
        self._active_sinks: dict[str, list[LogSink]] = {}
        self._active_file_sinks: dict[str, LogSink] = {}
        self._sinks_lock = threading.Lock()
        
        # 清理上下文变量，确保新实例不会继承旧的上下文状态
        # 这对于测试场景很重要，其中多个实例可能在同一线程中创建
        self._context_trace_id.set(None)
        self._context_start_time.set(None)
        self._context_model_call_start_time.set(None)
        
        # 临时保留这些实例属性，直到 task 3 重构生命周期方法
        # 这些属性将在 task 3 中被移除，改用 context variables
        self._trace_id: str | None = None
        self._agent_start_time: float | None = None
        self._model_call_start_time: float | None = None
        self._current_file_sink: LogSink | None = None
    
    @property
    def log_dir(self) -> Path | None:
        """获取日志目录路径（延迟转换为 Path）"""
        if self._log_dir is None and self._raw_log_dir is not None:
            self._log_dir = Path(self._raw_log_dir)
        return self._log_dir
    
    def _generate_trace_id(self) -> str:
        """生成唯一追踪 ID
        
        Returns:
            UUID 格式的追踪标识符
        """
        return str(uuid.uuid4())
    
    def _get_current_sinks(self) -> list[LogSink]:
        """获取当前上下文的 sinks 列表
        
        根据当前 trace_id 从字典中获取对应的 sinks。
        如果 trace_id 不存在，返回 base_sinks 的副本。
        
        优先使用 ContextVar，如果为 None 则使用实例变量作为 fallback。
        这解决了 ContextVar 在不同 hook 间丢失的问题。
        
        Returns:
            当前上下文的 sinks 列表
        """
        # 优先使用 ContextVar
        trace_id = self._context_trace_id.get()
        
        # 如果 ContextVar 为 None，使用实例变量作为 fallback
        if trace_id is None:
            trace_id = self._trace_id
        
        if trace_id is None:
            return list(self._base_sinks)
        
        with self._sinks_lock:
            if trace_id in self._active_sinks:
                return self._active_sinks[trace_id]
            # 如果 trace_id 存在但没有对应的 sinks，返回 base_sinks 的副本
            return list(self._base_sinks)
    
    def _add_sink(self, sink: LogSink) -> None:
        """向当前上下文添加 sink
        
        Args:
            sink: 要添加的 LogSink 实例
        """
        trace_id = self._context_trace_id.get()
        if trace_id is None:
            # 没有 trace_id，添加到 base_sinks
            self._base_sinks.append(sink)
            return
        
        with self._sinks_lock:
            if trace_id in self._active_sinks:
                self._active_sinks[trace_id].append(sink)
            else:
                # 创建新的 sinks 列表
                sinks = list(self._base_sinks)
                sinks.append(sink)
                self._active_sinks[trace_id] = sinks
    
    def _remove_sink(self, sink: LogSink) -> None:
        """从当前上下文移除 sink
        
        Args:
            sink: 要移除的 LogSink 实例
        """
        trace_id = self._context_trace_id.get()
        if trace_id is None:
            # 没有 trace_id，从 base_sinks 移除
            try:
                self._base_sinks.remove(sink)
            except ValueError:
                pass
            return
        
        with self._sinks_lock:
            if trace_id in self._active_sinks:
                try:
                    self._active_sinks[trace_id].remove(sink)
                except ValueError:
                    pass
    
    def _log(self, entry: LogEntry) -> None:
        """内部日志方法（向后兼容）
        
        根据日志级别过滤，然后格式化并写入所有 sink。
        这是一个向后兼容的方法，内部调用 _safe_log()。
        
        Args:
            entry: 要记录的日志条目
        """
        # For backward compatibility, delegate to _safe_log
        self._safe_log(entry)
    
    def _safe_format(self, entry: LogEntry) -> str:
        """安全的格式化方法
        
        如果格式化失败，返回 fallback 格式。
        
        Args:
            entry: 要格式化的日志条目
            
        Returns:
            格式化后的字符串
        """
        try:
            return self.formatter.format(entry)
        except Exception as e:
            # Fallback format
            return (
                f"[{entry.timestamp.isoformat()}] [{entry.level.name}] "
                f"[{entry.agent_name}] [{entry.trace_id}] {entry.event_type}: {entry.message} "
                f"(format error: {e})"
            )
    
    def _safe_log(self, entry: LogEntry) -> None:
        """安全的日志方法
        
        确保不会因日志失败影响 Agent 执行。
        单个 sink 写入失败不影响其他 sink。
        
        自动检测是否在异步上下文中：
        - 如果在异步上下文中，使用 asyncio.to_thread 避免阻塞
        - 否则直接使用同步方式
        
        Args:
            entry: 要记录的日志条目
        """
        # 检测是否在异步上下文中
        try:
            loop = asyncio.get_running_loop()
            # 在异步上下文中，使用 asyncio.create_task 或 to_thread
            # 但由于这是同步方法，我们使用 run_coroutine_threadsafe
            # 或者直接在后台线程中执行
            import threading
            
            # 捕获当前的 sinks，避免在线程中访问 ContextVar
            current_sinks = self._get_current_sinks()
            
            # 在后台线程中执行日志写入，避免阻塞事件循环
            def log_in_thread():
                self._sync_safe_log_with_sinks(entry, current_sinks)
            
            thread = threading.Thread(target=log_in_thread, daemon=True)
            thread.start()
        except RuntimeError:
            # 不在异步上下文中，直接使用同步方式
            self._sync_safe_log(entry)
    
    def _sync_safe_log(self, entry: LogEntry) -> None:
        """同步安全的日志方法（内部使用）
        
        Args:
            entry: 要记录的日志条目
        """
        try:
            if entry.level >= self.level:
                formatted = self._safe_format(entry)
                for sink in self._get_current_sinks():
                    try:
                        sink.write(formatted)
                    except Exception as e:
                        print(f"Logger sink error: {e}", file=sys.stderr)
        except Exception as e:
            print(f"Logger error: {e}", file=sys.stderr)
    
    def _sync_safe_log_with_sinks(self, entry: LogEntry, sinks: list[LogSink]) -> None:
        """同步安全的日志方法，使用显式传入的 sinks（用于线程）
        
        This method is used when logging from a background thread where
        context variables are not available.
        
        Args:
            entry: 要记录的日志条目
            sinks: 要写入的 sinks 列表
        """
        try:
            if entry.level >= self.level:
                formatted = self._safe_format(entry)
                for sink in sinks:
                    try:
                        sink.write(formatted)
                    except Exception as e:
                        print(f"Logger sink error: {e}", file=sys.stderr)
        except Exception as e:
            print(f"Logger error: {e}", file=sys.stderr)
    
    async def _async_safe_log(self, entry: LogEntry) -> None:
        """异步安全的日志方法
        
        确保不会因日志失败影响 Agent 执行。
        单个 sink 写入失败不影响其他 sink。
        所有可能的阻塞操作都通过 asyncio.to_thread 执行。
        
        Args:
            entry: 要记录的日志条目
        """
        try:
            if entry.level >= self.level:
                # 使用 asyncio.to_thread 包装格式化操作，避免任何潜在的阻塞
                formatted = await asyncio.to_thread(self._safe_format, entry)
                for sink in self._get_current_sinks():
                    try:
                        if hasattr(sink, 'awrite'):
                            await sink.awrite(formatted)
                        else:
                            # 使用 asyncio.to_thread 包装同步写入，避免阻塞
                            await asyncio.to_thread(sink.write, formatted)
                    except Exception as e:
                        # 静默处理错误，避免影响主流程
                        pass
        except Exception:
            # 静默处理错误，避免影响主流程
            pass
    
    def _truncate_content(self, content: str, max_length: int = 200) -> str:
        """截取内容，DEBUG 级别不截取
        
        Args:
            content: 要截取的内容
            max_length: 最大长度，默认 200
            
        Returns:
            截取后的内容
        """
        if self.level <= LogLevel.DEBUG:
            # DEBUG 级别不截取，保留完整内容
            return content
        if len(content) > max_length:
            return content[:max_length] + "..."
        return content
    
    def _create_log_entry(
        self,
        level: LogLevel,
        event_type: str,
        message: str,
        trace_id: str | None = None,
        data: dict[str, Any] | None = None,
        duration_s: float | None = None,
    ) -> LogEntry:
        """创建日志条目的辅助方法
        
        Args:
            level: 日志级别
            event_type: 事件类型
            message: 日志消息
            trace_id: 追踪 ID，如果为 None 则使用当前上下文的 trace_id
            data: 附加数据
            duration_s: 执行耗时（秒）
            
        Returns:
            创建的 LogEntry 实例
        """
        # 如果没有提供 trace_id，从上下文获取
        if trace_id is None:
            trace_id = self._context_trace_id.get()
            # 如果 ContextVar 为 None，使用实例变量作为 fallback
            if trace_id is None:
                trace_id = self._trace_id or "unknown"
        
        return LogEntry(
            timestamp=datetime.now(),
            level=level,
            agent_name=self.agent_name,
            event_type=event_type,
            trace_id=trace_id,
            message=message,
            data=data or {},
            duration_s=duration_s,
        )
        

    def _summarize_state(self, state: dict[str, Any]) -> dict[str, Any]:
        """生成状态摘要
        
        Args:
            state: Agent 状态字典
            
        Returns:
            状态摘要字典
        """
        summary: dict[str, Any] = {}
        messages = state.get("messages", [])
        summary["message_count"] = len(messages)
        if messages:
            last_msg = messages[-1]
            summary["last_message_type"] = type(last_msg).__name__
        return summary

    def _extract_error_info(self, state: dict[str, Any]) -> dict[str, Any] | None:
        """从状态中提取错误信息
        
        检查常见的错误字段，如果发现错误则返回错误信息。
        
        Args:
            state: Agent 状态字典
            
        Returns:
            错误信息字典，如果没有错误则返回 None
        """
        # 检查常见的错误字段
        error_fields = ["error", "exception", "failure", "error_message"]
        
        for field in error_fields:
            if field in state and state[field]:
                error_value = state[field]
                
                # 如果是异常对象
                if isinstance(error_value, Exception):
                    return {
                        "message": str(error_value),
                        "error_type": type(error_value).__name__,
                        "details": getattr(error_value, "__dict__", {}),
                    }
                
                # 如果是字符串
                elif isinstance(error_value, str):
                    return {
                        "message": error_value,
                        "error_type": "Unknown",
                        "details": {"field": field},
                    }
                
                # 如果是字典（可能包含详细错误信息）
                elif isinstance(error_value, dict):
                    message = error_value.get("message") or error_value.get("error") or str(error_value)
                    return {
                        "message": message,
                        "error_type": error_value.get("type", "Unknown"),
                        "details": error_value,
                    }
        
        # 检查消息中是否有错误消息
        messages = state.get("messages", [])
        if messages:
            last_msg = messages[-1]
            
            # 检查是否是错误类型的消息
            if hasattr(last_msg, "type") and "error" in str(last_msg.type).lower():
                content = getattr(last_msg, "content", str(last_msg))
                return {
                    "message": content,
                    "error_type": "MessageError",
                    "details": {"message_type": str(type(last_msg).__name__)},
                }
            
            # 检查消息内容是否包含错误关键词
            content = getattr(last_msg, "content", "")
            if isinstance(content, str):
                error_keywords = ["error:", "exception:", "failed:", "timeout:", "connection error"]
                content_lower = content.lower()
                for keyword in error_keywords:
                    if keyword in content_lower:
                        return {
                            "message": self._truncate_content(content),
                            "error_type": "ContentError",
                            "details": {"detected_keyword": keyword},
                        }
        
        return None

    def before_agent(
        self, state: dict[str, Any], runtime: Runtime
    ) -> dict[str, Any] | None:
        """Agent 开始执行前的 hook
        
        生成 trace_id，记录 Agent 启动日志。
        如果配置了 log_dir，创建基于 trace_id 的日志文件。
        使用 context variables 设置 trace_id、start_time。
        使用字典存储 sinks，以 trace_id 为 key。
        
        尝试从 runtime.context 或 state 中获取 thread_id，如果存在则使用它作为 trace_id。
        
        IMPORTANT: 不返回状态更新，避免并发冲突。
        所有状态都通过 context variables 和字典管理。
        
        Args:
            state: 当前 Agent 状态
            runtime: 运行时上下文
            
        Returns:
            None - 不更新状态，避免并发冲突
        """
        # 尝试从多个来源获取 thread_id
        thread_id = None
        
        # 方法 1: 从 runtime.context 获取
        if hasattr(runtime, 'context') and runtime.context:
            if isinstance(runtime.context, dict):
                thread_id = (
                    runtime.context.get('thread_id') or 
                    runtime.context.get('configurable', {}).get('thread_id')
                )
        
        # 方法 2: 从 state 获取（LangGraph 可能会将 config 放在 state 中）
        if not thread_id and 'configurable' in state:
            thread_id = state['configurable'].get('thread_id')
        
        # 方法 3: 检查 state 中的其他可能字段
        if not thread_id:
            for key in ['thread_id', 'conversation_id', 'session_id']:
                if key in state:
                    thread_id = state[key]
                    break
        
        # 如果找到 thread_id，使用它；否则生成新的 trace_id
        if thread_id:
            trace_id = str(thread_id)
        else:
            trace_id = self._generate_trace_id()
        
        self._context_trace_id.set(trace_id)
        
        # 同时保存到实例变量，作为 fallback（解决 ContextVar 在不同 hook 间丢失的问题）
        self._trace_id = trace_id
        
        # 设置开始时间
        start_time = time.time()
        self._context_start_time.set(start_time)
        self._agent_start_time = start_time
        
        # 初始化当前 trace_id 的 sinks（从 base_sinks 复制）
        current_sinks = list(self._base_sinks)
        
        # 如果没有使用自定义 sinks，且配置了 log_dir，创建基于 trace_id 的日志文件
        file_sink = None
        if not self._use_custom_sinks and self.log_dir:
            # 确保日志目录存在
            self.log_dir.mkdir(parents=True, exist_ok=True)
            
            # 创建基于 trace_id 的日志文件
            log_file = self.log_dir / f"{trace_id}.log"
            file_sink = FileSink(log_file)
            current_sinks.append(file_sink)
        
        # 使用字典存储 sinks，以 trace_id 为 key
        with self._sinks_lock:
            self._active_sinks[trace_id] = current_sinks
            if file_sink:
                self._active_file_sinks[trace_id] = file_sink
        
        state_summary = self._summarize_state(state)
        
        # 在日志中记录是否使用了 thread_id
        log_data = {"state_summary": state_summary}
        if thread_id:
            log_data["source"] = "thread_id"
        else:
            log_data["source"] = "generated"
        
        entry = self._create_log_entry(
            level=LogLevel.INFO,
            event_type=EventType.AGENT_START,
            message="Agent execution started",
            trace_id=trace_id,
            data=log_data,
        )
        self._safe_log(entry)
        
        # 不返回状态更新，避免并发冲突
        return None
        state_summary = self._summarize_state(state)
        
        entry = self._create_log_entry(
            level=LogLevel.INFO,
            event_type=EventType.AGENT_START,
            message="Agent execution started",
            trace_id=trace_id,
            data={"state_summary": state_summary},
        )
        self._safe_log(entry)
        
        # 不返回状态更新，避免并发冲突
        return None

    def after_agent(
        self, state: dict[str, Any], runtime: Runtime
    ) -> dict[str, Any] | None:
        """Agent 执行完成后的 hook
        
        记录 Agent 结束日志和总耗时。
        如果检测到错误状态，记录 AGENT_ERROR 事件。
        从 context variables 获取 trace_id，从字典获取 sinks。
        清理 FileSink，从字典中移除 sinks。
        
        Args:
            state: 当前 Agent 状态
            runtime: 运行时上下文
            
        Returns:
            None（不更新状态）
        """
        # 从上下文获取状态，with fallback
        trace_id = self._context_trace_id.get()
        if trace_id is None:
            trace_id = self._trace_id
        
        start_time = self._context_start_time.get()
        if start_time is None:
            start_time = self._agent_start_time
        
        # 从字典获取 file_sink
        file_sink = None
        if trace_id:
            with self._sinks_lock:
                file_sink = self._active_file_sinks.get(trace_id)
        
        # 计算耗时
        duration_s: float | None = None
        if start_time is not None:
            duration_s = time.time() - start_time
        
        state_summary = self._summarize_state(state)
        
        # 检查是否有错误状态
        error_info = self._extract_error_info(state)
        
        if error_info:
            # 记录 Agent 错误
            entry = self._create_log_entry(
                level=LogLevel.ERROR,
                event_type=EventType.AGENT_ERROR,
                message=f"Agent execution failed: {error_info['message']}",
                trace_id=trace_id,
                data={
                    "state_summary": state_summary,
                    "error_type": error_info.get("error_type"),
                    "error_message": error_info["message"],
                    "error_details": error_info.get("details"),
                },
                duration_s=duration_s,
            )
            self._safe_log(entry)
        else:
            # 记录正常结束
            entry = self._create_log_entry(
                level=LogLevel.INFO,
                event_type=EventType.AGENT_END,
                message="Agent execution completed",
                trace_id=trace_id,
                data={"state_summary": state_summary},
                duration_s=duration_s,
            )
            self._safe_log(entry)
        
        # 清理当前 trace_id 的 file sink
        if file_sink is not None:
            try:
                file_sink.close()
            except Exception as e:
                # 静默处理错误
                pass
        
        # 从字典中移除 sinks
        if trace_id:
            with self._sinks_lock:
                if trace_id in self._active_sinks:
                    del self._active_sinks[trace_id]
                if trace_id in self._active_file_sinks:
                    del self._active_file_sinks[trace_id]
        
        # 清理上下文变量（只清理当前 task 的，不影响其他并行任务）
        self._context_trace_id.set(None)
        self._context_start_time.set(None)
        
        # 清理实例变量
        self._trace_id = None
        self._agent_start_time = None
        
        return None

    def _setup_file_sink_sync(self, trace_id: str) -> FileSink | None:
        """同步设置文件 sink（供 asyncio.to_thread 调用）
        
        Args:
            trace_id: 追踪 ID，用于生成日志文件名
            
        Returns:
            创建的 FileSink 实例，如果没有配置 log_dir 则返回 None
        """
        if self._raw_log_dir is None:
            return None
        
        # 在线程中安全地进行 Path 操作
        log_dir = Path(self._raw_log_dir)
        log_dir.mkdir(parents=True, exist_ok=True)
        
        log_file = log_dir / f"{trace_id}.log"
        return FileSink(log_file, lazy_init=True)

    async def abefore_agent(
        self, state: dict[str, Any], runtime: Runtime
    ) -> dict[str, Any] | None:
        """异步版本：Agent 开始执行前的 hook
        
        生成 trace_id，记录 Agent 启动日志。
        如果配置了 log_dir，创建基于 trace_id 的日志文件。
        使用 context variables 设置 trace_id、start_time。
        使用字典存储 sinks，以 trace_id 为 key。
        
        尝试从 runtime.context 或 state 中获取 thread_id，如果存在则使用它作为 trace_id。
        
        IMPORTANT: 不返回状态更新，避免并发冲突。
        所有状态都通过 context variables 和字典管理。
        
        Args:
            state: 当前 Agent 状态
            runtime: 运行时上下文
            
        Returns:
            None - 不更新状态，避免并发冲突
        """
        # 尝试从多个来源获取 thread_id
        thread_id = None
        
        # 方法 1: 从 runtime.context 获取
        if hasattr(runtime, 'context') and runtime.context:
            if isinstance(runtime.context, dict):
                thread_id = (
                    runtime.context.get('thread_id') or 
                    runtime.context.get('configurable', {}).get('thread_id')
                )
        
        # 方法 2: 从 state 获取（LangGraph 可能会将 config 放在 state 中）
        if not thread_id and 'configurable' in state:
            thread_id = state['configurable'].get('thread_id')
        
        # 方法 3: 检查 state 中的其他可能字段
        if not thread_id:
            for key in ['thread_id', 'conversation_id', 'session_id']:
                if key in state:
                    thread_id = state[key]
                    break
        
        # 如果找到 thread_id，使用它；否则生成新的 trace_id
        if thread_id:
            trace_id = str(thread_id)
        else:
            trace_id = self._generate_trace_id()
        
        self._context_trace_id.set(trace_id)
        
        # 同时保存到实例变量，作为 fallback（解决 ContextVar 在不同 hook 间丢失的问题）
        self._trace_id = trace_id
        
        # 设置开始时间
        start_time = time.time()
        self._context_start_time.set(start_time)
        self._agent_start_time = start_time  # Fallback
        
        # 初始化当前 trace_id 的 sinks（从 base_sinks 复制）
        current_sinks = list(self._base_sinks)
        
        # 如果没有使用自定义 sinks，且配置了 log_dir，创建基于 trace_id 的日志文件
        file_sink = None
        if not self._use_custom_sinks and self._raw_log_dir:
            # 使用 asyncio.to_thread 包装所有 Path 操作，避免阻塞
            file_sink = await asyncio.to_thread(self._setup_file_sink_sync, trace_id)
            if file_sink:
                current_sinks.append(file_sink)
        
        # 使用字典存储 sinks，以 trace_id 为 key
        with self._sinks_lock:
            self._active_sinks[trace_id] = current_sinks
            if file_sink:
                self._active_file_sinks[trace_id] = file_sink
        
        state_summary = self._summarize_state(state)
        
        # 在日志中记录是否使用了 thread_id
        log_data = {"state_summary": state_summary}
        if thread_id:
            log_data["source"] = "thread_id"
        else:
            log_data["source"] = "generated"
        
        entry = self._create_log_entry(
            level=LogLevel.INFO,
            event_type=EventType.AGENT_START,
            message="Agent execution started",
            trace_id=trace_id,
            data=log_data,
        )
        await self._async_safe_log(entry)
        
        # 不返回状态更新，避免并发冲突
        return None

    async def aafter_agent(
        self, state: dict[str, Any], runtime: Runtime
    ) -> dict[str, Any] | None:
        """异步版本：Agent 执行完成后的 hook
        
        记录 Agent 结束日志和总耗时。
        如果检测到错误状态，记录 AGENT_ERROR 事件。
        从 context variables 获取 trace_id，从字典获取 sinks。
        清理 FileSink，从字典中移除 sinks。
        
        Args:
            state: 当前 Agent 状态
            runtime: 运行时上下文
            
        Returns:
            None（不更新状态）
        """
        # 从上下文获取状态，with fallback
        trace_id = self._context_trace_id.get()
        if trace_id is None:
            trace_id = self._trace_id
        
        start_time = self._context_start_time.get()
        if start_time is None:
            start_time = self._agent_start_time
        
        # 从字典获取 file_sink
        file_sink = None
        if trace_id:
            with self._sinks_lock:
                file_sink = self._active_file_sinks.get(trace_id)
        
        # 计算耗时
        duration_s: float | None = None
        if start_time is not None:
            duration_s = time.time() - start_time
        
        state_summary = self._summarize_state(state)
        
        # 检查是否有错误状态
        error_info = self._extract_error_info(state)
        
        if error_info:
            # 记录 Agent 错误
            entry = self._create_log_entry(
                level=LogLevel.ERROR,
                event_type=EventType.AGENT_ERROR,
                message=f"Agent execution failed: {error_info['message']}",
                trace_id=trace_id,
                data={
                    "state_summary": state_summary,
                    "error_type": error_info.get("error_type"),
                    "error_message": error_info["message"],
                    "error_details": error_info.get("details"),
                },
                duration_s=duration_s,
            )
            await self._async_safe_log(entry)
        else:
            # 记录正常结束
            entry = self._create_log_entry(
                level=LogLevel.INFO,
                event_type=EventType.AGENT_END,
                message="Agent execution completed",
                trace_id=trace_id,
                data={"state_summary": state_summary},
                duration_s=duration_s,
            )
            await self._async_safe_log(entry)
        
        # 清理当前 trace_id 的 file sink
        if file_sink is not None:
            try:
                if hasattr(file_sink, 'aclose'):
                    await file_sink.aclose()
                else:
                    await asyncio.to_thread(file_sink.close)
            except Exception as e:
                # 静默处理错误
                pass
        
        # 从字典中移除 sinks
        if trace_id:
            with self._sinks_lock:
                if trace_id in self._active_sinks:
                    del self._active_sinks[trace_id]
                if trace_id in self._active_file_sinks:
                    del self._active_file_sinks[trace_id]
        
        # 清理上下文变量（只清理当前 task 的，不影响其他并行任务）
        self._context_trace_id.set(None)
        self._context_start_time.set(None)
        
        # 清理实例变量
        self._trace_id = None
        self._agent_start_time = None
        
        return None
        # 从字典中移除 sinks
        if trace_id:
            with self._sinks_lock:
                if trace_id in self._active_sinks:
                    del self._active_sinks[trace_id]
                if trace_id in self._active_file_sinks:
                    del self._active_file_sinks[trace_id]
        
        # 清理上下文变量（只清理当前 task 的，不影响其他并行任务）
        self._context_trace_id.set(None)
        self._context_start_time.set(None)
        
        return None

    def before_model(
        self, state: dict[str, Any], runtime: Runtime
    ) -> dict[str, Any] | None:
        """模型调用开始前的 hook
        
        记录模型调用开始，包括模型名称、输入消息数量和系统提示摘要。
        Uses context variables to manage model call start time.
        
        Args:
            state: 当前 Agent 状态
            runtime: 运行时上下文
            
        Returns:
            None（不更新状态）
        """
        start_time = time.time()
        self._context_model_call_start_time.set(start_time)
        self._model_call_start_time = start_time  # Fallback
        
        messages = state.get("messages", [])
        message_count = len(messages)
        
        # Extract model name from runtime if available
        model_name = "unknown"
        if hasattr(runtime, "model") and runtime.model:
            model_name = getattr(runtime.model, "model_name", str(runtime.model))
        
        # Summarize system prompt if available
        system_prompt_summary = None
        if hasattr(runtime, "system_prompt") and runtime.system_prompt:
            prompt = str(runtime.system_prompt)
            system_prompt_summary = self._truncate_content(prompt, 200)
        
        # Extract input messages summary
        input_messages_summary = []
        for msg in messages[-3:]:  # Last 3 messages for context
            msg_type = type(msg).__name__
            content = getattr(msg, "content", "")
            if isinstance(content, str):
                content_preview = self._truncate_content(content, 100)
            else:
                content_preview = self._truncate_content(str(content), 100)
            input_messages_summary.append({
                "type": msg_type,
                "content": content_preview
            })
        
        entry = self._create_log_entry(
            level=LogLevel.INFO,
            event_type=EventType.MODEL_CALL_START,
            message=f"Model call started: {model_name}",
            data={
                "model_name": model_name,
                "input_message_count": message_count,
                "system_prompt_summary": system_prompt_summary,
                "input_messages": input_messages_summary,
            },
        )
        self._safe_log(entry)
        
        return None

    def after_model(
        self, state: dict[str, Any], runtime: Runtime
    ) -> dict[str, Any] | None:
        """模型调用完成后的 hook
        
        记录模型响应，包括响应内容摘要、token 使用量（如果可用）和调用耗时。
        Uses context variables to retrieve model call start time.
        
        Args:
            state: 当前 Agent 状态
            runtime: 运行时上下文
            
        Returns:
            None（不更新状态）
        """
        # Get start time from context, with fallback
        start_time = self._context_model_call_start_time.get()
        if start_time is None:
            start_time = self._model_call_start_time
        
        duration_s: float | None = None
        if start_time is not None:
            duration_s = (time.time() - start_time)
        
        messages = state.get("messages", [])
        
        # Get response summary from the last message
        response_summary = None
        token_usage = None
        model_name = "unknown"
        
        if messages:
            last_msg = messages[-1]
            content = getattr(last_msg, "content", str(last_msg))
            if isinstance(content, str):
                response_summary = self._truncate_content(content)
            else:
                response_summary = self._truncate_content(str(content))
            
            # Try to extract token usage if available
            if hasattr(last_msg, "response_metadata"):
                metadata = last_msg.response_metadata
                if isinstance(metadata, dict):
                    token_usage = metadata.get("token_usage") or metadata.get("usage")
                    # Also try to get model name from metadata
                    model_name = metadata.get("model_name") or metadata.get("model") or "unknown"
        
        entry = self._create_log_entry(
            level=LogLevel.INFO,
            event_type=EventType.MODEL_CALL_END,
            message="Model call completed",
            data={
                "model_name": model_name,
                "response_summary": response_summary,
                "token_usage": token_usage,
            },
            duration_s=duration_s,
        )
        self._safe_log(entry)
        
        return None

    def wrap_model_call(
        self,
        request: "ModelRequest",
        handler: Callable[["ModelRequest"], "ModelResponse"],
    ) -> "ModelResponse":
        """包装模型调用，记录耗时和异常
        
        Wrap-style hook that wraps each model call with timing and error logging.
        Uses context variables to manage start time for proper isolation.
        
        Args:
            request: The model request being processed
            handler: The handler function to call with the request
            
        Returns:
            The model response from the handler
            
        Raises:
            Exception: Re-raises any exception from the handler after logging
        """
        start_time = time.time()
        self._context_model_call_start_time.set(start_time)
        
        # Extract model info for logging
        model_name = "unknown"
        if hasattr(request, "model") and request.model:
            model_name = getattr(request.model, "model_name", str(request.model))
        
        message_count = len(request.messages) if hasattr(request, "messages") else 0
        
        # Log model call start
        entry = self._create_log_entry(
            level=LogLevel.DEBUG,
            event_type=EventType.MODEL_CALL_START,
            message=f"Model call started: {model_name}",
            data={
                "model_name": model_name,
                "input_message_count": message_count,
            },
        )
        self._safe_log(entry)
        
        try:
            response = handler(request)
            
            # Get start time from context
            call_start_time = self._context_model_call_start_time.get()
            duration_s = (time.time() - call_start_time) if call_start_time is not None else None
            
            # Extract response info
            response_summary = None
            token_usage = None
            
            # ModelResponse has a 'result' attribute which is a list of messages
            if hasattr(response, "result") and response.result:
                # Get the first message from the result list
                msg = response.result[0] if isinstance(response.result, list) else response.result
                content = getattr(msg, "content", str(msg))
                if isinstance(content, str):
                    response_summary = self._truncate_content(content)
                else:
                    response_summary = self._truncate_content(str(content))
                
                # Extract token usage from response_metadata
                if hasattr(msg, "response_metadata"):
                    metadata = msg.response_metadata
                    if isinstance(metadata, dict):
                        token_usage = metadata.get("token_usage") or metadata.get("usage")
            
            # Log model call end
            entry = self._create_log_entry(
                level=LogLevel.DEBUG,
                event_type=EventType.MODEL_CALL_END,
                message="Model call completed",
                data={
                    "model_name": model_name,
                    "response_summary": response_summary,
                    "token_usage": token_usage,
                },
                duration_s=duration_s,
            )
            self._safe_log(entry)
            
            return response
            
        except Exception as e:
            # Get start time from context
            call_start_time = self._context_model_call_start_time.get()
            duration_s = (time.time() - call_start_time) if call_start_time is not None else None
            
            # Log model call error
            entry = self._create_log_entry(
                level=LogLevel.ERROR,
                event_type=EventType.MODEL_CALL_ERROR,
                message=f"Model call failed: {str(e)}",
                data={
                    "model_name": model_name,
                    "error_type": type(e).__name__,
                    "error_message": str(e),
                },
                duration_s=duration_s,
            )
            self._safe_log(entry)
            
            raise

    def wrap_tool_call(
        self,
        request: "ToolCallRequest",
        handler: Callable[["ToolCallRequest"], "ToolMessage | Command"],
    ) -> "ToolMessage | Command":
        """包装工具调用，记录耗时和异常
        
        Wrap-style hook that wraps each tool call with timing and error logging.
        Ensures trace_id is correctly retrieved from context variables.
        
        Args:
            request: The tool call request being processed
            handler: The handler function to call with the request
            
        Returns:
            The tool message or command from the handler
            
        Raises:
            Exception: Re-raises any exception from the handler after logging
        """
        start_time = time.time()
        
        # Extract tool info for logging
        tool_call = getattr(request, "tool_call", {})
        tool_name = tool_call.get("name", "unknown") if isinstance(tool_call, dict) else "unknown"
        tool_args = tool_call.get("args", {}) if isinstance(tool_call, dict) else {}
        
        # Summarize tool arguments (avoid logging sensitive data)
        args_summary = {}
        for key, value in tool_args.items():
            if isinstance(value, str):
                args_summary[key] = self._truncate_content(value, 100)
            else:
                args_summary[key] = value
        
        # Log tool call start - trace_id will be retrieved from context in _create_log_entry
        entry = self._create_log_entry(
            level=LogLevel.INFO,
            event_type=EventType.TOOL_CALL_START,
            message=f"Tool call started: {tool_name}",
            data={
                "tool_name": tool_name,
                "tool_args": args_summary,
            },
        )
        self._safe_log(entry)
        
        try:
            result = handler(request)
            
            duration_s = (time.time() - start_time)
            
            # Extract result summary
            result_summary = None
            if hasattr(result, "content"):
                content = result.content
                if isinstance(content, str):
                    result_summary = self._truncate_content(content)
                else:
                    result_summary = self._truncate_content(str(content))
            else:
                result_summary = self._truncate_content(str(result))
            
            # Log tool call end - trace_id will be retrieved from context in _create_log_entry
            entry = self._create_log_entry(
                level=LogLevel.INFO,
                event_type=EventType.TOOL_CALL_END,
                message=f"Tool call completed: {tool_name}",
                data={
                    "tool_name": tool_name,
                    "result_summary": result_summary,
                },
                duration_s=duration_s,
            )
            self._safe_log(entry)
            
            return result
            
        except Exception as e:
            duration_s = (time.time() - start_time)
            
            # Log tool call error - trace_id will be retrieved from context in _create_log_entry
            entry = self._create_log_entry(
                level=LogLevel.ERROR,
                event_type=EventType.TOOL_CALL_ERROR,
                message=f"Tool call failed: {tool_name} - {str(e)}",
                data={
                    "tool_name": tool_name,
                    "tool_args": args_summary,
                    "error_type": type(e).__name__,
                    "error_message": str(e),
                },
                duration_s=duration_s,
            )
            self._safe_log(entry)
            
            raise

    async def awrap_model_call(
        self,
        request: "ModelRequest",
        handler: Callable[["ModelRequest"], Awaitable["ModelResponse"]],
    ) -> "ModelResponse":
        """异步包装模型调用，记录耗时和异常
        
        Async wrap-style hook that wraps each model call with timing and error logging.
        Uses context variables to manage start time for proper isolation.
        
        Args:
            request: The model request being processed
            handler: The async handler function to call with the request
            
        Returns:
            The model response from the handler
            
        Raises:
            Exception: Re-raises any exception from the handler after logging
        """
        start_time = time.time()
        self._context_model_call_start_time.set(start_time)
        
        # Extract model info for logging
        model_name = "unknown"
        if hasattr(request, "model") and request.model:
            model_name = getattr(request.model, "model_name", str(request.model))
        
        message_count = len(request.messages) if hasattr(request, "messages") else 0
        
        # Log model call start
        entry = self._create_log_entry(
            level=LogLevel.DEBUG,
            event_type=EventType.MODEL_CALL_START,
            message=f"Model call started: {model_name}",
            data={
                "model_name": model_name,
                "input_message_count": message_count,
            },
        )
        await self._async_safe_log(entry)
        
        try:
            response = await handler(request)
            
            # Get start time from context
            call_start_time = self._context_model_call_start_time.get()
            duration_s = (time.time() - call_start_time) if call_start_time is not None else None
            
            # Extract response info
            response_summary = None
            token_usage = None
            
            # ModelResponse has a 'result' attribute which is a list of messages
            if hasattr(response, "result") and response.result:
                # Get the first message from the result list
                msg = response.result[0] if isinstance(response.result, list) else response.result
                content = getattr(msg, "content", str(msg))
                if isinstance(content, str):
                    response_summary = self._truncate_content(content)
                else:
                    response_summary = self._truncate_content(str(content))
                
                # Extract token usage from response_metadata
                if hasattr(msg, "response_metadata"):
                    metadata = msg.response_metadata
                    if isinstance(metadata, dict):
                        token_usage = metadata.get("token_usage") or metadata.get("usage")
            
            # Log model call end
            entry = self._create_log_entry(
                level=LogLevel.DEBUG,
                event_type=EventType.MODEL_CALL_END,
                message="Model call completed",
                data={
                    "model_name": model_name,
                    "response_summary": response_summary,
                    "token_usage": token_usage,
                },
                duration_s=duration_s,
            )
            await self._async_safe_log(entry)
            
            return response
            
        except Exception as e:
            # Get start time from context
            call_start_time = self._context_model_call_start_time.get()
            duration_s = (time.time() - call_start_time) if call_start_time is not None else None
            
            # Log model call error
            entry = self._create_log_entry(
                level=LogLevel.ERROR,
                event_type=EventType.MODEL_CALL_ERROR,
                message=f"Model call failed: {str(e)}",
                data={
                    "model_name": model_name,
                    "error_type": type(e).__name__,
                    "error_message": str(e),
                },
                duration_s=duration_s,
            )
            await self._async_safe_log(entry)
            
            raise

    async def awrap_tool_call(
        self,
        request: "ToolCallRequest",
        handler: Callable[["ToolCallRequest"], Awaitable["ToolMessage | Command"]],
    ) -> "ToolMessage | Command":
        """异步包装工具调用，记录耗时和异常
        
        Async wrap-style hook that wraps each tool call with timing and error logging.
        Ensures trace_id is correctly retrieved from context variables.
        
        Args:
            request: The tool call request being processed
            handler: The async handler function to call with the request
            
        Returns:
            The tool message or command from the handler
            
        Raises:
            Exception: Re-raises any exception from the handler after logging
        """
        start_time = time.time()
        
        # Extract tool info for logging
        tool_call = getattr(request, "tool_call", {})
        tool_name = tool_call.get("name", "unknown") if isinstance(tool_call, dict) else "unknown"
        tool_args = tool_call.get("args", {}) if isinstance(tool_call, dict) else {}
        
        # Summarize tool arguments (avoid logging sensitive data)
        args_summary = {}
        for key, value in tool_args.items():
            if isinstance(value, str):
                args_summary[key] = self._truncate_content(value, 100)
            else:
                args_summary[key] = value
        
        # Log tool call start - trace_id will be retrieved from context in _create_log_entry
        entry = self._create_log_entry(
            level=LogLevel.INFO,
            event_type=EventType.TOOL_CALL_START,
            message=f"Tool call started: {tool_name}",
            data={
                "tool_name": tool_name,
                "tool_args": args_summary,
            },
        )
        await self._async_safe_log(entry)
        
        try:
            result = await handler(request)
            
            duration_s = (time.time() - start_time)
            
            # Extract result summary
            result_summary = None
            if hasattr(result, "content"):
                content = result.content
                if isinstance(content, str):
                    result_summary = self._truncate_content(content)
                else:
                    result_summary = self._truncate_content(str(content))
            else:
                result_summary = self._truncate_content(str(result))
            
            # Log tool call end - trace_id will be retrieved from context in _create_log_entry
            entry = self._create_log_entry(
                level=LogLevel.INFO,
                event_type=EventType.TOOL_CALL_END,
                message=f"Tool call completed: {tool_name}",
                data={
                    "tool_name": tool_name,
                    "result_summary": result_summary,
                },
                duration_s=duration_s,
            )
            await self._async_safe_log(entry)
            
            return result
            
        except Exception as e:
            duration_s = (time.time() - start_time)
            
            # Log tool call error - trace_id will be retrieved from context in _create_log_entry
            entry = self._create_log_entry(
                level=LogLevel.ERROR,
                event_type=EventType.TOOL_CALL_ERROR,
                message=f"Tool call failed: {tool_name} - {str(e)}",
                data={
                    "tool_name": tool_name,
                    "tool_args": args_summary,
                    "error_type": type(e).__name__,
                    "error_message": str(e),
                },
                duration_s=duration_s,
            )
            await self._async_safe_log(entry)
            
            raise
