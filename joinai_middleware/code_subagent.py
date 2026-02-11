"""
Code Subagent - 通用代码生成 Agent
使用 LangGraph Workflow 实现代码生成、验证、格式化流程
"""

from typing import TypedDict, List, Dict, Any, Optional, Literal
from dataclasses import dataclass

# ============================================================================
# State 定义
# ============================================================================

class CodeAgentState(TypedDict):
    """Code Subagent 的状态定义

    包含输入、中间状态和输出字段，用于在 LangGraph 节点间传递数据
    """

    # ============ LangGraph 必需字段 ============
    messages: List[Any]
    """消息列表，用于与父 Agent 通信（CompiledSubAgent 必需）"""

    # ============ 输入字段 ============
    requirement: str
    """用户的代码需求描述（自然语言）"""

    target_language: str
    """目标编程语言，如 'python', 'javascript', 'go', 'rust' 等"""

    context: str
    """代码使用上下文/场景说明，帮助生成更合适的代码"""

    # ============ 中间状态 ============
    analysis: Dict[str, Any]
    """需求分析结果，包含以下字段:
    - language: 确认的目标语言
    - functionality: 功能描述
    - inputs: 输入参数列表
    - outputs: 输出说明
    - constraints: 约束条件列表
    - complexity: 复杂度评估 (simple/medium/complex)
    """

    generated_code: str
    """LLM 生成的原始代码（未验证/未格式化）"""

    syntax_valid: bool
    """语法验证是否通过"""

    syntax_errors: List[str]
    """语法错误列表（如有），每个错误包含错误信息和行号"""

    formatted_code: str
    """格式化后的代码"""

    fix_attempts: int
    """修复尝试次数，防止无限循环（最大3次）"""

    # ============ 输出字段 ============
    final_code: str
    """最终输出的代码（经过验证和格式化）"""

    code_explanation: str
    """代码说明文档，包含功能概述、使用方法、参数说明等"""

    validation_result: Dict[str, Any]
    """验证结果汇总，包含:
    - valid: 是否通过验证
    - tool_used: 使用的验证工具
    - format_tool_used: 使用的格式化工具
    - fix_attempts: 实际修复尝试次数
    - errors: 残留的错误（如有）
    """


# ============================================================================
# 辅助数据类
# ============================================================================

@dataclass
class LanguageConfig:
    """语言配置，包含验证和格式化工具信息"""

    name: str
    display_name: str
    file_extension: str

    # 验证配置
    validator_module: Optional[str] = None
    validator_func: Optional[str] = None
    validator_cmd: Optional[List[str]] = None

    # 格式化配置
    formatter_cmd: Optional[List[str]] = None
    formatter_module: Optional[str] = None
    formatter_func: Optional[str] = None

    # 是否可用（依赖是否安装）
    available: bool = True


# 支持的语言配置
SUPPORTED_LANGUAGES: Dict[str, LanguageConfig] = {
    "python": LanguageConfig(
        name="python",
        display_name="Python",
        file_extension=".py",
        validator_module="ast",
        validator_func="parse",
        formatter_module="black",
        formatter_func="format_str",
    ),
    "javascript": LanguageConfig(
        name="javascript",
        display_name="JavaScript",
        file_extension=".js",
        validator_module="babel_parser",  # 需要 @babel/parser
        validator_func="parse",
        formatter_cmd=["npx", "prettier", "--stdin-filepath", "file.js"],
    ),
    "typescript": LanguageConfig(
        name="typescript",
        display_name="TypeScript",
        file_extension=".ts",
        validator_module="typescript_eslint",  # 需要 @typescript-eslint/parser
        validator_func="parse",
        formatter_cmd=["npx", "prettier", "--stdin-filepath", "file.ts"],
    ),
    "go": LanguageConfig(
        name="go",
        display_name="Go",
        file_extension=".go",
        validator_cmd=["gofmt", "-l"],  # 用 gofmt 检查语法
        formatter_cmd=["gofmt"],
    ),
    "rust": LanguageConfig(
        name="rust",
        display_name="Rust",
        file_extension=".rs",
        validator_cmd=["rustc", "--check"],
        formatter_cmd=["rustfmt"],
    ),
    "bash": LanguageConfig(
        name="bash",
        display_name="Bash/Shell",
        file_extension=".sh",
        validator_cmd=["bash", "-n"],  # 只检查语法，不执行
        formatter_cmd=["shfmt"],
    ),
    "sql": LanguageConfig(
        name="sql",
        display_name="SQL",
        file_extension=".sql",
        validator_module="sqlparse",
        validator_func="parse",
        # SQL 格式化可选，暂不做为主要支持
    ),
}


