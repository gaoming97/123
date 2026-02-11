"""
图片生成网页智能体 - Image Webpage Generation Agent
使用 LangGraph Workflow 实现智能图片生成与精美网页展示流程
支持两种模式：
- 模式A：有参考图 + 文字描述 -> 基于参考图风格生成图片并生成网页
- 模式B：纯文字描述 -> 文生图生成风格统一图片并生成网页

核心功能：自动生成包含图片的精美HTML网页展示页面，适合相册展示

v3 特性：并行图片生成 + 自动生成HTML网页展示，大幅提升生成速度和展示效果
"""

from typing import TypedDict, List, Dict, Any, Optional, Literal
from dataclasses import dataclass
from pathlib import Path
import json
import re
import base64
import uuid
import os
from datetime import datetime
import requests
from langchain_core.messages import AIMessage
from langgraph.graph import StateGraph, END
from deepagents import CompiledSubAgent
from concurrent.futures import ThreadPoolExecutor, as_completed
import threading
import ast
from dotenv import load_dotenv

# 导入 HTML 生成模块
import generate_html

# 加载环境变量
load_dotenv()

# ============================================================================
# 全局配置
# ============================================================================

# 默认输出目录（可从环境变量覆盖）
DEFAULT_BASE_OUTPUT_PATH = os.getenv(
    "PHOTO_GEN_OUTPUT_DIR",
    "./fs/photo_gen_output"
)

# ============================================================================
# State 定义
# ============================================================================

class PhotoGenAgentState(TypedDict):
    """照片生成智能体的状态定义

    包含输入、中间状态和输出字段，用于在 LangGraph 节点间传递数据

    输入方式：
    - messages: 主要输入源，包含用户需求和附件路径（由 AttachmentsMiddleware 注入）
    - user_input: 已废弃，从 messages 中提取
    - reference_images: 内部使用，从 messages 中的路径解析并转换为 base64
    """

    # ============ LangGraph 必需字段 ============
    messages: List[Any]
    """消息列表，用于与父 Agent 通信

    格式：
    "[系统提示] 用户上传的参考图片路径：['/uploads/ref1.jpg', ...]\\n\\n用户原始需求..."
    """

    # ============ 输入字段（已废弃，保留用于兼容性）============
    user_input: str
    """【已废弃】用户的输入文本，现在从 messages 中提取"""

    reference_images: List[str]
    """【内部使用】参考图片列表（base64 编码），从 messages 中的路径解析得来"""

    num_images: int
    """需要生成的图片数量"""

    # ============ 中间状态 ============
    intent_result: Dict[str, Any]
    """意图识别结果，包含以下字段:
    - mode: "image_edit" 或 "text_to_image"
    - has_reference: 是否包含参考图
    - user_description: 用户提供的文字描述
    - confidence: 识别置信度
    - cover_title: 封面大标题
    - cover_subtitle: 封面子标题
    """

    image_analysis: Dict[str, Any]
    """图片分析结果（仅在有参考图时），包含:
    - style_description: 风格描述
    - content_description: 内容描述
    - color_scheme: 色彩方案
    - mood: 情绪/氛围
    - key_elements: 关键元素列表
    """

    title_descriptions: List[Dict[str, str]]
    """标题和描述列表，每项包含:
    - title: 图片标题
    - description: 详细描述
    - style_hint: 风格提示词（用于保持风格统一）
    """

    cover_title: str
    """封面大标题"""

    cover_subtitle: str
    """封面子标题"""

    # ============ 输出字段 ============
    generated_images: List[Dict[str, Any]]
    """生成的图片列表，每项包含:
    - image_data: 图片数据（base64 或路径）
    - title: 标题
    - description: 描述
    - generation_mode: 生成模式
    - index: 序号
    """

    output_path: str
    """输出目录路径"""

    final_summary: str
    """最终生成的摘要信息"""

    html_generated: bool
    """HTML 是否已生成"""

    html_path: str
    """生成的 HTML 文件路径"""

    temp_generated_paths: List[str]
    """临时字段：用于在节点间传递已生成的文件路径列表"""

    cache_dir: str
    """当前会话的缓存目录路径（由 PreprocessingMiddleware 注入）"""





# ============================================================================
# 辅助函数
# ============================================================================

def generate_task_id() -> str:
    """生成唯一的任务 ID

    Returns:
        格式为 {timestamp}_{uuid} 的任务 ID
    """
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    unique_id = str(uuid.uuid4())[:8]
    return f"task_{timestamp}_{unique_id}"


def call_image_generation_api(
    api_key: str,
    base_url: str,
    model: str,
    prompt: str,
    reference_image_base64: Optional[str] = None,
    image_size: str = "1024x1024"
) -> dict:
    """使用 requests 调用图片生成 API (SiliconFlow 格式)

    Args:
        api_key: API 密钥
        base_url: API 基础 URL
        model: 模型名称
        prompt: 生成提示词
        reference_image_base64: 参考图片的 base64 编码（可选，用于图编辑）
        image_size: 图片尺寸，默认 1024x1024

    Returns:
        API 响应的 JSON 数据
    """
    # 构建请求 URL - SiliconFlow 使用 /v1/images/generations
    if base_url.endswith('/'):
        base_url = base_url[:-1]

    url = f"{base_url}/images/generations"

    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}"
    }

    # SiliconFlow 的请求格式
    payload = {
        "model": model,
        "prompt": prompt,
        "image_size": image_size
    }

    # 如果有参考图，添加到 payload（用于图编辑）
    if reference_image_base64:
        payload["image"] = reference_image_base64

    # print(payload)
    response = requests.post(url, headers=headers, json=payload, timeout=120)
    response.raise_for_status()

    return response.json()


def download_image_from_url(image_url: str, save_path: str) -> bool:
    """从 URL 下载图片并保存到本地

    Args:
        image_url: 图片 URL
        save_path: 保存路径

    Returns:
        是否成功
    """
    try:
        response = requests.get(image_url, timeout=120)
        response.raise_for_status()

        # 确保目录存在
        Path(save_path).parent.mkdir(parents=True, exist_ok=True)

        # 保存图片
        with open(save_path, 'wb') as f:
            f.write(response.content)

        return True
    except Exception as e:
        print(f"下载图片失败: {e}")
        return False


