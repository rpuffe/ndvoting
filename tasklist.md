Here's the task list, roughly in priority order:
Data gaps to fix (re-scrape)

Re-scrape Rolette County. Zero SOS data came back — the session almost certainly expired during the statewide run. Re-run the scraper targeting just Rolette County, then re-run the parser and comparison. This affects 15 unmatched master list races and 23 candidate rows.
Re-scrape McLean County city-level contests. County-wide races came through but city contests (Garrison, Max, Turtle Lake, Underwood, Wilton, etc.) are missing. Likely a precinct coverage issue — the discovery step may not have found all McLean precincts. Check all_valid_precincts.json to see how many McLean precincts were discovered vs expected.
Investigate the Burleigh (2), LaMoure (3), and Mercer (1) unmatched races. Small numbers — could be naming mismatches the fuzzy matcher missed rather than actual scrape failures. Check manually before re-scraping.
Fix the 18 empty-county rows in parsed_ballots.csv. These precincts are missing their county metadata. The precinct ID encodes the county number, so you can backfill from the precinct-to-county mapping in all_valid_precincts.json.

Data quality issues to resolve

Fix the candidate semicolon parsing. The Phase 2 parser is undercounting candidates because of inconsistent semicolon separation. This makes candidate count comparisons unreliable. Worth fixing before handoff so the "candidate count mismatch" flags in the validation report are trustworthy.
Fix the truncated contest names. You noted earlier that "Judge of the District Court No. 1 Unexpired 4" was getting cut off. If that wasn't fixed yet, do it now — it'll cause matching failures for judicial races.