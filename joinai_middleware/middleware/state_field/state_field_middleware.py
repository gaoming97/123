"""State Field Middleware - 动态添加自定义字段到 Agent State

通过 Middleware 机制为 deepagents 的 Agent 动态添加自定义 state 字段。
字段在 state_schema 中声明，在 before_agent 中初始化默认值。

用法:
    >>> from middleware.state_field import StateFieldMiddleware
    >>> mw = StateFieldMiddleware(fields={
    ...     "user_id": "",
    ...     "progress": 0,
    ...     "metadata": {},
    ...     "logs": [],
    ... })
    >>> agent = create_deep_agent(
    ...     model=model,
    ...     middleware=[mw],
    ... )
"""

from __future__ import annotations

import logging
from typing import Any, NotRequired

from langchain.agents.middleware.types import AgentMiddleware, AgentState
from langgraph.runtime import Runtime

logger = logging.getLogger(__name__)


def _build_state_class(
    fields: dict[str, Any],
) -> type[AgentState]:
    """根据字段定义动态生成 State 类

    Args:
        fields: 字段名到默认值的映射，类型从默认值推断

    Returns:
        动态生成的 AgentState 子类
    """
    type_map = {
        str: str,
        int: int,
        float: float,
        bool: bool,
        list: list,
        dict: dict,
    }

    annotations: dict[str, Any] = {}
    for name, default_value in fields.items():
        value_type = type(default_value)
        resolved_type = type_map.get(value_type, Any)
        annotations[name] = NotRequired[resolved_type]

    state_cls = type("DynamicState", (AgentState,), {"__annotations__": annotations})
    return state_cls


class StateFieldMiddleware(AgentMiddleware):
    """动态添加自定义字段到 Agent State 的 Middleware

    通过传入字段名和默认值的字典，自动生成 state_schema 并在
    Agent 启动时初始化默认值。

    Attributes:
        fields: 字段名到默认值的映射
        state_schema: 动态生成的 AgentState 子类

    Example:
        >>> mw = StateFieldMiddleware(fields={
        ...     "user_id": "",
        ...     "progress": 0,
        ...     "metadata": {"source": "web"},
        ...     "logs": [],
        ... })
    """

    def __init__(self, fields: dict[str, Any]) -> None:
        """初始化 StateFieldMiddleware

        Args:
            fields: 字段名到默认值的映射。
                    键为字段名，值为默认值（同时用于推断类型）。
                    支持 str, int, float, bool, list, dict 类型。

        Raises:
            ValueError: 当 fields 为空或字段名与 AgentState 内置字段冲突时
        """
        if not fields:
            raise ValueError("fields 不能为空")

        reserved = set(AgentState.__annotations__.keys())
        conflicts = set(fields.keys()) & reserved
        if conflicts:
            raise ValueError(
                f"字段名与 AgentState 内置字段冲突: {conflicts}"
            )

        self.fields = fields
        self.state_schema = _build_state_class(fields)
        super().__init__()

    def before_agent(
        self, state: AgentState, runtime: Runtime
    ) -> dict[str, Any] | None:
        """Agent 启动前初始化自定义字段的默认值

        仅对 state 中尚未存在的字段设置默认值，
        不会覆盖调用时传入的初始值。
        """
        updates: dict[str, Any] = {}
        for name, default_value in self.fields.items():
            if name not in state or state.get(name) is None:
                # 对可变类型做拷贝，避免多次调用共享同一对象
                if isinstance(default_value, (list, dict)):
                    updates[name] = type(default_value)(default_value)
                else:
                    updates[name] = default_value
        if updates:
            logger.debug("初始化自定义 state 字段: %s", list(updates.keys()))
            return updates
        return None

    async def abefore_agent(
        self, state: AgentState, runtime: Runtime
    ) -> dict[str, Any] | None:
        """异步版本：Agent 启动前初始化自定义字段的默认值"""
        return self.before_agent(state, runtime)
