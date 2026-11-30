"""Tool implementations. Kept free of MCP imports so they can be unit tested directly."""
from __future__ import annotations

import datetime as dt

from . import db, matching, quality
from .limits import clamp_limit, fit

SOURCE = "US Consumer Product Safety Commission recalls feed, loaded nightly"
MAX_NOTE_CHARS = 2_000
EXAMPLES = 5  # how many recalls to list under each caveat

TRIMMED = "Fewer rows than requested were returned to keep the response small. Continue from next_cursor."


def now() -> dt.datetime:
    """The current time. A function so tests can pin it."""
    return dt.datetime.now(dt.timezone.utc)


# --- shared pieces -----------------------------------------------------------------------------

def _year(value: int | None, name: str = "year") -> int | None:
    if not value:
        return None
    if not 1973 <= value <= 2100:  # CPSC was founded in 1973; "25" is ambiguous, so say so
        raise ValueError(f"{name} must be a four-digit year such as 2025, got {value!r}")
    return value


def _since(days: int | None, today: dt.date | None, most: int) -> tuple[int | None, str | None, dt.date]:
    today = today or now().date()
    if not days:
        return None, None, today
    days = max(1, min(days, most))
    return days, (today - dt.timedelta(days=days)).isoformat(), today


def _data_as_of() -> dict:
    """Attached to every answer so an agent can say how current it is, and sees it when it isn't."""
    facts = db.freshness()
    out = {"newest_recall": facts["newest_recall"], "last_load_at": facts["last_load_at"]}
    warnings = quality.freshness_warnings(facts, now())
    if warnings:
        out["warnings"] = warnings
    return out


def _describe(scope: db.Scope, today: dt.date | None = None) -> dict:
    """Say back what was counted, so "2025" and "sold at" can't be misread."""
    out: dict = {}
    if scope.query:
        out["query"] = scope.query
    if scope.year:
        out["year"] = scope.year
        out["year_means"] = "calendar year of the announcement date"
    if scope.fiscal_year:
        fy = scope.fiscal_year
        out["fiscal_year"] = fy
        out["fiscal_year_means"] = f"CPSC fiscal year, October {fy - 1} to September {fy} (recall numbers {fy % 100:02d}-xxx)"
    if scope.since:
        out["announced"] = {"from": scope.since, "to": (today or now().date()).isoformat()}
    if scope.retailer:
        out["sold_at"] = scope.retailer
        out["sold_at_means"] = matching.MATCH_RULE
    return out


def _page(scope: db.Scope, limit: int, cursor: int, sort: str = "newest", today: dt.date | None = None,
          extra: dict | None = None) -> dict:
    """One page of results. `extra` is added before the size check so it counts toward the budget."""
    if sort not in db.SORTS:
        raise ValueError(f"sort must be one of {sorted(db.SORTS)}, got {sort!r}")
    limit = clamp_limit(limit)
    cursor = max(cursor or 0, 0)
    total, rows = db.search(scope, limit, cursor, sort)
    asked = len(rows)
    payload = {
        "total": total,
        "returned": asked,
        "next_cursor": cursor + asked,
        "trimmed": TRIMMED,
        "scope": _describe(scope, today),
        **(extra or {}),
        "results": rows,
        "data_as_of": _data_as_of(),
    }
    first = rows[:1]
    fit(payload)
    if not payload["results"]:
        payload["results"].extend(first)  # always make progress: an oversized page beats a stuck cursor
    kept = len(payload["results"])
    payload["returned"] = kept
    payload["next_cursor"] = cursor + kept  # by what was actually sent, so no row is skipped
    if kept == asked:
        del payload["trimmed"]
    if cursor + kept >= total:
        del payload["next_cursor"]
    return payload


def _brief(row: dict) -> dict:
    return {"recall_number": row["recall_number"], "recall_date": row["recall_date"],
            "title": row["title"][:120], "issue": row["issue"]}


def _sold_at_doubts(scope: db.Scope) -> dict | None:
    """Recalls a sold-at answer may have wrongly included or missed because the stored text is bad."""
    doubtful = db.sold_at_doubts(scope)
    matched = [d for d in doubtful if matching.matches(d["sold_at"], scope.retailer)]
    elsewhere = [
        d for d in doubtful
        if not matching.matches(d["sold_at"], scope.retailer)
        and (matching.matches(d["title"], scope.retailer) or matching.matches(d["description"], scope.retailer))
    ]
    if not matched and not elsewhere:
        return None
    return {
        "why": (
            "For these recalls the stored sold-at text is empty, cut off, or identical to the previous "
            "recall's, so they may be wrongly included or wrongly left out. Check them on cpsc.gov."
        ),
        "included_but_doubtful": {"count": len(matched), "examples": [_brief(d) for d in matched[:EXAMPLES]]},
        "left_out_but_name_the_retailer_elsewhere": {
            "count": len(elsewhere), "examples": [_brief(d) for d in elsewhere[:EXAMPLES]]},
    }


def _retailer(value: str) -> str:
    value = (value or "").strip()
    if matching.names_several(value):
        raise ValueError(f"Ask about one retailer at a time; {value!r} looks like several.")
    if len(matching.retailer_key(value)) < 2:
        raise ValueError("retailer is required, for example 'Amazon' or 'Walmart'")
    return value


# --- tools -------------------------------------------------------------------------------------

def search_recalls(query: str = "", year: int | None = None, limit: int = 20, cursor: int = 0,
                   sort: str = "newest", fiscal_year: int | None = None) -> dict:
    scope = db.Scope(query=query or "", year=_year(year), fiscal_year=_year(fiscal_year, "fiscal_year"))
    return _page(scope, limit, cursor, sort)


