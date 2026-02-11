"use client";

import Image from 'next/image'
import { useAgentContext } from "@/lib/agent-context";
import { useState, useMemo } from "react";
import { motion, AnimatePresence } from "framer-motion";
// import { planTodosSample } from "./plan-todos-sample";

const slideVariants = {
    enter: (direction: number) => ({
        x: direction === 0 ? 0 : direction > 0 ? 48 : -48,
        opacity: direction === 0 ? 1 : 0,
    }),
    center: {
        x: 0,
        opacity: 1,
    },
    exit: (direction: number) => ({
        x: direction === 0 ? 0 : direction > 0 ? -48 : 48,
        opacity: direction === 0 ? 1 : 0,
    }),
};

export function PlanView() {
    const { agentState } = useAgentContext();
    const [currentGroupIndex, setCurrentGroupIndex] = useState(0);
    const [direction, setDirection] = useState(0);

    type TodoItem = { content: string; status: "in_progress" | "pending" | "completed" };
    // agentState.todos 为多组：每组是一个 todo 数组。兼容旧版扁平数组（视为单组）
    const todoGroups = useMemo((): TodoItem[][] => {
        const raw = agentState.todos ?? [];
        if (raw.length === 0) return [];
        const first = raw[0];
        if (Array.isArray(first)) return raw as TodoItem[][];
        return [raw as unknown as TodoItem[]];
    }, [agentState.todos]);

    const currentTodos = useMemo(() => {
        if (todoGroups.length === 0) return [];
        const idx = Math.min(currentGroupIndex, todoGroups.length - 1);
        const group = todoGroups[idx];
        return Array.isArray(group) ? group : [];
    }, [todoGroups, currentGroupIndex]);

    const hasMultipleGroups = todoGroups.length > 1;
    const canPrev = hasMultipleGroups && currentGroupIndex > 0;
    const canNext = hasMultipleGroups && currentGroupIndex < todoGroups.length - 1;

    // const loadSample = () => {
    //     setAgentState((prev) => ({ ...prev, todos: planTodosSample }));
    // };

    if (todoGroups.length === 0) {
        return (
            <div className="w-full h-full flex flex-col rounded-lg p-2 bg-[url(/工作台背景.png)] bg-cover bg-top bg-transparent">
                <div className="w-full flex-none flex flex-row items-center justify-between p-4">
                    <div className="font-[PingFang_SC] font-bold flex flex-row items-center gap-2 ">
                        <Image width="25" height="25" src="/工作台icon.png" alt="Send" />
                        规划
                    </div>
                </div>
                {/* <div className="flex-1 flex flex-col items-center justify-center gap-4 p-4">
                    <p className="font-[PingFang_SC] text-sm text-gray-500">暂无规划</p>
                    <button
                        type="button"
                        onClick={loadSample}
                        className="font-[PingFang_SC] text-sm px-4 py-2 rounded-lg bg-white/30 hover:bg-white/40 transition-colors"
                    >
                        加载示例数据
                    </button>
                </div> */}
            </div>
        );
    }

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
                    规划
                </div>
            </div>

            {/* 规划步骤：只展示当前组的 todo，切换时滑动过渡 */}
            <div className="w-full flex-1 min-h-0 overflow-hidden flex flex-col">
                <div className="flex-1 overflow-y-auto p-4 overflow-x-hidden">
                    <AnimatePresence mode="wait" custom={direction} initial={false}>
                        <motion.div
                            key={currentGroupIndex}
                            custom={direction}
                            variants={slideVariants}
                            initial="enter"
                            animate="center"
                            exit="exit"
                            transition={{ duration: 0.25, ease: [0.32, 0.72, 0, 1] }}
                            className="flex flex-col items-start gap-3"
                        >
                            {currentTodos.map((todo, index) => {
                                const isCompleted = todo.status === "completed";
                                const isCurrent = todo.status === "in_progress";
                                return (
                                    <div
                                        key={index}
                                        className="w-full relative group"
                                    >

                                        {/* 卡片内容 */}
                                        <div className={`relative flex flex-row items-center gap-4 p-4 rounded-lg bg-[url(/工作台卡片.png)] bg-cover bg-center backdrop-blur-sm border shadow-sm transition-all duration-300 ${isCurrent
                                            ? 'border-[#5991FF]/60 shadow-lg shadow-[#5991FF]/20 scale-[1.02] ring-2 ring-[#5991FF]/30'
                                            : isCompleted
                                                ? 'border-green-400/40 shadow-md hover:shadow-lg hover:border-green-400/50 hover:scale-[1.01] opacity-90'
                                                : 'border-white/20 hover:shadow-md hover:border-white/30 hover:scale-[1.01] opacity-70'
                                            }`}>
                                            {/* 序号圆圈 */}
                                            <div className={`flex-shrink-0 w-10 h-10 rounded-full flex items-center justify-center text-white font-bold text-sm font-[PingFang_SC] shadow-md z-10 transition-all duration-300 ${isCurrent
                                                ? 'bg-gradient-to-br from-[#5991FF] via-[#73AAFF] to-[#AFD4FF] animate-pulse'
                                                : isCompleted
                                                    ? 'bg-gradient-to-br from-[#10B981] via-[#34D399] to-[#6EE7B7]'
                                                    : 'bg-gradient-to-br from-[#9CA3AF] via-[#D1D5DB] to-[#E5E7EB]'
                                                }`}>
                                                {isCompleted ? (
                                                    <svg className="w-5 h-5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                                                        <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={3} d="M5 13l4 4L19 7" />
                                                    </svg>
                                                ) : (
                                                    <span>{index + 1}</span>
                                                )}
                                            </div>

                                            {/* 内容区域 */}
                                            <div className="flex-1 flex flex-col gap-2 min-w-0">
                                                <div className={`font-[PingFang_SC] font-normal text-sm flex items-center gap-2 ${isCurrent
                                                    ? 'text-gray-900'
                                                    : isCompleted
                                                        ? 'text-gray-700'
                                                        : 'text-gray-500'
                                                    }`}>
                                                    <span className="">{todo.content}</span>
                                                    {isCurrent && (
                                                        <span className="flex-none ml-auto flex items-center gap-1 text-xs text-[#5991FF] font-normal">
                                                            <span className="w-2 h-2 rounded-full bg-[#5991FF] animate-pulse"></span>
                                                            执行中
                                                        </span>
                                                    )}
                                                </div>
                                            </div>
                                        </div>
                                    </div>
                                );
                            })}
                        </motion.div>
                    </AnimatePresence>
                </div>
            </div>

            {/* 多组时显示前后切换按钮 */}
            {hasMultipleGroups && (
                <div className="w-full flex-none flex flex-row items-center justify-center gap-4 py-3 px-4 border-t border-white/20">
                    <button
                        type="button"
                        onClick={() => {
                            setDirection(-1);
                            setCurrentGroupIndex((i) => Math.max(0, i - 1));
                        }}
                        disabled={!canPrev}
                        className="font-[PingFang_SC] text-sm px-4 py-2 rounded-lg bg-white/20 hover:bg-white/30 disabled:opacity-40 disabled:cursor-not-allowed transition-colors cursor-pointer"
                    >
                        上一组
                    </button>
                    <span className="font-[PingFang_SC] text-sm text-gray-600">
                        {currentGroupIndex + 1} / {todoGroups.length}
                    </span>
                    <button
                        type="button"
                        onClick={() => {
                            setDirection(1);
                            setCurrentGroupIndex((i) => Math.min(todoGroups.length - 1, i + 1));
                        }}
                        disabled={!canNext}
                        className="font-[PingFang_SC] text-sm px-4 py-2 rounded-lg bg-white/20 hover:bg-white/30 disabled:opacity-40 disabled:cursor-not-allowed transition-colors cursor-pointer"
                    >
                        下一组
                    </button>
                </div>
            )}
        </div>
    )
}
