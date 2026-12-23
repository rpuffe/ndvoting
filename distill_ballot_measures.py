"""Distill parsed_ballots.csv into one-row-per-measure with jurisdiction info.

Outputs:
- ballot_measures.csv          — main table (minutes dropped)
- minutes_excluded.csv         — audit of minutes measures that were dropped
- jurisdiction_review.csv      — rows where text-based and coverage-based
                                 jurisdiction inference disagree (human review)
- ballot_measures_by_county.md — human-readable by-county view

Jurisdiction is inferred two ways and cross-checked:
- text:     regex on the question text ("Shall the City of X..." etc.)
- coverage: which precincts the measure appears on (city_district /
            school_district / county totals from the full CSV)
"""
import re
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).parent
CSV_IN = ROOT / "parsed_ballots.csv"
CSV_OUT = ROOT / "ballot_measures.csv"
BY_COUNTY_CSV_OUT = ROOT / "ballot_measures_by_county.csv"
MINUTES_OUT = ROOT / "minutes_excluded.csv"
REVIEW_OUT = ROOT / "jurisdiction_review.csv"
MD_OUT = ROOT / "ballot_measures_by_county.md"


# --- Minutes detection ------------------------------------------------------

MINUTES_TITLE_RE = re.compile(r"publication of|official (?:city )?newspaper|minutes", re.I)
MINUTES_QUESTION_RES = [
    re.compile(r"publish(?:ed|ing)?\s+(?:the\s+)?(?:school\s+board\s+)?minutes", re.I),
    re.compile(r"minutes\s+(?:of\s+(?:the\s+)?(?:governing\s+body|proceedings|school\s+board)[^.]{0,80})?be\s+publish(?:ed)?", re.I),
    re.compile(r"publication\s+of\s+(?:the\s+)?minutes", re.I),
    re.compile(r"official\s+(?:city\s+)?newspaper", re.I),
    re.compile(r"place on its ballot the question of whether or not the minutes", re.I),
    re.compile(r"record of the proceedings for the school board", re.I),
]


def is_minutes_measure(title: str, question: str) -> bool:
    if MINUTES_TITLE_RE.search(title or ""):
        return True
    q = question or ""
    return any(p.search(q) for p in MINUTES_QUESTION_RES)


# --- Text-based jurisdiction inference --------------------------------------

# Ordered: first match wins.
TEXT_PATTERNS = [
    ("city",            re.compile(r"\bShall\s+the\s+City\s+of\s+([A-Z][A-Za-z .\-]+?)(?:['’]s|\s+(?:be|adopt|amend|continue|impose|increase|levy|reallocate|extend|ban|grant|have|renew|authorize|empower|reduce|consider|Park|Board|Council|City)|[,.])", re.I)),
    ("city",            re.compile(r"\bShall\s+the\s+City\s+Council\s+of\s+the\s+City\s+of\s+([A-Z][A-Za-z .'\-]+?)\b", re.I)),
    ("city",            re.compile(r"\bHome\s+Rule\s+Charter\s+for\s+the\s+City\s+of\s+([A-Z][A-Za-z .'\-]+?)\b", re.I)),
    ("school_district", re.compile(r"\bShall\s+([A-Z][A-Za-z .'#\-\d ]+?)\s+(?:Public\s+)?School\s+District\s+(?:No\.?\s*\d+\s+)?of\b", re.I)),
    ("school_district", re.compile(r"\bShall\s+([A-Z][A-Za-z .'#\-\d ]+?)\s+School\s+District\b", re.I)),
    ("school_district", re.compile(r"\bShall\s+the\s+([A-Z][A-Za-z .'#\-\d ]+?)\s+(?:Public\s+)?School\s+District\b", re.I)),
    ("park_district",   re.compile(r"\bShall\s+the\s+([A-Z][A-Za-z .'\-]+?)\s+Park\s+District\b", re.I)),
    ("county",          re.compile(r"\bHome\s+Rule\s+Charter\s+for\s+the\s+County\s+of\s+([A-Z][A-Za-z .'\-]+?)\b", re.I)),
    ("county",          re.compile(r"\bShall\s+the\s+County\s+of\s+([A-Z][A-Za-z .'\-]+?)\b", re.I)),
    ("county",          re.compile(r"\bShall\s+([A-Z][A-Za-z .'\-]+?)\s+County\b", re.I)),
]


