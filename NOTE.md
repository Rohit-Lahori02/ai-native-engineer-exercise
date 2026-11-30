# Note for Dana

**Ready for Monday? No.** Both capabilities work (`recalls_sold_at`, `total_units`) and four bugs
in v0.4 are fixed, but the data can't be relied on unattended. The cause is in the loader, which
I don't have.

- **The data stopped on 5 November and nothing noticed.** The load log says "ok" nightly through
  19 November, and loads after the 6th claim 19 rows written. None are in the table.
- **The loader damages "sold at" text** in 27 of 1,475 recalls. Confirmed on cpsc.gov: 25-351 was
  sold on Walmart.com and is stored as Amazon.
- **Unit totals are approximate.** Only the first figure is stored: 10 recalls undercount
  (24-018 is stored as 17, should be 17,370) and 40 overlap an earlier recall.

Search, count and total answers now carry these as warnings, so an agent can't pass off a stale
or shaky number as fact. Safe today: lookups and counts for January 2023 to 5 November 2026, read with those caveats.

**Checked.** 72 tests pass, the original 15 unchanged. Every tool answer compared with separately
written SQL on the real snapshot. Paging walked to the last row (v0.4 silently skipped 117 of
1,475). Server driven over MCP stdio. A headless agent asked the five questions: right tool each
time, caveats passed on. Three recalls compared with cpsc.gov.

**Not checked.** Completeness before 5 November beyond those three recalls. Other clients' size
limits. Concurrent note writes. Anything inside the loader.

**Questions, and what I assumed.**
- "2025": calendar or CPSC fiscal year (411 vs 341 recalls)? Assumed calendar; `fiscal_year` is offered too.
- Units "sold at X" are per recall, not per retailer. Assumed the total for recalls naming X, US units only.
- Does Walmart include Sam's Club? Assumed no.
- Does the nightly load replace the database file, wiping notes? Assumed no.
- Who owns the loader and its alerting?

**AI tools.** Claude Code (Claude Fable 5.2) read the repo, profiled the data, wrote the code and
tests, and ran a second agent as reviewer. [ADD: what you reviewed or decided yourself, and time spent.]