def count_recalls(query: str = "", year: int | None = None, fiscal_year: int | None = None) -> dict:
    scope = db.Scope(query=query or "", year=_year(year), fiscal_year=_year(fiscal_year, "fiscal_year"))
    return {"count": db.count(scope), "scope": _describe(scope), "data_as_of": _data_as_of()}


def get_recall(recall_number: str) -> dict:
    record = db.get(recall_number)
    if record is None:
        return {"found": False, "recall_number": recall_number}
    record["found"] = True
    return record


def recent_recalls(days: int = 30, limit: int = 20, cursor: int = 0, today: dt.date | None = None) -> dict:
    days, since, today = _since(days or 30, today, most=365)
    # `count` is kept for callers of v0.4, where it was the number of rows on the page.
    payload = _page(db.Scope(since=since), limit, cursor, today=today, extra={"days": days, "count": 10**9})
    payload["count"] = payload["total"]
    return payload


def recalls_sold_at(retailer: str, year: int | None = None, days: int | None = None,
                    limit: int = 20, cursor: int = 0, today: dt.date | None = None) -> dict:
    days, since, today = _since(days, today, most=3650)
    scope = db.Scope(retailer=_retailer(retailer), year=_year(year), since=since)
    doubts = None if cursor else _sold_at_doubts(scope)  # caveats once, on the first page
    payload = _page(scope, limit, cursor, today=today, extra={"sold_at_doubts": doubts} if doubts else None)
    if not payload["total"]:
        payload["hint"] = "No recall in scope names this retailer in its sold-at text. Check the spelling, or try search_recalls."
    return payload


def total_units(year: int | None = None, retailer: str = "", query: str = "",
                fiscal_year: int | None = None) -> dict:
    scope = db.Scope(
        query=query or "", year=_year(year), fiscal_year=_year(fiscal_year, "fiscal_year"),
        retailer=_retailer(retailer) if (retailer or "").strip() else "",
    )
    rows = db.units_rows(scope)
    counted = [r for r in rows if r["units"] is not None]
    flagged: dict[str, list[dict]] = {quality.INCOMPLETE: [], quality.EARLIER_RECALL: [], quality.OUTSIDE_US: []}
    for row in rows:
        for flag in quality.units_flags(row["units_text"]):
            flagged[flag].append(row)

    def examples(items: list[dict]) -> list[dict]:
        return [{"recall_number": r["recall_number"], "units": r["units"], "units_text": (r["units_text"] or "")[:200]}
                for r in items[:EXAMPLES]]

    caveats: list[dict] = []
    if scope.retailer:
        caveats.append({
            "issue": "per recall, not per retailer",
            "detail": (
                f"A recall that names {scope.retailer} and other sellers counts in full. This is the units "
                f"in recalls that name {scope.retailer}, not the units {scope.retailer} sold."
            ),
        })
    if flagged[quality.INCOMPLETE]:
        items = flagged[quality.INCOMPLETE]
        caveats.append({
            "issue": "undercount",
            "recalls": len(items),
            "detail": "The units text holds more than the one figure that was stored (several products, or a figure the loader misread), so the total is too low.",
            "examples": examples(items),
        })
    if flagged[quality.EARLIER_RECALL]:
        items = flagged[quality.EARLIER_RECALL]
        caveats.append({
            "issue": "possible double count",
            "recalls": len(items),
            "units_in_these_recalls": sum(r["units"] or 0 for r in items),
            "detail": "The units text refers to an earlier recall of the same product. Some of these units, not necessarily all, may also be counted under that recall.",
            "examples": examples(items),
        })
    if flagged[quality.OUTSIDE_US]:
        caveats.append({
            "issue": "US only",
            "recalls": len(flagged[quality.OUTSIDE_US]),
            "detail": "Units sold in Canada or Mexico are mentioned in the units text and are not in the total.",
        })

    payload = {
        "total_units": sum(r["units"] for r in counted),
        "recalls_counted": len(counted),
        "recalls_without_a_units_figure": len(rows) - len(counted),
        "how_to_read": "US units as CPSC announced them, one figure per recall. Report the total as approximate.",
        "scope": _describe(scope),
        "largest": [
            {"recall_number": r["recall_number"], "title": r["title"], "recall_date": r["recall_date"],
             "units": r["units"], "units_text": (r["units_text"] or "")[:200]}
            for r in counted[:EXAMPLES]
        ],
        "caveats": caveats,
        "data_as_of": _data_as_of(),
    }
    if scope.retailer:
        doubts = _sold_at_doubts(scope)
        if doubts:
            payload["sold_at_doubts"] = doubts
        if not rows:
            payload["hint"] = "No recall in scope names this retailer in its sold-at text. Check the spelling."
    return payload


def add_note(recall_number: str, note: str, author: str = "agent") -> dict:
    note = (note or "").strip()
    if not note:
        return {"saved": False, "error": "note is empty"}
    if len(note) > MAX_NOTE_CHARS:
        return {"saved": False, "error": f"note is {len(note)} characters; the limit is {MAX_NOTE_CHARS}"}
    saved = db.add_note(recall_number, note, (author or "agent").strip() or "agent")
    if saved is None:
        return {"saved": False, "error": f"No recall numbered {recall_number!r} in the data. Nothing was saved."}
    return {"saved": True, **saved}


def server_status() -> dict:
    facts = db.status()
    return {**facts, "warnings": quality.freshness_warnings(facts, now()), "source": SOURCE}