def call_llm_api(
    api_key: str,
    base_url: str,
    model: str,
    messages: list,
    temperature: float = 0.7
) -> dict:
    """使用 requests 调用大模型 API

    Args:
        api_key: API 密钥
        base_url: API 基础 URL
        model: 模型名称
        messages: 消息列表 [{"role": "system/user", "content": "..."}]
        temperature: 温度参数

    Returns:
        API 响应的 JSON 数据
    """
    # 构建请求 URL（支持 OpenAI 兼容格式）
    if base_url.endswith('/'):
        base_url = base_url[:-1]
    url = f"{base_url}/chat/completions"

    # 构建请求头
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}"
    }

    # 构建请求体
    payload = {
        "model": model,
        "messages": messages,
        "temperature": temperature
    }

    # 发送请求
    response = requests.post(url, headers=headers, json=payload, timeout=60)
    response.raise_for_status()

    return response.json()


# def encode_image_to_base64(image_path: str) -> str:
#     """将图片文件编码为 base64"""
#     with open(image_path, "rb") as img_file:
#         return base64.b64encode(img_file.read()).decode('utf-8')

def encode_image_to_base64(image_path):
    with open(image_path, "rb") as image_file:
        image_base64 = base64.b64encode(image_file.read()).decode('utf-8')
    return f"data:image/jpeg;base64,{image_base64}"  # 添加前缀


def decode_base64_to_image(base64_str: str, output_path: str) -> str:
    """将 base64 字符串解码并保存为图片文件"""
    img_data = base64.b64decode(base64_str)
    with open(output_path, "wb") as f:
        f.write(img_data)
    return output_path


def is_base64_image(s: str) -> bool:
    """检查字符串是否为 base64 编码的图片"""
    # 简单检查：长度和字符集
    if len(s) < 100:
        return False
    try:
        base64.b64decode(s, validate=True)
        return True
    except:
        return False


def _generate_single_image(
    photo_spec: Dict[str, str],
    idx: int,
    task_id: str | None,  # 保留参数但设为可选（兼容旧接口）
    task_output_dir: Path,
    api_key: str,
    base_url: str,
    model: str,
    mode: str,
    reference_image_base64: Optional[str] = None
) -> Dict[str, Any]:
    """并行生成单张图片的辅助函数

    Args:
        photo_spec: 图片规格（title, description, style_hint）
        idx: 图片索引
        task_id: 任务ID（已废弃，保留参数以兼容接口）
        task_output_dir: 输出目录
        api_key: API密钥
        base_url: API基础URL
        model: 模型名称
        mode: 生成模式（text_to_image 或 image_edit）
        reference_image_base64: 参考图片base64（图编辑模式使用）

    Returns:
        生成的图片信息字典
    """
    title = photo_spec.get("title", f"照片_{idx+1}")
    description = photo_spec.get("description", "")
    style_hint = photo_spec.get("style_hint", "")

    # 构建完整的生成 prompt
    full_prompt = f"{description}\n\n风格：{style_hint}"

    try:
        # 调用图片生成 API
        response_data = call_image_generation_api(
            api_key=api_key,
            base_url=base_url,
            model=model,
            prompt=full_prompt,
            reference_image_base64=reference_image_base64
        )

        # 从响应中提取图片 URL
        image_url = _extract_image_url_from_response(response_data)

        if image_url:
            # 生成文件名：{sanitize_title}_{index}.png
            safe_title = _sanitize_filename(title)
            image_filename = task_output_dir / f"{safe_title}_{idx+1}.png"

            save_result = _save_image_from_url(image_url, str(image_filename))

            if save_result["success"]:
                return {
                    "image_url": image_url,
                    "image_path": save_result["path"],
                    "title": title,
                    "description": description,
                    "generation_mode": mode,
                    "index": idx + 1,
                    "success": True,
                    "task_id": None,  # 不再使用 task_id
                }
            else:
                raise Exception(save_result.get("error", "保存失败"))
        else:
            raise Exception("未能从 API 响应中提取图片 URL")

    except Exception as e:
        # 生成失败，记录错误
        print(f"[并行生成] 图片 {idx+1} 生成失败: {e}")
        return {
            "image_url": None,
            "image_path": None,
            "title": title,
            "description": description,
            "generation_mode": mode,
            "index": idx + 1,
            "success": False,
            "error": str(e),
            "task_id": None,  # 不再使用 task_id
        }


# ============================================================================
# LangGraph 节点实现
# ============================================================================