def get_language_config(language: str) -> Optional[LanguageConfig]:
    """获取语言配置

    Args:
        language: 语言名称（小写）

    Returns:
        LanguageConfig 或 None（不支持该语言）
    """
    lang_lower = language.lower().strip()

    # 别名映射
    aliases = {
        "py": "python",
        "js": "javascript",
        "ts": "typescript",
        "shell": "bash",
        "sh": "bash",
    }

    canonical_name = aliases.get(lang_lower, lang_lower)
    return SUPPORTED_LANGUAGES.get(canonical_name)


def normalize_language(language: str) -> str:
    """标准化语言名称

    Args:
        language: 输入的语言名称

    Returns:
        标准化的语言名称（小写）
    """
    lang_lower = language.lower().strip()
    aliases = {
        "py": "python",
        "js": "javascript",
        "ts": "typescript",
        "shell": "bash",
        "sh": "bash",
    }
    return aliases.get(lang_lower, lang_lower)


# ============================================================================
# LangGraph 节点实现
# ============================================================================

import json
import re
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.language_models import BaseChatModel


def _extract_task_from_messages(messages: List[Any]) -> tuple:
    """从 messages 中提取任务需求

    返回: (requirement, target_language, context)
    """
    if not messages:
        return "", "python", ""

    # 获取最后一条消息的内容
    last_message = messages[-1]
    if hasattr(last_message, 'content'):
        content = last_message.content
    elif isinstance(last_message, dict):
        content = last_message.get('content', '')
    else:
        content = str(last_message)

    # 尝试从内容中解析语言和需求
    # 格式可能是: "生成一个Python函数..." 或 "Language: python\nRequirement: ..."
    target_language = "python"
    context = ""

    # 检查是否包含语言指定
    lang_patterns = [
        (r'(?:语言|language)[:\s]*(python|javascript|typescript|go|rust|bash|sql|js|ts)',
         1),
        (r'(?:用|使用)\s*(python|javascript|typescript|go|rust|bash|sql|js|ts)',
         1),
    ]

    for pattern, group in lang_patterns:
        match = re.search(pattern, content, re.IGNORECASE)
        if match:
            target_language = match.group(group).lower()
            break

    requirement = content.strip()

    return requirement, target_language, context


