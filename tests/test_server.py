"""End to end: start server.py the way an agent's client does and talk MCP to it over stdio.

The other tests call the tool functions directly. This one proves the thing agents actually
connect to starts, lists its tools, and returns answers of the size and shape the functions
promise. It runs against a temporary copy of the snapshot.
"""
import asyncio
import contextlib
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from recalls_server import db, limits  # noqa: E402

EXPECTED_TOOLS = {
    "search_recalls", "count_recalls", "get_recall", "recent_recalls",
    "recalls_sold_at", "total_units", "add_note", "server_status",
}


@unittest.skipUnless(os.path.exists(db.DEFAULT_DB), "data/recalls.db is not present")
class ServerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "recalls.db")
        shutil.copy(db.DEFAULT_DB, self.path)

    def tearDown(self):
        self.tmp.cleanup()

    async def asyncSetUp(self):
        # unittest runs the loop in debug mode, which reports the wait for the server to start.
        asyncio.get_running_loop().slow_callback_duration = 10

    @contextlib.asynccontextmanager
    async def session(self):
        params = StdioServerParameters(
            command=sys.executable,
            args=[os.path.join(ROOT, "server.py")],
            env={**os.environ, "RECALLS_DB": self.path},
        )
        with open(os.devnull, "w") as quiet:
            async with stdio_client(params, errlog=quiet) as (read, write):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    yield session

    async def call(self, session, name, **arguments):
        result = await session.call_tool(name, arguments)
        self.assertFalse(result.isError, result.content)
        text = result.content[0].text
        # What the client receives is the indented JSON text; that is what the cap must hold for.
        self.assertLessEqual(len(text), limits.MAX_RESPONSE_CHARS)
        return json.loads(text)

    def sql(self, statement):
        con = sqlite3.connect(self.path)
        try:
            return con.execute(statement).fetchone()[0]
        finally:
            con.close()

    async def test_server_starts_and_lists_documented_tools(self):
        async with self.session() as session:
            tools = (await session.list_tools()).tools
        self.assertEqual({t.name for t in tools}, EXPECTED_TOOLS)
        for tool in tools:
            self.assertTrue((tool.description or "").strip(), f"{tool.name} has no description")

    async def test_answers_over_the_wire_match_the_database(self):
        async with self.session() as session:
            count = await self.call(session, "count_recalls", year=2025)
            units = await self.call(session, "total_units", year=2024)
            sold = await self.call(session, "recalls_sold_at", retailer="Walmart", limit=50)
            status = await self.call(session, "server_status")
        self.assertEqual(count["count"], self.sql("SELECT COUNT(*) FROM recalls WHERE recall_date LIKE '2025%'"))
        self.assertEqual(units["total_units"], self.sql("SELECT SUM(units) FROM recalls WHERE recall_date LIKE '2024%'"))
        self.assertEqual(units["largest"][0]["recall_number"],
                         self.sql("SELECT recall_number FROM recalls WHERE recall_date LIKE '2024%' ORDER BY units DESC LIMIT 1"))
        self.assertEqual(sold["total"], self.sql(
            "SELECT COUNT(*) FROM recalls WHERE lower(sold_at) LIKE '%walmart%' OR lower(sold_at) LIKE '%wal-mart%'"))
        self.assertEqual(sold["returned"], len(sold["results"]))
        self.assertEqual(status["recalls_loaded"], self.sql("SELECT COUNT(*) FROM recalls"))
        self.assertIn("data_as_of", count)

    async def test_note_round_trip_with_a_dashed_number(self):
        async with self.session() as session:
            saved = await self.call(session, "add_note", recall_number="27-010", note="Legal is reviewing our listings.")
            recall = await self.call(session, "get_recall", recall_number="27-010")
            refused = await self.call(session, "add_note", recall_number="99-999", note="lost")
        self.assertTrue(saved["saved"])
        self.assertEqual(recall["notes"][-1]["body"], "Legal is reviewing our listings.")
        self.assertFalse(refused["saved"])

    async def test_bad_arguments_come_back_as_tool_errors(self):
        async with self.session() as session:
            result = await session.call_tool("count_recalls", {"year": 25})
        self.assertTrue(result.isError)
        self.assertIn("four-digit year", result.content[0].text)


if __name__ == "__main__":
    unittest.main()
