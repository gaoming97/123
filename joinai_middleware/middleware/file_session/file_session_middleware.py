"""文件会话管理中间件

基于 thread_id 扫描前端创建的 `basedir/{thread_id}/raw/` 目录，
自动检测新增文件并将文件绝对路径注入到用户消息中。

## 核心功能
1. 根据 thread_id 定位 `basedir/{thread_id}/raw/` 目录（由前端创建）
2. 定期扫描目录中的文件（不包括文件夹）
3. 检测新增文件，更新已知文件集合
4. 将所有文件的绝对路径注入到 user_prompt

## 使用示例
```python
from middleware.file_session import FileSessionMiddleware

middleware = FileSessionMiddleware(
    backend=make_backend,
    base_directory="/path/to/basedir",
    scan_interval=5.0  # 扫描间隔秒数
)

agent = create_deep_agent(
    model=model,
    middleware=[middleware, ...]
)
```
"""

from __future__ import annotations

import logging
import time
from typing import Any, TYPE_CHECKING

try:
    from typing import NotRequired
except ImportError:
    from typing_extensions import NotRequired

from langchain.agents.middleware.types import AgentMiddleware, AgentState
from langgraph.runtime import Runtime

from .utils import (
    extract_thread_id_from_state,
    get_session_directory,
    get_new_files,
    should_scan,
    scan_directory_files,
    async_scan_directory_files,
    format_file_paths_for_message,
)

if TYPE_CHECKING:
    from deepagents.backends.protocol import BACKEND_TYPES, BackendProtocol

logger = logging.getLogger(__name__)


class FileSessionState(AgentState):
    """文件会话中间件的状态结构"""

    session_file_dir: NotRequired[str]
    """会话 raw 目录路径，格式为：basedir/{thread_id}/raw/"""

    last_scan_time: NotRequired[float]
    """上次文件扫描的时间戳"""

    known_files: NotRequired[list[str]]
    """已知文件路径列表（绝对路径）"""