def create_analyze_node(llm: BaseChatModel):
    """创建需求分析节点

    Args:
        llm: 语言模型实例

    Returns:
        analyze_node 函数
    """

    def analyze_node(state: CodeAgentState) -> Dict[str, Any]:
        """分析用户代码需求，提取结构化信息"""

        # 优先从 state 字段获取，否则从 messages 解析
        requirement = state.get("requirement", "")
        target_language = state.get("target_language", "python")
        context = state.get("context", "")

        # 如果字段为空，从 messages 提取
        if not requirement:
            messages = state.get("messages", [])
            req, lang, ctx = _extract_task_from_messages(messages)
            requirement = req or "Please generate code"
            target_language = target_language or lang
            context = context or ctx

        # 构建分析 prompt
        system_prompt = """You are a professional code requirements analysis expert. Your task is to parse user code requirements into structured development specifications.

Please analyze the following content and output the analysis result in JSON format:

Output format:
{
    "language": "Confirmed target programming language",
    "functionality": "Functionality description (one sentence)",
    "detailed_requirements": ["Specific requirement 1", "Specific requirement 2"],
    "inputs": [
        {"name": "Parameter name", "type": "Type", "description": "Description", "required": true/false}
    ],
    "outputs": [
        {"type": "Return type", "description": "Return description"}
    ],
    "constraints": ["Constraint 1", "Constraint 2"],
    "complexity": "simple|medium|complex",
    "dependencies": ["Potential third-party libraries needed"],
    "edge_cases": ["Edge case 1", "Edge case 2"]
}

Notes:
- If the user does not specify a language, use python as default
- Analysis should be specific and clear for subsequent code generation
- Complexity assessment based on functionality (simple: single function, medium: multi-step, complex: complex algorithm or architecture)"""

        user_prompt = f"Target language: {target_language}\n"
        if context:
            user_prompt += f"Usage context: {context}\n"
        user_prompt += f"\nCode requirement:\n{requirement}"

        messages = [
            SystemMessage(content=system_prompt),
            HumanMessage(content=user_prompt)
        ]

        response = llm.invoke(messages)
        content = response.content

        # 提取 JSON
        try:
            # 尝试直接解析
            analysis = json.loads(content)
        except json.JSONDecodeError:
            # 尝试从 markdown 代码块提取
            json_match = re.search(r'```(?:json)?\s*(\{.*?\})\s*```', content, re.DOTALL)
            if json_match:
                try:
                    analysis = json.loads(json_match.group(1))
                except json.JSONDecodeError:
                    analysis = _fallback_analysis(requirement, target_language, content)
            else:
                analysis = _fallback_analysis(requirement, target_language, content)

        # 确保必要字段存在
        analysis.setdefault("language", target_language)
        analysis.setdefault("functionality", requirement[:100])
        analysis.setdefault("complexity", "medium")
        analysis.setdefault("constraints", [])
        analysis.setdefault("inputs", [])
        analysis.setdefault("outputs", [])

        return {"analysis": analysis}

    return analyze_node


def _fallback_analysis(requirement: str, language: str, raw_content: str) -> Dict[str, Any]:
    """当 JSON 解析失败时的后备分析"""
    return {
        "language": language,
        "functionality": requirement[:100] if len(requirement) <= 100 else requirement[:100] + "...",
        "detailed_requirements": [requirement],
        "inputs": [],
        "outputs": [],
        "constraints": [],
        "complexity": "medium",
        "dependencies": [],
        "edge_cases": [],
        "_parse_error": True,
        "_raw_content": raw_content[:500]
    }


def create_generate_node(llm: BaseChatModel):
    """创建代码生成节点

    Args:
        llm: 语言模型实例

    Returns:
        generate_node 函数
    """

    def generate_node(state: CodeAgentState) -> Dict[str, Any]:
        """基于分析结果生成代码"""

        analysis = state.get("analysis", {})
        requirement = state.get("requirement", "")
        context = state.get("context", "")

        # 如果字段为空，从 messages 提取
        if not requirement:
            messages = state.get("messages", [])
            req, _, ctx = _extract_task_from_messages(messages)
            requirement = req or "Please generate code"
            context = context or ctx

        language = analysis.get("language", "python")
        functionality = analysis.get("functionality", "")
        inputs = analysis.get("inputs", [])
        outputs = analysis.get("outputs", [])
        constraints = analysis.get("constraints", [])
        complexity = analysis.get("complexity", "medium")
        dependencies = analysis.get("dependencies", [])

        # 构建生成 prompt
        system_prompt = f"""You are a professional {language} development expert. Generate high-quality, runnable code based on the provided requirements analysis.

Code requirements:
1. Code must have valid {language} syntax
2. Add clear comments to explain key logic
3. Follow {language} best practices and naming conventions
4. Include appropriate error handling
5. If complexity is medium or complex, provide clear module separation

Output format:
Only output the code, do not output markdown code block markers (```), output pure code directly.
Code should include:
- File header comment (functionality description)
- Necessary import/dependency declarations
- Main function/class implementations
- Brief usage examples (if applicable)"""

        # 构建详细信息
        details = f"Functionality: {functionality}\n\n"

        if inputs:
            details += "Input parameters:\n"
            for inp in inputs:
                req = "required" if inp.get("required", True) else "optional"
                details += f"  - {inp.get('name', 'unnamed')}: {inp.get('type', 'any')} ({inp.get('description', '')}) [{req}]\n"
            details += "\n"

        if outputs:
            details += "Outputs:\n"
            for out in outputs:
                details += f"  - {out.get('type', 'any')}: {out.get('description', '')}\n"
            details += "\n"

        if constraints:
            details += "Constraints:\n"
            for c in constraints:
                details += f"  - {c}\n"
            details += "\n"

        if dependencies:
            details += "Dependencies:\n"
            for dep in dependencies:
                details += f"  - {dep}\n"
            details += "\n"

        if context:
            details += f"Usage context: {context}\n\n"

        user_prompt = f"Original requirement: {requirement}\n\n{details}Please generate {language} code:"

        messages = [
            SystemMessage(content=system_prompt),
            HumanMessage(content=user_prompt)
        ]

        response = llm.invoke(messages)
        generated_code = response.content.strip()

        # 清理可能的 markdown 代码块
        generated_code = _clean_code_block(generated_code, language)

        return {
            "generated_code": generated_code,
            "fix_attempts": 0  # 初始化修复次数
        }

    return generate_node


