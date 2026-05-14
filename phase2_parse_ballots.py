"""
Phase 2: Parse raw HTML files into structured CSV data.

Reads all precinct_*_candidates.html and precinct_*_contests.html
from data/raw/ and outputs:
  - parsed_ballots.csv   — one row per contest per precinct
  - contest_comparison.csv — pivot of which contests appear in which precincts
"""

import csv
import json
import re
from pathlib import Path

from bs4 import BeautifulSoup

RAW_DIR = Path("data/raw")
OUTPUT_CANDIDATES = Path("parsed_ballots.csv")
OUTPUT_COMPARISON = Path("contest_comparison.csv")
PRECINCT_MAP_FILE = Path("all_valid_precincts.json")


def load_precinct_county_map() -> dict[str, str]:
    """precinct_id -> county name, used as a fallback when the scraped page
    didn't render the county metadata row."""
    if not PRECINCT_MAP_FILE.exists():
        return {}
    data = json.loads(PRECINCT_MAP_FILE.read_text())
    return {p["precinct_id"]: p["county"] for p in data if p.get("county")}


# ---------------------------------------------------------------------------
# Title parsing
# ---------------------------------------------------------------------------

def parse_contest_title(raw_title: str) -> dict:
    """
    Parse a candidateHeader <b> title into its components.

    Examples:
      "Representative in Congress - Vote For 1 - 2-Year Term - (Republican Party)"
        -> contest="Representative in Congress", sub="", vote_for=1,
           term="2-Year Term", party="Republican Party"

      "School Board Member - Jamestown School Dist #1 - Vote For 2 - 4-Year Term"
        -> contest="School Board Member", sub="Jamestown School Dist #1",
           vote_for=2, term="4-Year Term", party=""

      "County Commissioner - Vote For 3 - 4-Year Term"
        -> contest="County Commissioner", sub="", vote_for=3,
           term="4-Year Term", party=""

      "Mayor - Spiritwood Lake - Vote For 1 - 4-Year Term"
        -> contest="Mayor", sub="Spiritwood Lake", vote_for=1,
           term="4-Year Term", party=""
    """
    title = raw_title.strip()

    # All separators require whitespace on both sides of the dash so that
    # intra-token hyphens like "4-Year" are not treated as field delimiters.
    SEP = r'\s+-\s+'

    # Extract trailing party: ends with " - (Something Party)"
    party = ""
    party_match = re.search(SEP + r'\(([^)]+)\)\s*$', title)
    if party_match:
        party = party_match.group(1).strip()
        title = title[:party_match.start()].strip()

    # Extract " - Vote For N - <term>" together so that the term that follows
    # vote-for is always captured, even if the office string itself contained
    # a phrase like "Unexpired 4-Year Term" earlier.
    vote_for = 1
    term = ""
    vt_match = re.search(
        SEP + r'Vote For (\d+)(?:' + SEP + r'(.+?[Tt]erm.*?))?\s*$',
        title, re.I
    )
    if vt_match:
        vote_for = int(vt_match.group(1))
        if vt_match.group(2):
            term = vt_match.group(2).strip()
        title = title[:vt_match.start()].strip()
    else:
        # Fallback: Vote For alone
        vf_match = re.search(SEP + r'Vote For (\d+)', title, re.I)
        if vf_match:
            vote_for = int(vf_match.group(1))
            title = title[:vf_match.start()].strip()

    # What remains in `title` is: "Contest Name" or "Contest Name - Sub Designation".
    # Sub designations can include judicial districts ("Southeast"), city names,
    # school district labels, etc. Split on the FIRST space-dash-space.
    contest_name = title
    sub_designation = ""

    sep_match = re.search(SEP, title)
    if sep_match:
        candidate_contest = title[:sep_match.start()].strip()
        candidate_sub = title[sep_match.end():].strip()
        # Reject if sub looks like a leftover term/vote-for fragment
        if not re.match(r'(?:Vote For|Unexpired)', candidate_sub, re.I):
            contest_name = candidate_contest
            sub_designation = candidate_sub

    return {
        "contest_name": contest_name,
        "contest_sub_designation": sub_designation,
        "vote_for_count": vote_for,
        "term": term,
        "party": party,
    }


# ---------------------------------------------------------------------------
# Candidates file parsing
# ---------------------------------------------------------------------------

