"""SubAgent Tracker Middleware - 追踪并行 subagent 调用信息

在 Agent 并行调用 subagent（task 工具）时，将调用信息记录到 state 的
自定义字段中，便于前端或其他组件获取 subagent 执行状态。

数据结构:
    {
        "thread_id": "xxx",
        "sub_agents": [
            {
                "batch_index": 0,
                "message_id": "msg_...",
                "agents": [
                    {"index": 1, "tool_call_id": "c1", "subagent_type": "...",
                     "description": "...", "result": "", "status": "running"},
                ]
            },
            ...
        ]
    }

前端获取最新一批: sub_agents[-1]
前端获取最新一批的 batch_index: sub_agents[-1]["batch_index"]
前端获取最新一批的 message_id: sub_agents[-1]["message_id"]

持久化策略:
    - after_model: 记录 running 状态（通过 node 返回值持久化）
    - wrap_tool_call: 原地修改 result/status（当前 run 内可见）
    - before_model: 将 wrap_tool_call 的原地修改重新通过返回值持久化，
      确保 human-in-the-loop interrupt 恢复后数据不丢失
"""

from __future__ import annotations

import copy
import logging
from collections.abc import Awaitable, Callable
from typing import Any, NotRequired, TYPE_CHECKING

from langchain.agents.middleware.types import AgentMiddleware, AgentState
from langgraph.runtime import Runtime

if TYPE_CHECKING:
    from langchain.agents.middleware import ModelRequest, ModelResponse
    from langchain.tools.tool_node import ToolCallRequest
    from langchain.messages import ToolMessage
    from langgraph.types import Command

logger = logging.getLogger(__name__)

# state 字段名
TRACKER_FIELD = "subagent_tracker"
# task 工具名
TASK_TOOL_NAME = "task"


class SubAgentTrackerState(AgentState):
    """SubAgent Tracker 的 state schema"""

    subagent_tracker: NotRequired[dict[str, Any]]


