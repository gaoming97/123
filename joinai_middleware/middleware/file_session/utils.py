"""文件会话管理工具函数

提供基于 thread_id 的文件目录扫描和路径管理功能。
"""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import TYPE_CHECKING, List, Set

if TYPE_CHECKING:
    from deepagents.backends.protocol import BackendProtocol

logger = logging.getLogger(__name__)


def extract_thread_id_from_state(state) -> str | None:
    """从状态中提取线程ID

    Args:
        state: Agent状态字典

    Returns:
        线程ID，如果找不到则返回None
    """
    # 方法 1: 直接从 state 获取
    thread_id_keys = ['thread_id', 'threadId', 'session_id', 'sessionId']

    for key in thread_id_keys:
        thread_id = state.get(key)
        if thread_id and isinstance(thread_id, str) and thread_id.strip():
            return thread_id.strip()

    # 方法 2: 从 configurable 配置中获取
    configurable = state.get('configurable', {})
    if configurable:
        for key in thread_id_keys:
            thread_id = configurable.get(key)
            if thread_id and isinstance(thread_id, str) and thread_id.strip():
                return thread_id.strip()

    logger.debug("未能从 state 中提取到 thread_id")
    return None


def get_session_directory(thread_id: str, base_directory: str) -> str:
    """根据线程ID生成会话 raw 目录路径

    Args:
        thread_id: 会话线程ID
        base_directory: 基础目录路径

    Returns:
        完整的会话 raw 目录路径，格式为：basedir/{thread_id}/raw/

    Raises:
        ValueError: thread_id 为空时抛出异常
    """
    if not thread_id:
        raise ValueError("thread_id 不能为空")

    # 构建 basedir/{thread_id}/raw/ 目录（前端已创建）
    session_dir = Path(base_directory) / thread_id / "raw"
    return str(session_dir)


def scan_directory_files(backend: BackendProtocol, directory: str) -> List[str]:
    """扫描指定目录中的所有文件（不包括文件夹）

    Args:
        backend: 后端存储实例
        directory: 要扫描的目录路径

    Returns:
        文件绝对路径列表（不包括文件夹）
    """
    try:
        # 检查目录是否存在
        if hasattr(backend, 'info'):
            try:
                dir_info = backend.info(directory)
                if not dir_info or not dir_info.get("is_dir"):
                    logger.debug("目录不存在: %s", directory)
                    return []
            except Exception as e:
                logger.debug("检查目录信息失败 %s: %s", directory, str(e))
                return []

        # 获取目录内容
        if hasattr(backend, 'ls_info'):
            file_infos = backend.ls_info(directory)
        elif hasattr(backend, 'ls'):
            file_infos = backend.ls(directory)
            # 转换为统一格式
            file_infos = [{"path": str(Path(directory) / name)} for name in file_infos]
        else:
            logger.warning("backend 不支持文件扫描接口")
            return []

        # 过滤出文件（不包括目录）
        files = []
        for item in file_infos:
            if isinstance(item, dict):
                file_path = item.get("path", "")
                # 检查是否为文件
                is_file = not item.get("is_dir", False)
            else:
                # 如果是字符串，假设是路径
                file_path = str(item)
                is_file = True

            if file_path and is_file:
                files.append(file_path)

        return files

    except Exception as e:
        logger.error("扫描目录时发生错误 %s: %s", directory, str(e))
        return []


async def async_scan_directory_files(backend: BackendProtocol, directory: str) -> List[str]:
    """异步扫描指定目录中的所有文件（不包括文件夹）

    Args:
        backend: 后端存储实例
        directory: 要扫描的目录路径

    Returns:
        文件绝对路径列表（不包括文件夹）
    """
    try:
        # 检查目录是否存在
        if hasattr(backend, 'info'):
            try:
                dir_info = await backend.ainfo(directory)
                if not dir_info or not dir_info.get("is_dir"):
                    logger.debug("目录不存在: %s", directory)
                    return []
            except Exception as e:
                logger.debug("检查目录信息失败 %s: %s", directory, str(e))
                return []

        # 获取目录内容
        if hasattr(backend, 'als_info'):
            file_infos = await backend.als_info(directory)
        elif hasattr(backend, 'als'):
            file_infos = await backend.als(directory)
            # 转换为统一格式
            file_infos = [{"path": str(Path(directory) / name)} for name in file_infos]
        else:
            logger.warning("backend 不支持异步文件扫描接口")
            # 尝试使用同步接口
            return scan_directory_files(backend, directory)

        # 过滤出文件（不包括目录）
        files = []
        for item in file_infos:
            if isinstance(item, dict):
                file_path = item.get("path", "")
                is_file = not item.get("is_dir", False)
            else:
                file_path = str(item)
                is_file = True

            if file_path and is_file:
                files.append(file_path)

        return files

    except Exception as e:
        logger.error("异步扫描目录时发生错误 %s: %s", directory, str(e))
        return []


def get_new_files(current_files: List[str], known_files: Set[str]) -> List[str]:
    """获取新增文件列表

    Args:
        current_files: 当前目录中的所有文件路径列表
        known_files: 已知的文件路径集合

    Returns:
        新增文件路径列表（在 current_files 但不在 known_files 中的文件）
    """
    new_files = [f for f in current_files if f not in known_files]
    return new_files


def format_file_paths_for_message(all_files: List[str]) -> str:
    """将文件路径格式化为适合注入用户消息的文本

    使用绝对路径格式，告知模型所有可用文件。

    Args:
        all_files: 所有文件的绝对路径列表

    Returns:
        格式化的文件信息字符串
    """
    if not all_files:
        return ""

    # 构建文件路径列表
    files_list = "\n".join([f"- {path}" for path in all_files])

    message = f"\n\n当前会话有以下 {len(all_files)} 个文件可用:\n{files_list}\n请根据需要查看这些文件的内容。"

    return message


def should_scan(last_scan_time: float, scan_interval: float) -> bool:
    """判断是否需要执行文件扫描

    Args:
        last_scan_time: 上次扫描时间戳
        scan_interval: 扫描间隔（秒）

    Returns:
        是否需要扫描
    """
    current_time = time.time()
    return (current_time - last_scan_time) >= scan_interval