def create_intent_recognition_node(
    api_key: str,
    base_url: str,
    model: str,
    temperature: float = 0.3
):
    """创建意图识别节点

    只分析用户文本描述，提取照片生成需求
    不判断是否有参考图，由后续条件路由决定使用哪个模型

    Args:
        api_key: API 密钥
        base_url: API 基础 URL
        model: 模型名称
        temperature: 温度参数（默认 0.3，保证识别准确性）
    """
    def intent_recognition_node(state: PhotoGenAgentState) -> Dict[str, Any]:
        # 获取输入
        messages = state.get("messages", [])

        # 从 messages 提取内容
        if messages:
            last_message = messages[-1]
            if hasattr(last_message, 'content'):
                full_content = last_message.content
            elif isinstance(last_message, dict):
                full_content = last_message.get('content', '')
            else:
                full_content = str(last_message)
        else:
            full_content = state.get("user_input", "")

        # 解析 messages 中的两部分：系统提示（附件路径）和用户输入
        user_input = full_content
        attachment_paths = []
        #获取当前项目根目录
        project_root = Path(__file__).parent.parent
        project_root = os.path.join(project_root, ".cache")

        if "[系统提示]" in full_content and "用户上传的参考图片路径" in full_content:
            # 分割系统提示和用户输入
            parts = full_content.split("\n\n", 1)  # 分割为两部分
            system_part = parts[0]  # 系统提示部分
            user_input = parts[1] if len(parts) > 1 else ""  # 用户原始输入

            # 从系统提示中提取文件路径（JSON 格式）
            try:
                import re
                path_match = re.search(r'用户上传的参考图片路径：(\[.*?\])', system_part)
                if path_match:
                    attachment_paths = ast.literal_eval(path_match.group(1))
                    print(f"[意图识别] 从 messages 解析到 {len(attachment_paths)} 个附件路径")
            except Exception as e:
                print(f"[意图识别] 解析附件路径失败: {e}")
                attachment_paths = []
        else:
            # 没有系统提示，直接使用完整内容作为用户输入
            user_input = full_content
            print(f"[意图识别] 未检测到附件路径，直接使用用户输入")

        # 将文件路径转换为 base64（供后续节点使用）
        reference_images = []
        for file_path in attachment_paths:
            file_path = os.path.join(project_root, file_path)
            print(f"[意图识别] 读取文件: {file_path}")
            try:
                # 检查文件是否存在
                if Path(file_path).exists():
                    base64_data = encode_image_to_base64(file_path)
                    reference_images.append(base64_data)
                    print(f"[意图识别] 成功读取并转换文件: {file_path}")
                else:
                    print(f"[意图识别] 文件不存在，跳过: {file_path}")
            except Exception as e:
                print(f"[意图识别] 读取文件失败 {file_path}: {e}")

        # 构建 prompt 让 LLM 提取用户描述并生成封面标题
        system_prompt = """你是一个照片生成系统的意图识别专家。
你的任务是从用户输入中提取照片生成的需求描述，并为相册生成吸引人的封面标题。

分析用户输入并提取：
1. 核心照片生成需求
2. 提到的风格偏好
3. 内容规格要求
4. 需要的照片数量（如果指定了）
5. 为整个相册设计一个封面大标题（简洁、有吸引力、2-8个英文单词）
6. 为整个相册设计一个封面子标题（简短、富有诗意、2-6个英文单词）

标题设计要求：
- 大标题：应该概括整个相册的主题，风格大气、简洁
- 子标题：应该补充说明相册的内涵，风格诗意、简洁
- 避免使用过于普通的词汇，要有创意和个性
- 如果用户输入是中文，请生成英文标题（更具国际感）

重要限制：单次最多只能生成 20 张照片。如果用户请求超过 20 张，请将其限制为 20 张。

以 JSON 格式输出：
{
    "user_description": "要生成的照片的主要描述",
    "style_preferences": ["风格1", "风格2"],
    "content_specs": ["规格1", "规格2"],
    "requested_count": 5,
    "cover_title": "Cover Title (简洁大气)",
    "cover_subtitle": "Subtitle (诗意简短)"
}

如果未指定数量，默认为 10。

示例：
输入："生成5张极简风格的产品照片"
输出：
{
    "user_description": "生成极简风格的产品照片",
    "style_preferences": ["极简", "干净", "现代"],
    "content_specs": ["产品摄影"],
    "requested_count": 5,
    "cover_title": "Minimalist Elegance",
    "cover_subtitle": "Pure Simplicity"
}

输入："生成10张风景照片，展示四季变化"
输出：
{
    "user_description": "生成展示四季变化的风景照片",
    "style_preferences": ["自然", "风景"],
    "content_specs": ["四季主题"],
    "requested_count": 10,
    "cover_title": "Seasons of Beauty",
    "cover_subtitle": "Nature's Canvas"
}
"""

        # 使用 requests 调用 API
        response_data = call_llm_api(
            api_key=api_key,
            base_url=base_url,
            model=model,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_input}
            ],
            temperature=temperature
        )

        # 解析 API 响应
        try:
            content = response_data["choices"][0]["message"]["content"]
            # 尝试提取 JSON
            json_match = re.search(r'\{.*\}', content, re.DOTALL)
            if json_match:
                intent_data = json.loads(json_match.group())
                print(f"[意图识别] 获取意图识别结果：{intent_data}")
            else:
                print(f"[意图识别] 未找到 JSON 数据，使用默认值")
                intent_data = {
                    "user_description": user_input,
                    "style_preferences": [],
                    "content_specs": [],
                    "requested_count": 1,
                    "cover_title": "Photo Collection",
                    "cover_subtitle": "Our Journey"
                }
        except:
            print(f"[意图识别] 解析 API 响应失败，使用默认值")
            intent_data = {
                "user_description": user_input,
                "style_preferences": [],
                "content_specs": [],
                "requested_count": 1,
                "cover_title": "Photo Collection",
                "cover_subtitle": "Our Journey"
            }

        # 限制最大数量为 20 张
        requested_count = intent_data.get("requested_count", 1)
        max_count = 20
        if requested_count > max_count:
            requested_count = max_count

        # 提取封面标题和子标题
        cover_title = intent_data.get("cover_title", "Photo Collection")
        cover_subtitle = intent_data.get("cover_subtitle", "Our Journey")

        # 构建 intent_result
        intent_result = {
            "user_description": intent_data.get("user_description", user_input),
            "style_preferences": intent_data.get("style_preferences", []),
            "content_specs": intent_data.get("content_specs", []),
            "requested_count": requested_count,
            "cover_title": cover_title,
            "cover_subtitle": cover_subtitle
        }

        # 构建输出路径：{cache_dir}/photo_gen
        cache_dir = state.get("cache_dir", "")
        if cache_dir:
            output_path = str(Path(cache_dir) / "photo_gen")
        else:
            # 降级到默认路径
            output_path = str(Path(DEFAULT_BASE_OUTPUT_PATH) / "photo_gen")

        return {
            "intent_result": intent_result,
            "num_images": intent_result["requested_count"],
            "user_input": user_input,
            "reference_images": reference_images,  # 将转换后的 base64 数据存储，供后续节点使用
            "cover_title": cover_title,
            "cover_subtitle": cover_subtitle,
            "output_path": output_path,  # 使用新的路径
            "cache_dir": cache_dir,  # 透传 cache_dir
        }

    return intent_recognition_node