class SubAgentTrackerMiddleware(AgentMiddleware):
    """追踪并行 subagent 调用的 Middleware

    工作流程:
    1. after_model: 检测 AIMessage 中的并行 task tool_calls，
       创建一组 agents 记录（status=running）写入 state
    2. wrap_tool_call: task 工具执行完成后，原地填充 result 并更新 status=completed
    3. before_model: 将 wrap_tool_call 的原地修改通过返回值持久化到 checkpoint
    """

    state_schema = SubAgentTrackerState

    def _init_tracker(self, state: dict[str, Any]) -> dict[str, Any]:
        """确保 tracker 结构存在，返回深拷贝避免意外共享"""
        tracker = state.get(TRACKER_FIELD)
        if not tracker or not isinstance(tracker, dict):
            tracker = {"thread_id": "", "sub_agents": []}
        else:
            tracker = copy.deepcopy(tracker)
        if "sub_agents" not in tracker:
            tracker["sub_agents"] = []
        return tracker

    def _extract_task_calls(self, state: dict[str, Any]) -> list[dict[str, Any]]:
        """从最后一条 AIMessage 中提取并行的 task tool_calls"""
        messages = state.get("messages", [])
        if not messages:
            return []

        last_msg = messages[-1]
        tool_calls = getattr(last_msg, "tool_calls", None)
        if not tool_calls:
            return []

        return [tc for tc in tool_calls if tc.get("name") == TASK_TOOL_NAME]

    def _extract_message_id(self, state: dict[str, Any]) -> str:
        """提取触发 task 调用的 message_id

        优先使用 AIMessage.id，如果没有则回退为消息索引字符串。
        """
        messages = state.get("messages", [])
        if not messages:
            return ""
        last_msg = messages[-1]
        msg_id = getattr(last_msg, "id", None)
        if msg_id:
            return str(msg_id)
        return f"message_index_{len(messages) - 1}"

    def _has_pending_updates(self, state: dict[str, Any]) -> bool:
        """检查是否有 wrap_tool_call 原地修改的 completed 状态需要持久化"""
        tracker = state.get(TRACKER_FIELD)
        if not tracker or not isinstance(tracker, dict):
            return False
        for batch in tracker.get("sub_agents", []):
            for agent_info in batch.get("agents", []):
                if agent_info.get("status") == "completed" and agent_info.get("result"):
                    return True
        return False

    # ── before_model: 持久化 wrap_tool_call 的原地修改 ────────────────

    def before_model(
        self, state: AgentState, runtime: Runtime
    ) -> dict[str, Any] | None:
        """将 wrap_tool_call 中的原地修改通过返回值持久化到 checkpoint

        tool 执行完后 graph 回到 before_model → model 循环，
        此时把 tracker 当前状态重新写入，确保 checkpoint 包含最新数据。
        """
        if self._has_pending_updates(state):
            tracker = copy.deepcopy(state[TRACKER_FIELD])
            logger.debug("持久化 subagent tracker 到 checkpoint")
            return {TRACKER_FIELD: tracker}
        return None

    async def abefore_model(
        self, state: AgentState, runtime: Runtime
    ) -> dict[str, Any] | None:
        return self.before_model(state, runtime)

    # ── after_model: 记录并行 task 调用 ─────────────────────────────

    def after_model(
        self, state: AgentState, runtime: Runtime
    ) -> dict[str, Any] | None:
        task_calls = self._extract_task_calls(state)
        if not task_calls:
            return None

        tracker = self._init_tracker(state)

        # 从 state 获取 thread_id
        thread_id = state.get("thread_id", "")
        if thread_id:
            tracker["thread_id"] = thread_id

        # batch_index 递增
        batch_index = len(tracker["sub_agents"])
        message_id = self._extract_message_id(state)

        # 构建本批次的 agents 列表
        agents = []
        for idx, tc in enumerate(task_calls):
            args = tc.get("args", {})
            agents.append({
                "index": idx + 1,
                "tool_call_id": tc.get("id", ""),
                "subagent_type": args.get("subagent_type", ""),
                "description": args.get("description", ""),
                "result": "",
                "status": "running",
            })

        tracker["sub_agents"].append({
            "batch_index": batch_index,
            "message_id": message_id,
            "agents": agents,
        })

        logger.debug("记录并行 subagent 调用: batch_index=%d, count=%d", batch_index, len(agents))
        return {TRACKER_FIELD: tracker}

    async def aafter_model(
        self, state: AgentState, runtime: Runtime
    ) -> dict[str, Any] | None:
        return self.after_model(state, runtime)

    # ── wrap_tool_call: 填充 result 和 status ───────────────────────

    def _update_tracker_after_tool(
        self,
        state: dict[str, Any],
        tool_call_id: str,
        result_content: str,
    ) -> bool:
        """根据 tool_call_id 找到对应记录，原地更新 result 和 status

        Returns:
            是否找到并更新了记录
        """
        tracker = state.get(TRACKER_FIELD)
        if not tracker or not isinstance(tracker, dict):
            return False

        for batch in tracker.get("sub_agents", []):
            for agent_info in batch.get("agents", []):
                if agent_info.get("tool_call_id") == tool_call_id:
                    agent_info["result"] = result_content
                    agent_info["status"] = "completed"
                    return True
        return False

    def _extract_result_content(self, result: Any) -> str:
        """从工具返回值中提取文本内容"""
        if hasattr(result, "content"):
            content = result.content
            return content if isinstance(content, str) else str(content)
        return str(result)

    def wrap_tool_call(
        self,
        request: "ToolCallRequest",
        handler: Callable[["ToolCallRequest"], "ToolMessage | Command[Any]"],
    ) -> "ToolMessage | Command[Any]":
        tool_call = getattr(request, "tool_call", {})
        tool_name = tool_call.get("name", "") if isinstance(tool_call, dict) else ""

        if tool_name != TASK_TOOL_NAME:
            return handler(request)

        tool_call_id = tool_call.get("id", "")
        result = handler(request)

        # 原地更新 tracker（before_model 会负责持久化）
        state = getattr(request, "state", {})
        if state and isinstance(state, dict):
            content = self._extract_result_content(result)
            if self._update_tracker_after_tool(state, tool_call_id, content):
                logger.debug("更新 subagent 结果: tool_call_id=%s", tool_call_id)

        return result

    async def awrap_tool_call(
        self,
        request: "ToolCallRequest",
        handler: Callable[["ToolCallRequest"], Awaitable["ToolMessage | Command[Any]"]],
    ) -> "ToolMessage | Command[Any]":
        tool_call = getattr(request, "tool_call", {})
        tool_name = tool_call.get("name", "") if isinstance(tool_call, dict) else ""

        if tool_name != TASK_TOOL_NAME:
            return await handler(request)

        tool_call_id = tool_call.get("id", "")
        result = await handler(request)

        state = getattr(request, "state", {})
        if state and isinstance(state, dict):
            content = self._extract_result_content(result)
            if self._update_tracker_after_tool(state, tool_call_id, content):
                logger.debug("更新 subagent 结果: tool_call_id=%s", tool_call_id)

        return result
