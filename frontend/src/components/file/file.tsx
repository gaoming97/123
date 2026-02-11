"use client";

import Image from "next/image";
import { useEffect, useState, useCallback } from "react";
import { motion, AnimatePresence } from "framer-motion";
import { Folder, FileText, ChevronLeft, Loader2, X, Maximize2, Minimize2, RefreshCw } from "lucide-react";
import { formatFileSizeAuto } from "@/utils/file";
import { formatDate } from "@/utils/date";
import { pageVariants, listItemVariants, containerVariants } from "@/lib/animations/variants";

interface FileListItem {
    name: string;
    path: string;
    isDirectory: boolean;
    size?: number;
    mtime?: string;
}

const HTML_EXT = ["html", "htm"];
const IMAGE_EXT = ["png", "jpg", "jpeg", "gif", "svg", "webp", "ico"];
const TEXT_EXT = ["txt", "md", "json", "csv", "xml", "log", "js", "ts", "css", "py", "tsx", "jsx"];

function getFileExt(path: string): string {
    return path.split(".").pop()?.toLowerCase() || "";
}

function isHtml(path: string): boolean {
    return HTML_EXT.includes(getFileExt(path));
}

function isImage(path: string): boolean {
    return IMAGE_EXT.includes(getFileExt(path));
}

function isText(path: string): boolean {
    return TEXT_EXT.includes(getFileExt(path));
}

function isPdf(path: string): boolean {
    return getFileExt(path) === "pdf";
}

