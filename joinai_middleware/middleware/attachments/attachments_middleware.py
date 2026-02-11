"""Attachments Middleware - 处理主智能体与子智能体之间的文件路径传递

功能：
1. 在调用图片生成子智能体前，将 state.attachments 注入到 messages 中
2. 在图片生成子智能体执行后，从返回结果中提取生成的文件路径
3. 将生成的文件路径信息写入 state.generated_paths

数据流：
- 输入: state.attachments (list[str]) -> messages -> 子智能体
- 输出: 子智能体 -> AIMessage.content -> 解析 -> state.generated_paths
"""

from __future__ import annotations

import json
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime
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
ATTACHMENTS_FIELD = "attachments"
GENERATED_PATHS_FIELD = "generated_paths"
# task 工具名
TASK_TOOL_NAME = "task"
# 图片生成子智能体名称
PHOTO_GEN_SUBAGENT = "photo-generator"


class AttachmentsState(AgentState):
    """Attachments Middleware 的 state schema"""

    attachments: NotRequired[list[str]]  # 输入文件路径数组
    generated_paths: NotRequired[list[dict]]  # 生成的文件路径记录数组


class AttachmentsMiddleware(AgentMiddleware):
    """处理主智能体与子智能体之间的文件路径传递

    工作流程:
    1. before_model: 检测 photo-generator 调用，将 state.attachments 注入到 messages
    2. wrap_tool_call: 拦截 task 工具返回结果，提取生成的文件路径
    3. 更新 state.generated_paths
    """

    state_schema = AttachmentsState

    def _init_generated_paths(self, state: dict[str, Any]) -> list[dict]:
        """确保 generated_paths 字段存在"""
        if GENERATED_PATHS_FIELD not in state:
            state[GENERATED_PATHS_FIELD] = []
        return state[GENERATED_PATHS_FIELD]

    def _is_photo_gen_call(self, state: dict[str, Any]) -> bool:
        """检测是否正在调用图片生成子智能体"""
        messages = state.get("messages", [])
        if not messages:
            return False

        last_msg = messages[-1]
        tool_calls = getattr(last_msg, "tool_calls", None)
        if not tool_calls:
            return False

        # 检查是否有调用 photo-generator 的 task 工具
        for tc in tool_calls:
            if tc.get("name") == TASK_TOOL_NAME:
                args = tc.get("args", {})
                if args.get("subagent_type") == PHOTO_GEN_SUBAGENT:
                    return True

        return False

    def _inject_attachments_to_message(
        self,
        messages: list,
        attachments: list[str]
    ) -> list:
        """将 state.attachments 注入到 messages 中

        在最后一条消息的 content 前附加路径信息
        """
        if not attachments:
            return messages

        # 构建附件信息
        attachments_info = f"[系统提示] 用户上传的参考图片路径：{json.dumps(attachments, ensure_ascii=False)}\n\n"

        # 修改最后一条消息的 content
        last_msg = messages[-1]
        if hasattr(last_msg, "content"):
            original_content = last_msg.content
            # 创建新的消息对象（避免直接修改原消息）
            from langchain_core.messages import AIMessage
            messages[-1] = AIMessage(
                id=getattr(last_msg, "id", None),
                content=attachments_info + original_content,
                tool_calls=getattr(last_msg, "tool_calls", None),
                additional_kwargs=getattr(last_msg, "additional_kwargs", {}),
            )
            logger.debug(f"已注入 {len(attachments)} 个附件路径到消息中")

        return messages

    def _extract_generated_paths_from_result(self, result_content: str) -> list[str] | None:
        """从子智能体返回结果中提取生成的文件路径

        子智能体返回格式：
        {
          "summary": "...",
          "generated_paths": ["path1", "path2", ...],
          "metadata": {...}
        }

        Returns:
            生成的文件路径列表，如果解析失败返回 None
        """
        try:
            # 尝试解析 JSON
            logger.info(f"子智能体返回结果：{result_content}")
            data = json.loads(result_content)

            if isinstance(data, dict) and "generated_paths" in data:
                paths = data["generated_paths"]
                if isinstance(paths, list):
                    return paths

            # 如果是纯文本，尝试提取 JSON 部分
            if isinstance(data, str):
                # 查找 JSON 代码块
                import re
                json_match = re.search(r'```json\s*(\{.*?\})\s*```', result_content, re.DOTALL)
                if json_match:
                    json_data = json.loads(json_match.group(1))
                    if "generated_paths" in json_data:
                        return json_data["generated_paths"]

                # 尝试直接查找 JSON 对象
                json_match = re.search(r'\{[^}]*"generated_paths"[^}]*\}', result_content, re.DOTALL)
                if json_match:
                    json_data = json.loads(json_match.group())
                    if "generated_paths" in json_data:
                        return json_data["generated_paths"]

        except (json.JSONDecodeError, KeyError, TypeError) as e:
            logger.info(f"传入的文本为：{result_content}")
            logger.error(f"解析子智能体返回结果失败: {e}")

        return None

    # ── before_model: 注入 attachments 到 messages ─────────────────────

    def before_model(
        self, state: AgentState, runtime: Runtime
    ) -> dict[str, Any] | None:
        """在调用模型前，检测 photo-generator 调用并注入 attachments"""
        if not self._is_photo_gen_call(state):
            return None

        attachments = state.get(ATTACHMENTS_FIELD, [])
        if not attachments:
            logger.debug("没有附件需要注入")
            return None

        # 注入 attachments 到 messages
        messages = state.get("messages", [])
        messages = self._inject_attachments_to_message(messages, attachments)

        # 返回更新后的 messages（注意：这里会修改 messages）
        return {"messages": messages}

    async def abefore_model(
        self, state: AgentState, runtime: Runtime
    ) -> dict[str, Any] | None:
        return self.before_model(state, runtime)

    # ── wrap_tool_call: 提取生成的文件路径 ─────────────────────────────

    def _update_generated_paths(
        self,
        state: dict[str, Any],
        generated_paths: list[str],
        subagent_type: str = PHOTO_GEN_SUBAGENT
    ) -> bool:
        """更新 state.generated_paths

        Returns:
            是否成功更新
        """
        if not generated_paths:
            return False

        # 确保字段存在
        generated_paths_list = self._init_generated_paths(state)

        # 添加新的路径记录
        record = {
            "subagent_type": subagent_type,
            "paths": generated_paths,
            "timestamp": datetime.now().isoformat(),
        }
        generated_paths_list.append(record)

        logger.debug(f"已更新 generated_paths: 添加 {len(generated_paths)} 个文件路径")
        return True

    def _extract_result_content(self, result: Any) -> str:
        """从工具返回值中提取文本内容"""
        if hasattr(result, "content"):
            content = result.content
            return content if isinstance(content, str) else str(content)
        elif hasattr(result, "update"):  # 处理 Command 对象（LangGraph 子代理）
            # Command.update.messages 包含 ToolMessage，从其中提取 content
            update = result.update
            if isinstance(update, dict):
                messages = update.get("messages", [])
                if messages and len(messages) > 0:
                    first_message = messages[0]
                    if hasattr(first_message, "content"):
                        content = first_message.content
                        return content if isinstance(content, str) else str(content)
        return str(result)

    def wrap_tool_call(
        self,
        request: "ToolCallRequest",
        handler: Callable[["ToolCallRequest"], "ToolMessage | Command[Any]"],
    ) -> "ToolMessage | Command[Any]":
        """拦截 task 工具调用，提取生成的文件路径"""
        tool_call = getattr(request, "tool_call", {})
        tool_name = tool_call.get("name", "") if isinstance(tool_call, dict) else ""

        # 只处理 photo-generator 的 task 调用
        if tool_name != TASK_TOOL_NAME:
            return handler(request)

        # 检查是否是 photo-generator
        args = tool_call.get("args", {}) if isinstance(tool_call, dict) else {}
        if args.get("subagent_type") != PHOTO_GEN_SUBAGENT:
            return handler(request)

        # 执行工具调用
        result = handler(request)

        # 提取结果内容并解析生成的路径
        state = getattr(request, "state", {})
        if state and isinstance(state, dict):
            content = self._extract_result_content(result)
            generated_paths = self._extract_generated_paths_from_result(content)

            if generated_paths:
                self._update_generated_paths(state, generated_paths, PHOTO_GEN_SUBAGENT)
            else:
                logger.debug("未从子智能体返回结果中提取到 generated_paths")

        return result

    async def awrap_tool_call(
        self,
        request: "ToolCallRequest",
        handler: Callable[["ToolCallRequest"], Awaitable["ToolMessage | Command[Any]"]],
    ) -> "ToolMessage | Command[Any]":
        """异步版本的 wrap_tool_call"""
        tool_call = getattr(request, "tool_call", {})
        tool_name = tool_call.get("name", "") if isinstance(tool_call, dict) else ""

        # 只处理 photo-generator 的 task 调用
        if tool_name != TASK_TOOL_NAME:
            return await handler(request)

        # 检查是否是 photo-generator
        args = tool_call.get("args", {}) if isinstance(tool_call, dict) else {}
        if args.get("subagent_type") != PHOTO_GEN_SUBAGENT:
            return await handler(request)

        # 执行工具调用
        result = await handler(request)

        # 提取结果内容并解析生成的路径
        state = getattr(request, "state", {})
        if state and isinstance(state, dict):
            content = self._extract_result_content(result)
            generated_paths = self._extract_generated_paths_from_result(content)

            if generated_paths:
                self._update_generated_paths(state, generated_paths, PHOTO_GEN_SUBAGENT)
            else:
                logger.debug("未从子智能体返回结果中提取到 generated_paths")

        return result
