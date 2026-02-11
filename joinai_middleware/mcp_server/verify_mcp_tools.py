import argparse
import asyncio
import json
from pathlib import Path

from middleware.mcp.mcp_parser import MCPConfigParser


async def _get_tools_for_server(server_name: str, server_cfg: dict) -> tuple[str, list[str], str | None]:
    try:
        from langchain_mcp_adapters.client import MultiServerMCPClient
    except Exception as exc:
        return server_name, [], f"missing dependency: {exc}"

    try:
        client = MultiServerMCPClient({server_name: server_cfg})
        tools = await client.get_tools()
        names = [getattr(t, "name", str(t)) for t in tools]
        return server_name, names, None
    except Exception as exc:
        return server_name, [], str(exc)


async def main() -> None:
    parser = argparse.ArgumentParser(description="Verify MCP servers can be connected and tools can be loaded")
    parser.add_argument(
        "--config",
        default="config/mcp_server.json",
        help="Path to MCP config JSON (default: config/mcp_server.json)",
    )
    args = parser.parse_args()

    config_path = Path(args.config)
    cfg_parser = MCPConfigParser(config_path)
    payload = cfg_parser.load_config()
    cfg_parser.parse_servers(payload)
    client_config = cfg_parser.get_client_config()

    if not client_config:
        print(json.dumps({"ok": False, "error": "no enabled MCP servers found"}, ensure_ascii=False, indent=2))
        return

    tasks = [
        _get_tools_for_server(server_name, server_cfg)
        for server_name, server_cfg in client_config.items()
    ]
    results = await asyncio.gather(*tasks)

    report = {
        "ok": True,
        "config": str(config_path),
        "servers": {},
    }
    all_ok = True
    for server_name, tool_names, error in results:
        item = {
            "ok": error is None,
            "tool_count": len(tool_names),
            "tools": tool_names,
        }
        if error:
            all_ok = False
            item["error"] = error
        report["servers"][server_name] = item

    report["ok"] = all_ok
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
