"""Shared MCP client used by all configurations, including the ablation."""
import asyncio
import json
import sys
import time
from datetime import timedelta

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def _fetch(dataset, semantic, trace, timeout):
    tools = ["get_schema"]
    if semantic:
        tools.extend(["get_metric_definition", "get_join_paths"])
    server = StdioServerParameters(command=sys.executable, args=["-m", "salesbench.catalog_server"])
    async with asyncio.timeout(timeout), stdio_client(server) as (read, write):
        async with ClientSession(read, write, read_timeout_seconds=timedelta(seconds=timeout)) as session:
            await session.initialize()
            context = {}
            for name in tools:
                started = time.monotonic()
                event = dict(kind="mcp", tool=name, dataset=dataset)
                try:
                    result = await session.call_tool(name, {"dataset": dataset})
                    if result.isError:
                        raise ValueError("Catalog rejected the request")
                    data = result.structuredContent
                    if data is None:
                        data = json.loads(result.content[0].text)
                    context[name] = data["data"]
                except (Exception, asyncio.CancelledError):
                    event["failed"] = True
                    raise
                finally:
                    event["seconds"] = time.monotonic() - started
                    trace.append(event)
            return context


def fetch(dataset, semantic, trace, timeout):
    return asyncio.run(_fetch(dataset, semantic, trace, timeout))
