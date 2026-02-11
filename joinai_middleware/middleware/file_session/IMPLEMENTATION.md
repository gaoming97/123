# FileSessionMiddleware 实现说明

## 概述

已重新实现 `joinai_middleware/middleware/file_session`，根据实际业务需求简化了逻辑。

## 核心逻辑

### 前端职责
- ✅ 新建会话时生成 `thread_id`
- ✅ 创建目录结构：`basedir/{thread_id}/raw/`
- ✅ 上传文件到：`basedir/{thread_id}/raw/uuid.filetype`

### FileSessionMiddleware 职责
- ✅ 根据 `thread_id` 定位 `basedir/{thread_id}/raw/` 目录
- ✅ 定期扫描目录中的文件（不包括文件夹）
- ✅ 检测新增文件，更新已知文件集合
- ✅ 将所有文件的**绝对路径**注入到 user_prompt 中
- ✅ 使用 middleware 架构与项目保持一致

## 实现的文件

### 1. `utils.py`
简化的工具函数集合：

- `extract_thread_id_from_state(state)`: 从状态中提取 thread_id
- `get_session_directory(thread_id, base_directory)`: 生成 `basedir/{thread_id}/raw/` 路径（不创建目录）
- `scan_directory_files(backend, directory)`: 同步扫描目录中的文件
- `async_scan_directory_files(backend, directory)`: 异步扫描目录中的文件
- `get_new_files(current_files, known_files)`: 获取新增文件列表
- `format_file_paths_for_message(all_files)`: 格式化所有文件的绝对路径为消息文本
- `should_scan(last_scan_time, scan_interval)`: 判断是否需要执行扫描

### 2. `file_session_middleware.py`
核心中间件实现，提供以下钩子方法：

- `__init__(backend, base_directory, scan_interval)`: 初始化中间件
- `before_agent(state, runtime)`: 提取 thread_id，生成目录路径，初始化状态（不创建目录）
- `abefore_agent(state, runtime)`: 异步版本的 before_agent
- `before_model(state, runtime)`: 扫描文件，更新 known_files，注入所有文件路径
- `abefore_model(state, runtime)`: 异步版本的 before_model

## 使用方式

### 在 `deepagents_agent.py` 中的使用

```python
from middleware.file_session import FileSessionMiddleware

# 配置文件会话中间件
file_session_middleware = FileSessionMiddleware(
    backend=make_backend,
    base_directory=str(FS_ROOT / "sessions"),
    scan_interval=5.0
)

# 应用到主智能体
agent = create_deep_agent(
    model=agent_model,
    tools=[],
    system_prompt=planner_prompt,
    subagents=subagents_list,
    backend=make_backend,
    middleware=[preprocessing_middleware, state_field_middleware, subagent_tracker_middleware, file_session_middleware, main_logger_middleware],
)

# 应用到子智能体
research_sub_agent = {
    "model": research_sub_agent_model,
    "name": "research-subagent",
    "middleware": [research_logger_middleware, skills_middleware, file_session_middleware, shell_middleware, tool_retry_middleware],
    "backend": make_backend
}
```

## 工作流程

### 1. 初始化阶段 (`before_agent`)

```
用户请求
  ↓
提取 thread_id（从 state）
  ↓
生成路径：basedir/{thread_id}/raw/
  ↓
初始化状态：
  - session_file_dir: basedir/{thread_id}/raw/
  - last_scan_time: 0.0（确保首次扫描）
  - known_files: []
```

**注意**：不创建目录，假设目录已由前端创建。

### 2. 扫描阶段 (`before_model`)

```
每次模型调用
  ↓
检查扫描间隔（默认 5 秒）
  ↓
扫描 basedir/{thread_id}/raw/ 目录
  ↓
过滤出文件（不包括文件夹）
  ↓
检测新增文件（对比 known_files）
  ↓
更新 known_files 集合
```

### 3. 注入阶段

```
如果有文件（无论是新增还是已有）
  ↓
格式化所有文件的绝对路径
  ↓
注入到 state.messages
  ↓
模型可以看到所有可用文件
```

## 消息格式示例

扫描到文件后，会注入如下消息：

```
当前会话有以下 3 个文件可用:
- /path/to/sessions/thread-abc123/raw/file1.txt
- /path/to/sessions/thread-abc123/raw/file2.pdf
- /path/to/sessions/thread-abc123/raw/file3.doc
请根据需要查看这些文件的内容。
```

## 验证测试

