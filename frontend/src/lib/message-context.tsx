"use client";

import { SubAgent } from "@/types/agent";
import React, { createContext, useContext, useCallback, ReactNode, useRef, useState } from "react";

interface MessageContextType {
    setMessage: (inputMessage: string, inputMode: string, inputAgentType: string, inputAttachments: { original_name: string, path: string }[]) => void;
    getAgentInfo: () => { mode: string, agentType: string, attachments: { original_name: string, path: string }[] };
    getMessage: () => string;
    isInit: () => boolean;
    subAgents: SubAgent[];
    setSubAgents: (subAgents: SubAgent[]) => void;
    setRecursionLimit: (recursionLimit: number) => void;
    getRecursionLimit: () => number;
}

const MessageContext = createContext<MessageContextType | undefined>(undefined);

export const MessageProvider: React.FC<{ children: ReactNode }> = ({ children }) => {
    const message = useRef<string>("");
    const mode = useRef<string>("");
    const agentType = useRef<string>("");
    const init = useRef<boolean>(false);
    const attachments = useRef<{ original_name: string, path: string }[]>([]);
    const recursionLimit = useRef<number>(50);
    const [subAgents, setSubAgents] = useState<SubAgent[]>([]);

    const setMessage = useCallback((inputMessage: string, inputMode: string, inputAgentType: string, inputAttachments: { original_name: string, path: string }[]) => {
        message.current = inputMessage;
        mode.current = inputMode;
        agentType.current = inputAgentType;
        attachments.current = inputAttachments;
        init.current = true;
    }, []);

    const getAgentInfo = useCallback(() => {
        return {
            mode: mode.current,
            agentType: agentType.current,
            attachments: attachments.current
        };
    }, []);

    const getMessage = useCallback(() => {
        init.current = false;
        return message.current;
    }, []);

    const isInit = useCallback(() => {
        return init.current;
    }, []);

    const setRecursionLimit = useCallback((inputRecursionLimit: number) => {
        recursionLimit.current = inputRecursionLimit;
    }, []);

    const getRecursionLimit = useCallback(() => {
        return recursionLimit.current;
    }, []);

    return (
        <MessageContext.Provider value={{
            setMessage,
            getAgentInfo,
            getMessage,
            isInit,
            subAgents,
            setSubAgents,
            setRecursionLimit,
            getRecursionLimit,
        }}>
            {children}
        </MessageContext.Provider>
    );
};

export function useMessageContext() {
    const context = useContext(MessageContext);
    if (!context) {
        throw new Error("useMessageContext 必须在 MessageProvider 内部使用");
    }
    return context;
} 