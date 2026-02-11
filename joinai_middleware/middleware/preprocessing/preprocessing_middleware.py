import asyncio
from typing import Any
from pathlib import Path

from langchain.agents.middleware import AgentMiddleware
from langgraph.runtime import Runtime


def _get_thread_id(state: dict[str, Any], runtime: Runtime) -> str | None:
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

    return thread_id


class PreprocessingMiddleware(AgentMiddleware):
    def __init__(self, *, cache_dir: Path | None = None) -> None:
        self.cache_dir = cache_dir

    async def abefore_agent(self, state: dict[str, Any], runtime: Runtime, *args: Any, **kwargs: Any) -> dict[str, Any] | None:
        if not self.cache_dir:
            return None
        thread_id = _get_thread_id(state, runtime)
        if not thread_id:
            return None
        path = self.cache_dir / str(thread_id)
        try:
            await asyncio.to_thread(path.mkdir, parents=True, exist_ok=True)
            # 返回 cache_dir 到 state，供子智能体使用
            return {"cache_dir": str(path)}
        except Exception:
            print("thread cache目录创建失败")

        return None
