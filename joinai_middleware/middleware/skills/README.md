# Skills Middleware 架构与实现文档

本文档详细说明了 `middleware/skills/skills.py` 模块的实现方式、工作原理及设计思想。该模块实现了 Anthropic 的 **Agent Skills** 模式，通过**渐进式披露（Progressive Disclosure）**机制为 Agent 提供扩展能力。

## 1. 核心概念

### 1.1 Agent Skills 模式
Agent Skills 是一种让 AI Agent 学习和使用新能力的模式。与传统的 Tool（工具）不同，Skill（技能）通常是一组结构化的文档、代码示例和最佳实践，教 Agent **如何**完成特定任务，而不仅仅是提供一个可调用的函数。

### 1.2 渐进式披露 (Progressive Disclosure)
为了避免一次性将所有技能的详细内容塞入 System Prompt 导致上下文溢出或注意力分散，Skills Middleware 采用了渐进式披露策略：
1.  **摘要阶段**：在 System Prompt 中仅展示技能的**名称**、**描述**和**路径**。
2.  **按需加载**：Agent 根据用户任务判断是否需要某个技能。如果需要，Agent 会读取该技能的详细文档（`SKILL.md`）。

### 1.3 技能分层 (Layering)
支持从多个**源 (Sources)** 加载技能，且具有优先级覆盖机制。
- 允许定义多个技能目录（例如：基础技能、用户自定义技能、项目特定技能）。
- 后加载的源优先级更高（Last-one-wins），允许项目级技能覆盖用户级技能。

---

## 2. 目录结构与规范

### 2.1 Skill 目录结构
每个 Skill 是一个独立的目录，必须包含 `SKILL.md` 文件：

```
/skills/source_name/
├── skill-name-a/
│   ├── SKILL.md        # 必须：包含 YAML Frontmatter 和详细说明
│   └── helper.py       # 可选：辅助脚本或代码
└── skill-name-b/
    └── ...
```

### 2.2 SKILL.md 规范
`SKILL.md` 必须以 YAML Frontmatter 开头，定义元数据：

```markdown
---
name: web-research
description: Structured approach to conducting thorough web research
license: MIT
---

# Web Research Skill

## When to Use
- User asks you to research a topic...

## Workflow
1. Search for ...
2. ...
```

**元数据要求**：
- `name`: 技能标识符（小写字母、数字、连字符，最长 64 字符）。必须与目录名一致。
- `description`: 技能简介（最长 1024 字符）。
- `path`: 后端存储路径（自动生成）。

---

## 3. 代码实现详解

### 3.1 核心类：`SkillsMiddleware`

继承自 `AgentMiddleware`，负责协调技能的加载和注入。

#### 初始化 (`__init__`)
```python
def __init__(self, *, backend: BACKEND_TYPES, sources: list[str]) -> None:
```
- **backend**: 负责文件操作的后端实例（如 `FilesystemBackend`）或工厂函数。
- **sources**: 技能源路径列表（如 `["/user_skills/", "/project_skills/"]`）。

#### 运行前钩子 (`before_agent` / `abefore_agent`)
在 Agent 执行前运行，负责发现和加载技能：
1.  遍历 `sources` 列表。
2.  调用 `_list_skills` 扫描每个源目录下的子目录。
3.  下载并解析 `SKILL.md` 的 Frontmatter。
4.  将解析出的 `SkillMetadata` 存入 `state["skills_metadata"]`。
    *   **覆盖机制**：使用字典 `all_skills[name] = skill`，同名技能会被后加载的覆盖。

#### 请求修改 (`modify_request` / `wrap_model_call`)
在调用 LLM 之前，修改 System Prompt：
1.  读取 `state["skills_metadata"]`。
2.  格式化技能列表（仅名称、描述、路径）。
3.  将格式化后的文本注入到 System Prompt 的末尾。
4.  使用的模板定义在 `SKILLS_SYSTEM_PROMPT`。

### 3.2 辅助函数

#### `_list_skills` / `_alist_skills`
负责具体的扫描和解析工作：
1.  **ls_info**: 列出源目录下的所有子目录。
2.  **download_files**: 并行下载所有子目录中的 `SKILL.md` 文件。
3.  **_parse_skill_metadata**: 解析文件内容。

#### `_parse_skill_metadata`
解析并验证 `SKILL.md` 内容：
1.  提取 YAML Frontmatter。
2.  验证 `name` 格式和长度。
3.  验证 `description` 长度。
4.  返回结构化的 `SkillMetadata` 对象。

---

## 4. 工作流程图解

1.  **启动阶段**: `SkillsMiddleware` 初始化，配置 Backend 和 Sources。
2.  **Agent 运行前 (`before_agent`)**:
    *   扫描 `/user_skills/` -> 发现 `report` 技能 -> 解析元数据。
    *   扫描 `/project_skills/` -> 发现 `web-research` 技能 -> 解析元数据。
    *   合并元数据列表 -> 存入 State。
3.  **模型调用前 (`wrap_model_call`)**:
    *   获取 State 中的技能元数据。
    *   生成 Prompt 片段：
        ```text
        **Available Skills:**
        - **report**: Generates detailed reports...
          -> Read `/user_skills/report/SKILL.md` for full instructions
        - **web-research**: Structured web research...
          -> Read `/project_skills/web-research/SKILL.md` for full instructions
        ```
    *   注入到 System Prompt。
4.  **模型执行**:
    *   LLM 看到可用技能列表。
    *   如果用户请求写报告，LLM 决定读取 `/user_skills/report/SKILL.md`。
    *   LLM 使用文件读取工具获取 `SKILL.md` 的完整内容。
    *   LLM 根据完整指导执行任务。

## 5. 扩展性与移植性

- **Backend Abstraction**: Middleware 不直接操作本地文件系统，而是通过 `BackendProtocol`。这意味着技能可以存储在本地磁盘、内存 (`StateBackend`)、S3 或数据库中，只需提供相应的 Backend 实现。
- **无状态设计**: 技能元数据存储在 Agent State 中，支持分布式和持久化 Agent。
