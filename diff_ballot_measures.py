"""Compare volunteer-collected markdown measures against SOS parsed_ballots.csv."""
import re
from difflib import SequenceMatcher
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).parent
MD_PATH = ROOT / "June 2026 Local Ballot Measures.md"
CSV_PATH = ROOT / "parsed_ballots.csv"
OUT_PATH = ROOT / "ballot_measures_diff.md"


# --- Parse markdown ---------------------------------------------------------

def parse_markdown(path: Path):
    text = path.read_text()
    # Start after the "June 9 Ballot Measures:" line
    marker = "**June 9 Ballot Measures:**"
    idx = text.find(marker)
    if idx == -1:
        raise RuntimeError("Marker not found")
    body = text[idx + len(marker):]

    entries = []
    current_county = None  # tracks county headers like "**Burleigh County:**"
    current_city = None    # tracks city headers like "**Pembina City**"
    current_title = None
    current_body: list[str] = []

    county_header_re = re.compile(r"^\*\*([A-Z][A-Za-z ]+ County):?\*\*\s*$", re.IGNORECASE)
    city_header_re = re.compile(r"^\*\*([A-Z][A-Za-z ]+ City)\*\*\s*$")
    # Bold title line that looks like a measure title
    bold_title_re = re.compile(r"^\*\*(.+?)\*\*\s*$")
    # Also handle unbolded "City Measure" lines like "Minot City Measure No. 1"
    plain_title_re = re.compile(r"^([A-Z][A-Za-z .'#/\-]+(?:City|County|School District|Measure).*Measure.*No\. ?[\w\-]+.*)$")
    # And Pembina-style "Pembina City Measure No. 2026-1 Shall ..." — also
    # matches bare "Measure No. 2026-2 Shall ..." when a city header is active.
    inline_title_re = re.compile(r"^([A-Za-z][A-Za-z .'#/\-]*Measure No\. ?[\w\-]+)\s+(.+)$")
    bare_measure_re = re.compile(r"^(Measure No\. ?[\w\-]+)\s+(.+)$")

    def flush():
        nonlocal current_title, current_body
        if current_title:
            entries.append({
                "title": current_title.strip(),
                "text": " ".join(current_body).strip(),
                "county_hint": current_county,
                "city_hint": current_city,
            })
        current_title = None
        current_body = []

    lines = body.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i].strip()
        if not line:
            i += 1
            continue

        m = county_header_re.match(line)
        if m:
            flush()
            current_county = m.group(1).strip()
            current_city = None
            i += 1
            continue

        m = city_header_re.match(line)
        if m:
            flush()
            current_city = m.group(1).strip()
            i += 1
            continue

        m = bold_title_re.match(line)
        if m:
            inner = m.group(1).strip()
            # Skip "Yes - ..." explainer text
            if inner.lower().startswith("yes -") or inner.lower().startswith("no -"):
                i += 1
                continue
            # "LaMoure County EMS County Measure" may span two bold lines
            # (title on one, "No. 1" on next)
            if inner.endswith("Measure") and i + 1 < len(lines):
                next_line = lines[i + 1].strip()
                m2 = bold_title_re.match(next_line)
                if m2 and m2.group(1).strip().startswith("No."):
                    inner = f"{inner} {m2.group(1).strip()}"
                    i += 1
            flush()
            current_title = inner
            i += 1
            continue

        # Inline title like "Pembina City Measure No. 2026-1 Shall ..."
        m = inline_title_re.match(line)
        if m:
            flush()
            current_title = m.group(1).strip()
            current_body.append(m.group(2).strip())
            i += 1
            continue

        # Bare "Measure No. 2026-2 Shall ..." under an active city header.
        m = bare_measure_re.match(line)
        if m and current_city:
            flush()
            current_title = f"{current_city} {m.group(1).strip()}"
            current_body.append(m.group(2).strip())
            i += 1
            continue

        # Plain (unbolded) title-looking line
        m = plain_title_re.match(line)
        if m and "Yes -" not in line and "No -" not in line:
            flush()
            current_title = m.group(1).strip()
            i += 1
            continue

        # Skip Yes/No explainer lines
        low = line.lower()
        if low.startswith("yes -") or low.startswith("yes \\-") or low.startswith("no -") or low.startswith("no \\-"):
            i += 1
            continue

        if current_title:
            current_body.append(line)
        i += 1

    flush()
    return entries


