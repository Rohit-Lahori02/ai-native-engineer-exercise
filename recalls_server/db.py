"""Read and write access to the recalls snapshot (SQLite)."""
from __future__ import annotations

import contextlib
import dataclasses
import datetime as dt
import os
import re
import sqlite3
from typing import Any, Iterator

from . import matching, quality

DEFAULT_DB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "recalls.db")

SUMMARY_COLUMNS = (
    "recall_number, title, recall_date, product_name, hazard, units, sold_at, url"
)

SORTS = {
    "newest": "recall_date DESC, recall_number DESC",
    "units": "units DESC, recall_date DESC, recall_number DESC",
}


@dataclasses.dataclass(frozen=True)
class Scope:
    """Which recalls a question is about. Every tool builds one, so search, count and totals
    always agree on what "2025" or "sold at Amazon" means."""

    query: str = ""                  # text in title, product name, hazard or sold-at
    year: int | None = None          # calendar year of the announcement date
    fiscal_year: int | None = None   # CPSC fiscal year (October to September), the recall-number prefix
    since: str | None = None         # ISO date, inclusive
    retailer: str = ""               # named in the sold-at text; see matching.py


def db_path() -> str:
    return os.environ.get("RECALLS_DB", DEFAULT_DB)


@contextlib.contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    con = sqlite3.connect(db_path())
    con.row_factory = sqlite3.Row
    con.create_function("retailer_match", 2, matching.matches, deterministic=True)
    con.create_function("sold_at_issue", 2, quality.sold_at_issue, deterministic=True)
    try:
        yield con
    finally:
        con.close()


def normalize_recall_number(value: str) -> str:
    """Accept '26-123', '26123' or 'Recall 26-123' and return the stored form."""
    return re.sub(r"\D", "", value or "")


