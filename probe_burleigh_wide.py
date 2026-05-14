"""Brute-force probe Burleigh County (08) at wider (LD, area) combinations.

Phase A seeds for Burleigh only covered areas 01-05 across 6 LDs. Wing and
Regan precincts weren't found there. This script probes areas 06-20 for
each known LD, and also tries a handful of plausible extra LDs, with
subs 01-50. Merges any finds into all_valid_precincts.json and downloads
raw HTML for each.
"""

import asyncio
import json
import time
from pathlib import Path

from playwright.async_api import async_playwright

from all_precincts_discovery import (
    establish_session,
    extract_cookies,
    make_requests_session,
    probe_precinct_id,
)
from targeted_rediscover import download_raw_html, OUTPUT_FILE

COUNTY_NUM = "08"
COUNTY_NAME = "Burleigh"
LDS = ["07", "08", "30", "32", "35", "47"]
AREAS = [f"{i:02d}" for i in range(1, 21)]  # 01-20
SUB_MAX = 50
DELAY = 0.15


def main():
    async def _session():
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            context = await browser.new_context()
            await establish_session(context)
            cookies = await extract_cookies(context)
            await browser.close()
            return cookies

    cookies = asyncio.run(_session())
    sess = make_requests_session(cookies)

    existing = json.loads(OUTPUT_FILE.read_text())
    existing_ids = {p["precinct_id"] for p in existing}

    new_precincts = []
    total_probes = 0
    start = time.time()

    for ld in LDS:
        for area in AREAS:
            base = f"{COUNTY_NUM}{ld}{area}"
            found_in_tuple = 0
            for sub in range(1, SUB_MAX + 1):
                pid = f"{base}{sub:02d}"
                if pid in existing_ids:
                    found_in_tuple += 1
                    continue
                valid, _ = probe_precinct_id(sess, pid)
                total_probes += 1
                if valid:
                    found_in_tuple += 1
                    new_precincts.append({
                        "precinct_id": pid,
                        "county": COUNTY_NAME,
                        "county_number": COUNTY_NUM,
                        "legislative_district": ld,
                    })
                    existing_ids.add(pid)
                    print(f"  HIT {pid}")
                time.sleep(DELAY)
            elapsed = time.time() - start
            print(f"LD={ld} area={area}: tuple_total={found_in_tuple} "
                  f"(probes={total_probes}, elapsed={elapsed/60:.1f}m)")

    if not new_precincts:
        print("\nNo new precincts found.")
        return

    print(f"\nDownloading raw HTML for {len(new_precincts)} new precincts...")
    for p in new_precincts:
        ok = download_raw_html(sess, p["precinct_id"])
        print(f"  {p['precinct_id']}: {'ok' if ok else 'FAIL'}")

    merged = existing + new_precincts
    merged.sort(key=lambda x: x["precinct_id"])
    OUTPUT_FILE.write_text(json.dumps(merged, indent=2))
    print(f"\nMerged: {len(existing)} + {len(new_precincts)} = {len(merged)}")


if __name__ == "__main__":
    main()
