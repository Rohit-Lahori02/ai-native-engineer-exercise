"""Match a retailer name against CPSC's free-text "sold at" field.

The field is prose ("Walmart stores nationwide and online at www.amazon.com from ..."), so a plain
substring search is both too loose (it also hits titles such as "Walmart Recalls ...", and
"Target" would hit "targeted") and too strict ("Walmart" misses "Wal-Mart", "TJ Maxx" misses
"T.J. Maxx" and "TJMaxx"). Here a retailer matches when its name appears as a whole name, written
as a name (capitalised, or as a web address), ignoring punctuation and spacing inside it.

Known limits, stated in MATCH_RULE so agents can pass them on: a name also matches a longer name
that contains it ("Nordstrom" matches "Nordstrom Rack"), and a name that is an ordinary word
("Gap", "Apple") can match a place or another firm ("stores in Gap, Pennsylvania").
"""
from __future__ import annotations

import functools
import re

MATCH_RULE = (
    "Matched against the 'sold at' text only (not titles), as a capitalised whole name or web "
    "address, ignoring punctuation and spacing: Amazon = Amazon.com, Walmart = Wal-Mart, "
    "Kohls = Kohl's. A name also matches longer names that contain it (Nordstrom matches "
    "Nordstrom Rack). Different names are not merged (Walmart excludes Sam's Club)."
)

_TLD = r"\.(?:com|net|org|us|co)\b"
# What may sit between two letters of one retailer name: punctuation, spaces, "&", or the word "and".
_INSIDE_NAME = r"(?:[\s.'’‘`\-&+]|(?<=\s)and(?=\s))*"
# Words people add that the sold-at text usually leaves out.
_SUFFIXES = {"inc", "llc", "co", "corp", "corporation", "company", "store", "stores", "wholesale"}
# The feed sometimes drops the space after "at": "online atAmazon.com", "atwww.roomandboard.com".
_STUCK_AT = re.compile(r"\bat(?=[A-Z]|www\.)")


def names_several(retailer: str) -> bool:
    """True if the text looks like a list ("Amazon.com and Walmart.com", "Costco / Sam's Club")."""
    return bool(re.search(r"[,;/|]|\s+or\s+", retailer or "")) or len(re.findall(_TLD, retailer or "", re.I)) > 1


def retailer_key(retailer: str) -> str:
    """The letters and digits that identify a retailer: 'www.Amazon.com' -> 'amazon',
    "Kohl's" -> 'kohls', 'T.J. Maxx' -> 'tjmaxx', 'Bed Bath and Beyond' -> 'bedbathbeyond',
    'The Home Depot' -> 'homedepot', 'Tractor Supply Co.' -> 'tractorsupply'."""
    name = (retailer or "").strip().lower()
    name = re.sub(r"^(?:https?://)?(?:www\.)?", "", name)
    name = re.sub(_TLD, " ", name)
    words = [re.sub(r"[^a-z0-9]", "", word) for word in name.split()]
    words = [word for word in words if word and word != "and"]
    if len(words) > 1 and words[0] == "the":
        words = words[1:]
    while len(words) > 1 and words[-1] in _SUFFIXES:
        words.pop()
    return "".join(words)


@functools.lru_cache(maxsize=256)
def _pattern(key: str) -> re.Pattern[str]:
    body = _INSIDE_NAME.join(re.escape(ch) for ch in key)
    return re.compile(rf"(?<![A-Za-z0-9]){body}(?![A-Za-z0-9])", re.I)


def _written_as_a_name(text: str, found: re.Match[str]) -> bool:
    """Retailers are capitalised ("At Home") or given as a web address ("amazon.com"). Ordinary
    prose is not ("sold at home shows", "other home goods stores")."""
    span = found.group(0)
    if span[0].isupper() or span[0].isdigit() or (len(span) > 1 and span[1].isupper()):  # eBay
        return True
    before = text[max(0, found.start() - 4): found.start()].lower()
    return before.endswith(("www.", "//")) or re.match(_TLD, text[found.end():], re.I) is not None


def matches(text: str | None, retailer: str | None) -> bool:
    """True if `retailer` is named in `text`. Also registered as a SQL function."""
    key = retailer_key(retailer or "")
    if not text or len(key) < 2:
        return False
    text = _STUCK_AT.sub("at ", text)
    return any(_written_as_a_name(text, found) for found in _pattern(key).finditer(text))
