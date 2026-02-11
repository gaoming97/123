"use client";

import { useState, useRef, useCallback, useLayoutEffect, useEffect } from "react";
import Image from "next/image";
import { createPortal } from "react-dom";
import { motion, AnimatePresence } from "framer-motion";
import { useMessageContext } from "@/lib/message-context";
import { MarkdownText } from "@/components/assistant-ui/markdown-text";
import type { SubAgent } from "@/types/agent";

// 根据 index 生成稳定但不同的头像背景色
function avatarColor(index: number) {
    const hues = [200, 260, 320, 40, 160, 280];
    return `hsl(${hues[index % hues.length]}, 60%, 55%)`;
}

const TOOLTIP_WIDTH = 256;
const TOOLTIP_MARGIN = 8;

export function SubAgentView() {
    const { subAgents } = useMessageContext();
    const [selectedIndex, setSelectedIndex] = useState<number | null>(null);
    const [hoverIndex, setHoverIndex] = useState<number | null>(null);
    const [tooltipRect, setTooltipRect] = useState<{ left: number; bottom: number } | null>(null);
    const cardRefs = useRef<(HTMLDivElement | null)[]>([]);
    const selected = selectedIndex != null ? subAgents[selectedIndex] : null;

    const updateTooltipPosition = useCallback(() => {
        if (hoverIndex == null || !cardRefs.current[hoverIndex]) return;
        const rect = cardRefs.current[hoverIndex]!.getBoundingClientRect();
        setTooltipRect({
            left: rect.left + rect.width / 2 - TOOLTIP_WIDTH / 2,
            // 用 bottom 定位，使 tooltip 出现在卡片正上方，避免被 motion 的 transform 覆盖
            bottom: window.innerHeight - rect.top + TOOLTIP_MARGIN,
        });
    }, [hoverIndex]);

    useLayoutEffect(() => {
        if (hoverIndex == null) {
            setTooltipRect(null);
            return;
        }
        updateTooltipPosition();
    }, [hoverIndex, updateTooltipPosition]);

    useEffect(() => {
        if (hoverIndex == null) return;
        const scrollEl = cardRefs.current[hoverIndex]?.closest(".overflow-x-auto");
        const onScrollOrResize = () => updateTooltipPosition();
        window.addEventListener("resize", onScrollOrResize);
        scrollEl?.addEventListener("scroll", onScrollOrResize);
        return () => {
            window.removeEventListener("resize", onScrollOrResize);
            scrollEl?.removeEventListener("scroll", onScrollOrResize);
        };
    }, [hoverIndex, updateTooltipPosition]);

    return (
        <div className="w-full h-full flex flex-col rounded-lg p-2 bg-[url(/工作台背景.png)] bg-cover bg-top bg-transparent">
            {/* 顶部title */}
            <div className="w-full flex-none flex flex-row items-center justify-between p-4">
                <div className="font-[PingFang_SC] font-bold flex flex-row items-center gap-2 ">
                    <Image
                        className="transition-all duration-200"
                        width="25"
                        height="25"
                        src="/工作台icon.png"
                        alt="Send"
                    />
                    子智能体
                </div>
            </div>

            {/* 子智能体执行结果 */}
            <div className="flex-1 min-h-0 px-2 pb-2 overflow-auto">
                {selected ? (
                    <div className="h-full rounded-md border border-gray-300/30 bg-white/60 backdrop-blur-sm p-3 custom-scrollbar">
                        <MarkdownText className="text-sm prose prose-sm max-w-none">
                            {selected.result || "暂无结果"}
                        </MarkdownText>
                    </div>
                ) : (
                    <div className="h-full flex items-center justify-center rounded-md border border-dashed border-gray-300/50 bg-white/30 text-gray-400 text-sm">
                        点击下方子任务查看执行结果
                    </div>
                )}
            </div>

            {/* 子智能体列表：横向可滚动；tooltip 用 Portal 挂到 body 避免被 overflow 裁剪 */}
            <div className="flex-none px-2 pb-2">
                <div className="flex gap-2 overflow-x-auto overflow-y-hidden py-1 px-3">
                    {subAgents.map((agent: SubAgent, idx: number) => (
                        <div
                            key={agent.index}
                            ref={(el) => {
                                cardRefs.current[idx] = el;
                            }}
                            className="relative flex-shrink-0"
                            onMouseEnter={() => setHoverIndex(idx)}
                            onMouseLeave={() => setHoverIndex(null)}
                        >
                            <motion.button
                                type="button"
                                onClick={() => setSelectedIndex(idx)}
                                whileHover={{ scale: 1.02 }}
                                whileTap={{ scale: 0.98 }}
                                className={`
                                    flex-shrink-0 w-[140px] rounded-lg text-left
                                    border transition-colors duration-200 overflow-hidden cursor-pointer
                                    ${selectedIndex === idx
                                        ? "border-indigo-500 bg-indigo-100/80 shadow-sm"
                                        : "border-gray-200 bg-white/70 hover:border-gray-300 hover:bg-white/90"
                                    }
                                `}
                            >
                                {/* 上排：左上角 子智能体N，右上角 序号01 + 状态点 */}
                                <div className="flex items-center justify-between px-2.5 pt-2 pb-1">
                                    <img
                                        src={`/sub_agent_avatar/avatar-${(idx % 54) + 1}.jpg`}
                                        alt=""
                                        className="w-8 h-8 rounded-full object-cover"
                                    />
                                    <span className="flex items-center gap-1">
                                        <span className="text-xs font-mono text-gray-500">
                                            {String(agent.index + 1).padStart(2, "0")}
                                        </span>
                                    </span>
                                </div>
                                {/* 下排：sub_task 固定宽度省略 */}
                                <div
                                    className="px-2.5 pb-2 text-xs text-gray-800 truncate"
                                    title={agent.status === "running" ? "执行中" : "已完成"}
                                >
                                    {agent.status === "running" ? "执行中" : "已完成"}
                                </div>
                            </motion.button>
                        </div>
                    ))}
                </div>

                {/* Tooltip 通过 Portal 挂到 body，避免被 overflow-y-hidden 裁剪 */}
                {typeof document !== "undefined" &&
                    createPortal(
                        <AnimatePresence>
                            {hoverIndex != null && tooltipRect != null && subAgents[hoverIndex] && (
                                <motion.div
                                    initial={{ opacity: 0, y: 6 }}
                                    animate={{ opacity: 1, y: 0 }}
                                    exit={{ opacity: 0, y: 6 }}
                                    transition={{ duration: 0.15 }}
                                    className="fixed z-[100] pointer-events-none w-64"
                                    style={{
                                        left: tooltipRect.left,
                                        bottom: tooltipRect.bottom,
                                    }}
                                >
                                    <div className="rounded-lg border border-gray-200 bg-white/95 shadow-lg backdrop-blur-sm overflow-hidden">
                                        <div className="flex items-center gap-2 p-2.5 border-b border-gray-100">
                                            <img
                                                src={`/sub_agent_avatar/avatar-${(subAgents[hoverIndex].index % 54) + 1}.jpg`}
                                                alt=""
                                                className="w-8 h-8 rounded-full object-cover"
                                            />
                                            <span className="text-sm font-medium text-gray-800 flex-1 min-w-0 truncate">
                                                子智能体{subAgents[hoverIndex].index + 1}
                                            </span>
                                        </div>
                                        <div className="max-h-24 overflow-y-auto p-2.5 text-xs text-gray-600 custom-scrollbar">
                                            {subAgents[hoverIndex].description}
                                        </div>
                                    </div>
                                    <div
                                        className="absolute left-1/2 -translate-x-1/2 -bottom-1.5 w-3 h-3 rotate-45 border-r border-b border-gray-200 bg-white/95"
                                        style={{ boxShadow: "1px 1px 1px rgba(0,0,0,0.06)" }}
                                    />
                                </motion.div>
                            )}
                        </AnimatePresence>,
                        document.body
                    )}
            </div>
        </div>
    );
}