# --- Load SOS ---------------------------------------------------------------

def load_sos(path: Path):
    df = pd.read_csv(path)
    bm = df[df["is_ballot_measure"].eq(True)].copy()
    bm["candidates"] = bm["candidates"].fillna("")
    # Filter: drop statewide constitutional measures
    bm = bm[~bm["contest_name"].str.contains("Constitutional Measure", case=False, na=False)]
    # Filter: drop publication of minutes / official newspaper — check title AND
    # the question text (some titles are generic like "School District Measure
    # No. 1" but the question is actually a minutes-publication measure).
    title_pat = r"Publication of|Official Newspaper|Minutes"
    question_pat = r"publish(?:ed)?\s+(?:the\s+)?(?:school\s+board\s+)?minutes|publication\s+of\s+(?:the\s+)?minutes|official\s+(?:city\s+)?newspaper"
    bm = bm[~bm["contest_name"].str.contains(title_pat, case=False, na=False, regex=True)]
    bm = bm[~bm["candidates"].str.contains(question_pat, case=False, na=False, regex=True)]
    # Dedupe on (county, ballot_measure_title)
    bm["title_key"] = bm["ballot_measure_title"].fillna(bm["contest_name"])
    dedup = bm.drop_duplicates(subset=["county", "title_key"]).copy()
    return dedup


# --- Matching ---------------------------------------------------------------