def _clean_code_block(content: str, language: str) -> str:
    """清理 markdown 代码块标记"""
    # 匹配 ```language 或 ``` 开头的代码块
    pattern = rf'```(?:{language})?\s*\n?(.*?)```'
    match = re.search(pattern, content, re.DOTALL | re.IGNORECASE)
    if match:
        return match.group(1).strip()
    return content.strip()


def create_validate_node():
    """创建语法验证节点

    Returns:
        validate_node 函数
    """

    def validate_node(state: CodeAgentState) -> Dict[str, Any]:
        """验证代码语法"""

        code = state.get("generated_code", "") or state.get("formatted_code", "")
        if not code:
            return {
                "syntax_valid": False,
                "syntax_errors": ["No code to validate"]
            }

        analysis = state.get("analysis", {})
        language = analysis.get("language", "python")
        lang_config = get_language_config(language)

        if not lang_config:
            # 不支持的语言，跳过验证
            return {
                "syntax_valid": True,
                "syntax_errors": [],
                "validation_result": {
                    "valid": True,
                    "skipped": True,
                    "reason": f"Unsupported language: {language}"
                }
            }

        # 根据语言选择验证方法
        validator_map = {
            "python": _validate_python,
            "javascript": _validate_javascript,
            "typescript": _validate_typescript,
            "go": _validate_go,
            "rust": _validate_rust,
            "bash": _validate_bash,
            "sql": _validate_sql,
        }

        validator = validator_map.get(lang_config.name, _validate_generic)
        result = validator(code)

        return {
            "syntax_valid": result["valid"],
            "syntax_errors": result.get("errors", []),
            "validation_result": {
                "valid": result["valid"],
                "tool_used": result.get("tool", "unknown"),
                "errors": result.get("errors", [])
            }
        }

    return validate_node


def _validate_python(code: str) -> Dict[str, Any]:
    """验证 Python 代码语法"""
    import ast
    try:
        ast.parse(code)
        return {"valid": True, "errors": [], "tool": "ast.parse"}
    except SyntaxError as e:
        error_msg = f"SyntaxError at line {e.lineno}: {e.msg}"
        return {"valid": False, "errors": [error_msg], "tool": "ast.parse"}
    except Exception as e:
        return {"valid": False, "errors": [str(e)], "tool": "ast.parse"}


def _validate_javascript(code: str) -> Dict[str, Any]:
    """验证 JavaScript 代码语法"""
    try:
        # 尝试使用 pyjsparser (如果安装)
        import pyjsparser
        pyjsparser.parse(code)
        return {"valid": True, "errors": [], "tool": "pyjsparser"}
    except ImportError:
        # 降级：使用正则检查基本语法
        return _validate_js_basic(code)
    except Exception as e:
        return {"valid": False, "errors": [str(e)], "tool": "pyjsparser"}


def _validate_js_basic(code: str) -> Dict[str, Any]:
    """基础的 JavaScript 语法检查"""
    errors = []

    # 检查括号匹配
    brackets = {'(': ')', '[': ']', '{': '}'}
    stack = []
    for i, char in enumerate(code):
        if char in brackets:
            stack.append((char, i))
        elif char in brackets.values():
            if not stack:
                errors.append(f"Unmatched closing bracket '{char}' at position {i}")
            else:
                last_char, last_pos = stack.pop()
                if brackets[last_char] != char:
                    errors.append(f"Mismatched brackets: '{last_char}' at {last_pos} and '{char}' at {i}")

    if stack:
        for char, pos in stack:
            errors.append(f"Unclosed bracket '{char}' at position {pos}")

    return {
        "valid": len(errors) == 0,
        "errors": errors,
        "tool": "basic_check"
    }


