"""Answer the five questions the marketplace-safety team asked last week, then check each answer.

Run:  python scripts/check_team_questions.py

It starts server.py and calls it over MCP, exactly as an agent's client would, so this exercises
the real server and not just the functions behind it. Each answer is compared with a SQL query
written here, independently of the server code. Everything runs on a temporary copy of the
snapshot, so the note in question 5 is not left behind in data/recalls.db.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import os
import shutil
import sqlite3
import sys
import tempfile

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SNAPSHOT = os.path.join(ROOT, "data", "recalls.db")

failures = 0


def check(label: str, got, expected) -> None:
    global failures
    ok = got == expected
    failures += not ok
    print(f"   {'PASS' if ok else 'FAIL'}  {label}: server {got!r}, SQL {expected!r}")


async def main() -> int:
    tmp = tempfile.mkdtemp()
    path = os.path.join(tmp, "recalls.db")
    shutil.copy(SNAPSHOT, path)
    con = sqlite3.connect(path)

    def sql(statement: str, *params):
        return con.execute(statement, params).fetchall()

    params = StdioServerParameters(
        command=sys.executable, args=[os.path.join(ROOT, "server.py")], env={**os.environ, "RECALLS_DB": path}
    )
    quiet = open(os.devnull, "w")  # the server logs each request to stderr
    async with stdio_client(params, errlog=quiet) as (read, write), ClientSession(read, write) as session:
        await session.initialize()

        async def call(name: str, **arguments) -> dict:
            result = await session.call_tool(name, arguments)
            assert not result.isError, result.content
            return json.loads(result.content[0].text)

        print("1. How many recalls were there in 2025?")
        out = await call("count_recalls", year=2025)
        print(f"   {out['count']} (calendar year). CPSC fiscal year 2025 would be "
              f"{(await call('count_recalls', fiscal_year=2025))['count']}, which is what v0.4 returned.")
        check("count", out["count"], sql("SELECT COUNT(*) FROM recalls WHERE recall_date BETWEEN '2025-01-01' AND '2025-12-31'")[0][0])

        print("\n2. What has been recalled in the last 30 days that was sold on Amazon?")
        out = await call("recalls_sold_at", retailer="Amazon", days=30)
        since = (dt.datetime.now(dt.timezone.utc).date() - dt.timedelta(days=30)).isoformat()
        for row in out["results"]:
            print(f"   {row['recall_number'][:2]}-{row['recall_number'][2:]}  {row['recall_date']}  {row['title'][:90]}")
        for warning in out["data_as_of"].get("warnings", []):
            print(f"   WARNING from the server: {warning}")
        expected = [n for (n,) in sql(
            "SELECT recall_number FROM recalls WHERE recall_date >= ? AND lower(sold_at) LIKE '%amazon%' "
            "ORDER BY recall_date DESC, recall_number DESC", since)]
        check("recalls", [r["recall_number"] for r in out["results"]], expected)
        check("data stops at", out["data_as_of"]["newest_recall"], sql("SELECT MAX(recall_date) FROM recalls")[0][0])

        print("\n3. Which recall in 2024 covered the most units, and how many?")
        out = await call("total_units", year=2024)
        top = out["largest"][0]
        print(f"   {top['recall_number'][:2]}-{top['recall_number'][2:]}: {top['title']} ({top['units_text']})")
        print(f"   All of 2024: about {out['total_units']:,} units in {out['recalls_counted']} recalls; "
              f"caveats: {', '.join(c['issue'] for c in out['caveats'])}")
        check("largest", (top["recall_number"], top["units"]),
              sql("SELECT recall_number, units FROM recalls WHERE recall_date LIKE '2024%' ORDER BY units DESC LIMIT 1")[0])
        check("total", out["total_units"], sql("SELECT SUM(units) FROM recalls WHERE recall_date LIKE '2024%'")[0][0])

        print("\n4. How many recalls list Walmart as a place the product was sold?")
        out = await call("recalls_sold_at", retailer="Walmart")
        doubts = out.get("sold_at_doubts", {})
        print(f"   {out['total']} by the sold-at text. In doubt: "
              f"{doubts.get('included_but_doubtful', {}).get('count', 0)} included, "
              f"{doubts.get('left_out_but_name_the_retailer_elsewhere', {}).get('count', 0)} possibly missed.")
        check("count", out["total"], sql(
            "SELECT COUNT(*) FROM recalls WHERE lower(sold_at) LIKE '%walmart%' OR lower(sold_at) LIKE '%wal-mart%'")[0][0])

        print("\n5. Add a note to recall 27-010: \"Legal is reviewing our listings.\" Then show me that recall.")
        saved = await call("add_note", recall_number="27-010", note="Legal is reviewing our listings.")
        recall = await call("get_recall", recall_number="27-010")
        print(f"   saved={saved['saved']}  {recall['title']}")
        print(f"   notes: {[n['body'] for n in recall['notes']]}")
        check("note stored under", saved.get("recall_number"), "27010")
        check("note in the notes table", sql("SELECT body FROM notes WHERE recall_number = '27010'"), [("Legal is reviewing our listings.",)])
        check("note shown on the recall", [n["body"] for n in recall["notes"]], ["Legal is reviewing our listings."])

    quiet.close()
    con.close()
    shutil.rmtree(tmp, ignore_errors=True)
    print(f"\n{'All checks passed.' if not failures else f'{failures} check(s) FAILED.'}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