class FileSessionMiddleware(AgentMiddleware):
    """文件会话管理中间件

    根据 thread_id 扫描前端创建的 raw 目录，
    定期检测新增文件，并将所有文件的绝对路径注入到用户消息中。

    Attributes:
        backend: 后端存储实例或工厂函数
        base_directory: 会话文件的基础存储目录
        scan_interval: 文件扫描间隔（秒），默认5秒
        state_schema: 中间件状态模式
    """

    state_schema = FileSessionState

    def __init__(
        self,
        *,
        backend: BACKEND_TYPES,
        base_directory: str,
        scan_interval: float = 5.0
    ) -> None:
        """初始化文件会话中间件

        Args:
            backend: 后端存储实例或工厂函数
            base_directory: 会话文件的基础存储目录（basedir）
            scan_interval: 文件扫描间隔（秒）
        """
        self._backend = backend
        self.base_directory = base_directory
        self.scan_interval = scan_interval
        super().__init__()

    def _get_backend(self, state: FileSessionState, runtime: Runtime) -> BackendProtocol:
        """解析后端实例（支持工厂函数）"""
        if callable(self._backend):
            # 如果是工厂函数，调用它获取后端实例
            from langchain_core.runnables import RunnableConfig
            from langgraph.prebuilt import ToolRuntime

            config = RunnableConfig()
            tool_runtime = ToolRuntime(
                state=state,
                context=runtime.context,
                stream_writer=runtime.stream_writer,
                store=runtime.store,
                config=config,
                tool_call_id=None,
            )
            backend = self._backend(tool_runtime)
            if backend is None:
                raise AssertionError("FileSessionMiddleware 需要有效的后端实例")
            return backend

        return self._backend

    def before_agent(
        self,
        state: FileSessionState,
        runtime: Runtime,
        *args: Any,
        **kwargs: Any
    ) -> dict[str, Any] | None:
        """Agent执行前的初始化处理

        提取 thread_id，生成会话 raw 目录路径，初始化状态变量。
        注意：目录由前端创建，此处不创建目录。

        Args:
            state: 当前Agent状态
            runtime: 运行时上下文

        Returns:
            状态更新字典，或None表示无需更新
        """
        # 如果状态已经初始化，直接返回
        if "session_file_dir" in state:
            return None

        # 提取线程ID
        thread_id = extract_thread_id_from_state(state)
        if not thread_id:
            logger.warning("无法获取 thread_id，跳过文件会话初始化")
            return None

        # 生成会话 raw 目录路径：basedir/{thread_id}/raw/（由前端创建）
        try:
            session_dir = get_session_directory(thread_id, self.base_directory)
            logger.info("会话 raw 目录路径: %s（由前端创建）", session_dir)
        except ValueError as e:
            logger.error("生成会话目录失败: %s", str(e))
            return None

        # 初始化状态（不创建目录，假设目录已由前端创建）
        initial_state = {
            "session_file_dir": session_dir,
            "last_scan_time": 0.0,  # 初始为0，确保第一次调用时立即扫描
            "known_files": []
        }

        logger.info("初始化文件会话状态，目录: %s", session_dir)
        return initial_state

    async def abefore_agent(
        self,
        state: FileSessionState,
        runtime: Runtime,
        *args: Any,
        **kwargs: Any
    ) -> dict[str, Any] | None:
        """异步版本的 before_agent 方法"""
        return self.before_agent(state, runtime, *args, **kwargs)

    def before_model(
        self,
        state: FileSessionState,
        runtime: Runtime
    ) -> dict[str, Any] | None:
        """模型调用前的处理

        扫描文件目录，检测新增文件，将所有文件绝对路径注入到消息中。

        工作流程：
        1. 根据 thread_id 找到 basedir/{thread_id}/raw/ 目录
        2. 扫描目录中的所有文件（不包括文件夹）
        3. 发现新增文件，更新 known_files 集合
        4. 将所有已知文件的绝对路径注入到 user_prompt

        Args:
            state: 当前Agent状态
            runtime: 运行时上下文

        Returns:
            状态更新字典，或None表示无需更新
        """
        # 获取会话目录
        session_dir = state.get("session_file_dir")
        if not session_dir:
            logger.debug("未找到会话文件目录，跳过文件扫描")
            return None

        # 获取上次扫描时间和已知文件
        last_scan_time = state.get("last_scan_time", 0.0)
        known_files_set = set(state.get("known_files", []))

        # 检查是否需要扫描（基于时间间隔）
        if not should_scan(last_scan_time, self.scan_interval):
            logger.debug("扫描间隔未到，跳过扫描")
            return None

        logger.debug("开始扫描会话目录: %s", session_dir)

        # 执行文件扫描
        try:
            backend = self._get_backend(state, runtime)
            current_files = scan_directory_files(backend, session_dir)

            # 检测新增文件
            new_files = get_new_files(current_files, known_files_set)

            # 更新已知文件集合
            updated_known_files = list(current_files)

            # 更新状态
            state_update = {
                "last_scan_time": time.time(),
                "known_files": updated_known_files
            }

            # 如果有文件（无论是新增还是已有的），都注入到消息中
            if updated_known_files:
                # 格式化文件路径信息（使用绝对路径）
                file_message = format_file_paths_for_message(updated_known_files)
                logger.info(
                    "当前会话有 %d 个文件可用（新增 %d 个），注入到消息中",
                    len(updated_known_files),
                    len(new_files)
                )

                # 将文件信息注入到 state 的 messages 中
                messages = state.get("messages", [])
                if messages:
                    # 修改最后一条消息的内容
                    last_message = messages[-1]
                    if hasattr(last_message, "content") and isinstance(last_message.content, str):
                        # 在原有内容前添加文件信息
                        new_content = file_message + last_message.content
                        # 创建新的消息对象
                        from langchain_core.messages import SystemMessage
                        # 保持原消息类型
                        message_type = type(last_message)
                        messages[-1] = message_type(
                            id=getattr(last_message, "id", None),
                            content=new_content,
                            tool_calls=getattr(last_message, "tool_calls", None),
                            additional_kwargs=getattr(last_message, "additional_kwargs", {}),
                        )
                        state_update["messages"] = messages
                else:
                    # 如果没有消息，创建一个新的系统消息来通知模型
                    from langchain_core.messages import SystemMessage
                    messages = [
                        SystemMessage(content=file_message)
                    ]
                    state_update["messages"] = messages

            return state_update if state_update else None

        except Exception as e:
            logger.error("文件扫描过程中出错: %s", str(e))
            # 出错时更新扫描时间，避免连续出错
            return {"last_scan_time": time.time()}

    async def abefore_model(
        self,
        state: FileSessionState,
        runtime: Runtime
    ) -> dict[str, Any] | None:
        """异步版本的 before_model 方法"""
        # 获取会话目录
        session_dir = state.get("session_file_dir")
        if not session_dir:
            logger.debug("未找到会话文件目录，跳过文件扫描")
            return None

        # 获取上次扫描时间和已知文件
        last_scan_time = state.get("last_scan_time", 0.0)
        known_files_set = set(state.get("known_files", []))

        # 检查是否需要扫描（基于时间间隔）
        if not should_scan(last_scan_time, self.scan_interval):
            logger.debug("扫描间隔未到，跳过扫描")
            return None

        logger.debug("开始异步扫描会话目录: %s", session_dir)

        # 执行异步文件扫描
        try:
            backend = self._get_backend(state, runtime)
            current_files = await async_scan_directory_files(backend, session_dir)

            # 检测新增文件
            new_files = get_new_files(current_files, known_files_set)

            # 更新已知文件集合
            updated_known_files = list(current_files)

            # 更新状态
            state_update = {
                "last_scan_time": time.time(),
                "known_files": updated_known_files
            }

            # 如果有文件（无论是新增还是已有的），都注入到消息中
            if updated_known_files:
                # 格式化文件路径信息（使用绝对路径）
                file_message = format_file_paths_for_message(updated_known_files)
                logger.info(
                    "当前会话有 %d 个文件可用（新增 %d 个），注入到消息中",
                    len(updated_known_files),
                    len(new_files)
                )

                # 将文件信息注入到 state 的 messages 中
                messages = state.get("messages", [])
                if messages:
                    # 修改最后一条消息的内容
                    last_message = messages[-1]
                    if hasattr(last_message, "content") and isinstance(last_message.content, str):
                        # 在原有内容前添加文件信息
                        new_content = file_message + last_message.content
                        # 创建新的消息对象
                        from langchain_core.messages import SystemMessage
                        # 保持原消息类型
                        message_type = type(last_message)
                        messages[-1] = message_type(
                            id=getattr(last_message, "id", None),
                            content=new_content,
                            tool_calls=getattr(last_message, "tool_calls", None),
                            additional_kwargs=getattr(last_message, "additional_kwargs", {}),
                        )
                        state_update["messages"] = messages
                else:
                    # 如果没有消息，创建一个新的系统消息来通知模型
                    from langchain_core.messages import SystemMessage
                    messages = [
                        SystemMessage(content=file_message)
                    ]
                    state_update["messages"] = messages

            return state_update if state_update else None

        except Exception as e:
            logger.error("异步文件扫描过程中出错: %s", str(e))
            # 出错时更新扫描时间，避免连续出错
            return {"last_scan_time": time.time()}
