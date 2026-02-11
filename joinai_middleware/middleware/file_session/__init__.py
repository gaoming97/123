"""文件会话管理中间件包

提供基于会话的文件管理功能，自动检测新增文件并让AI能够访问文件内容。
"""

from .file_session_middleware import FileSessionMiddleware, FileSessionState

__all__ = ["FileSessionMiddleware", "FileSessionState"]