def create_title_description_node(
    api_key: str,
    base_url: str,
    model: str,
    temperature: float = 0.7
):
    """创建标题描述提取节点

    为每张要生成的图片生成标题和详细描述
    基于用户文本描述生成，不判断模式

    Args:
        api_key: API 密钥
        base_url: API 基础 URL
        model: 模型名称
        temperature: 温度参数（默认 0.7，增加创意性）
    """
    def title_description_node(state: PhotoGenAgentState) -> Dict[str, Any]:
        intent_result = state.get("intent_result", {})
        num_images = state.get("num_images", 10)

        user_description = intent_result.get("user_description", "")
        style_preferences = intent_result.get("style_preferences", [])
        content_specs = intent_result.get("content_specs", [])

        # 构建风格提示词
        style_hint = f"风格偏好：{', '.join(style_preferences) if style_preferences else '专业、高质量'}"

        system_prompt = f"""你是一个创意照片规划专家。你的任务是根据用户需求生成 {num_images} 张独特的照片标题和详细描述。

每张照片应该：
1. 有一个独特的、描述性的标题
2. 有关于应该显示什么的详细描述
3. 与所有其他照片保持一致的风格
4. 涵盖主题的不同方面或变化

风格指南：
{style_hint}

用户需求：
{user_description}

附加规格：
{chr(10).join(f'- {spec}' for spec in content_specs) if content_specs else '无'}

以 JSON 格式生成输出：
{{
    "photos": [
        {{
            "title": "照片1标题",
            "description": "照片1应该显示什么的详细描述",
            "style_hint": "这张照片的具体风格指导",
            "variation": "这张照片的独特之处/不同之处"
        }}
    ]
}}

确保每张照片都有明确的目的和变化，同时保持风格一致。"""

        # 使用 requests 调用 API
        response_data = call_llm_api(
            api_key=api_key,
            base_url=base_url,
            model=model,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": f"为以下需求生成 {num_images} 张照片的描述：{user_description}"}
            ],
            temperature=temperature
        )

        # 解析响应
        try:
            content = response_data["choices"][0]["message"]["content"]
            json_match = re.search(r'\{.*\}', content, re.DOTALL)
            if json_match:
                data = json.loads(json_match.group())
                title_descriptions = data.get("photos", [])
            else:
                # 如果解析失败，生成默认的标题描述
                title_descriptions = [
                    {
                        "title": f"照片 {i+1}",
                        "description": f"{user_description} - 变体 {i+1}",
                        "style_hint": style_hint,
                        "variation": f"变体 {i+1}"
                    }
                    for i in range(num_images)
                ]
        except Exception:
            # 备用方案
            title_descriptions = [
                {
                    "title": f"照片 {i+1}",
                    "description": f"{user_description} - 变体 {i+1}",
                    "style_hint": style_hint,
                    "variation": f"变体 {i+1}"
                }
                for i in range(num_images)
            ]

        return {"title_descriptions": title_descriptions}

    return title_description_node


def create_text_to_image_generation_node(
    api_key: str,
    base_url: str,
    model: str,
    image_base_url: str,
    max_workers: int = 5
):
    """创建文生图生成节点（并行生成）

    使用文生图模型并行生成图片（无参考图）

    Args:
        api_key: API 密钥
        base_url: API 基础 URL（保留参数以兼容旧接口，实际使用image_base_url）
        model: 模型名称
        image_base_url: 图像大模型 API 基础 URL
        max_workers: 最大并行线程数（默认5）
    """
    def text_to_image_node(state: PhotoGenAgentState) -> Dict[str, Any]:
        title_descriptions = state.get("title_descriptions", [])

        # 从 state.output_path 获取（已在意图识别节点设置）
        output_path = state.get("output_path", DEFAULT_BASE_OUTPUT_PATH)
        task_output_dir = Path(output_path)

        # 确保目录存在
        task_output_dir.mkdir(parents=True, exist_ok=True)

        print(f"[路径] 输出目录: {task_output_dir}")

        mode = "text_to_image"

        # 使用线程池并行生成图片
        generated_images = []
        lock = threading.Lock()  # 用于线程安全地添加结果

        print(f"[并行生成] 开始并行生成 {len(title_descriptions)} 张图片，最大并发数: {max_workers}")

        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            # 提交所有任务
            futures = {
                executor.submit(
                    _generate_single_image,
                    photo_spec=photo_spec,
                    idx=idx,
                    task_id=None,  # 不再使用 task_id
                    task_output_dir=task_output_dir,
                    api_key=api_key,
                    base_url=image_base_url,
                    model=model,
                    mode=mode,
                    reference_image_base64=None
                ): idx for idx, photo_spec in enumerate(title_descriptions)
            }

            # 收集结果
            for future in as_completed(futures):
                result = future.result()
                with lock:
                    generated_images.append(result)
                print(f"[并行生成] 完成 {result['index']}/{len(title_descriptions)}: {result['title']} - {'成功' if result['success'] else '失败'}")

        # 按 index 排序
        generated_images.sort(key=lambda x: x['index'])

        print(f"[并行生成] 所有图片生成完成，成功: {sum(1 for img in generated_images if img['success'])}/{len(generated_images)}")

        return {"generated_images": generated_images}

    return text_to_image_node


def create_image_edit_generation_node(
    api_key: str,
    base_url: str,
    model: str,
    image_base_url: str,
    max_workers: int = 5
):
    """创建图编辑生成节点（并行生成）

    使用图编辑模型并行基于参考图生成新图片

    Args:
        api_key: API 密钥
        base_url: API 基础 URL（保留参数以兼容旧接口，实际使用image_base_url）
        model: 模型名称
        image_base_url: 图像大模型 API 基础 URL
        max_workers: 最大并行线程数（默认5）
    """
    def image_edit_node(state: PhotoGenAgentState) -> Dict[str, Any]:
        title_descriptions = state.get("title_descriptions", [])
        reference_images = state.get("reference_images", [])

        # 从 state.output_path 获取（已在意图识别节点设置）
        output_path = state.get("output_path", DEFAULT_BASE_OUTPUT_PATH)
        task_output_dir = Path(output_path)

        # 确保目录存在
        task_output_dir.mkdir(parents=True, exist_ok=True)

        print(f"[路径] 输出目录: {task_output_dir}")

        mode = "image_edit"

        # 获取参考图base64（所有图片使用同一参考图）
        reference_image_base64 = reference_images[0] if reference_images else None

        # 使用线程池并行生成图片
        generated_images = []
        lock = threading.Lock()  # 用于线程安全地添加结果

        print(f"[并行生成] 开始并行生成 {len(title_descriptions)} 张图片（图编辑模式），最大并发数: {max_workers}")

        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            # 提交所有任务
            futures = {
                executor.submit(
                    _generate_single_image,
                    photo_spec=photo_spec,
                    idx=idx,
                    task_id=None,  # 不再使用 task_id
                    task_output_dir=task_output_dir,
                    api_key=api_key,
                    base_url=image_base_url,
                    model=model,
                    mode=mode,
                    reference_image_base64=reference_image_base64
                ): idx for idx, photo_spec in enumerate(title_descriptions)
            }

            # 收集结果
            for future in as_completed(futures):
                result = future.result()
                with lock:
                    generated_images.append(result)
                print(f"[并行生成] 完成 {result['index']}/{len(title_descriptions)}: {result['title']} - {'成功' if result['success'] else '失败'}")

        # 按 index 排序
        generated_images.sort(key=lambda x: x['index'])

        print(f"[并行生成] 所有图片生成完成，成功: {sum(1 for img in generated_images if img['success'])}/{len(generated_images)}")

        return {"generated_images": generated_images}

    return image_edit_node


