"use client"

import { useCoAgent } from "@copilotkit/react-core";
import { AgentState, defaultAgentState, AGENT_TYPE } from "@/types/agent";
import { AgentProvider } from "@/lib/agent-context";
import { useMessageContext } from "@/lib/message-context";

import { CASE_MESSAGE } from "@/cases";

export function AgentComponent({ graph_id, children, caseId, threadId }: { graph_id: string, children: React.ReactNode, caseId: string, threadId: string }) {

    const initialState = defaultAgentState;

    const { getAgentInfo, getRecursionLimit } = useMessageContext();


    if (caseId) {
        const caseData = CASE_MESSAGE[caseId as keyof typeof CASE_MESSAGE];
        initialState.e2b_sandbox_id = "debug_sandbox_id";

        const configItem = caseData[0];
        if (configItem && 'state' in configItem) {
            initialState.agent_type = configItem.state!.agent_type as AGENT_TYPE;
        }
    } else {
        initialState.agent_type = getAgentInfo().agentType as AGENT_TYPE;
        initialState.thread_id = threadId;
    }

    const agentConfig = {
        name: graph_id,
        initialState,
        config: {
            configurable: {
                thread_id: threadId,
            },
            recursion_limit: getRecursionLimit(),
        },
    };

    const { state, setState } = useCoAgent<AgentState>(agentConfig);

    return (
        <AgentProvider value={{
            sandboxId: state.e2b_sandbox_id || "",
            agentState: state,
            setAgentState: setState
        }}>
            {children}
        </AgentProvider>
    );
} 