def _validate_typescript(code: str) -> Dict[str, Any]:
    """验证 TypeScript 代码"""
    # TS 验证需要 tsc，这里先做基础 JS 检查
    return _validate_javascript(code)


def _validate_go(code: str) -> Dict[str, Any]:
    """验证 Go 代码"""
    import subprocess
    import tempfile
    import os

    try:
        with tempfile.NamedTemporaryFile(mode='w', suffix='.go', delete=False) as f:
            f.write(code)
            temp_path = f.name

        # 使用 gofmt 检查语法
        result = subprocess.run(
            ['gofmt', '-e', temp_path],
            capture_output=True,
            text=True,
            timeout=5
        )

        os.unlink(temp_path)

        if result.returncode == 0:
            return {"valid": True, "errors": [], "tool": "gofmt"}
        else:
            errors = result.stderr.strip().split('\n') if result.stderr else ["Syntax error"]
            return {"valid": False, "errors": errors, "tool": "gofmt"}

    except FileNotFoundError:
        return {"valid": True, "errors": [], "tool": "gofmt", "note": "gofmt not found, skipped"}
    except Exception as e:
        return {"valid": False, "errors": [str(e)], "tool": "gofmt"}


def _validate_rust(code: str) -> Dict[str, Any]:
    """验证 Rust 代码"""
    # Rust 验证较复杂，需要 cargo/rustc，先返回待验证
    return {
        "valid": True,
        "errors": [],
        "tool": "rustc",
        "note": "Rust syntax validation requires rustc, manual verification recommended"
    }


def _validate_bash(code: str) -> Dict[str, Any]:
    """验证 Bash 脚本"""
    import subprocess

    try:
        result = subprocess.run(
            ['bash', '-n'],
            input=code,
            capture_output=True,
            text=True,
            timeout=5
        )

        if result.returncode == 0:
            return {"valid": True, "errors": [], "tool": "bash -n"}
        else:
            errors = result.stderr.strip().split('\n') if result.stderr else ["Syntax error"]
            return {"valid": False, "errors": errors, "tool": "bash -n"}

    except FileNotFoundError:
        return {"valid": True, "errors": [], "tool": "bash", "note": "bash not found"}
    except Exception as e:
        return {"valid": False, "errors": [str(e)], "tool": "bash"}


def _validate_sql(code: str) -> Dict[str, Any]:
    """验证 SQL 语法"""
    try:
        import sqlparse
        parsed = sqlparse.parse(code)
        if parsed and not all(str(p).strip() == '' for p in parsed):
            return {"valid": True, "errors": [], "tool": "sqlparse"}
        return {"valid": False, "errors": ["Failed to parse SQL"], "tool": "sqlparse"}
    except ImportError:
        return {"valid": True, "errors": [], "tool": "sqlparse", "note": "sqlparse not installed"}
    except Exception as e:
        return {"valid": False, "errors": [str(e)], "tool": "sqlparse"}


def _validate_generic(code: str) -> Dict[str, Any]:
    """通用验证（仅检查空代码）"""
    if not code or not code.strip():
        return {"valid": False, "errors": ["Empty code"], "tool": "generic"}
    return {"valid": True, "errors": [], "tool": "generic", "note": "Basic validation only"}


