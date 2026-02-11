from typing import List, Dict, Any
import logging
import os

from dotenv import load_dotenv
from mcp.server.fastmcp import FastMCP
from tavily import TavilyClient


load_dotenv()
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


mcp = FastMCP("JoinAI Tavily", json_response=True)


@mcp.tool(name="tavily_search", description="使用 Tavily 搜索引擎进行搜索")
def tavily_search(
    query: str,
    max_results: int = 5,
    topic: str = "general",
) -> List[Dict[str, Any]]:
    api_key = os.getenv("TAVILY_API_KEY", "")
    if not api_key:
        raise ValueError("Tavily 需要 API Key，请在 .env 中配置 TAVILY_API_KEY")

    try:
        client = TavilyClient(api_key=api_key)
        search_result = client.search(
            query=query,
            max_results=max_results,
            topic=topic,
            search_depth=os.getenv("TAVILY_SEARCH_DEPTH", "basic"),
            include_answer=False,
            include_images=False,
            include_raw_content=False,
        )

        raw_items = search_result.get("results", []) if isinstance(search_result, dict) else []
        results: List[Dict[str, Any]] = []
        for idx, item in enumerate(raw_items, 1):
            if not isinstance(item, dict):
                continue
            results.append(
                {
                    "title": item.get("title", "无标题"),
                    "url": item.get("url", ""),
                    "abstract": item.get("content", ""),
                    "rank": idx,
                    "engine": "tavily",
                    "result_type": "search_result",
                    "score": item.get("score", 0.0),
                }
            )

        if results:
            return results

        return [
            {
                "title": "[空结果]",
                "url": "",
                "abstract": "Tavily 未返回可解析结果",
                "rank": 0,
                "engine": "tavily",
                "result_type": "empty",
            }
        ]
    except Exception as e:
        logger.error(f"Tavily 搜索失败: {e}")
        return [
            {
                "title": "[错误]",
                "url": "",
                "abstract": f"Tavily 搜索失败: {e}",
                "rank": 0,
                "engine": "tavily",
                "result_type": "error",
                "metadata": {
                    "suggestion": "请检查 TAVILY_API_KEY、网络连接或稍后重试"
                },
            }
        ]


@mcp.tool(name="get_engine_info", description="获取 Tavily 引擎信息")
def get_engine_info() -> Dict[str, Any]:
    return {
        "name": "tavily",
        "description": "Tavily 搜索引擎（本地 HTTP MCP）",
        "requires_auth": True,
        "status": "ready",
    }


app = mcp.streamable_http_app()


def main() -> None:
    import uvicorn

    port = int(os.getenv("JOINAI_TAVILY_MCP_PORT", "7804"))
    uvicorn.run(app, host=os.getenv("JOINAI_MCP_HOST", "127.0.0.1"), port=port)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print(f"启动失败: {e}")
        import sys

        sys.exit(1)