def parse_candidates_file(html: str, precinct_id: str) -> tuple[list[dict], dict]:
    """
    Returns (rows, metadata) where:
      rows     = list of contest dicts ready for CSV
      metadata = district fields extracted from the page
    """
    soup = BeautifulSoup(html, "html.parser")

    # -- District metadata -----------------------------------------------
    metadata = {"precinct_id": precinct_id, "county": ""}
    dist_map = {
        "legislative":       "legislative_district",
        "school":            "school_district",
        "city district":     "city_district",
        "county":            "county",
        "precinct":          "precinct_label",
        "county commissioner": "county_commissioner_district",
        "judicial":          "judicial_district",
    }
    for td_left in soup.find_all("td", class_="districtLeft"):
        label_el = td_left.find("label")
        td_right = td_left.find_next_sibling("td", class_="districtRight")
        if not label_el or not td_right:
            continue
        label = label_el.get_text(strip=True).rstrip(":").lower()
        value_el = td_right.find("label")
        value = value_el.get_text(strip=True) if value_el else td_right.get_text(strip=True)
        key = dist_map.get(label, label.replace(" ", "_"))
        metadata[key] = value

    # -- Contests & candidates -------------------------------------------
    # The SOS HTML is malformed: candidateBody <div>s are never closed before
    # the next candidateHeader, so using find_next_sibling / descendant search
    # grabs content across contests. Instead, walk the document linearly in
    # source order: each candidateHeader starts a new contest, each
    # bullet <img> within "display: inline" divs marks one candidate, and the
    # candidate's name is in the inner <div style="display: inline;"> that
    # immediately follows the bullet image.
    rows = []

    all_nodes = soup.find_all(["div", "img"])
    current_contest = None
    contests_in_order = []

    for node in all_nodes:
        if node.name == "div" and "candidateHeader" in (node.get("class") or []):
            bold = node.find("b")
            if not bold:
                continue
            raw_title = bold.get_text(" ", strip=True)
            current_contest = {
                "parsed": parse_contest_title(raw_title),
                "names": [],
            }
            contests_in_order.append(current_contest)
        elif (
            node.name == "img"
            and current_contest is not None
            and "bullet" in (node.get("src") or "")
        ):
            # The candidate name div is the next sibling inside the bullet's
            # parent wrapper. Fall back to the nearest following display:inline
            # div in document order.
            name_div = node.find_next(
                "div",
                style=lambda s: bool(
                    s and "display: inline" in s and "margin-left" not in s
                ),
            )
            if name_div:
                name = name_div.get_text(" ", strip=True)
                if name:
                    current_contest["names"].append(name)

    for c in contests_in_order:
        rows.append({
            **metadata,
            **c["parsed"],
            "candidates": "; ".join(c["names"]),
            "is_ballot_measure": False,
            "ballot_measure_title": "",
        })

    return rows, metadata


# ---------------------------------------------------------------------------
# Contests file parsing (ballot measures)
# ---------------------------------------------------------------------------

def parse_contests_file(html: str, precinct_id: str, metadata: dict) -> list[dict]:
    """
    Parse ballot measures from the RadPanelBar accordion.
    Returns list of measure rows.
    """
    soup = BeautifulSoup(html, "html.parser")
    rows = []

    # BallotViewer link
    ballot_link = soup.find("a", class_="sampleBallotLink")
    sample_ballot_url = ""
    if ballot_link and ballot_link.get("href"):
        href = ballot_link["href"]
        sample_ballot_url = f"https://vip.sos.nd.gov/{href}" if not href.startswith("http") else href

    # RadPanelBar root items — each is a ballot measure
    rpb = soup.find("div", class_=re.compile(r"RadPanelBar"))
    if not rpb:
        return rows

    root_items = rpb.select("ul.rpRootGroup > li.rpItem")
    for item in root_items:
        # Title: first rpText inside the root link (not nested children)
        root_link = item.find("a", class_=re.compile(r"rpRootLink"))
        if not root_link:
            continue
        title_span = root_link.find("span", class_="rpText")
        if not title_span:
            continue
        measure_title = title_span.get_text(" ", strip=True)
        if not measure_title or measure_title.isspace():
            continue

        # Description: text in body content items (non-separator li items)
        body_texts = []
        slide = item.find("div", class_="rpSlide")
        if slide:
            for li in slide.select("ul.rpGroup li.rpItem"):
                if "rpSeparator" in li.get("class", []):
                    continue
                link = li.find("a", class_="rpLink")
                if link:
                    text_span = link.find("span", class_="rpText")
                    if text_span:
                        text = text_span.get_text(" ", strip=True)
                        if text:
                            body_texts.append(text)

        rows.append({
            **metadata,
            "contest_name": measure_title,
            "contest_sub_designation": "",
            "vote_for_count": "",
            "term": "",
            "party": "",
            "candidates": "; ".join(body_texts) if body_texts else "",
            "is_ballot_measure": True,
            "ballot_measure_title": measure_title,
            "sample_ballot_url": sample_ballot_url,
        })

    return rows


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