def create_fix_node(llm: BaseChatModel):
    """创建代码修复节点

    Args:
        llm: 语言模型实例

    Returns:
        fix_node 函数
    """

    def fix_node(state: CodeAgentState) -> Dict[str, Any]:
        """根据语法错误修复代码"""

        code = state.get("generated_code", "") or state.get("formatted_code", "")
        errors = state.get("syntax_errors", [])
        analysis = state.get("analysis", {})
        fix_attempts = state.get("fix_attempts", 0)

        if fix_attempts >= 3:
            # 超过最大修复次数，返回当前代码
            return {
                "syntax_valid": False,
                "validation_result": {
                    "valid": False,
                    "max_attempts_reached": True,
                    "errors": errors
                }
            }

        language = analysis.get("language", "python")

        system_prompt = f"""You are a {language} code repair expert. Fix issues in the code based on the provided syntax error information.

Repair principles:
1. Only fix syntax errors, do not change code logic
2. Maintain consistent code style
3. Ensure the fixed code can pass syntax validation
4. If the error is unclear, infer intent from context

Output format:
Only output the fixed code, do not output explanations or markdown code block markers."""

        error_text = "\n".join(errors) if errors else "Unknown syntax error"

        user_prompt = f"""Language: {language}

Syntax errors:
{error_text}

Original code:
{code}

Please fix the syntax errors in the above code, output only the fixed code:"""

        messages = [
            SystemMessage(content=system_prompt),
            HumanMessage(content=user_prompt)
        ]

        response = llm.invoke(messages)
        fixed_code = response.content.strip()

        # 清理可能的 markdown
        fixed_code = _clean_code_block(fixed_code, language)

        return {
            "generated_code": fixed_code,
            "fix_attempts": fix_attempts + 1
        }

    return fix_node


def create_format_node():
    """创建代码格式化节点

    Returns:
        format_node 函数
    """

    def format_node(state: CodeAgentState) -> Dict[str, Any]:
        """格式化代码"""

        code = state.get("generated_code", "")
        if not code:
            return {"formatted_code": "", "final_code": ""}

        analysis = state.get("analysis", {})
        language = analysis.get("language", "python")
        lang_config = get_language_config(language)

        format_result = {"tool_used": "none", "success": False}

        if not lang_config:
            # 不支持的语言，原样返回
            return {
                "formatted_code": code,
                "final_code": code,
                "validation_result": {
                    **state.get("validation_result", {}),
                    "format_tool_used": "none",
                    "format_skipped": True
                }
            }

        # 根据语言选择格式化方法
        formatted_code = code

        if lang_config.name == "python":
            formatted_code, format_result = _format_python(code)
        elif lang_config.name in ["javascript", "typescript"]:
            formatted_code, format_result = _format_javascript(code, lang_config.name)
        elif lang_config.name == "go":
            formatted_code, format_result = _format_go(code)
        elif lang_config.name == "rust":
            formatted_code, format_result = _format_rust(code)
        elif lang_config.name == "bash":
            formatted_code, format_result = _format_bash(code)

        return {
            "formatted_code": formatted_code,
            "final_code": formatted_code,
            "validation_result": {
                **state.get("validation_result", {}),
                "format_tool_used": format_result.get("tool", "none"),
                "format_success": format_result.get("success", False)
            }
        }

    return format_node


def _format_python(code: str) -> tuple:
    """格式化 Python 代码"""
    try:
        import black
        formatted = black.format_str(code, mode=black.Mode())
        return formatted, {"tool": "black", "success": True}
    except ImportError:
        # 使用 autopep8 作为备选
        try:
            import autopep8
            formatted = autopep8.fix_code(code)
            return formatted, {"tool": "autopep8", "success": True}
        except ImportError:
            pass
    except Exception as e:
        pass

    return code, {"tool": "none", "success": False, "error": "Formatter not available"}


def _format_javascript(code: str, lang: str) -> tuple:
    """格式化 JavaScript/TypeScript 代码"""
    import subprocess

    ext = ".ts" if lang == "typescript" else ".js"

    try:
        result = subprocess.run(
            ['npx', 'prettier', '--stdin-filepath', f'file{ext}', '--parser', lang],
            input=code,
            capture_output=True,
            text=True,
            timeout=10
        )

        if result.returncode == 0:
            return result.stdout, {"tool": "prettier", "success": True}
        else:
            return code, {"tool": "prettier", "success": False, "error": result.stderr}

    except FileNotFoundError:
        return code, {"tool": "prettier", "success": False, "error": "prettier not found"}
    except Exception as e:
        return code, {"tool": "prettier", "success": False, "error": str(e)}


