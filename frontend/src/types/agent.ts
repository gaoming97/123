import { BrowserUseSteps } from "./browser-use";

export interface UsageMetadata {
    input_tokens?: number;
    output_tokens?: number;
    total_tokens?: number;
    time_to_first_token?: number;
    total_response_time?: number;
    generation_time?: number;
}

export type AGENT_TYPE = "normal";

export type AGENT_STATUS = "idle" | "running" | "canceled";

export type SubAgent = {
    index: number;
    description: string;
    result: string;
    status: "running" | "completed";
    selected?: boolean;
}

// 定义 AgentState 类型
export type AgentState = {
    thread_id?: string;
    status?: AGENT_STATUS;
    e2b_sandbox_id?: string;
    copilotkit?: { actions: any[] };
    messages?: any[];
    logs?: any[];
    todos?: {
        content: string;
        status: "in_progress" | "pending" | "completed";
    }[][];
    current_plan_step?: number;
    structure_tool_results?: Record<string, Record<string, any>>;
    mcp_tool_execution_results?: any[];
    mode?: string;
    agent_type?: AGENT_TYPE;
    usage_metadata?: Record<string, UsageMetadata>;
    inner_messages?: any[];
    attachments?: { original_name: string, path: string }[];
    browser_use_steps?: BrowserUseSteps | null;
    subagent_tracker?: {
        sub_agents?: {
            message_id: string;
            agents: SubAgent[];
        }[];
    }
};

// 默认的 AgentState
export const defaultAgentState: AgentState = {
};

export const defaultMetaData = {
    title: "",
    assistantId: "",
    top: false,
    attachmentList: [],
    agentType: 'normal',
}