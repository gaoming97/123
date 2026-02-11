#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
婚礼相册HTML生成脚本
支持动态数据生成HTML页面
"""

import os
import re
from typing import List, Dict, Any, Optional, Tuple
from pathlib import Path


def convert_path_to_url(image_path: str, server_ip: str = "172.32.147.61", server_port: int = 9999) -> str:
    """将本地图片路径转换为HTTP URL

    Args:
        image_path: 图片路径
        server_ip: 服务器IP地址
        server_port: 服务器端口

    Returns:
        HTTP URL
    """
    return f"http://{server_ip}:{server_port}/{image_path}"


def generate_timeline_html_from_images(
    images: List[Dict[str, Any]],
    use_relative_path: bool = True
) -> str:
    """从生成的图片列表生成时间线HTML

    Args:
        images: 图片信息列表，每项包含:
            - image_path: 图片路径
            - title: 标题
            - description: 描述
            - index: 序号
        use_relative_path: 是否使用相对路径（True）或绝对路径/URL（False）

    Returns:
        时间线HTML字符串
    """
    html_lines = []

    for img in images:
        # 获取图片信息
        image_path = img.get("image_path", "")
        title = img.get("title", f"Photo {img.get('index', '?')}")
        description = img.get("description", "")
        index = img.get("index", 1)

        # 生成章节编号（01, 02, 03...）
        chapter = f"{index:02d}"

        # 使用图片路径
        image_src = image_path

        # 从描述中提取位置信息（如果没有位置信息，使用标题）
        location = title

        # 将描述按句子分割，如果有多句则分别显示
        desc_parts = [d.strip() for d in description.split('。') if d.strip()]
        if len(desc_parts) >= 2:
            desc1 = desc_parts[0] + '。'
            desc2 = desc_parts[1] + '。'
        elif len(desc_parts) == 1:
            desc1 = desc_parts[0] + '。'
            desc2 = ""
        else:
            desc1 = description
            desc2 = ""

        html_lines.append(f'        <!-- Page {index} - {location} -->')
        html_lines.append(f'        <div class="timeline-item" id="page{index}">')
        html_lines.append('            <div class="timeline-dot"></div>')
        html_lines.append('            <div class="timeline-image-section">')
        html_lines.append('                <div class="timeline-image-wrapper">')
        html_lines.append(f'                    <img src="{image_src}" alt="{location}" class="timeline-image">')
        html_lines.append('                </div>')
        html_lines.append('            </div>')
        html_lines.append('            <div class="timeline-content">')
        html_lines.append(f'                <span class="chapter-label">Chapter {chapter}</span>')
        html_lines.append(f'                <h2 class="timeline-location">{location}</h2>')
        html_lines.append('                <div class="timeline-description">')
        html_lines.append(f'                    <p>{desc1}</p>')
        if desc2:
            html_lines.append(f'                    <p>{desc2}</p>')
        html_lines.append('                </div>')
        html_lines.append('            </div>')
        html_lines.append('        </div>')
        html_lines.append('')

    return '\n'.join(html_lines)


def generate_timeline_html():
    """生成时间线HTML（兼容旧版，使用硬编码数据）"""
    # 这个函数保留用于向后兼容，但实际使用时应该用 generate_timeline_html_from_images
    return generate_timeline_html_from_images([], use_relative_path=True)


def generate_html_from_template(
    cover_image_path: Optional[str] = None,
    cover_subtitle: str = "Our Journey",
    cover_title: str = "Photo Collection",
    cover_date: str = "2026",
    images: Optional[List[Dict[str, Any]]] = None,
    template_path: str = "template.html",
    use_relative_path: bool = True
) -> Optional[str]:
    """从模板文件生成HTML（支持动态数据）

    Args:
        cover_image_path: 封面图片路径（可选）
        cover_subtitle: 封面副标题
        cover_title: 封面标题
        cover_date: 封面日期
        images: 图片信息列表
        template_path: 模板文件路径
        use_relative_path: 是否使用相对路径

    Returns:
        生成的HTML内容，失败返回None
    """
    # 读取模板文件
    if not os.path.exists(template_path):
        print(f"[错误] 找不到模板文件: {template_path}")
        return None

    with open(template_path, 'r', encoding='utf-8') as f:
        template = f.read()

    # 生成时间线HTML
    if images:
        timeline_html = generate_timeline_html_from_images(images, use_relative_path)
    else:
        timeline_html = ""

    # 替换封面图片占位符 {COVER_IMAGE}
    if '{COVER_IMAGE}' in template:
        if cover_image_path:
            cover_image_url = cover_image_path if use_relative_path else convert_path_to_url(cover_image_path)
        else:
            # 使用第一张图片作为封面
            cover_image_url = images[0].get("image_path", "") if images else ""
        template = template.replace('{COVER_IMAGE}', cover_image_url)

    # 替换封面文字占位符
    template = template.replace('{cover_subtitle}', cover_subtitle)
    template = template.replace('{cover_title}', cover_title)
    template = template.replace('{cover_date}', cover_date)

    # 替换时间线占位符 {generate_timeline_html()}
    if '{generate_timeline_html()}' in template:
        template = template.replace('{generate_timeline_html()}', timeline_html)
    else:
        # 如果没有占位符，使用正则替换
        pattern = r'(<div class="timeline-container">\s*<div class="timeline-line"></div>\s*\n)(.*?)(\s*</div>\s*</div>)'
        template = re.sub(pattern, lambda m: m.group(1) + timeline_html + m.group(3), template, flags=re.DOTALL)

    return template


def generate_html_from_images(
    images: List[Dict[str, Any]],
    output_path: str,
    template_path: str = "template.html",
    cover_info: Optional[Dict[str, str]] = None
) -> bool:
    """从生成的图片列表生成HTML文件

    Args:
        images: 图片信息列表
        output_path: 输出HTML文件路径
        template_path: 模板文件路径
        cover_info: 封面信息字典，包含:
            - subtitle: 副标题
            - title: 标题
            - date: 日期
            - image_path: 封面图片路径（可选）

    Returns:
        是否成功生成
    """
    # 默认封面信息
    default_cover = {
        "subtitle": "Our Journey",
        "title": "Photo Collection",
        "date": "2026",
        "image_path": None
    }
    if cover_info:
        default_cover.update(cover_info)

    # 获取HTML文件的目录，用于计算相对路径
    html_file_path = Path(output_path)
    html_dir = html_file_path.parent

    # 转换图片路径为相对路径
    images_with_relative_path = []
    for img in images:
        img_copy = img.copy()
        original_path = img.get("image_path", "")

        if original_path:
            try:
                # 转换为相对于HTML文件的路径
                img_abs_path = Path(original_path).resolve()
                relative_path = os.path.relpath(img_abs_path, html_dir)
                # 使用POSIX路径格式（正斜杠）
                img_copy["image_path"] = relative_path.replace("\\", "/")
            except (ValueError, OSError):
                # 如果无法计算相对路径，使用文件名
                img_copy["image_path"] = Path(original_path).name
        else:
            img_copy["image_path"] = ""

        images_with_relative_path.append(img_copy)

    # 处理封面图片路径
    cover_image_path = default_cover["image_path"]
    if cover_image_path:
        try:
            cover_abs_path = Path(cover_image_path).resolve()
            cover_relative_path = os.path.relpath(cover_abs_path, html_dir)
            default_cover["image_path"] = cover_relative_path.replace("\\", "/")
        except (ValueError, OSError):
            default_cover["image_path"] = Path(cover_image_path).name

    # 生成HTML
    html_content = generate_html_from_template(
        cover_image_path=default_cover["image_path"],
        cover_subtitle=default_cover["subtitle"],
        cover_title=default_cover["title"],
        cover_date=default_cover["date"],
        images=images_with_relative_path,
        template_path=template_path,
        use_relative_path=True
    )

    if html_content is None:
        return False

    # 确保输出目录存在
    Path(output_path).parent.mkdir(parents=True, exist_ok=True)

    # 写入文件
    with open(output_path, 'w', encoding='utf-8') as f:
        f.write(html_content)

    print(f"[OK] 已生成HTML: {output_path}")
    return True


def main():
    """主函数（兼容旧版）"""
    print("开始生成婚礼相册HTML...")

    # 生成HTML
    html_content = generate_html_from_template()

    if html_content is None:
        return

    # 输出文件
    output_file = "wedding_timeline_generated.html"
    with open(output_file, 'w', encoding='utf-8') as f:
        f.write(html_content)

    print(f"[OK] 已生成: {output_file}")
    # print(f"[信息] 访问: http://{SERVER_IP}:{SERVER_PORT}/{output_file}")
    # print(f"[提示] 确保HTTP服务器运行: python http_server.py")


if __name__ == "__main__":
    main()
