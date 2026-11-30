"""Recalls MCP server (stdio).

Run:  python server.py
Agents connect to it as an MCP server named "recalls". See README.md for client setup.
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from mcp.server.fastmcp import FastMCP  # noqa: E402

from recalls_server import tools  # noqa: E402

mcp = FastMCP(
    "recalls",
    instructions=(
        "Product recall lookups for the marketplace-safety team. Data comes from the US Consumer "
        "Product Safety Commission (CPSC) and is meant to be refreshed nightly.\n"
        "Which tool to use:\n"
        "- 'What was recalled that was sold at X?' or 'how many recalls list X?': recalls_sold_at.\n"
        "- 'How many units were recalled?' or 'which recall covered the most units?': total_units.\n"
        "- 'How many recalls ...?': count_recalls, not paging search_recalls.\n"
        "- Free-text lookups: search_recalls. It also matches titles, so do not use it for sold-at questions.\n"
        "When you answer:\n"
        "- Search, count, list and total results carry data_as_of. If it has warnings, tell the user: "
        "the data may stop before today.\n"
        "- Unit totals are approximate. Say 'about', and pass on any caveats the tool returns.\n"
        "- 'year' means calendar year. Use fiscal_year only if the user asks for CPSC's fiscal year."
    ),
)


@mcp.tool()
def search_recalls(query: str = "", year: int | None = None, limit: int = 20, cursor: int = 0,
                   sort: str = "newest", fiscal_year: int | None = None) -> dict:
    """Search product recalls by free text.

    `query` matches the recall title, product name, hazard and sold-at text. For "sold at a
    retailer" questions use recalls_sold_at instead: a query of "Walmart" also matches recalls
    whose title merely mentions Walmart.
    `year` is the calendar year the recall was announced. `fiscal_year` is CPSC's fiscal year
    (October to September), which is what the recall-number prefix encodes.
    `sort` is "newest" (default) or "units" (largest recall first).
    Returns `total` (all matches), `returned`, the results, and `next_cursor` when there are
    more: pass it back as `cursor`. Responses are capped in size, so a page usually holds about
    15 recalls whatever `limit` asks for (default 20, max 50).
    """
    return tools.search_recalls(query, year, limit, cursor, sort, fiscal_year)


@mcp.tool()
def count_recalls(query: str = "", year: int | None = None, fiscal_year: int | None = None) -> dict:
    """Count recalls matching `query` and/or a year. Same matching rules as search_recalls.

    `year` is the calendar year of the announcement; `fiscal_year` is CPSC's October-to-September
    year. To count recalls sold at a retailer, use recalls_sold_at and read `total`.
    """
    return tools.count_recalls(query, year, fiscal_year)


@mcp.tool()
def get_recall(recall_number: str) -> dict:
    """Get one recall with all its details and any notes the team has added.

    Accepts the number with or without the dash (for example 26-123 or 26123).
    """
    return tools.get_recall(recall_number)


@mcp.tool()
def recent_recalls(days: int = 30, limit: int = 20, cursor: int = 0) -> dict:
    """List recalls announced in the last `days` days (default 30, max 365), newest first.

    The window ends today. If `data_as_of` shows the data stops earlier, the list is incomplete
    for the days after that. `total` is the full count; page with `next_cursor`.
    """
    return tools.recent_recalls(days, limit, cursor)


@mcp.tool()
def recalls_sold_at(retailer: str, year: int | None = None, days: int | None = None,
                    limit: int = 20, cursor: int = 0) -> dict:
    """List recalls whose "sold at" text names a retailer, newest first. `total` is the count.

    Use for "what was recalled that was sold on Amazon?" and "how many recalls list Walmart?".
    Only the sold-at text is matched, as a whole name: "Amazon" matches "Amazon.com" and
    "www.amazon.com"; "Walmart" matches "Wal-Mart" but not "Sam's Club". One retailer per call.
    A name that is also an ordinary word or place ("Gap", "Apple") can match other text, so
    read the results before quoting a count for such a name.
    Narrow with `year` (calendar year announced) and/or `days` (announced in the last N days).
    `sold_at_doubts`, when present, lists recalls that may be wrongly included or missed because
    the stored sold-at text is unreliable. Page with `next_cursor`.
    """
    return tools.recalls_sold_at(retailer, year, days, limit, cursor)


@mcp.tool()
def total_units(year: int | None = None, retailer: str = "", query: str = "",
                fiscal_year: int | None = None) -> dict:
    """Total the units recalled, for a year, for a retailer, for a text query, or any combination.

    Use for "how many units were recalled in 2025?", "how many units in recalls of products sold
    at Target?" and "which recall in 2024 covered the most units?" (see `largest`).
    Returns `total_units`, `recalls_counted`, the five `largest` recalls, and `caveats`.
    The total is approximate: it is the US figure CPSC announced for each recall, counted once
    per recall (not split by retailer). `caveats` lists the recalls where that figure is known
    to undercount or may double count. Give the total as "about N" and mention the caveats.
    `retailer` matches like recalls_sold_at; `query` matches like search_recalls.
    """
    return tools.total_units(year, retailer, query, fiscal_year)


@mcp.tool()
def add_note(recall_number: str, note: str, author: str = "agent") -> dict:
    """Attach a short note to a recall so teammates and their agents can see it on get_recall.

    Accepts the recall number with or without the dash. Returns `saved: false` with an `error`
    if the recall does not exist. Notes cannot be edited or deleted.
    """
    return tools.add_note(recall_number, note, author)


@mcp.tool()
def server_status() -> dict:
    """Report how many recalls are loaded, how current they are, and any freshness warnings.

    `last_load_status` alone is not proof the data is current: compare `newest_recall` with
    today, and read `warnings`.
    """
    return tools.server_status()


if __name__ == "__main__":
    mcp.run()
