"""
targeted_rediscover.py — Rediscover precincts for specific counties with a
wider sub-precinct range than the main discovery script used.

Background: the main discovery run (all_precincts_discovery.py) used
SUB_PRECINCT_MAX=15 with EARLY_STOP_CONSEC=3. This systematically missed
small-city precincts whose sub-precinct suffixes are sparse or >15
(e.g. McLean County had precincts at sub=50, 108, 180, 250, 285).

This script:
  1. Loads precinct_seeds.json (Phase A output from the main script).
  2. Probes each (county, LD, area) seed tuple for the target counties
     across a wide sub range (1-299), with a tolerant early-stop.
  3. Downloads raw HTML for any newly discovered precincts.
  4. MERGES new precincts into all_valid_precincts.json (does not overwrite).

Run phase2_parse_ballots.py + validate_master_list.py afterwards to
refresh downstream CSVs.
"""

import asyncio
import json
import time
from pathlib import Path

import requests
from playwright.async_api import async_playwright

# Reuse probe helpers from the main discovery script.
from all_precincts_discovery import (
    establish_session,
    extract_cookies,
    make_requests_session,
    probe_precinct_id,
)

SEEDS_FILE = Path("precinct_seeds.json")
OUTPUT_FILE = Path("all_valid_precincts.json")
RAW_DIR = Path("data/raw")
DETAIL_URL = "https://vip.sos.nd.gov/WhereToVoteDetail.aspx"

# County numbers to rediscover.
TARGET_COUNTIES = {"08": "Burleigh", "23": "LaMoure"}

# Probe all subs 1..SUB_MAX_LOW unconditionally; if we've found at least one
# valid precinct in this tuple, also probe SUB_MAX_LOW+1..SUB_MAX_HIGH with
# a tolerant consecutive-miss cutoff.
SUB_MAX_LOW = 99
SUB_MAX_HIGH = 299
HIGH_RANGE_STOP_CONSEC = 40

DELAY_PROBE = 0.2


def probe_tuple(sess, county_num, ld, area):
    """Return list of valid precinct IDs for one (county, LD, area) seed."""
    base = f"{county_num.zfill(2)}{ld.zfill(2)}{area.zfill(2)}"
    found = []

    for sub in range(1, SUB_MAX_LOW + 1):
        pid = f"{base}{sub:02d}"
        valid, _ = probe_precinct_id(sess, pid)
        if valid:
            found.append(pid)
        time.sleep(DELAY_PROBE)

    if not found:
        return found

    consec_miss = 0
    for sub in range(SUB_MAX_LOW + 1, SUB_MAX_HIGH + 1):
        pid = f"{base}{sub:02d}"
        valid, _ = probe_precinct_id(sess, pid)
        if valid:
            found.append(pid)
            consec_miss = 0
        else:
            consec_miss += 1
            if consec_miss >= HIGH_RANGE_STOP_CONSEC:
                break
        time.sleep(DELAY_PROBE)

    return found


def download_raw_html(sess, pid):
    """Save both tabs to data/raw/. Returns True on success."""
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    for tab, fname in [
        ("Candidates", f"precinct_{pid}_candidates.html"),
        ("Contests", f"precinct_{pid}_contests.html"),
    ]:
        url = f"{DETAIL_URL}?ID=&part={pid}&ptlPKID=&ptlhPKID=&tab={tab}"
        try:
            resp = sess.get(url, timeout=20)
            resp.raise_for_status()
            (RAW_DIR / fname).write_text(resp.text, encoding="utf-8")
            time.sleep(DELAY_PROBE)
        except Exception as e:
            print(f"  [warn] failed to fetch {pid} {tab}: {e}")
            return False
    return True


async def main():
    seeds = json.loads(SEEDS_FILE.read_text())
    target_seeds = [
        s for s in seeds
        if s.get("County Number", "").zfill(2) in TARGET_COUNTIES
    ]
    print(f"Target seeds: {len(target_seeds)} across counties {list(TARGET_COUNTIES.values())}")

    existing = json.loads(OUTPUT_FILE.read_text()) if OUTPUT_FILE.exists() else []
    existing_ids = {p["precinct_id"] for p in existing}
    print(f"Existing precincts in {OUTPUT_FILE.name}: {len(existing)}")

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        context = await browser.new_context()
        print("Establishing session...")
        await establish_session(context)
        cookies = await extract_cookies(context)
        await browser.close()

    sess = make_requests_session(cookies)

    new_precincts = []
    for i, seed in enumerate(target_seeds, 1):
        county_num = seed["County Number"].zfill(2)
        county_name = seed["County"]
        ld = seed["Legislative District"].zfill(2)
        area = seed["Precinct Number"].zfill(2)

        found = probe_tuple(sess, county_num, ld, area)
        new = [pid for pid in found if pid not in existing_ids]
        print(
            f"[{i}/{len(target_seeds)}] {county_num} {county_name} LD={ld} area={area} "
            f"→ found={len(found)} new={len(new)} {new if new else ''}"
        )

        for pid in new:
            new_precincts.append({
                "precinct_id": pid,
                "county": county_name,
                "county_number": county_num,
                "legislative_district": ld,
            })
            existing_ids.add(pid)

    if not new_precincts:
        print("\nNo new precincts found.")
        return

    print(f"\nDownloading raw HTML for {len(new_precincts)} new precincts...")
    for p in new_precincts:
        ok = download_raw_html(sess, p["precinct_id"])
        print(f"  {p['precinct_id']} {p['county']}: {'ok' if ok else 'FAIL'}")

    merged = existing + new_precincts
    merged.sort(key=lambda x: x["precinct_id"])
    OUTPUT_FILE.write_text(json.dumps(merged, indent=2))
    print(f"\nMerged: {len(existing)} + {len(new_precincts)} = {len(merged)} precincts in {OUTPUT_FILE.name}")

    by_county = {}
    for p in new_precincts:
        by_county[p["county"]] = by_county.get(p["county"], 0) + 1
    print("New precincts by county:")
    for c, n in sorted(by_county.items()):
        print(f"  {c}: +{n}")


if __name__ == "__main__":
    asyncio.run(main())