def create_image_generation_router():
    """创建图片生成路由函数

    根据是否有参考图选择使用哪个生成节点
    """
    def route_for_generation_model(state: PhotoGenAgentState) -> str:
        """条件路由函数：决定使用文生图还是图编辑"""
        reference_images = state.get("reference_images", [])
        has_reference = len(reference_images) > 0

        if has_reference:
            return "image_edit_generation"
        else:
            return "text_to_image_generation"

    return route_for_generation_model


def _extract_image_url_from_response(response_data: dict) -> Optional[str]:
    """从 SiliconFlow API 响应中提取图片 URL

    SiliconFlow 响应格式:
    {
      "images": [
        {
          "url": "<string>"
        }
      ],
      "timings": {
        "inference": 123
      },
      "seed": 123
    }

    Args:
        response_data: API 响应的 JSON 数据

    Returns:
        图片 URL，如果提取失败返回 None
    """
    try:
        # 提取 images 数组中的第一个 URL
        if "images" in response_data and len(response_data["images"]) > 0:
            return response_data["images"][0].get("url")
        return None
    except Exception as e:
        print(f"提取图片 URL 失败: {e}")
        return None


def _sanitize_filename(name: str) -> str:
    """清理文件名，移除非法字符"""
    # 移除或替换非法字符
    illegal_chars = '<>:"/\\|?*'
    for char in illegal_chars:
        name = name.replace(char, '_')
    return name[:100]  # 限制长度


def _save_image_from_url(image_url: str, save_path: str) -> Dict[str, Any]:
    """从 URL 下载图片并保存到本地

    Args:
        image_url: 图片 URL
        save_path: 保存路径

    Returns:
        包含成功状态和路径/错误信息的字典
    """
    try:
        success = download_image_from_url(image_url, save_path)
        if success:
            return {"success": True, "path": save_path}
        else:
            return {"success": False, "error": "下载失败"}
    except Exception as e:
        return {"success": False, "error": str(e)}


def create_output_storage_node():
    """创建输出与存储节点

    保存所有生成的图片和元数据到任务文件夹
    """
    def output_storage_node(state: PhotoGenAgentState) -> Dict[str, Any]:
        generated_images = state.get("generated_images", [])
        intent_result = state.get("intent_result", {})
        reference_images = state.get("reference_images", [])

        # 直接使用 state.output_path（已在意图识别节点设置）
        output_dir = Path(state.get("output_path", DEFAULT_BASE_OUTPUT_PATH))
        output_dir.mkdir(parents=True, exist_ok=True)

        print(f"[存储] 元数据保存目录: {output_dir}")

        # 判断是否有参考图和生成模式
        has_reference = len(reference_images) > 0
        generation_mode = "image_edit" if has_reference else "text_to_image"

        # 使用时间戳作为任务标识
        task_timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")

        # 保存元数据 JSON
        metadata = {
            "task_timestamp": task_timestamp,  # 使用时间戳代替 task_id
            "generation_mode": generation_mode,
            "user_description": intent_result.get("user_description", ""),
            "has_reference": has_reference,
            "generated_count": len(generated_images),
            "images": []
        }

        for img in generated_images:
            metadata["images"].append({
                "title": img.get("title"),
                "description": img.get("description"),
                "url": img.get("image_url"),
                "path": img.get("image_path"),
                "mode": img.get("generation_mode"),
                "index": img.get("index"),
                "success": img.get("success", False),
                "error": img.get("error")
            })

        # 保存元数据文件
        metadata_path = output_dir / "metadata.json"
        with open(metadata_path, 'w', encoding='utf-8') as f:
            json.dump(metadata, f, ensure_ascii=False, indent=2)

        # 生成摘要
        successful = [img for img in generated_images if img.get("success", False)]
        failed = [img for img in generated_images if not img.get("success", True)]

        summary = f"""## Photo Generation Summary

**Task Time**: {task_timestamp}
**Generation Mode**: {generation_mode}
**User Request**: {intent_result.get('user_description', 'N/A')}
**Reference Image**: {'Yes' if has_reference else 'No'}

**Results**:
- Total requested: {len(generated_images)}
- Successfully generated: {len(successful)}
- Failed: {len(failed)}

**Output Location**: {output_dir}

**Generated Photos**:
"""

        for img in successful:
            summary += f"\n- {img.get('title', 'Untitled')}: {img.get('description', 'No description')[:80]}..."

        if failed:
            summary += "\n\n**Failed Generation**:\n"
            for img in failed:
                summary += f"\n- {img.get('title', 'Untitled')}: {img.get('error', 'Unknown error')}"

        # 保存摘要到 markdown 文件
        summary_path = output_dir / "summary.md"
        with open(summary_path, 'w', encoding='utf-8') as f:
            f.write(summary)

        # 收集所有生成的文件路径（图片 + metadata + summary）
        all_generated_paths = []

        # 1. 图片文件路径
        for img in successful:
            if img.get("image_path"):
                all_generated_paths.append(img.get("image_path"))

        # 2. 元数据文件路径
        all_generated_paths.append(str(metadata_path))

        # 3. 摘要文件路径
        all_generated_paths.append(str(summary_path))

        # 创建 AIMessage 作为输出（包含结构化的路径信息）
        result_data = {
            "summary": summary,
            "generated_paths": all_generated_paths,  # 包含所有已生成的文件
            "metadata": {
                "task_timestamp": task_timestamp,  # 使用时间戳
                "generation_mode": generation_mode,
                "total_count": len(generated_images),
                "successful_count": len(successful),
                "failed_count": len(failed),
                "has_reference": has_reference
            }
        }
        result_message = AIMessage(content=json.dumps(result_data, ensure_ascii=False, indent=2))

        return {
            "final_summary": summary,
            "temp_generated_paths": all_generated_paths,  # 暂存到 state，供后续节点使用
            "messages": [result_message]
        }

    return output_storage_node