def _where(scope: Scope, use_retailer: bool = True) -> tuple[str, list[Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    query = scope.query.strip()
    if query:
        # Escape LIKE wildcards so "100%" searches for the text, not for everything.
        like = "%" + re.sub(r"([\\%_])", r"\\\1", query) + "%"
        clauses.append(
            "(title LIKE ? ESCAPE '\\' OR product_name LIKE ? ESCAPE '\\' "
            "OR hazard LIKE ? ESCAPE '\\' OR sold_at LIKE ? ESCAPE '\\')"
        )
        params += [like, like, like, like]
    if scope.year:
        # By announcement date. The recall-number prefix is CPSC's fiscal year, which starts in
        # October: recall 25-001 was announced in October 2024.
        clauses.append("recall_date >= ? AND recall_date < ?")
        params += [f"{scope.year:04d}-01-01", f"{scope.year + 1:04d}-01-01"]
    if scope.fiscal_year:
        clauses.append("recall_number LIKE ?")
        params.append(f"{scope.fiscal_year % 100:02d}%")
    if scope.since:
        clauses.append("recall_date >= ?")
        params.append(scope.since)
    if scope.retailer and use_retailer:
        clauses.append("retailer_match(sold_at, ?)")
        params.append(scope.retailer)
    return (" WHERE " + " AND ".join(clauses)) if clauses else "", params


def search(scope: Scope, limit: int = 20, offset: int = 0, sort: str = "newest") -> tuple[int, list[dict]]:
    where, params = _where(scope)
    with connect() as con:
        total = con.execute(f"SELECT COUNT(*) FROM recalls{where}", params).fetchone()[0]
        rows = con.execute(
            f"SELECT {SUMMARY_COLUMNS} FROM recalls{where} ORDER BY {SORTS[sort]} LIMIT ? OFFSET ?",
            params + [limit, offset],
        ).fetchall()
    return total, [dict(r) for r in rows]


def count(scope: Scope) -> int:
    where, params = _where(scope)
    with connect() as con:
        return con.execute(f"SELECT COUNT(*) FROM recalls{where}", params).fetchone()[0]


def units_rows(scope: Scope) -> list[dict]:
    """Every recall in scope with its stored units and the original wording, largest first."""
    where, params = _where(scope)
    with connect() as con:
        rows = con.execute(
            f"SELECT recall_number, title, recall_date, units, units_text FROM recalls{where} "
            "ORDER BY units DESC, recall_number",
            params,
        ).fetchall()
    return [dict(r) for r in rows]


def sold_at_doubts(scope: Scope) -> list[dict]:
    """Recalls in scope (ignoring the retailer) whose sold-at text can't be trusted."""
    where, params = _where(scope, use_retailer=False)
    issue = "sold_at_issue(sold_at, previous_sold_at)"
    with connect() as con:
        rows = con.execute(
            "WITH r AS (SELECT *, LAG(sold_at) OVER (ORDER BY recall_id) AS previous_sold_at FROM recalls) "
            f"SELECT recall_number, title, recall_date, description, sold_at, {issue} AS issue FROM r"
            f"{where}{' AND ' if where else ' WHERE '}{issue} IS NOT NULL ORDER BY recall_date DESC, recall_number DESC",
            params,
        ).fetchall()
    return [dict(r) for r in rows]


def get(recall_number: str) -> dict | None:
    number = normalize_recall_number(recall_number)
    with connect() as con:
        row = con.execute("SELECT * FROM recalls WHERE recall_number = ?", [number]).fetchone()
        if row is None:
            return None
        record = dict(row)
        # Older notes were saved exactly as typed ("27-010"), so compare without the dash.
        notes = con.execute(
            "SELECT author, body, created_at FROM notes WHERE REPLACE(recall_number, '-', '') = ? "
            "ORDER BY created_at, id",
            [number],
        ).fetchall()
    record["notes"] = [dict(n) for n in notes]
    return record


def add_note(recall_number: str, body: str, author: str) -> dict | None:
    """Save a note under the stored form of the recall number. Returns None if there is no such recall."""
    number = normalize_recall_number(recall_number)
    body = body.strip()
    created = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    with connect() as con:
        if con.execute("SELECT 1 FROM recalls WHERE recall_number = ?", [number]).fetchone() is None:
            return None
        cur = con.execute(
            "INSERT INTO notes (recall_number, author, body, created_at) VALUES (?, ?, ?, ?)",
            [number, author, body, created],
        )
        con.commit()
        note_id = cur.lastrowid
    return {"id": note_id, "recall_number": number, "author": author, "created_at": created}


def freshness() -> dict:
    """Raw facts about how current the snapshot is. quality.freshness_warnings() interprets them."""
    with connect() as con:
        newest_recall, newest_change = con.execute(
            "SELECT MAX(recall_date), MAX(MAX(recall_date), COALESCE(MAX(last_updated), '')) FROM recalls"
        ).fetchone()
        last = con.execute(
            "SELECT run_at, status, rows_upserted FROM load_log ORDER BY run_at DESC LIMIT 1"
        ).fetchone()
        # A load can only write recalls announced up to the day before it ran. Rows the log claims
        # after that, with no matching change in the table, were never really written.
        unseen = con.execute(
            "SELECT COALESCE(SUM(rows_upserted), 0) FROM load_log WHERE substr(run_at, 1, 10) > date(?, '+1 day')",
            [newest_change],
        ).fetchone()[0] if newest_change else 0
    return {
        "newest_recall": newest_recall,
        "newest_change": newest_change,
        "last_load_at": last["run_at"] if last else None,
        "last_load_status": last["status"] if last else "never",
        "last_load_rows_upserted": last["rows_upserted"] if last else None,
        "unseen_upserts": unseen,
    }


def status() -> dict:
    with connect() as con:
        rows, oldest = con.execute("SELECT COUNT(*), MIN(recall_date) FROM recalls").fetchone()
    doubts = sold_at_doubts(Scope())
    return {
        "recalls_loaded": rows,
        "oldest_recall": oldest,
        "sold_at_text_in_doubt": len(doubts),
        **freshness(),
    }
