"use server";
/**
 * 文件列表接口
 * 根据 threadId 拼接 FILE_SAVE_DIRECTORY，获取指定路径下的所有文件和文件夹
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
    if (path.length > 500) {
        return { isValid: false, error: '路径超出限制' };
    }
    const hasForbidden = FORBIDDEN_PATH_PATTERNS.some((p) => p.test(path));
    if (hasForbidden) {
        return { isValid: false, error: '路径包含禁止访问的目录' };
    }
    return { isValid: true };
}

export interface FileListItem {
    name: string;
    path: string; // 相对于 threadId 根目录的路径，用于后续请求
    isDirectory: boolean;
    size?: number;
    mtime?: string; // 最后修改时间 ISO 字符串
}

export async function GET(req: NextRequest) {
    try {
        const threadId = req.nextUrl.searchParams.get('threadId') || '';
        const relativePath = decodeURIComponent(
            req.nextUrl.searchParams.get('path') || ''
        ).replace(/^\/+/, '');

        if (!threadId.trim()) {
            return NextResponse.json(
                { error: 'threadId 不能为空' },
                { status: 400 }
            );
        }

        const pathValidation = validatePath(relativePath);
        if (!pathValidation.isValid) {
            return NextResponse.json(
                { error: pathValidation.error },
                { status: 400 }
            );
        }

        const fullPath = join(SAVE_DIRECTORY, threadId, relativePath);
        const resolvedPath = resolve(fullPath);

        // 确保解析后的路径仍在 SAVE_DIRECTORY/threadId 之下，防止目录遍历
        const basePath = resolve(join(SAVE_DIRECTORY, threadId));
        if (!resolvedPath.startsWith(basePath)) {
            return NextResponse.json(
                { error: '路径越界' },
                { status: 400 }
            );
        }

        const stat = await fs.stat(resolvedPath);
        if (!stat.isDirectory()) {
            return NextResponse.json(
                { error: '指定路径不是目录' },
                { status: 400 }
            );
        }

        const entries = await fs.readdir(resolvedPath, { withFileTypes: true });
        const items: FileListItem[] = [];

        for (const entry of entries) {
            const itemPath = relativePath
                ? join(relativePath, entry.name)
                : entry.name;
            const itemFullPath = join(resolvedPath, entry.name);

            const stat = await fs.stat(itemFullPath);
            if (entry.isDirectory()) {
                items.push({
                    name: entry.name,
                    path: itemPath.replace(/\\/g, '/'),
                    isDirectory: true,
                    mtime: stat.mtime.toISOString(),
                });
            } else {
                items.push({
                    name: entry.name,
                    path: itemPath.replace(/\\/g, '/'),
                    isDirectory: false,
                    size: stat.size,
                    mtime: stat.mtime.toISOString(),
                });
            }
        }

        // 文件夹在前，文件在后；同类型按名称排序
        items.sort((a, b) => {
            if (a.isDirectory !== b.isDirectory) {
                return a.isDirectory ? -1 : 1;
            }
            return a.name.localeCompare(b.name, undefined, { numeric: true });
        });

        return NextResponse.json({
            success: true,
            data: {
                items,
                currentPath: relativePath,
            },
        });
    } catch (error: any) {
        if (error.code === 'ENOENT') {
            return NextResponse.json(
                { error: '目录不存在' },
                { status: 404 }
            );
        }
        console.error('[file/list] 错误:', error);
        return NextResponse.json(
            { error: error?.message || '获取文件列表失败' },
            { status: 500 }
        );
    }
}