def create_html_generation_node(template_path: str = "template.html"):
    """创建 HTML 生成节点

    从生成的图片生成 HTML 网页

    Args:
        template_path: HTML 模板文件路径
    """
    def html_generation_node(state: PhotoGenAgentState) -> Dict[str, Any]:
        generated_images = state.get("generated_images", [])
        intent_result = state.get("intent_result", {})

        # 直接使用 state.output_path（已在意图识别节点设置）
        output_dir = Path(state.get("output_path", DEFAULT_BASE_OUTPUT_PATH))
        output_dir.mkdir(parents=True, exist_ok=True)

        print(f"[HTML] HTML保存目录: {output_dir}")

        # 从 state 中获取封面标题和子标题（在意图识别阶段生成）
        cover_title = state.get("cover_title", "Photo Collection")
        cover_subtitle = state.get("cover_subtitle", "Our Journey")

        # 只处理成功生成的图片
        successful_images = [img for img in generated_images if img.get("success", False)]

        if not successful_images:
            return {
                "html_generated": False,
                "html_path": ""
            }

        # 准备图片数据用于HTML生成
        images_for_html = []
        for img in successful_images:
            images_for_html.append({
                "image_path": img.get("image_path", ""),
                "title": img.get("title", ""),
                "description": img.get("description", ""),
                "index": img.get("index", 0)
            })

        # 封面信息（使用意图识别阶段生成的标题）
        cover_info = {
            "subtitle": cover_subtitle,
            "title": cover_title,
            "date": datetime.now().strftime("%Y"),
            "image_path": None  # 使用第一张图片作为封面
        }

        # 生成 HTML 文件路径
        html_path = output_dir / "index.html"

        # 调用 HTML 生成函数
        success = generate_html.generate_html_from_images(
            images=images_for_html,
            output_path=str(html_path),
            template_path=template_path,
            cover_info=cover_info
        )

        if success:
            print(f"[HTML] 已生成网页: {html_path}")
            print(f"[HTML] 封面标题: {cover_title}")
            print(f"[HTML] 封面子标题: {cover_subtitle}")

            # 从 state 中获取之前收集的文件路径
            previous_paths = state.get("temp_generated_paths", [])

            # 追加 HTML 文件路径
            all_generated_paths = previous_paths + [str(html_path)]

            print(f"[HTML] 总共生成了 {len(all_generated_paths)} 个文件")

            # 更新 AIMessage 的 content，包含完整的路径列表
            # 从 state 中获取之前的 AIMessage
            messages = state.get("messages", [])
            if messages:
                last_message = messages[-1]
                if hasattr(last_message, 'content'):
                    try:
                        # 解析原有的 JSON 数据
                        original_data = json.loads(last_message.content)
                        # 更新 generated_paths 为完整的路径列表
                        original_data["generated_paths"] = all_generated_paths
                        # 创建新的 AIMessage
                        updated_message = AIMessage(
                            content=json.dumps(original_data, ensure_ascii=False, indent=2)
                        )
                        # 替换最后一条消息
                        messages[-1] = updated_message
                    except:
                        print(f"[HTML] 更新消息内容失败，使用原始消息")

            return {
                "html_generated": success,
                "html_path": str(html_path),
                "temp_generated_paths": all_generated_paths,  # 更新完整的路径列表
                "messages": messages  # 更新消息列表
            }
        else:
            print(f"[HTML] 网页生成失败")

            # 即使 HTML 生成失败，也保留之前的路径
            previous_paths = state.get("temp_generated_paths", [])

            return {
                "html_generated": False,
                "html_path": "",
                "temp_generated_paths": previous_paths  # 保留已有路径
            }

    return html_generation_node


# ============================================================================
# Workflow 构建和 CompiledSubAgent 创建
# ============================================================================