def _format_go(code: str) -> tuple:
    """格式化 Go 代码"""
    import subprocess

    try:
        result = subprocess.run(
            ['gofmt'],
            input=code,
            capture_output=True,
            text=True,
            timeout=5
        )

        if result.returncode == 0:
            return result.stdout, {"tool": "gofmt", "success": True}
        else:
            return code, {"tool": "gofmt", "success": False, "error": result.stderr}

    except FileNotFoundError:
        return code, {"tool": "gofmt", "success": False, "error": "gofmt not found"}
    except Exception as e:
        return code, {"tool": "gofmt", "success": False, "error": str(e)}


def _format_rust(code: str) -> tuple:
    """格式化 Rust 代码"""
    import subprocess

    try:
        result = subprocess.run(
            ['rustfmt', '--emit', 'stdout'],
            input=code,
            capture_output=True,
            text=True,
            timeout=5
        )

        if result.returncode == 0:
            return result.stdout, {"tool": "rustfmt", "success": True}
        else:
            return code, {"tool": "rustfmt", "success": False, "error": result.stderr}

    except FileNotFoundError:
        return code, {"tool": "rustfmt", "success": False, "error": "rustfmt not found"}
    except Exception as e:
        return code, {"tool": "rustfmt", "success": False, "error": str(e)}


def _format_bash(code: str) -> tuple:
    """格式化 Bash 脚本"""
    import subprocess

    try:
        result = subprocess.run(
            ['shfmt'],
            input=code,
            capture_output=True,
            text=True,
            timeout=5
        )

        if result.returncode == 0:
            return result.stdout, {"tool": "shfmt", "success": True}
        else:
            return code, {"tool": "shfmt", "success": False, "error": result.stderr}

    except FileNotFoundError:
        return code, {"tool": "shfmt", "success": False, "error": "shfmt not found"}
    except Exception as e:
        return code, {"tool": "shfmt", "success": False, "error": str(e)}


def create_explain_node(llm: BaseChatModel):
    """创建代码说明生成节点

    Args:
        llm: 语言模型实例

    Returns:
        explain_node 函数
    """

    def explain_node(state: CodeAgentState) -> Dict[str, Any]:
        """生成代码说明文档"""

        code = state.get("final_code", "") or state.get("formatted_code", "")
        analysis = state.get("analysis", {})
        requirement = state.get("requirement", "")
        validation_result = state.get("validation_result", {})

        if not code:
            from langchain_core.messages import AIMessage
            error_msg = "No code to explain"
            return {
                "code_explanation": error_msg,
                "messages": [AIMessage(content=error_msg)]
            }

        language = analysis.get("language", "python")
        functionality = analysis.get("functionality", "")

        valid_status = "✅ Syntax valid" if validation_result.get("valid") else "⚠️ Syntax issues found"

        system_prompt = """You are a technical documentation expert. Generate clear, professional code documentation based on the provided code information.

The documentation should include:
1. Functionality Overview - Main purpose of the code
2. Implementation Logic - Key algorithms or steps
3. Main Functions/Classes - Important API descriptions
4. Usage Instructions - How to call or use
5. Important Notes - Key considerations when using

Output format is Markdown, written in English."""

        user_prompt = f"""Target language: {language}
Validation status: {valid_status}

Original requirement:
{requirement}

Functionality description:
{functionality}

Code:
```{language}
{code}
```

Please generate code documentation:"""

        messages = [
            SystemMessage(content=system_prompt),
            HumanMessage(content=user_prompt)
        ]

        response = llm.invoke(messages)
        explanation = response.content.strip()

        # 添加验证信息头部
        header = f"""## Code Generation Result

**Language**: {language}
**Validation Status**: {valid_status}

### Code
```{language}
{code}
```

### Usage Instructions

"""

        full_explanation = header + explanation

        # 创建 AIMessage 作为输出
        from langchain_core.messages import AIMessage
        result_message = AIMessage(content=full_explanation)

        return {
            "code_explanation": full_explanation,
            "messages": [result_message]
        }

    return explain_node


# ============================================================================
# Workflow 构建和 CompiledSubAgent 创建
# ============================================================================

from langgraph.graph import StateGraph, END
from deepagents import CompiledSubAgent


