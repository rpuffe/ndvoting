"""Audit + validation for the ballot-measure diff.

Produces three artifacts:
1. canonical_ballot_measures.md — all SOS local measures grouped by county,
   with full question text. This is what the doc would look like if generated
   purely from SOS data (after filters).
2. audit_report.md — everything that got filtered and why, plus the list of
   strong match pairs for human sanity-check.
3. Console output — high-level counts with expected-vs-actual.
"""
from pathlib import Path

import pandas as pd

from diff_ballot_measures import (
    CSV_PATH,
    MD_PATH,
    build_sos_records,
    load_sos,
    match,
    parse_markdown,
)

ROOT = Path(__file__).parent
CANONICAL_PATH = ROOT / "canonical_ballot_measures.md"
AUDIT_PATH = ROOT / "audit_report.md"


def canonical_doc(sos_records):
    by_county: dict[str, list] = {}
    for r in sos_records:
        for c in r["counties"]:
            by_county.setdefault(c, []).append(r)

    lines = [
        "# Canonical Local Ballot Measures (SOS-derived)",
        "",
        "Generated directly from parsed_ballots.csv after filtering:",
        "- dropped statewide Constitutional Measures",
        "- dropped Publication-of-minutes / Official-Newspaper measures",
        "",
        f"Total unique measures: **{len(sos_records)}**  ",
        f"Counties represented: **{len(by_county)}**",
        "",
        "Cross-county measures (e.g. Oakes School District) are listed under each county.",
        "",
    ]
    for county in sorted(by_county):
        lines.append(f"## {county} County")
        lines.append("")
        for r in sorted(by_county[county], key=lambda x: x["title"].lower()):
            lines.append(f"**{r['title']}**  ")
            q = r["question"].strip()
            if q:
                lines.append(q)
            else:
                lines.append("_(no question text in SOS data)_")
            if len(r["counties"]) > 1:
                others = [c for c in r["counties"] if c != county]
                lines.append(f"_Also on: {', '.join(others)}_")
            lines.append(f"[Sample ballot]({r['sample_ballot_url']})")
            lines.append("")
    return "\n".join(lines)