def text_jurisdiction(contest_name: str, question: str, fallback_county: str) -> tuple[str, str, float]:
    """Return (level, name, confidence). Confidence in [0,1]."""
    name = contest_name or ""
    q = question or ""
    combined = f"{name}\n{q}"

    if re.search(r"Constitutional Measure", name, re.I):
        return ("statewide", "North Dakota", 1.0)

    for level, pat in TEXT_PATTERNS:
        m = pat.search(combined)
        if m:
            return (level, m.group(1).strip().rstrip(".,"), 0.85)

    # Title-only clues
    m = re.search(r"^([A-Z][A-Za-z .'\-]+?)\s+City\s+Measure", name)
    if m:
        return ("city", m.group(1).strip(), 0.70)
    m = re.search(r"^([A-Z][A-Za-z .'\-]+?)\s+County\s+Measure", name)
    if m:
        return ("county", m.group(1).strip(), 0.70)
    m = re.search(r"^([A-Z][A-Za-z .'#\-\d ]+?)\s+School\s+District", name)
    if m:
        return ("school_district", m.group(1).strip(), 0.70)

    return ("other", fallback_county or "unknown", 0.0)


# --- Coverage-based jurisdiction inference ----------------------------------

def build_coverage_index(all_bm: pd.DataFrame):
    """Precompute per-county precinct totals (how many distinct precincts per
    county), plus (county, city_district) precinct totals for city sanity check."""
    county_precincts = all_bm.groupby("county")["precinct_id"].nunique().to_dict()
    city_precincts = (
        all_bm.dropna(subset=["city_district"])
              .groupby(["county", "city_district"])["precinct_id"].nunique().to_dict()
    )
    school_precincts = (
        all_bm.dropna(subset=["school_district"])
              .groupby(["county", "school_district"])["precinct_id"].nunique().to_dict()
    )
    return county_precincts, city_precincts, school_precincts


def coverage_jurisdiction(rows: pd.DataFrame, county_precincts, city_precincts, school_precincts) -> tuple[str, str, float]:
    """Infer (level, name, confidence) from which precincts the measure appears on."""
    counties = sorted(rows["county"].dropna().unique().tolist())
    n_precincts = rows["precinct_id"].nunique()

    # Statewide: touches many counties
    if len(counties) >= 40:
        return ("statewide", "North Dakota", 1.0)

    # Single-county analysis
    if len(counties) == 1:
        county = counties[0]
        # City check: all non-null city_districts are one value, and precinct
        # count matches that city's total precinct count in this county.
        cities = [c for c in rows["city_district"].unique().tolist() if isinstance(c, str)]
        non_city_rows = rows[rows["city_district"].isna()]
        if len(cities) == 1 and non_city_rows.empty:
            city = cities[0]
            expected = city_precincts.get((county, city), 0)
            if expected and n_precincts == expected:
                return ("city", city, 0.95)
            return ("city", city, 0.70)

        # School district check: same but for school_district, and title/question
        # should not look like a city measure.
        schools = [s for s in rows["school_district"].unique().tolist() if isinstance(s, str)]
        non_school_rows = rows[rows["school_district"].isna()]
        if len(schools) == 1 and non_school_rows.empty:
            school = schools[0]
            expected = school_precincts.get((county, school), 0)
            if expected and n_precincts == expected:
                return ("school_district", school, 0.90)

        # County-wide check: measure appears on every precinct in the county.
        if n_precincts == county_precincts.get(county, -1):
            return ("county", f"{county} County", 0.95)

        return ("other", county, 0.30)

    # Multi-county but not statewide — e.g., Oakes School District #41 spans 4
    # counties. Likely a school district.
    schools = [s for s in rows["school_district"].unique().tolist() if isinstance(s, str)]
    if len(schools) == 1:
        return ("school_district", schools[0], 0.80)

    return ("other", "|".join(counties), 0.30)


# --- Dedup + main -----------------------------------------------------------

def norm_text(s: str) -> str:
    s = (s or "").lower()
    s = re.sub(r"\s+", " ", s)
    return s.strip()


# Strip common suffixes/words so "Oakes" and "Oakes School District #41" compare equal.
_NAME_NOISE_RE = re.compile(r"\b(the|county|city|school|public|district|no\.?\s*\d+|#\d+)\b", re.I)


def _name_core(s: str) -> set:
    s = _NAME_NOISE_RE.sub(" ", s or "")
    return {t for t in re.findall(r"[a-z]+", s.lower()) if len(t) > 1}