FIELDNAMES = [
    "precinct_id",
    "county",
    "legislative_district",
    "school_district",
    "city_district",
    "county_commissioner_district",
    "judicial_district",
    "precinct_label",
    "contest_name",
    "contest_sub_designation",
    "vote_for_count",
    "term",
    "party",
    "candidates",
    "is_ballot_measure",
    "ballot_measure_title",
    "sample_ballot_url",
]


def main():
    # Discover precinct IDs from filenames
    precinct_ids = sorted(set(
        f.stem.replace("_candidates", "").replace("precinct_", "")
        for f in RAW_DIR.glob("precinct_*_candidates.html")
    ))
    print(f"Found {len(precinct_ids)} precincts: {precinct_ids}")

    county_fallback = load_precinct_county_map()
    county_backfills = 0

    all_rows = []

    for pid in precinct_ids:
        cand_file = RAW_DIR / f"precinct_{pid}_candidates.html"
        cont_file = RAW_DIR / f"precinct_{pid}_contests.html"

        print(f"\nParsing {pid}...")

        # Candidates tab
        cand_rows, metadata = parse_candidates_file(cand_file.read_text(), pid)

        # Backfill county from the discovery map if the page didn't render it
        if not metadata.get("county") and pid in county_fallback:
            metadata["county"] = county_fallback[pid]
            for row in cand_rows:
                row["county"] = county_fallback[pid]
            county_backfills += 1
        print(f"  {len(cand_rows)} contests")
        print(f"  metadata: legislative={metadata.get('legislative_district','')}  "
              f"school={metadata.get('school_district','')}  "
              f"city={metadata.get('city_district','')}")
        all_rows.extend(cand_rows)

        # Contests tab (ballot measures)
        if cont_file.exists():
            measure_rows = parse_contests_file(cont_file.read_text(), pid, metadata)
            print(f"  {len(measure_rows)} ballot measures")
            all_rows.extend(measure_rows)

    # Write parsed_ballots.csv
    with OUTPUT_CANDIDATES.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDNAMES, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(all_rows)
    print(f"\nWrote {len(all_rows)} rows to {OUTPUT_CANDIDATES}")
    if county_backfills:
        print(f"  (backfilled county from discovery map for {county_backfills} precinct(s))")

    # -----------------------------------------------------------------------
    # contest_comparison.csv — pivot: contest_key x precinct_id
    # -----------------------------------------------------------------------
    # Build a unique contest key per row
    contest_precincts: dict[str, dict] = {}  # contest_key -> {precinct_id: candidates}

    for row in all_rows:
        if row["is_ballot_measure"]:
            key = f"[MEASURE] {row['contest_name']}"
        else:
            sub = f" — {row['contest_sub_designation']}" if row["contest_sub_designation"] else ""
            party = f" ({row['party']})" if row["party"] else ""
            key = f"{row['contest_name']}{sub}{party}"

        if key not in contest_precincts:
            contest_precincts[key] = {}
        contest_precincts[key][row["precinct_id"]] = row["candidates"]

    # Flag contests that appear in only one precinct
    all_precinct_ids = precinct_ids
    comparison_rows = []
    for contest_key, pid_map in sorted(contest_precincts.items()):
        unique_flag = len(pid_map) == 1
        row = {
            "contest": contest_key,
            "precinct_count": len(pid_map),
            "unique_to_precinct": list(pid_map.keys())[0] if unique_flag else "",
        }
        for pid in all_precinct_ids:
            row[pid] = "Y" if pid in pid_map else ""
        comparison_rows.append(row)

    comparison_fields = ["contest", "precinct_count", "unique_to_precinct"] + all_precinct_ids
    with OUTPUT_COMPARISON.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=comparison_fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(comparison_rows)
    print(f"Wrote {len(comparison_rows)} contest rows to {OUTPUT_COMPARISON}")

    # Quick sanity output
    print("\n=== Unique contests per precinct ===")
    for row in comparison_rows:
        if row["unique_to_precinct"]:
            print(f"  [{row['unique_to_precinct']}] {row['contest']}")


if __name__ == "__main__":
    main()
