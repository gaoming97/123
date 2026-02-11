"""State Field Middleware - 动态添加自定义字段到 Agent State

Public API:
- StateFieldMiddleware: 通过字段名和默认值动态扩展 Agent State

Example:
    >>> from middleware.state_field import StateFieldMiddleware
    >>> mw = StateFieldMiddleware(fields={"user_id": "", "progress": 0})
"""

from middleware.state_field.state_field_middleware import StateFieldMiddleware

__all__ = ["StateFieldMiddleware"]
