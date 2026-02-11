"""SubAgent Tracker Middleware - 追踪并行 subagent 调用信息

Public API:
- SubAgentTrackerMiddleware: 追踪 task 工具的并行调用，记录到 state

Example:
    >>> from middleware.subagent_tracker import SubAgentTrackerMiddleware
    >>> tracker_mw = SubAgentTrackerMiddleware()
"""

from middleware.subagent_tracker.subagent_tracker_middleware import (
    SubAgentTrackerMiddleware,
    SubAgentTrackerState,
    TRACKER_FIELD,
)

__all__ = ["SubAgentTrackerMiddleware", "SubAgentTrackerState", "TRACKER_FIELD"]
