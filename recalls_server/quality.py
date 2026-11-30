"""Checks that tell an agent how far to trust an answer.

Nothing here changes the data. Each check looks at what the nightly loader stored and reports
where the stored value is known to be shaky, so a caller can say "about" or "at least" instead of
repeating a wrong number with confidence.
"""
from __future__ import annotations

import datetime as dt
import re

# --- units -------------------------------------------------------------------------------------
# The loader stores the first figure of CPSC's units text in `units`. That is right for
# "About 2,650" and wrong, or at least incomplete, for the shapes below.

INCOMPLETE = "stored_figure_incomplete"  # "About 75,400 X and about 119,000 Y": only 75,400 is stored.
#                                          Also CPSC's own typo "About 17, 370" (stored as 17), and a
#                                          figure in words ("1.2 million" would be stored as 1).
EARLIER_RECALL = "earlier_recall"        # "(About 32,000 were previously recalled in March 2022)"
OUTSIDE_US = "outside_us"                # "(In addition, about 350 were sold in Canada)"

_PARENTHESES = re.compile(r"\([^)]*\)")
# A quantity, but not a size such as the 13 in "13-Drawer Dressers".
_FIGURE = re.compile(r"(?<![\w.,-])\d[\d,]*(?:\.\d+)?(?![\d,]*-?[A-Za-z])(?!\s*-\s*[A-Za-z])")
_SCALE_WORD = re.compile(r"\b(?:thousand|million|billion)\b", re.I)
_BARE_YEAR = re.compile(r"(?:19|20)\d{2}")  # "sold since 2019" is a year; CPSC writes quantities as "2,019"
_EARLIER = re.compile(
    r"previously recalled|original recall|re-?announc|\bexpand(?:s|ed|ing)?\b|\bexpansion\b|"
    r"\b(?:was|were|been) recalled\b|\brecalled (?:in|on)\b",
    re.I,
)
_OUTSIDE_US = re.compile(r"\b(?:canada|mexico)\b", re.I)


def units_flags(units_text: str | None) -> list[str]:
    text = units_text or ""
    flags = []
    # Count figures in the headline part only: drop asides, and anything about an earlier recall.
    headline = _PARENTHESES.sub(" ", text)
    earlier = _EARLIER.search(headline)
    if earlier:
        headline = headline[: earlier.start()]
    figures = [f for f in _FIGURE.findall(headline) if not _BARE_YEAR.fullmatch(f)]
    if len(figures) > 1 or _SCALE_WORD.search(headline):
        flags.append(INCOMPLETE)
    if _EARLIER.search(text):
        flags.append(EARLIER_RECALL)
    if _OUTSIDE_US.search(text):
        flags.append(OUTSIDE_US)
    return flags


# --- sold at -----------------------------------------------------------------------------------
# The loader "tidies" the sold-at text. In the snapshot that left some rows empty, some cut off
# mid-sentence ("The play kitchens were sold"), and some holding the previous recall's text.

def sold_at_issue(sold_at: str | None, previous_sold_at: str | None) -> str | None:
    """Why this row's sold-at text can't be trusted, or None. Also registered as a SQL function."""
    text = (sold_at or "").strip()
    if not text:
        return "empty"
    if re.search(r"\bsold$", text):
        return "cut off before the retailer"
    if len(text) >= 25 and text == (previous_sold_at or "").strip():
        return "identical to the previous recall's text"
    return None


# --- freshness ---------------------------------------------------------------------------------

LOAD_OVERDUE_HOURS = 36   # the load is nightly; allow one late run
QUIET_DAYS = 10           # CPSC publishes most weeks; ten days with nothing new is unusual


def _parse_time(value: str | None) -> dt.datetime | None:
    """Read a date or timestamp written by the loader. None if it is missing or unreadable: a
    warning check must never be the thing that takes the server down."""
    try:
        parsed = dt.datetime.fromisoformat((value or "").replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=dt.timezone.utc)


def _ago(age: dt.timedelta) -> str:
    hours = int(age.total_seconds() // 3600)
    return f"{hours} hours" if hours < 72 else f"{age.days} days"


def freshness_warnings(facts: dict, now: dt.datetime) -> list[str]:
    """Turn the raw facts from db.freshness() into plain-language warnings."""
    warnings = []
    last_load = facts.get("last_load_at")
    if not last_load:
        warnings.append("No load has ever been recorded.")
    else:
        if facts.get("last_load_status") != "ok":
            warnings.append(f"The last load ({last_load}) ended with status '{facts.get('last_load_status')}'.")
        ran = _parse_time(last_load)
        if ran is None:
            warnings.append(f"The last load time ({last_load!r}) could not be read, so its age is unknown.")
        elif now - ran > dt.timedelta(hours=LOAD_OVERDUE_HOURS):
            warnings.append(f"The nightly load last ran {last_load}, {_ago(now - ran)} ago.")
    newest = facts.get("newest_recall")
    newest_day = _parse_time(newest)
    if newest and newest_day is None:
        warnings.append(f"The newest recall date ({newest!r}) could not be read, so the data's age is unknown.")
    if newest_day:
        quiet = (now.date() - newest_day.date()).days
        if quiet > QUIET_DAYS:
            warnings.append(
                f"The newest recall in the data is dated {newest}, {quiet} days ago. "
                "Anything CPSC announced after that date is missing."
            )
    unseen = facts.get("unseen_upserts")
    if unseen:
        warnings.append(
            f"Later loads report {unseen} row{'' if unseen == 1 else 's'} written, but no recall has been "
            f"added or changed since {facts.get('newest_change')}. A load marked 'ok' is not proof of fresh data."
        )
    return warnings