def audit_doc():
    df = pd.read_csv(CSV_PATH)
    bm = df[df["is_ballot_measure"].eq(True)].copy()
    bm["candidates"] = bm["candidates"].fillna("")

    total_measure_rows = len(bm)

    # Replicate filters so we can report what each one dropped
    statewide = bm[bm["contest_name"].str.contains("Constitutional Measure", case=False, na=False)]
    after_statewide = bm.drop(statewide.index)

    title_pat = r"Publication of|Official Newspaper|Minutes"
    title_filtered = after_statewide[after_statewide["contest_name"].str.contains(title_pat, case=False, na=False, regex=True)]
    after_title = after_statewide.drop(title_filtered.index)

    question_pat = r"publish(?:ed)?\s+(?:the\s+)?(?:school\s+board\s+)?minutes|publication\s+of\s+(?:the\s+)?minutes|official\s+(?:city\s+)?newspaper"
    question_filtered = after_title[after_title["candidates"].str.contains(question_pat, case=False, na=False, regex=True)]
    after_question = after_title.drop(question_filtered.index)

    # Dedupe
    after_question["title_key"] = after_question["ballot_measure_title"].fillna(after_question["contest_name"])
    unique = after_question.drop_duplicates(subset=["county", "title_key"])

    lines = ["# Audit Report", ""]
    lines.append(f"- Total rows where `is_ballot_measure == True`: **{total_measure_rows}**")
    lines.append(f"- Unique (county, title) before filtering: **{bm.assign(k=bm['ballot_measure_title'].fillna(bm['contest_name'])).drop_duplicates(['county','k']).shape[0]}**")
    lines.append(f"- Statewide Constitutional rows dropped: **{len(statewide)}** ({statewide['contest_name'].nunique()} unique)")
    lines.append(f"- Title-based minutes/newspaper rows dropped: **{len(title_filtered)}** ({title_filtered['contest_name'].nunique()} unique)")
    lines.append(f"- Content-based minutes rows dropped (title looked generic, question was a minutes measure): **{len(question_filtered)}** ({question_filtered['contest_name'].nunique()} unique)")
    lines.append(f"- Final unique measures after all filters + dedupe: **{len(unique)}**")
    lines.append("")

    lines.append("## Statewide measures dropped")
    lines.append("")
    for name in sorted(statewide["contest_name"].unique()):
        count = (statewide["contest_name"] == name).sum()
        lines.append(f"- {name} ({count} rows)")
    lines.append("")

    lines.append("## Title-filtered (minutes / official newspaper)")
    lines.append("")
    grouped = title_filtered.drop_duplicates(subset=["county", "contest_name"])
    for _, r in grouped.iterrows():
        lines.append(f"- **{r['county']}**: {r['contest_name']}")
    lines.append("")

    lines.append("## Content-filtered (generic title, minutes question)")
    lines.append("")
    lines.append("These are rows whose `contest_name` didn't trigger the title filter but whose question text is clearly a minutes-publication measure. Worth double-checking.")
    lines.append("")
    grouped_q = question_filtered.drop_duplicates(subset=["county", "contest_name"])
    for _, r in grouped_q.iterrows():
        snippet = (r["candidates"][:200] + "...") if len(r["candidates"]) > 200 else r["candidates"]
        lines.append(f"- **{r['county']}**: {r['contest_name']}")
        lines.append(f"  - Question: {snippet}")
    lines.append("")

    # Match pairs for sanity-check
    md = parse_markdown(MD_PATH)
    sos_df = load_sos(CSV_PATH)
    sos_records = build_sos_records(sos_df)
    strong, weak, md_un, sos_un = match(md, sos_records)

    lines.append("## Strong match pairs (sanity-check these)")
    lines.append("")
    lines.append(f"{len(strong)} pairs. Low-score matches are listed first so you can spot-check for false positives.")
    lines.append("")
    for i, j, sc in sorted(strong, key=lambda x: x[2]):
        m = md[i]
        s = sos_records[j]
        lines.append(f"- score={sc:.2f} — MD: **{m['title']}** ({m['county_hint']}) ⇄ SOS: **{s['title']}** ({', '.join(s['counties'])})")
    lines.append("")

    return lines, {
        "total_rows": total_measure_rows,
        "statewide_dropped_unique": statewide["contest_name"].nunique(),
        "title_filter_unique": title_filtered.drop_duplicates(["county", "contest_name"]).shape[0],
        "content_filter_unique": question_filtered.drop_duplicates(["county", "contest_name"]).shape[0],
        "final_unique": len(unique),
        "strong": len(strong),
        "weak": len(weak),
        "missing": len(sos_un),
        "extras": len(md_un),
        "counties": unique["county"].nunique(),
    }


def main():
    sos_df = load_sos(CSV_PATH)
    sos_records = build_sos_records(sos_df)

    CANONICAL_PATH.write_text(canonical_doc(sos_records))

    audit_lines, stats = audit_doc()
    AUDIT_PATH.write_text("\n".join(audit_lines))

    print("=" * 60)
    print("VALIDATION SUMMARY")
    print("=" * 60)
    print(f"Total ballot-measure rows in CSV: {stats['total_rows']}")
    print(f"Statewide Constitutional (unique): {stats['statewide_dropped_unique']} (expected: 1)")
    print(f"Title-filter dropped (unique): {stats['title_filter_unique']}")
    print(f"Content-filter dropped (unique): {stats['content_filter_unique']}")
    print(f"Final unique local measures: {stats['final_unique']} (prompt expected ~71)")
    print(f"Counties with measures: {stats['counties']} (prompt expected ~30)")
    print(f"After cross-county dedupe (title_key only): {len(sos_records)}")
    print()
    print(f"Matches: strong={stats['strong']}, weak={stats['weak']}, missing-from-MD={stats['missing']}, extras-in-MD={stats['extras']}")
    print()
    print(f"Wrote: {CANONICAL_PATH.name}, {AUDIT_PATH.name}")


if __name__ == "__main__":
    main()
