"""
Integration test — starts the real MCPServer in-process (no subprocess)
and drives it via an in-memory Client, verifying Claude Code's actual
discovery/call path. The underlying handler logic itself is already
covered by test_read_tools.py / test_write_tools.py; this file only
checks that server.py wires all 10 of them up correctly.
"""
import asyncio
from unittest.mock import patch

import config
from db import connection
from mcp import Client
from mcp_server.server import mcp

EXPECTED_TOOL_NAMES = {
    "get_macro_regime", "get_sector_rankings", "get_screener_output",
    "get_signals", "get_financials", "get_prices",
    "get_active_recommendations", "get_pipeline_health",
    "store_thesis", "run_screener_now",
}


def test_server_registers_all_ten_tools():
    async def _list():
        async with Client(mcp) as client:
            return await client.list_tools()

    result = asyncio.run(_list())
    names = {t.name for t in result.tools}
    assert names == EXPECTED_TOOL_NAMES


def test_get_pipeline_health_callable_through_the_protocol(tmp_path):
    db_path = str(tmp_path / "test_research.db")
    connection.init_schema(db_path=db_path)
    connection.execute(
        "INSERT INTO alerts (date, ticker, alert_type, message, delivered) "
        "VALUES ('2026-09-01','NVDA','data_gap','missing price data',0)",
        db_path=db_path,
    )

    async def _call():
        async with Client(mcp) as client:
            return await client.call_tool("get_pipeline_health", {})

    with patch.object(config, "DB_PATH", db_path):
        result = asyncio.run(_call())

    assert result.is_error is False
    assert result.structured_content["undelivered_alerts"][0]["ticker"] == "NVDA"