def create_photo_generation_agent(
    api_key: str,
    base_url: str,
    intent_model: str,
    title_desc_model: str,
    text_to_image_model: str,
    image_edit_model: str,
    image_base_url: str = None,
    max_workers: int = 5
) -> CompiledSubAgent:
    """创建图片生成网页智能体（CompiledSubAgent 格式）

    构建完整的图片生成+网页展示 workflow，包括：
    - 意图识别：分析用户文本描述，生成封面标题
    - 标题描述生成：为每张图片生成标题和详细描述
    - 条件路由：根据是否有参考图选择使用文生图或图编辑模型
    - 图片生成：并行调用相应模型生成图片
    - 输出存储：保存图片和元数据
    - HTML 生成：生成精美的网页展示（封面、图片网格、标题描述）

    Args:
        api_key: API 密钥
        base_url: 文本大模型 API 基础 URL
        intent_model: 用于意图识别的模型名称
        title_desc_model: 用于生成标题描述的模型名称
        text_to_image_model: 文生图模型名称
        image_edit_model: 图编辑模型名称（必需）
        image_base_url: 图像大模型 API 基础 URL（可选，默认使用base_url）
        max_workers: 最大并行线程数（默认5）

    Returns:
        CompiledSubAgent 实例，可直接挂载到 deepagents
    """

    # 如果未指定image_base_url，使用文本大模型的base_url
    if image_base_url is None:
        image_base_url = base_url

    # 创建 workflow
    workflow = StateGraph(PhotoGenAgentState)

    # 添加节点
    workflow.add_node("intent_recognition", create_intent_recognition_node(
        api_key=api_key,
        base_url=base_url,
        model=intent_model,
        temperature=0.3
    ))
    workflow.add_node("title_description", create_title_description_node(
        api_key=api_key,
        base_url=base_url,
        model=title_desc_model,
        temperature=0.7
    ))
    workflow.add_node("text_to_image_generation", create_text_to_image_generation_node(
        api_key=api_key,
        base_url=base_url,
        model=text_to_image_model,
        image_base_url=image_base_url,
        max_workers=max_workers
    ))
    workflow.add_node("image_edit_generation", create_image_edit_generation_node(
        api_key=api_key,
        base_url=base_url,
        model=image_edit_model,
        image_base_url=image_base_url,
        max_workers=max_workers
    ))
    workflow.add_node("output_storage", create_output_storage_node())
    workflow.add_node("html_generation", create_html_generation_node())

    # 创建条件路由函数
    generation_router = create_image_generation_router()

    # 设置边
    workflow.set_entry_point("intent_recognition")
    workflow.add_edge("intent_recognition", "title_description")

    # 标题描述 -> 条件路由（文生图 或 图编辑）
    workflow.add_conditional_edges(
        "title_description",
        generation_router,
        {
            "text_to_image_generation": "text_to_image_generation",
            "image_edit_generation": "image_edit_generation"
        }
    )

    # 文生图 -> 输出存储
    workflow.add_edge("text_to_image_generation", "output_storage")

    # 图编辑 -> 输出存储
    workflow.add_edge("image_edit_generation", "output_storage")

    # 输出存储 -> HTML 生成
    workflow.add_edge("output_storage", "html_generation")

    # HTML 生成 -> 结束
    workflow.add_edge("html_generation", END)

    # 编译 workflow
    photo_gen_graph = workflow.compile()

    # 包装为 CompiledSubAgent
    photo_gen_agent = CompiledSubAgent(
        name="photo-generator",
        description="""图片生成网页智能体 - 根据用户需求生成风格一致的图片，并自动创建精美的HTML网页展示页面。

这是一个完整的图片生成+网页展示解决方案，适合快速创建相册网页。

核心功能：
1. 智能图片生成：根据文字描述或参考图片生成风格统一的图片
2. 并行生成：支持快速批量生成图片（最多20张）
3. 自动网页生成：创建包含封面、标题、图片展示的精美HTML网页
4. 完整元数据：为每张图片生成标题、描述和风格说明

支持两种模式：
- 模式 A（参考图 + 文字）：上传参考图片并描述需求，智能体将基于参考图风格生成新图片并创建网页
- 模式 B（纯文字）：描述需要的图片，智能体将使用文生图模型生成多张风格统一的图片并创建网页

输入：
- 图片需求描述（主题、风格、数量）
- （可选）参考图片（base64格式）- 用于风格匹配
- （可选）图片数量（默认：10张，最多20张）

输出：
- 精美的HTML网页（包含封面、图片网格、标题和描述）
- 生成的图片文件（保存到磁盘）
- Markdown格式的总结报告
- 图片元数据（JSON格式）

网页特点：
- 响应式设计，支持各种设备
- 优雅的封面展示
- 图片网格布局
- 每张图片带有标题和描述
- 适合相册展示和分享

使用示例：
- "生成5张极简风格的产品照片" -> 生成产品图片并创建展示网页
- [上传参考图片] + "生成4张这种风格的婚纱照" -> 基于参考图风格生成婚纱照网页
- "创建3张展示四季变化的风景照片" -> 生成风景图片并创建四季主题网页""",
        runnable=photo_gen_graph
    )

    return photo_gen_agent


def create_photo_generation_agent_simple(
    api_key: str,
    base_url: str,
    intent_model: str,
    title_desc_model: str,
    text_to_image_model: str,
    image_edit_model: str,
    image_base_url: str = None,
    max_workers: int = 5
) -> dict:
    """创建简化的图片生成网页智能体（字典格式）

    如果不需要 CompiledSubAgent，可以使用此函数创建字典格式的 agent

    Args:
        api_key: API 密钥
        base_url: 文本大模型 API 基础 URL
        intent_model: 用于意图识别的模型名称
        title_desc_model: 用于生成标题描述的模型名称
        text_to_image_model: 文生图模型名称
        image_edit_model: 图编辑模型名称（必需）
        image_base_url: 图像大模型 API 基础 URL（可选，默认使用base_url）
        max_workers: 最大并行线程数（默认5）

    Returns:
        字典格式的 agent 配置
    """
    agent = create_photo_generation_agent(
        api_key=api_key,
        base_url=base_url,
        intent_model=intent_model,
        title_desc_model=title_desc_model,
        text_to_image_model=text_to_image_model,
        image_edit_model=image_edit_model,
        image_base_url=image_base_url,
        max_workers=max_workers
    )

    return {
        "name": "photo-generator",
        "description": "图片生成网页智能体 - 生成风格一致的图片并自动创建精美HTML网页展示。支持文生图和图片编辑两种模式，适合快速创建相册网页。",
        "runnable": agent.runnable
    }


# ============================================================================
# Agent 实例创建
# ============================================================================

import os
from dotenv import load_dotenv
load_dotenv()