def _real_disagreement(t_level, t_name, t_conf, c_level, c_name, c_conf) -> bool:
    # Both must be reasonably confident.
    if t_conf < 0.5 or c_conf < 0.5:
        return False
    # Known-harmless containment: city measure inside a school district, or
    # school-district measure inside a county. Only worth flagging if neither
    # level is a strict parent of the other.
    harmless_pairs = {("city", "school_district"), ("school_district", "county"),
                      ("city", "county"), ("park_district", "city"),
                      ("park_district", "county")}
    if t_level != c_level:
        if (t_level, c_level) in harmless_pairs or (c_level, t_level) in harmless_pairs:
            return False
        return True
    # Same level — compare core name tokens.
    ta, tb = _name_core(t_name), _name_core(c_name)
    if not ta or not tb:
        return False
    # One is a subset of the other → same jurisdiction, different wording.
    if ta.issubset(tb) or tb.issubset(ta):
        return False
    return True


def main():
    df = pd.read_csv(CSV_IN)
    bm = df[df["is_ballot_measure"].eq(True)].copy()
    bm["candidates"] = bm["candidates"].fillna("")
    bm["ballot_measure_title"] = bm["ballot_measure_title"].fillna(bm["contest_name"])

    county_pc, city_pc, school_pc = build_coverage_index(bm)

    # Dedup key — normalized question text. Fall back to title if question is empty.
    bm["dedup_key"] = bm.apply(
        lambda r: norm_text(r["candidates"]) or norm_text(r["contest_name"]), axis=1
    )

    measures = []
    for key, group in bm.groupby("dedup_key"):
        row = group.iloc[0]
        title = str(row["ballot_measure_title"])
        question = str(row["candidates"])
        counties = sorted(group["county"].unique().tolist())

        t_level, t_name, t_conf = text_jurisdiction(title, question, counties[0] if counties else "")
        c_level, c_name, c_conf = coverage_jurisdiction(group, county_pc, city_pc, school_pc)

        # Reconcile. Text parsing is often the *more specific* signal about the
        # measure's jurisdiction — a city measure's precincts are nested inside
        # a single school district, so coverage will see "one school_district"
        # and misclassify. Trust text when it's confident.
        if t_conf >= 0.85 and t_level in ("city", "county"):
            level, name = t_level, t_name
        elif c_conf >= 0.9:
            level, name = c_level, c_name
        elif t_conf >= 0.7:
            level, name = t_level, t_name
        else:
            level, name = c_level, c_name

        # When levels agree, prefer whichever name is the more complete form
        # (e.g., "Oakes School District #41" over "Oakes").
        if t_level == c_level:
            ta, tb = _name_core(t_name), _name_core(c_name)
            if ta and tb and ta.issubset(tb) and len(tb) > len(ta):
                name = c_name
            elif ta and tb and tb.issubset(ta) and len(ta) > len(tb):
                name = t_name

        disagrees = _real_disagreement(t_level, t_name, t_conf, c_level, c_name, c_conf)

        measures.append({
            "title": title,
            "question_text": question,
            "counties": "|".join(counties),
            "n_counties": len(counties),
            "precinct_count": group["precinct_id"].nunique(),
            "jurisdiction_level": level,
            "jurisdiction_name": name,
            "text_level": t_level,
            "text_name": t_name,
            "text_conf": round(t_conf, 2),
            "coverage_level": c_level,
            "coverage_name": c_name,
            "coverage_conf": round(c_conf, 2),
            "needs_review": disagrees,
            "is_minutes_related": is_minutes_measure(title, question),
            "sample_ballot_url": str(row["sample_ballot_url"]),
        })

    out = pd.DataFrame(measures)

    # Assign stable IDs, sort: statewide first, then by primary county
    out["primary_county"] = out["counties"].str.split("|").str[0]
    out["level_order"] = out["jurisdiction_level"].map({
        "statewide": 0, "county": 1, "city": 2, "school_district": 3,
        "park_district": 4, "other": 5,
    }).fillna(6)
    out = out.sort_values(["primary_county", "level_order", "jurisdiction_name"]).reset_index(drop=True)
    out.insert(0, "measure_id", range(1, len(out) + 1))

    # Split: minutes excluded from main, kept in separate file
    minutes = out[out["is_minutes_related"]].copy()
    main_out = out[~out["is_minutes_related"]].copy()
    review = out[out["needs_review"]].copy()

    main_cols = [
        "measure_id", "jurisdiction_level", "jurisdiction_name", "primary_county",
        "counties", "n_counties", "precinct_count", "title", "question_text",
        "sample_ballot_url",
    ]
    review_cols = [
        "measure_id", "title", "text_level", "text_name", "text_conf",
        "coverage_level", "coverage_name", "coverage_conf", "counties",
        "question_text",
    ]

    main_out[main_cols].to_csv(CSV_OUT, index=False)

    # Exploded by-county view: one row per (county, measure). Cross-county
    # measures (e.g. Oakes #41) appear once per county. Sorted by county then
    # jurisdiction level for easy per-county browsing.
    by_county = main_out[main_cols].copy()
    by_county["county"] = by_county["counties"].str.split("|")
    by_county = by_county.explode("county")
    level_order = {"statewide": 0, "county": 1, "city": 2, "school_district": 3, "park_district": 4, "other": 5}
    by_county["_order"] = by_county["jurisdiction_level"].map(level_order).fillna(6)
    by_county = by_county.sort_values(["county", "_order", "jurisdiction_name"])
    by_county = by_county.drop(columns=["_order", "primary_county"])
    # Put county first
    by_county_cols = ["county"] + [c for c in by_county.columns if c != "county"]
    by_county[by_county_cols].to_csv(BY_COUNTY_CSV_OUT, index=False)

    minutes[main_cols + ["is_minutes_related"]].to_csv(MINUTES_OUT, index=False)
    review[review_cols].to_csv(REVIEW_OUT, index=False)

    # Markdown by-county view
    md_lines = [
        "# Ballot Measures by County",
        "",
        f"Distilled from parsed_ballots.csv. Minutes measures dropped ({len(minutes)} excluded — see `minutes_excluded.csv`).",
        f"Total distinct measures: **{len(main_out)}** across **{main_out['primary_county'].nunique()}** counties + 1 statewide.",
        f"Rows flagged for jurisdiction review: **{len(review)}** (see `jurisdiction_review.csv`).",
        "",
    ]
    # Statewide first
    state = main_out[main_out["jurisdiction_level"] == "statewide"]
    if not state.empty:
        md_lines.append("## Statewide")
        md_lines.append("")
        for _, r in state.iterrows():
            md_lines.append(f"**{r['title']}** _(statewide)_  ")
            md_lines.append(r["question_text"])
            md_lines.append(f"[Sample ballot]({r['sample_ballot_url']})")
            md_lines.append("")

    local = main_out[main_out["jurisdiction_level"] != "statewide"]
    for county, group in local.groupby("primary_county"):
        md_lines.append(f"## {county} County")
        md_lines.append("")
        for _, r in group.iterrows():
            juris = f"{r['jurisdiction_level']}: {r['jurisdiction_name']}"
            extra = ""
            if r["n_counties"] > 1:
                others = [c for c in r["counties"].split("|") if c != county]
                extra = f" _(also on ballots in: {', '.join(others)})_"
            md_lines.append(f"**{r['title']}** — _{juris}_{extra}  ")
            md_lines.append(r["question_text"])
            md_lines.append(f"[Sample ballot]({r['sample_ballot_url']})")
            md_lines.append("")

    MD_OUT.write_text("\n".join(md_lines))

    # Console summary
    print("=" * 60)
    print("DISTILLATION SUMMARY")
    print("=" * 60)
    print(f"Raw ballot-measure rows: {len(bm)}")
    print(f"Distinct measures (by question text): {len(out)}")
    print(f"  - statewide: {(out['jurisdiction_level']=='statewide').sum()}")
    print(f"  - county:    {(out['jurisdiction_level']=='county').sum()}")
    print(f"  - city:      {(out['jurisdiction_level']=='city').sum()}")
    print(f"  - school:    {(out['jurisdiction_level']=='school_district').sum()}")
    print(f"  - park:      {(out['jurisdiction_level']=='park_district').sum()}")
    print(f"  - other:     {(out['jurisdiction_level']=='other').sum()}")
    print()
    print(f"Minutes measures (excluded from main): {len(minutes)}")
    print(f"Main output rows:                      {len(main_out)}")
    print(f"Flagged for jurisdiction review:       {len(review)}")
    print()
    print(f"Wrote: {CSV_OUT.name}, {MINUTES_OUT.name}, {REVIEW_OUT.name}, {MD_OUT.name}")


if __name__ == "__main__":
    main()
