"""
MCP server entry point — stdio transport (ADR-08). Registers all 8 read
tools + store_thesis + run_screener_now (10 total). Start with:
    python -m mcp_server.server
Claude Code auto-discovers it via the project's .mcp.json.
"""
from mcp.server import MCPServer

from mcp_server.tools import read_tools, write_tools

mcp = MCPServer("investing-tool")

for _fn in (
    read_tools.get_macro_regime,
    read_tools.get_sector_rankings,
    read_tools.get_screener_output,
    read_tools.get_signals,
    read_tools.get_financials,
    read_tools.get_prices,
    read_tools.get_active_recommendations,
    read_tools.get_pipeline_health,
    write_tools.store_thesis,
    write_tools.run_screener_now,
):
    mcp.add_tool(_fn)

if __name__ == "__main__":
    mcp.run()