def normalize(s: str) -> str:
    s = (s or "").lower()
    s = re.sub(r"[^a-z0-9 ]+", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


STOP = {"the", "of", "a", "an", "and", "to", "for", "in", "on", "by", "shall", "be", "means",
        "yes", "you", "approve", "as", "summarized", "above", "reject", "or", "not", "is",
        "that", "this", "with", "from", "at", "are", "have", "has", "it", "its", "any", "such",
        "no"}


def token_set(s: str) -> set:
    return {t for t in normalize(s).split() if t and t not in STOP and len(t) > 1}


def score(a_title: str, a_text: str, b_title: str, b_text: str) -> float:
    # Pooled content (title + body) — handles cases where MD title is generic
    # ("Wells County Measure No. 1") but body describes what's in SOS title.
    a_all = f"{a_title} {a_text}"
    b_all = f"{b_title} {b_text}"

    ta, tb = token_set(a_all), token_set(b_all)
    jac = len(ta & tb) / max(1, len(ta | tb))

    # Distinctive token overlap — tokens that appear in one measure but are rare
    # across the corpus carry the most signal. Proxy: length > 4.
    da = {t for t in ta if len(t) > 4}
    db = {t for t in tb if len(t) > 4}
    dist = len(da & db) / max(1, min(len(da), len(db)))

    title_seq = SequenceMatcher(None, normalize(a_title), normalize(b_title)).ratio()

    return 0.45 * jac + 0.35 * dist + 0.20 * title_seq


def build_sos_records(sos_df: pd.DataFrame):
    # Group by title_key so cross-county measures (e.g. Oakes) collapse
    records = []
    for key, group in sos_df.groupby("title_key"):
        counties = sorted(group["county"].unique().tolist())
        # Prefer the longest candidates string — some rows truncate.
        row = group.loc[group["candidates"].str.len().idxmax()]
        question = str(row.get("candidates") or "")
        records.append({
            "title": str(key),
            "text": question,  # full ballot question text
            "contest_name": str(row.get("contest_name") or ""),
            "counties": counties,
            "sample_ballot_url": str(row.get("sample_ballot_url") or ""),
            "question": question,
        })
    return records


def match(md_entries, sos_records, threshold_strong=0.40, threshold_weak=0.18):
    matches = []           # (md_idx, sos_idx, score)
    paraphrase = []        # (md_idx, sos_idx, score)
    md_unmatched = set(range(len(md_entries)))
    sos_unmatched = set(range(len(sos_records)))

    # Build scoring matrix
    scores = []
    for i, m in enumerate(md_entries):
        for j, s in enumerate(sos_records):
            sc = score(m["title"], m["text"], s["title"], s["text"])
            scores.append((sc, i, j))
    scores.sort(reverse=True)

    used_md = set()
    used_sos = set()
    for sc, i, j in scores:
        if sc < threshold_weak:
            break
        if i in used_md or j in used_sos:
            continue
        if sc >= threshold_strong:
            matches.append((i, j, sc))
        else:
            paraphrase.append((i, j, sc))
        used_md.add(i)
        used_sos.add(j)

    md_unmatched -= used_md
    sos_unmatched -= used_sos
    return matches, paraphrase, md_unmatched, sos_unmatched


# --- Report -----------------------------------------------------------------

def render(md_entries, sos_records, matches, paraphrase, md_unmatched, sos_unmatched):
    lines = ["# Ballot Measures Diff Report", ""]
    lines.append(f"- Markdown entries parsed: **{len(md_entries)}**")
    lines.append(f"- SOS local measures (after filtering, deduped by title): **{len(sos_records)}**")
    lines.append(f"- Strong matches: **{len(matches)}**")
    lines.append(f"- Paraphrase / weak matches (needs review): **{len(paraphrase)}**")
    lines.append(f"- In SOS, missing from markdown: **{len(sos_unmatched)}**")
    lines.append(f"- In markdown, not found in SOS: **{len(md_unmatched)}**")
    lines.append("")

    lines.append("## In SOS but missing from markdown")
    lines.append("")
    if not sos_unmatched:
        lines.append("_None._")
    for j in sorted(sos_unmatched, key=lambda x: (sos_records[x]["counties"], sos_records[x]["title"])):
        s = sos_records[j]
        counties = ", ".join(s["counties"])
        lines.append(f"- **{s['title']}** — counties: {counties}")
        lines.append(f"  - Contest: {s['contest_name']}")
        if s["sample_ballot_url"]:
            lines.append(f"  - Sample ballot: {s['sample_ballot_url']}")
    lines.append("")

    lines.append("## In markdown but not clearly in SOS")
    lines.append("")
    lines.append("### Paraphrase matches (human confirm)")
    lines.append("")
    if not paraphrase:
        lines.append("_None._")
    for i, j, sc in sorted(paraphrase, key=lambda x: -x[2]):
        m = md_entries[i]
        s = sos_records[j]
        lines.append(f"- score={sc:.2f}")
        lines.append(f"  - MD: **{m['title']}** (county hint: {m['county_hint']}, city hint: {m['city_hint']})")
        lines.append(f"  - SOS: **{s['title']}** — counties: {', '.join(s['counties'])}")
    lines.append("")
    lines.append("### True extras (in markdown, no SOS match)")
    lines.append("")
    if not md_unmatched:
        lines.append("_None._")
    for i in sorted(md_unmatched):
        m = md_entries[i]
        lines.append(f"- **{m['title']}** (county hint: {m['county_hint']}, city hint: {m['city_hint']})")
        snippet = m["text"][:160].replace("\n", " ")
        lines.append(f"  - Text: {snippet}...")
    lines.append("")

    lines.append("## Matched (summary)")
    lines.append("")
    lines.append(f"{len(matches)} measures strong-matched between markdown and SOS.")
    lines.append("")
    lines.append("## Notes / ambiguous")
    lines.append("")
    lines.append("- The 'Rolette: Yes' entry in SOS is a known data oddity — review manually if present.")

    return "\n".join(lines)


def main():
    md = parse_markdown(MD_PATH)
    sos_df = load_sos(CSV_PATH)
    sos_records = build_sos_records(sos_df)

    matches, paraphrase, md_unmatched, sos_unmatched = match(md, sos_records)
    report = render(md, sos_records, matches, paraphrase, md_unmatched, sos_unmatched)
    OUT_PATH.write_text(report)

    print(f"Markdown entries: {len(md)}")
    print(f"SOS measures (filtered, deduped): {len(sos_records)}")
    print(f"Strong matches: {len(matches)}")
    print(f"Paraphrase / weak matches: {len(paraphrase)}")
    print(f"Missing from markdown (in SOS): {len(sos_unmatched)}")
    print(f"Extras in markdown (not in SOS): {len(md_unmatched)}")
    print(f"Report written to: {OUT_PATH}")


if __name__ == "__main__":
    main()