已通过以下测试：

1. ✅ 语法检查：无语法错误
2. ✅ 导入测试：可以从 `middleware.file_session` 正确导入
3. ✅ 初始化测试：不创建目录，只初始化状态
4. ✅ 首次扫描测试：发现所有文件，注入到消息
5. ✅ 增量扫描测试：发现新增文件，更新并注入所有文件

## 关键设计决策

### 1. 不创建目录
- **原因**: 前端负责创建 `basedir/{thread_id}/raw/` 目录
- **实现**: `before_agent` 只初始化状态，不调用 `backend.mkdir()`
- **优势**: 职责分离，middleware 只负责扫描

### 2. 注入所有文件（不仅是新增的）
- **原因**: 模型需要知道所有可用文件，而不仅仅是新增的
- **实现**: 每次扫描后，将 `known_files` 中的所有文件路径注入
- **优势**: 模型可以查看之前上传的文件

### 3. 使用绝对路径
- **原因**: 用户明确要求使用绝对路径
- **优势**: 模型可以明确知道文件的完整位置，便于访问

### 4. 定期扫描而非实时扫描
- **原因**: 避免每次调用都扫描，提高性能
- **默认值**: 5 秒，可根据需要调整
- **实现**: 使用 `should_scan()` 判断是否需要扫描

### 5. 只处理文件
- **原因**: 用户要求"找到文件夹路径中的文件（文件夹除外）"
- **实现**: 在扫描时过滤掉 `is_dir=True` 的项

## 技术细节

### 状态管理

使用以下 state 字段：

```python
class FileSessionState(AgentState):
    session_file_dir: str      # 会话 raw 目录路径
    last_scan_time: float       # 上次扫描时间戳（初始为 0.0）
    known_files: list[str]      # 所有已知文件列表（绝对路径）
```

### 后端接口兼容

支持多种后端接口：

- `backend.info(path)`: 获取文件/目录信息
- `backend.ls_info(path)`: 列出目录内容（详细信息）
- `backend.als_info(path)`: 异步列出目录内容
- **不使用**: `backend.mkdir()`（目录由前端创建）

### 错误处理

- 目录不存在时：记录日志，跳过扫描
- 扫描失败时：记录日志，更新扫描时间避免连续出错
- 后端接口不可用时：优雅降级

## 与原实现的差异

| 特性 | 原实现 | 新实现 |
|------|--------|--------|
| 目录创建 | 自动创建目录 | 不创建（前端负责） |
| 注入内容 | 仅新增文件 | 所有已知文件 |
| last_scan_time 初始值 | 当前时间 | 0.0（确保首次扫描） |
| 消息格式 | "检测到 N 个新文件" | "当前会话有以下 N 个文件可用" |
| 职责定位 | 文件管理 + 目录创建 | 仅文件扫描和注入 |

## 使用场景示例

### 场景 1: 首次上传文件
```
前端：
  1. 生成 thread_id = "user-123"
  2. 创建目录: /sessions/user-123/raw/
  3. 上传文件: /sessions/user-123/raw/report.pdf

FileSessionMiddleware：
  1. 提取 thread_id = "user-123"
  2. 定位目录: /sessions/user-123/raw/
  3. 扫描发现: report.pdf
  4. 更新 known_files = ["report.pdf"]
  5. 注入消息: "当前会话有以下 1 个文件可用: - /sessions/user-123/raw/report.pdf"

模型：
  - 看到文件信息，可以读取 report.pdf
```

### 场景 2: 新增文件
```
前端：
  - 再上传文件: /sessions/user-123/raw/data.csv

FileSessionMiddleware：
  1. 扫描发现: report.pdf, data.csv（新增）
  2. 更新 known_files = ["report.pdf", "data.csv"]
  3. 注入消息: "当前会话有以下 2 个文件可用: - /sessions/user-123/raw/report.pdf - /sessions/user-123/raw/data.csv"

模型：
  - 可以查看所有 2 个文件
```

## 总结

`FileSessionMiddleware` 已根据实际业务需求重新实现：

- ✅ 前端负责创建目录和上传文件
- ✅ Middleware 只负责扫描和注入
- ✅ 使用绝对路径
- ✅ 注入所有文件路径（不仅是新增的）
- ✅ 支持同步和异步操作
- ✅ 完全兼容现有的 `deepagents_agent.py` 架构

该实现职责清晰、逻辑简洁，完美满足"基于会话的文件扫描和路径注入"需求。
