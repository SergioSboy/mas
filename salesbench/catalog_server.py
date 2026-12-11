"""Local MCP catalog over stdio."""
from typing import Any, Literal

from mcp.server.fastmcp import FastMCP

from . import catalog

server = FastMCP("salesbench-catalog", log_level="WARNING")
Dataset = Literal["fixture", "olist"]


@server.tool()
def get_schema(dataset: Dataset) -> dict[str, Any]:
    """Describe available relations, columns, keys and grain."""
    return {"data": catalog.get_schema(dataset)}


@server.tool()
def get_metric_definition(dataset: Dataset) -> dict[str, Any]:
    """Return definitions of the dataset's business metrics."""
    return {"data": catalog.get_metric_definition(dataset)}


@server.tool()
def get_join_paths(dataset: Dataset) -> dict[str, Any]:
    """Return supported join paths and aggregation pitfalls."""
    return {"data": catalog.get_join_paths(dataset)}


if __name__ == "__main__":
    server.run(transport="stdio")