def create_photo_gen_subagent(
    api_key: str = None,
    base_url: str = None,
    intent_model: str = None,
    title_desc_model: str = None,
    text_to_image_model: str = None,
    image_edit_model: str = None,
    image_base_url: str = None,
    max_workers: int = 5
) -> CompiledSubAgent:
    """创建图片生成网页 SubAgent（用于 deepagents 集成）

    这是一个便捷函数，从环境变量读取配置并创建图片生成网页智能体。

    该智能体能够：
    1. 根据用户需求生成风格统一的图片
    2. 自动创建包含图片的精美HTML网页展示页面
    3. 支持参考图风格匹配和纯文字描述两种模式
    4. 并行生成图片，提升效率

    Args:
        api_key: API 密钥（可选，默认从 OPENAI_API_KEY 读取）
        base_url: 文本大模型 API 基础 URL（可选，默认从 OPENAI_BASE_URL 读取）
        intent_model: 意图识别模型（可选，默认从 OPENAI_MODEL_NAME 读取）
        title_desc_model: 标题描述生成模型（可选，默认从 OPENAI_MODEL_NAME 读取）
        text_to_image_model: 文生图模型（可选，默认从 IMAGE_GEN_MODEL_NAME 读取）
        image_edit_model: 图编辑模型（可选，默认从 IMAGE_EDIT_MODEL_NAME 读取）
        image_base_url: 图像大模型 API 基础 URL（可选，默认从 IMAGE_BASE_URL 读取）
        max_workers: 最大并行线程数（可选，默认从 MAX_PARALLEL_IMAGES 读取）

    Returns:
        CompiledSubAgent 实例，可直接挂载到 deepagents
    """
    # 从环境变量读取默认配置
    if api_key is None:
        api_key = os.getenv("OPENAI_API_KEY")
        if not api_key:
            raise ValueError("未配置 OPENAI_API_KEY 环境变量")

    if base_url is None:
        base_url = os.getenv("OPENAI_BASE_URL")
        if not base_url:
            raise ValueError("未配置 OPENAI_BASE_URL 环境变量")

    if image_base_url is None:
        image_base_url = os.getenv("IMAGE_BASE_URL", base_url)

    if intent_model is None:
        intent_model = os.getenv("OPENAI_MODEL_NAME", "gpt-4o-mini")

    if title_desc_model is None:
        title_desc_model = os.getenv("OPENAI_MODEL_NAME", "gpt-4o-mini")

    if text_to_image_model is None:
        text_to_image_model = os.getenv("IMAGE_GEN_MODEL_NAME", "gpt-4o-mini")

    if image_edit_model is None:
        image_edit_model = os.getenv("IMAGE_EDIT_MODEL_NAME", "gpt-4o-mini")

    max_workers = int(os.getenv("MAX_PARALLEL_IMAGES", str(max_workers)))

    print(f"[PhotoGen SubAgent] 文本大模型 base_url: {base_url}")
    print(f"[PhotoGen SubAgent] 图像大模型 base_url: {image_base_url}")
    print(f"[PhotoGen SubAgent] 并行线程数: {max_workers}")

    return create_photo_generation_agent(
        api_key=api_key,
        base_url=base_url,
        intent_model=intent_model,
        title_desc_model=title_desc_model,
        text_to_image_model=text_to_image_model,
        image_edit_model=image_edit_model,
        image_base_url=image_base_url,
        max_workers=max_workers
    )


# 获取 API 配置（用于直接运行）
_api_key = os.getenv("OPENAI_API_KEY")
if not _api_key:
    raise ValueError("未配置 OPENAI_API_KEY 环境变量")

_base_url = os.getenv("OPENAI_BASE_URL")
if not _base_url:
    raise ValueError("未配置 OPENAI_BASE_URL 环境变量")

# 获取图像大模型的base_url，如果未配置则使用文本大模型的base_url
_image_base_url = os.getenv("IMAGE_BASE_URL", _base_url)
print(f"使用文本大模型 base_url: {_base_url}")
print(f"使用图像大模型 base_url: {_image_base_url}")

_intent_model = os.getenv("OPENAI_MODEL_NAME", "gpt-4o-mini")
_title_desc_model = os.getenv("OPENAI_MODEL_NAME", "gpt-4o-mini")
_text_to_image_model = os.getenv("IMAGE_GEN_MODEL_NAME", "gpt-4o-mini")
_image_edit_model = os.getenv("IMAGE_EDIT_MODEL_NAME", "gpt-4o-mini")

# 并行配置（可从环境变量读取）
_max_workers = int(os.getenv("MAX_PARALLEL_IMAGES", "20"))
print(f"使用 {_max_workers} 个线程进行图片生成")

# 直接创建编译后的 workflow（CompiledGraph，不是 CompiledSubAgent）
# LangGraph 需要的是 CompiledGraph，不是 CompiledSubAgent
workflow = StateGraph(PhotoGenAgentState)

workflow.add_node("intent_recognition", create_intent_recognition_node(
    api_key=_api_key,
    base_url=_base_url,
    model=_intent_model,
    temperature=0.3
))

workflow.add_node("title_description", create_title_description_node(
    api_key=_api_key,
    base_url=_base_url,
    model=_title_desc_model,
    temperature=0.7
))

workflow.add_node("text_to_image_generation", create_text_to_image_generation_node(
    api_key=_api_key,
    base_url=_base_url,
    model=_text_to_image_model,
    image_base_url=_image_base_url,
    max_workers=_max_workers
))

workflow.add_node("image_edit_generation", create_image_edit_generation_node(
    api_key=_api_key,
    base_url=_base_url,
    model=_image_edit_model,
    image_base_url=_image_base_url,
    max_workers=_max_workers
))

workflow.add_node("output_storage", create_output_storage_node())
workflow.add_node("html_generation", create_html_generation_node())

generation_router = create_image_generation_router()

workflow.set_entry_point("intent_recognition")
workflow.add_edge("intent_recognition", "title_description")
workflow.add_conditional_edges(
    "title_description",
    generation_router,
    {
        "text_to_image_generation": "text_to_image_generation",
        "image_edit_generation": "image_edit_generation"
    }
)
workflow.add_edge("text_to_image_generation", "output_storage")
workflow.add_edge("image_edit_generation", "output_storage")
workflow.add_edge("output_storage", "html_generation")
workflow.add_edge("html_generation", END)

# 编译为 LangGraph 可识别的 CompiledGraph
agent = workflow.compile()


# __all__ = ["agent", "create_photo_generation_agent", "create_photo_generation_agent_simple"]
if __name__ == "__main__":
    import time
    stime = time.time()
    #编写base64_from_image函数
    def base64_from_image(image_path):
        with open(image_path, "rb") as image_file:
            image_base64 = base64.b64encode(image_file.read()).decode('utf-8')
        return f"data:image/jpeg;base64,{image_base64}"  # 添加前缀
    #读取一张图片转成base64
    image_path = r"C:\Users\xuss\Desktop\img_test.jpg"
    image_base64 = base64_from_image(image_path)
    input = {"user_input":"以我的照片为基础，帮我生成2张背景不同的婚纱照，背景为世界各国的标志性建筑",
             "reference_images":[image_base64]}
    # input = {"user_input": "生成2张动物照片"}
    agent.invoke(input)
    endtime = time.time()
    print(f"运行时间：{endtime - stime}秒")