# Handoff notes: recalls server

## Update from the new owner (v0.5)

The short answer on readiness is in `NOTE.md`. This section is for whoever maintains the code next.
The original notes follow unchanged; where they disagree with this section, this section is right.

### Tools now (eight)

- `recalls_sold_at` (new): recalls whose "sold at" text names a retailer. `total` is the count.
- `total_units` (new): units recalled for a year, a retailer, a text query, or a combination, with
  the five largest recalls and the caveats on the total.
- `search_recalls`, `count_recalls`, `recent_recalls`, `get_recall`, `add_note`, `server_status`:
  as before, with the fixes below.

### What was wrong in v0.4

| Claim in the notes below | What I found |
|---|---|
| "Checked the year filter against the CPSC site for 2025. Counts matched." | The filter matched the recall-number prefix, which is CPSC's fiscal year (October to September). cpsc.gov groups its recall pages by fiscal year too (27-010, announced October 2026, lives under `/Recalls/2027/`), which is probably why the check agreed. For 2025: 341 by fiscal year, 411 by announcement date. `year` is now the calendar year; `fiscal_year` keeps the old meaning. |
| "Paged through a large search to make sure the cursor works." | The cursor advanced by `limit` even when the size cap had trimmed the page, so the trimmed rows were never returned: 117 of 1,475 skipped at the default limit, 913 at limit 50. It now advances by the rows actually sent. |
| "Tried searches for Amazon and Walmart. Results looked right." | Search also matches titles, so "Walmart" counted recalls merely titled "Walmart Recalls ...". Sold-at questions now have their own tool that matches only the sold-at text, on whole names. |
| "The load has been green every night." | It has, and the data still stopped on 2026-11-05. See Data below. |

Also fixed: a note added as "27-010" was stored under that text and never shown on the recall;
notes on recalls that don't exist were accepted; `recent_recalls` reported the page size as its
count; the size cap measured compact JSON while the SDK sends indented JSON (about 15% larger).

### Data: what the loader gets wrong

I can't fix these here. The server reports them instead, so answers carry the doubt with them.

- **Stale.** Newest recall 2026-11-05; last load 2026-11-19, status "ok". Loads run after
  2026-11-06 claim 19 rows written that are not in the table. `data_as_of` on every answer and
  `server_status` now warn about this.
- **Sold-at text.** 27 recalls: 18 identical to the previous recall's text, 8 cut off before the
  retailer ("The play kitchens were sold"), 1 empty. Checked two on cpsc.gov: 25-351 (really
  Walmart.com, stored as Amazon) and 26-104 (really Amazon, stored as "Spartan dealers").
  Not every identical pair is wrong: some are the same seller's sibling recalls. `sold_at_doubts`
  lists them rather than guessing.
- **Units.** `units` is the first figure in `units_text`. Wrong for multi-product recalls (10) and
  for CPSC's typo "About 17, 370" (24-018, stored as 17). 40 recalls refer to an earlier recall
  of the same units. 338 mention Canada or Mexico units that are not counted.

### How to check it yourself

```
python -m unittest discover -s tests -t .      # 72 tests, about 35 seconds
python scripts/check_team_questions.py         # the five team questions, each verified by SQL
```

`tests/test_real_data.py` compares every tool with independently written SQL on the snapshot.
`SnapshotFindings` in that file pins the data faults above; delete it once the loader is fixed.
`tests/test_server.py` starts `server.py` and talks MCP to it. All of them work on a temporary
copy, so nothing writes to `data/recalls.db`.

### Still open

- Notes live in the same file the nightly job loads. If the job replaces the file, notes are lost.
- The SDK sends each result twice (text and structured). The cap covers the text only.
- Retailer matching scans every row. Fine at 1,475 rows; revisit if the table grows a lot.
- Related chains are not merged (Walmart does not include Sam's Club). Ask the consumers.
- A retailer name also matches longer names that contain it (Nordstrom matches Nordstrom Rack),
  and a name that is an ordinary word can match a place ("Gap" matches "stores in Gap,
  Pennsylvania"). The tool descriptions say so. A curated retailer list would fix both.
- `get_recall` is not size-capped: a recall with many long notes can exceed the limit.
- Notes still can't be edited or deleted.

---

## Original notes (v0.4, previous owner)

Written on my last day on the team. Sorry it's brief.

## What it is

An MCP server that lets other teams' agents look up product recalls. Six tools:

- `search_recalls`: search with optional year, paged
- `count_recalls`: same filters, returns a count
- `get_recall`: one recall with its notes
- `recent_recalls`: the last N days
- `add_note`: attach a note to a recall
- `server_status`: row count and last load

Code is in `recalls_server/`. `server.py` wires the tools to MCP. Tests are in `tests/`.

## Data

`data/recalls.db` is SQLite. The loader is a nightly job in the data-platform repo. It pulls the
public CPSC recall feed and upserts into the `recalls` table. Each run writes a row to `load_log`.
I copied last night's snapshot into this repo so you have something to run against.

The loader keeps the original units wording in `units_text` and a parsed number in `units`. It
also tidies the "sold at" text.

## What I verified

- All tests pass.
- Connected it to Claude Code and tried searches for Amazon and Walmart. Results looked right.
- Checked the year filter against the CPSC site for 2025. Counts matched.
- Paged through a large search to make sure the cursor works.
- The load has been green every night since I set it up.

## Known gaps

- No way to total units, and no direct "sold at" lookup. That is what Dana is asking for.
- Notes can't be edited or deleted.
- Responses are capped in `limits.py` because one client was choking on large results.
