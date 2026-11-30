# Note for Dana

**Ready for Monday? No.** Both things you asked for work (`recalls_sold_at`, `total_units`), but
the data can't be relied on unattended. The cause is in the loader, which I don't have.

- **The data stopped on 5 November and nothing noticed.** Recalls come out weekly on Thursdays;
  12 and 19 November are missing. The load log shows 80 nightly runs, all "ok".
- **"Sold at" text is damaged in 27 of 1,475 recalls.** cpsc.gov says 25-351 was sold on
  Walmart.com; it is stored as Amazon.
- **Unit totals are approximate.** Only the first figure is stored, so 10 recalls undercount
  (24-018 is stored as 17, should be 17,370).

Answers now carry these as warnings. Safe today: lookups and counts up to 5 November.

**Checked.**
- The original code against the real data. Its 15 tests pass but use 10 made-up rows. On the
  real snapshot: paging returned 197 of 585 Amazon results (limit 50); a note added to 27-010 never showed;
  the 2025 count was 341 when 411 recalls were announced in 2025; `recent_recalls` reported 50
  for the past year when there were 551. All fixed.
- The new code. 72 tests pass. Every tool answer is compared with separately written SQL on the
  real snapshot. An agent given the five questions picked the right tool each time.

**Not checked.**
- Whether the data matches cpsc.gov. Three recalls were compared; staleness is judged from the
  weekly pattern, not from the source.
- The loader. I can't confirm it updates rows rather than replacing the file, which would
  delete notes.
- Retailer matching beyond common names. Parent companies (Sam's Club under Walmart) are not
  merged, and the 27 damaged records are flagged, not corrected.

**Questions, and what I assumed.**
- "2025": calendar or CPSC fiscal year (411 vs 341)? Assumed calendar; `fiscal_year` is offered too.
- Units "sold at X": assumed the total for recalls naming X, not X's own sales, US only.
- Does Walmart include Sam's Club? Assumed no.
- Who owns the loader and its alerting?

**AI tools.** Claude Code (Claude Fable 5.2) read the repo, profiled the data, wrote the code and
tests, and ran a second agent as reviewer. I reviewed the findings above. Time: a little more
than 45 minutes.