export function FileView({ threadId }: { threadId: string }) {
    const [items, setItems] = useState<FileListItem[]>([]);
    const [currentPath, setCurrentPath] = useState("");
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState<string | null>(null);
    const [previewFile, setPreviewFile] = useState<FileListItem | null>(null);
    const [textContent, setTextContent] = useState<string | null>(null);
    const [previewFullscreen, setPreviewFullscreen] = useState(false);

    const fetchList = useCallback(async (isInitial = false) => {
        if (!threadId) return;
        if (isInitial) setLoading(true);
        setError(null);
        try {
            const url = `/api/file/list?threadId=${encodeURIComponent(threadId)}&path=${encodeURIComponent(currentPath)}`;
            const res = await fetch(url);
            const data = await res.json();
            if (!res.ok) {
                if (res.status === 404) {
                    setItems([]);
                } else {
                    setError(data.error || "获取列表失败");
                    setItems([]);
                }
                return;
            }
            setItems(data.data?.items || []);
        } catch (e: any) {
            setError(e?.message || "网络错误");
            setItems([]);
        } finally {
            if (isInitial) setLoading(false);
        }
    }, [threadId, currentPath]);

    useEffect(() => {
        fetchList(true);
        const timer = setInterval(() => fetchList(false), 5000);
        return () => clearInterval(timer);
    }, [fetchList]);

    const goBack = () => {
        const parts = currentPath.replace(/\/$/, "").split("/").filter(Boolean);
        parts.pop();
        setCurrentPath(parts.join("/"));
        setPreviewFile(null);
    };

    const handleFolderClick = (item: FileListItem) => {
        const nextPath = currentPath ? `${currentPath}/${item.name}` : item.name;
        setCurrentPath(nextPath);
        setPreviewFile(null);
    };

    const handleFileClick = async (item: FileListItem) => {
        setPreviewFullscreen(false);
        setPreviewFile(item);
        if (isText(item.path)) {
            setTextContent(null);
            try {
                const url = `/api/file/preview-proxy/${encodeURIComponent(threadId)}/${encodeURIComponent(item.path)}`;
                const res = await fetch(url);
                if (res.ok) {
                    const text = await res.text();
                    setTextContent(text);
                } else {
                    setTextContent("无法加载内容");
                }
            } catch {
                setTextContent("加载失败");
            }
        } else {
            setTextContent(null);
        }
    };

    const getPreviewUrl = (path: string) => {
        return `/api/file/preview-proxy/${encodeURIComponent(threadId)}/${path.split("/").map(encodeURIComponent).join("/")}`;
    };

    return (
        <div className="w-full h-full flex flex-col rounded-lg p-2 bg-[url(/工作台背景.png)] bg-cover bg-top bg-transparent">
            {/* 顶部：文件标题（左）+ 返回上一级 + 刷新（右） */}
            <div className="w-full flex-none flex flex-row items-center justify-between gap-2 p-4">
                <div className="font-[PingFang_SC] font-bold flex flex-row items-center gap-2 min-w-0">
                    <Image
                        className="transition-all duration-200 flex-shrink-0"
                        width="25"
                        height="25"
                        src="/工作台icon.png"
                        alt="Send"
                    />
                    <span className="truncate">文件</span>
                </div>
                <div className="flex flex-row items-center gap-1 flex-shrink-0">
                    <AnimatePresence mode="wait">
                        {currentPath && (
                            <motion.button
                                key="back-nav"
                                initial={{ opacity: 0 }}
                                animate={{ opacity: 1 }}
                                exit={{ opacity: 0 }}
                                transition={{ duration: 0.2 }}
                                onClick={goBack}
                                className="flex items-center gap-1.5 text-sm text-muted-foreground hover:text-foreground transition-colors cursor-pointer px-2 py-1.5 rounded hover:bg-white/30 dark:hover:bg-white/10"
                            >
                                <ChevronLeft className="w-4 h-4" />
                                <span className="whitespace-nowrap">返回上一级</span>
                            </motion.button>
                        )}
                    </AnimatePresence>
                    <button
                        onClick={() => fetchList(true)}
                        disabled={loading}
                        className="p-1.5 rounded hover:bg-white/30 dark:hover:bg-white/10 transition-colors cursor-pointer disabled:opacity-50"
                        title="刷新"
                    >
                        <RefreshCw className={`w-4 h-4 ${loading ? "animate-spin" : ""}`} />
                    </button>
                </div>
            </div>

            {/* 文件列表 */}
            <div className="w-full flex-1 flex flex-col min-h-0 overflow-hidden relative">
                <div className="flex-1 overflow-y-auto p-4 space-y-1 min-h-0">
                    <AnimatePresence mode="wait">
                        {loading && (
                            <motion.div
                                key={`loading-${currentPath}`}
                                variants={pageVariants}
                                initial="initial"
                                animate="animate"
                                exit="exit"
                                transition={{ duration: 0.2 }}
                                className="flex items-center justify-center py-8 gap-2 text-muted-foreground"
                            >
                                <Loader2 className="w-5 h-5 animate-spin" />
                                <span>加载中...</span>
                            </motion.div>
                        )}
                        {!loading && error && (
                            <motion.div
                                key={`error-${currentPath}`}
                                variants={pageVariants}
                                initial="initial"
                                animate="animate"
                                exit="exit"
                                transition={{ duration: 0.2 }}
                                className="text-sm text-destructive py-4"
                            >
                                {error}
                            </motion.div>
                        )}
                        {!loading && !error && items.length === 0 && (
                            <motion.div
                                key={`empty-${currentPath}`}
                                variants={pageVariants}
                                initial="initial"
                                animate="animate"
                                exit="exit"
                                transition={{ duration: 0.2 }}
                                className="text-sm text-muted-foreground py-8 text-center"
                            >
                                该目录为空
                            </motion.div>
                        )}
                        {!loading && !error && items.length > 0 && (
                            <motion.div
                                key={`list-${currentPath}`}
                                variants={containerVariants}
                                initial="hidden"
                                animate="visible"
                                exit="hidden"
                                transition={{ duration: 0.2 }}
                                className="space-y-1"
                            >
                                {items.map((item, index) => (
                                    <motion.button
                                        key={item.path}
                                        variants={listItemVariants}
                                        onClick={() =>
                                            item.isDirectory
                                                ? handleFolderClick(item)
                                                : handleFileClick(item)
                                        }
                                        className="w-full flex items-start gap-3 px-3 py-2 rounded-lg hover:bg-white/30 dark:hover:bg-white/10 transition-colors text-left cursor-pointer"
                                    >
                                        {item.isDirectory ? (
                                            <Folder className="w-5 h-5 text-amber-500 flex-shrink-0 self-center" />
                                        ) : (
                                            <FileText className="w-5 h-5 text-blue-500 flex-shrink-0 self-center" />
                                        )}
                                        <div className="flex-1 min-w-0 flex flex-col gap-0.5">
                                            <span className="truncate font-medium">{item.name}</span>
                                            {!item.isDirectory && item.mtime && (
                                                <span className="text-xs text-muted-foreground">
                                                    {formatDate(item.mtime, "YYYY-MM-DD HH:mm:ss")}
                                                </span>
                                            )}
                                        </div>
                                        {!item.isDirectory && item.size != null && (
                                            <span className="text-xs text-muted-foreground flex-shrink-0 self-center">
                                                {formatFileSizeAuto(item.size)}
                                            </span>
                                        )}
                                    </motion.button>
                                ))}
                            </motion.div>
                        )}
                    </AnimatePresence>
                </div>

                {/* 文件预览区域 */}
                <AnimatePresence>
                    {previewFile && !previewFile.isDirectory && (
                        <motion.div
                            key={previewFile.path}
                            initial={{ opacity: 0, y: 24 }}
                            animate={{ opacity: 1, y: 0 }}
                            exit={{ opacity: 0, y: 24 }}
                            transition={{ duration: 0.3, ease: "easeInOut" }}
                            className={`border-t border-border/50 bg-background/80 rounded-t-lg flex flex-col ${previewFullscreen
                                ? "absolute inset-0 z-10 rounded-lg bg-white border"
                                : "flex-none max-h-[50%] min-h-[120px]"
                                }`}
                        >
                            <div className="flex items-center justify-between px-3 py-2 border-b border-border/50 flex-shrink-0">
                                <span className="text-sm font-medium truncate">
                                    {previewFile.name}
                                </span>
                                <div className="flex items-center gap-1">
                                    <button
                                        onClick={() => setPreviewFullscreen((v) => !v)}
                                        className="p-1 rounded hover:bg-muted cursor-pointer"
                                        title={previewFullscreen ? "退出全屏" : "全屏"}
                                    >
                                        {previewFullscreen ? (
                                            <Minimize2 className="w-4 h-4" />
                                        ) : (
                                            <Maximize2 className="w-4 h-4" />
                                        )}
                                    </button>
                                    <button
                                        onClick={() => {
                                            setPreviewFile(null);
                                            setTextContent(null);
                                            setPreviewFullscreen(false);
                                        }}
                                        className="p-1 rounded hover:bg-muted cursor-pointer"
                                    >
                                        <X className="w-4 h-4" />
                                    </button>
                                </div>
                            </div>
                            <div className="flex-1 overflow-auto p-2 min-h-0">
                                {isHtml(previewFile.path) && (
                                    <iframe
                                        src={getPreviewUrl(previewFile.path)}
                                        title={previewFile.name}
                                        className="w-full h-full min-h-[200px] border-0 rounded"
                                        sandbox="allow-scripts allow-same-origin"
                                    />
                                )}
                                {isImage(previewFile.path) && (
                                    <img
                                        src={getPreviewUrl(previewFile.path)}
                                        alt={previewFile.name}
                                        className="max-w-full max-h-full object-contain"
                                    />
                                )}
                                {isPdf(previewFile.path) && (
                                    <iframe
                                        src={getPreviewUrl(previewFile.path)}
                                        title={previewFile.name}
                                        className="w-full h-full min-h-[300px] border-0 rounded"
                                    />
                                )}
                                {isText(previewFile.path) && (
                                    <pre className="text-xs p-3 overflow-auto whitespace-pre-wrap break-words font-mono bg-muted/50 rounded">
                                        {textContent ?? "加载中..."}
                                    </pre>
                                )}
                                {!isHtml(previewFile.path) &&
                                    !isImage(previewFile.path) &&
                                    !isPdf(previewFile.path) &&
                                    !isText(previewFile.path) && (
                                        <div className="flex flex-col items-center justify-center py-8 text-muted-foreground text-sm gap-2">
                                            <FileText className="w-12 h-12" />
                                            <span>此文件类型暂不支持预览</span>
                                            <a
                                                href={getPreviewUrl(previewFile.path)}
                                                download={previewFile.name}
                                                className="text-primary hover:underline"
                                            >
                                                下载文件
                                            </a>
                                        </div>
                                    )}
                            </div>
                        </motion.div>
                    )}
                </AnimatePresence>
            </div>
        </div>
    );
}
