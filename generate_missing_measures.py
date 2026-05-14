"""Generate a paste-ready markdown scaffold of SOS measures missing from the
volunteer-collected doc, using the same formatting as the existing doc."""
import json
from pathlib import Path

import pandas as pd

from diff_ballot_measures import (
    MD_PATH, CSV_PATH, build_sos_records, load_sos, match, parse_markdown,
)

OUT_PATH = Path(__file__).parent / "missing_measures_to_add.md"


def main():
    md = parse_markdown(MD_PATH)
    sos_df = load_sos(CSV_PATH)
    sos_records = build_sos_records(sos_df)

    _, _, _, sos_unmatched = match(md, sos_records)

    # Group missing by county (use first county if measure spans multiple)
    missing = [sos_records[j] for j in sos_unmatched]
    # Skip the 'Yes' Rolette data oddity — flag separately
    oddities = [r for r in missing if r["title"].strip().lower() in {"yes", "no"}]
    missing = [r for r in missing if r not in oddities]

    by_county: dict[str, list] = {}
    for r in missing:
        county = r["counties"][0]
        by_county.setdefault(county, []).append(r)

    lines = ["# Missing Ballot Measures — Paste-Ready Scaffold", ""]
    lines.append(f"These {len(missing)} measures appear on SOS sample ballots but are not in the volunteer doc.")
    lines.append("Each block is formatted to match the existing doc — copy and paste into the appropriate section.")
    lines.append("")

    for county in sorted(by_county):
        lines.append(f"**{county} County:**")
        lines.append("")
        for r in by_county[county]:
            lines.append(f"**{r['title']}**  ")
            question = r["question"].strip()
            if question:
                lines.append(question)
            else:
                lines.append(f"_TODO: question text not in SOS data — see {r['sample_ballot_url']}_")
            if len(r["counties"]) > 1:
                lines.append(f"_(Also on ballots in: {', '.join(r['counties'][1:])})_")
            lines.append(f"[Sample ballot]({r['sample_ballot_url']})")
            lines.append("")

    if oddities:
        lines.append("---")
        lines.append("## Ambiguous / likely SOS data errors")
        lines.append("")
        for r in oddities:
            lines.append(f"- **{r['title']}** — county: {', '.join(r['counties'])} — {r['sample_ballot_url']}")
        lines.append("")

    OUT_PATH.write_text("\n".join(lines))
    print(f"Wrote {len(missing)} measures across {len(by_county)} counties to {OUT_PATH}")
    if oddities:
        print(f"Flagged {len(oddities)} oddities (Rolette 'Yes'-style data errors)")


if __name__ == "__main__":
    main()