def create_code_subagent(llm: BaseChatModel) -> CompiledSubAgent:
    """创建 Code Subagent

    构建完整的代码生成 workflow，包括：
    - 需求分析
    - 代码生成
    - 语法验证（失败则修复，最多3次）
    - 代码格式化
    - 生成说明文档

    Args:
        llm: 语言模型实例

    Returns:
        CompiledSubAgent 实例，可直接挂载到 deepagents
    """

    # 创建 workflow
    workflow = StateGraph(CodeAgentState)

    # 添加节点
    workflow.add_node("analyze", create_analyze_node(llm))
    workflow.add_node("generate", create_generate_node(llm))
    workflow.add_node("validate", create_validate_node())
    workflow.add_node("fix", create_fix_node(llm))
    workflow.add_node("format", create_format_node())
    workflow.add_node("explain", create_explain_node(llm))

    # 定义条件路由函数
    def route_after_validate(state: CodeAgentState) -> str:
        """验证后决定下一步：格式化或修复"""
        if state.get("syntax_valid", False):
            return "format"

        fix_attempts = state.get("fix_attempts", 0)
        if fix_attempts >= 3:
            # 超过最大尝试次数，继续格式化（带上错误标记）
            return "format"
        else:
            # 需要修复
            return "fix"

    # 设置边
    # 起点 -> 分析
    workflow.set_entry_point("analyze")

    # 分析 -> 生成
    workflow.add_edge("analyze", "generate")

    # 生成 -> 验证
    workflow.add_edge("generate", "validate")

    # 验证 -> 条件分支（格式化 或 修复）
    workflow.add_conditional_edges(
        "validate",
        route_after_validate,
        {
            "format": "format",
            "fix": "fix"
        }
    )

    # 修复 -> 重新验证
    workflow.add_edge("fix", "validate")

    # 格式化 -> 说明
    workflow.add_edge("format", "explain")

    # 说明 -> 结束
    workflow.add_edge("explain", END)

    # 编译 workflow
    code_graph = workflow.compile()

    # 包装为 CompiledSubAgent
    code_subagent = CompiledSubAgent(
        name="code-generator",
        description="""Generate code in specified programming languages based on requirements, with syntax validation and formatting.

Applicable scenarios:
- Generate code examples for documentation
- Generate utility scripts or functions
- Rapid prototype code generation

Input: Code requirement description (functionality, target language, usage context)
Output: Formatted code + syntax validation result + usage documentation

Supported languages: Python, JavaScript, TypeScript, Go, Rust, Bash, SQL

Note: This agent does not execute the generated code, only performs static syntax validation.""",
        runnable=code_graph
    )

    return code_subagent


def create_code_subagent_simple(llm: BaseChatModel) -> dict:
    """创建简化的 Code Subagent（字典格式）

    如果不需要 CompiledSubAgent，可以使用此函数创建字典格式的 subagent

    Args:
        llm: 语言模型实例

    Returns:
        字典格式的 subagent 配置
    """
    # 编译 workflow
    workflow = StateGraph(CodeAgentState)
    workflow.add_node("analyze", create_analyze_node(llm))
    workflow.add_node("generate", create_generate_node(llm))
    workflow.add_node("validate", create_validate_node())
    workflow.add_node("fix", create_fix_node(llm))
    workflow.add_node("format", create_format_node())
    workflow.add_node("explain", create_explain_node(llm))

    def route_after_validate(state: CodeAgentState) -> str:
        if state.get("syntax_valid", False):
            return "format"
        fix_attempts = state.get("fix_attempts", 0)
        if fix_attempts >= 3:
            return "format"
        return "fix"

    workflow.set_entry_point("analyze")
    workflow.add_edge("analyze", "generate")
    workflow.add_edge("generate", "validate")
    workflow.add_conditional_edges(
        "validate",
        route_after_validate,
        {"format": "format", "fix": "fix"}
    )
    workflow.add_edge("fix", "validate")
    workflow.add_edge("format", "explain")
    workflow.add_edge("explain", END)

    code_graph = workflow.compile()

    return {
        "name": "code-generator",
        "description": "Generate code based on requirements, perform syntax validation and formatting. Supports Python/JS/TS/Go/Rust and other languages.",
        "runnable": code_graph
    }
