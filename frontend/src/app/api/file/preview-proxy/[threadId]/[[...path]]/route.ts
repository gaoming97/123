"use server";
/**
 * 文件预览代理
 * 根据 threadId 和相对路径，从 FILE_SAVE_DIRECTORY/threadId/ 读取文件并返回
 * 用于 HTML 的 iframe 预览：iframe 内的 a、link、script 等相对路径会解析为同源 URL，
 * 例如 /api/file/preview-proxy/threadId/folder/script.js 即可正确加载
 *
 * 示例: /api/file/preview-proxy/thread-123/foo/index.html
 * HTML 内 <script src="script.js"> 会请求 /api/file/preview-proxy/thread-123/foo/script.js
 */

import { NextRequest, NextResponse } from 'next/server';
import { promises as fs } from 'fs';
import { join, resolve } from 'path';

const SAVE_DIRECTORY = process.env.FILE_SAVE_DIRECTORY || '/shared';

const FORBIDDEN_PATH_PATTERNS = [
    /\.\./,
    /\/\.\.\//,
    /^\/etc\//,
    /^\/proc\//,
    /^\/sys\//,
    /^\/dev\//,
];

function validatePath(path: string): { isValid: boolean; error?: string } {
    if (!path || path.length === 0) {
        return { isValid: false, error: '路径不能为空' };
    }
    if (path.length > 500) {
        return { isValid: false, error: '路径超出限制' };
    }
    const hasForbidden = FORBIDDEN_PATH_PATTERNS.some((p) => p.test(path));
    if (hasForbidden) {
        return { isValid: false, error: '路径包含禁止访问的目录' };
    }
    return { isValid: true };
}

function getContentType(filePath: string): string {
    const ext = filePath.split('.').pop()?.toLowerCase() || '';
    const mimeTypes: Record<string, string> = {
        html: 'text/html; charset=utf-8',
        htm: 'text/html; charset=utf-8',
        css: 'text/css; charset=utf-8',
        js: 'application/javascript; charset=utf-8',
        mjs: 'application/javascript; charset=utf-8',
        json: 'application/json; charset=utf-8',
        png: 'image/png',
        jpg: 'image/jpeg',
        jpeg: 'image/jpeg',
        gif: 'image/gif',
        svg: 'image/svg+xml',
        ico: 'image/x-icon',
        webp: 'image/webp',
        woff: 'font/woff',
        woff2: 'font/woff2',
        ttf: 'font/ttf',
        txt: 'text/plain; charset=utf-8',
        md: 'text/markdown; charset=utf-8',
    };
    return mimeTypes[ext] || 'application/octet-stream';
}

export async function GET(
    req: NextRequest,
    { params }: { params: Promise<{ threadId: string; path?: string[] }> }
) {
    try {
        const { threadId, path: pathSegments } = await params;
        const relativePath = pathSegments?.filter(Boolean).join('/') || 'index.html';

        if (!threadId?.trim()) {
            return NextResponse.json({ error: 'threadId 不能为空' }, { status: 400 });
        }

        const validation = validatePath(relativePath);
        if (!validation.isValid) {
            return NextResponse.json({ error: validation.error }, { status: 400 });
        }

        const fullPath = join(SAVE_DIRECTORY, threadId, relativePath);
        const resolvedPath = resolve(fullPath);
        const basePath = resolve(join(SAVE_DIRECTORY, threadId));

        if (!resolvedPath.startsWith(basePath)) {
            return NextResponse.json({ error: '路径越界' }, { status: 400 });
        }

        const stat = await fs.stat(resolvedPath);
        if (stat.isDirectory()) {
            const indexPath = join(resolvedPath, 'index.html');
            try {
                await fs.access(indexPath);
            } catch {
                return NextResponse.json({ error: '目录不可直接预览' }, { status: 400 });
            }
            const content = await fs.readFile(indexPath);
            return new NextResponse(content, {
                status: 200,
                headers: {
                    'Content-Type': 'text/html; charset=utf-8',
                    'Cache-Control': 'no-store',
                },
            });
        }

        const content = await fs.readFile(resolvedPath);
        const contentType = getContentType(relativePath);

        return new NextResponse(content, {
            status: 200,
            headers: {
                'Content-Type': contentType,
                'Cache-Control': 'no-store',
            },
        });
    } catch (error: any) {
        if (error.code === 'ENOENT') {
            return NextResponse.json({ error: '文件不存在' }, { status: 404 });
        }
        console.error('[file/preview-proxy] 错误:', error);
        return NextResponse.json(
            { error: error?.message || '代理请求失败' },
            { status: 500 }
        );
    }
}
