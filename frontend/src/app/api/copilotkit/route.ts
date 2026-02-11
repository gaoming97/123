import {
    CopilotRuntime,
    ExperimentalEmptyAdapter,
    copilotRuntimeNextJSAppRouterEndpoint
} from "@copilotkit/runtime";
import { NextRequest } from "next/server";

import {
    LangGraphAgent
} from "@copilotkit/runtime/langgraph";

const DEPLOYMENT_URL = process.env.LANGGRAPH_URL || "http://localhost:8123";
const LANGSMITH_API_KEY = process.env.LANGSMITH_API_KEY || "";
const GRAPH_ID = process.env.GRAPH_ID || "agent";

// You can use any service adapter here for multi-agent support.
const serviceAdapter = new ExperimentalEmptyAdapter();

export const POST = async (req: NextRequest) => {
    const userId = req.url.split('?')[1].split('=')[1];

    const runtime = new CopilotRuntime({
        agents: {
            agent: new LangGraphAgent({
                deploymentUrl: DEPLOYMENT_URL,
                graphId: GRAPH_ID,
                langsmithApiKey: LANGSMITH_API_KEY,
            }),
        }
    });

    const { handleRequest } = copilotRuntimeNextJSAppRouterEndpoint({
        runtime,
        serviceAdapter,
        endpoint: "/api/copilotkit",
    });

    return handleRequest(req);
};