"""
all_precincts_discovery.py — Discover all valid precinct IDs statewide.

Phase A: Paginate precincts.aspx?eid=346 to collect all unique
         (county, LD, precinct_area) tuples.
Phase B: For each tuple, probe sub-precinct suffixes 01-09 using
         requests (fast, no browser overhead). Valid IDs contain
         candidateHeader divs and are not the generic fallback page.

ID structure: county(2) + LD(2) + area(2) + sub(2)
  - area  = Precinct Number from the table (zero-padded to 2 digits)
  - sub   = 01-09, probed for each area

Output:
  precinct_seeds.json       — deduplicated rows from precincts.aspx
  all_valid_precincts.json  — confirmed part= IDs with metadata

Usage:
  python3 all_precincts_discovery.py              # full run
  python3 all_precincts_discovery.py --test       # Phase A: first 3 pages only
  python3 all_precincts_discovery.py --county 2   # only county number 2 (Barnes)
  python3 all_precincts_discovery.py --skip-a     # skip Phase A, use existing seeds
"""

import argparse
import asyncio
import json
import time
from pathlib import Path

import requests
from bs4 import BeautifulSoup
from playwright.async_api import async_playwright

EID = 346
PRECINCTS_URL = f"https://vip.sos.nd.gov/precincts.aspx?eid={EID}"
WHERE_TO_VOTE_URL = "https://vip.sos.nd.gov/wheretovote.aspx"
DETAIL_URL = "https://vip.sos.nd.gov/WhereToVoteDetail.aspx"

SEEDS_FILE = Path("precinct_seeds.json")
OUTPUT_FILE = Path("all_valid_precincts.json")

DELAY_PAGINATION = 0.5       # seconds between page-turns in Phase A
DELAY_PROBE = 0.25           # seconds between requests probes in Phase B

SUB_PRECINCT_MAX = 99        # probe suffixes 01-99 for each area
EARLY_STOP_CONSEC = 30       # stop probing only after this many consecutive
                             # invalid IDs — sub-precinct numbering is sparse
                             # in some counties (e.g. McLean had hits at 50,
                             # 108, 180, 250), so a small cutoff systematically
                             # misses small-city precincts. The Phase B time
                             # budget is bounded by EARLY_STOP_CONSEC, not
                             # SUB_PRECINCT_MAX, so this remains fast.

# The generic fallback page (shown when precinct ID is invalid but session is valid)
# is consistently 124,848 bytes with exactly 18 candidateHeader divs.
# We reject pages within 2,000 bytes of this size.
FALLBACK_SIZE = 124_848
FALLBACK_TOLERANCE = 2_000

MIN_VALID_SIZE = 50_000       # real ballot pages are always larger than this


# ---------------------------------------------------------------------------
# Session helpers
# ---------------------------------------------------------------------------

async def establish_session(context) -> None:
    """Do one address lookup to get a valid ASP.NET session cookie."""
    page = await context.new_page()
    try:
        await page.goto(WHERE_TO_VOTE_URL, wait_until="networkidle", timeout=30000)
        await page.fill("#ctl00_ContentPlaceHolder1_txtHouseNumber", "210")
        await page.fill("#ctl00_ContentPlaceHolder1_txtZip", "58401")
        await page.click("#ctl00_ContentPlaceHolder1_btnSearch")
        await page.wait_for_load_state("networkidle", timeout=30000)
        for row in await page.query_selector_all("tr"):
            if "10th St SE" in await row.inner_text():
                btn = await row.query_selector("input[type=submit], button, a")
                if btn:
                    await btn.click()
                    await page.wait_for_load_state("networkidle", timeout=30000)
                    break
        cookies = await context.cookies()
        session_val = next(
            (c["value"][:20] for c in cookies if c["name"] == "ASP.NET_SessionId"), "?"
        )
        print(f"  Session established (id prefix: {session_val})")
    finally:
        await page.close()


async def extract_cookies(context) -> dict:
    """Return a name→value dict of all sos.nd.gov cookies."""
    all_cookies = await context.cookies()
    return {
        c["name"]: c["value"]
        for c in all_cookies
        if "sos.nd.gov" in c.get("domain", "")
    }


# ---------------------------------------------------------------------------
# Phase A: Paginate precincts.aspx statewide table
# ---------------------------------------------------------------------------

def extract_rows_from_html(html: str) -> list[dict]:
    """Extract rows from the statewide polling places table."""
    soup = BeautifulSoup(html, "html.parser")
    for table in soup.find_all("table"):
        headers = [th.get_text(strip=True) for th in table.find_all("th")]
        if "Legislative District" in headers and "Precinct Number" in headers:
            col_names = [h for h in headers if h != "Data pager"]
            rows = []
            for tr in table.find_all(
                "tr", class_=lambda c: c and ("rgRow" in c or "rgAltRow" in c)
            ):
                cells = [td.get_text(strip=True) for td in tr.find_all("td")]
                if len(cells) >= 4:
                    rows.append(dict(zip(col_names, cells)))
            return rows
    return []


def deduplicate_seeds(seeds: list[dict]) -> list[dict]:
    """
    Remove duplicate rows: each precinct appears 3x in the table
    (regular/vote-center/absentee). Deduplicate by (County Number, LD, Precinct Number).
    """
    seen = set()
    unique = []
    for s in seeds:
        key = (
            s.get("County Number", "").zfill(2),
            s.get("Legislative District", "").zfill(2),
            s.get("Precinct Number", "").zfill(2),
        )
        if key not in seen:
            seen.add(key)
            unique.append(s)
    return unique


async def paginate_precincts_table(context, max_pages: int = 999) -> list[dict]:
    """
    Paginate through the Statewide Polling Places table.
    Returns list of ALL raw row dicts (including duplicates — caller deduplicates).
    """
    page = await context.new_page()
    await page.goto(PRECINCTS_URL, wait_until="networkidle")

    all_seeds = []
    page_num = 1

    # Read total page count from the Statewide Polling Places grid specifically
    # (there are 6 grids on the page; this targets rgStatewidePollingPlaces)
    total_pages = await page.evaluate("""
        () => {
            const container = document.querySelector(
                '[id*="rgStatewidePollingPlaces"] .rgInfoPart'
            );
            if (!container) return null;
            const m = container.textContent.match(/(\\d+)\\s+items?\\s+in\\s+(\\d+)\\s+pages?/i);
            return m ? parseInt(m[2]) : null;
        }
    """)
    effective_max = min(max_pages, total_pages) if total_pages else max_pages
    if total_pages:
        print(f"  Total pages in table: {total_pages} (will paginate up to {effective_max})")
    else:
        print(f"  Could not read total page count, will use content-change detection")

    while page_num <= effective_max:
        html = await page.content()
        rows = extract_rows_from_html(html)
        if not rows:
            print(f"  Page {page_num}: no rows found, stopping")
            break

        all_seeds.extend(rows)
        county_hint = rows[0].get("County", "?") if rows else "?"
        print(f"  Page {page_num}/{effective_max}: {len(rows)} rows | total raw: {len(all_seeds)} | county: {county_hint}")

        if page_num >= effective_max:
            print(f"  Reached last page ({page_num})")
            break

        # Target the Next button specifically inside rgStatewidePollingPlaces
        next_btn = await page.query_selector(
            "[id*='rgStatewidePollingPlaces'] input.rgPageNext"
        )
        if not next_btn:
            print(f"  No Next button for rgStatewidePollingPlaces at page {page_num}, stopping")
            break

        # Telerik disables via CSS class "rgDisabled", not the HTML disabled attribute
        disabled_attr = await next_btn.get_attribute("disabled")
        classes = await next_btn.get_attribute("class") or ""
        if disabled_attr is not None or "rgDisabled" in classes:
            print(f"  Last page reached (page {page_num})")
            break

        # JS click bypasses visibility/interactability checks (grid may be in hidden section)
        await page.evaluate("""
            () => {
                const btn = document.querySelector(
                    \"[id*='rgStatewidePollingPlaces'] input.rgPageNext\"
                );
                if (btn) btn.click();
            }
        """)
        await page.wait_for_load_state("networkidle")
        await asyncio.sleep(DELAY_PAGINATION)
        page_num += 1

    await page.close()
    return all_seeds


# ---------------------------------------------------------------------------
# Phase B: Probe IDs via requests
# ---------------------------------------------------------------------------

def make_requests_session(cookies: dict) -> requests.Session:
    sess = requests.Session()
    sess.cookies.update(cookies)
    sess.headers.update({
        "User-Agent": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/120.0.0.0 Safari/537.36"
        )
    })
    return sess


def probe_precinct_id(sess: requests.Session, precinct_id: str) -> tuple[bool, str]:
    """
    Return (is_valid, reason) for a precinct ID.
    Uses the pre-established requests session (cookies already set).
    """
    url = (
        f"{DETAIL_URL}?ID=&part={precinct_id}"
        f"&ptlPKID=&ptlhPKID=&tab=Candidates"
    )
    try:
        resp = sess.get(url, timeout=15, allow_redirects=True)
    except Exception as e:
        return False, f"exception: {e}"

    final_url = resp.url.lower()

    if "portallist" in final_url:
        return False, "redirect_portal"
    if "wheretovote.aspx" in final_url:
        return False, "session_expired"
    if "wheretovotedetail" not in final_url:
        return False, f"unexpected_url"

    html = resp.text
    size = len(html)

    if size < MIN_VALID_SIZE:
        return False, f"too_small_{size}"
    if abs(size - FALLBACK_SIZE) <= FALLBACK_TOLERANCE:
        return False, f"fallback_page_{size}"
    if "candidateHeader" not in html:
        return False, "no_candidateHeader"

    return True, "ok"


def discover_precincts_for_area(
    sess: requests.Session,
    county_name: str,
    county_num: str,
    ld: str,
    area: str,
) -> list[str]:
    """
    Probe sub-precinct suffixes 01-SUB_PRECINCT_MAX for one (county, LD, area) tuple.
    Stops after EARLY_STOP_CONSEC consecutive fallbacks (but resets counter on a valid hit,
    to handle gaps like Stutsman area=40 where subs 01 and 04 are valid but 02-03 are not).
    Returns list of valid precinct IDs found.
    """
    found = []
    base = f"{county_num.zfill(2)}{ld.zfill(2)}{area.zfill(2)}"
    consec_invalid = 0
    actual_probes = 0

    for sub in range(1, SUB_PRECINCT_MAX + 1):
        pid = f"{base}{sub:02d}"
        valid, reason = probe_precinct_id(sess, pid)
        actual_probes += 1
        if valid:
            found.append(pid)
            consec_invalid = 0
        else:
            consec_invalid += 1
            if consec_invalid >= EARLY_STOP_CONSEC:
                break
        time.sleep(DELAY_PROBE)

    return found, actual_probes


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

async def main(args):
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        context = await browser.new_context(
            user_agent=(
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/120.0.0.0 Safari/537.36"
            )
        )

        print("Establishing session...")
        await establish_session(context)
        print()

        # ---- Phase A -------------------------------------------------------
        if args.skip_a and SEEDS_FILE.exists():
            print(f"Skipping Phase A, loading {SEEDS_FILE}")
            raw_seeds = json.loads(SEEDS_FILE.read_text())
            all_seeds = deduplicate_seeds(raw_seeds)
            print(f"  {len(raw_seeds)} raw rows → {len(all_seeds)} unique after dedup")
        else:
            print("=== Phase A: Paginate precincts.aspx ===")
            max_pages = 3 if args.test else 999
            raw_seeds = await paginate_precincts_table(context, max_pages=max_pages)
            all_seeds = deduplicate_seeds(raw_seeds)
            SEEDS_FILE.write_text(json.dumps(all_seeds, indent=2))
            print(f"Saved {len(all_seeds)} unique seeds to {SEEDS_FILE} "
                  f"(from {len(raw_seeds)} raw rows)")

        # Filter by county if requested
        if args.county is not None:
            target = str(args.county).zfill(2)
            all_seeds = [s for s in all_seeds if s.get("County Number", "").zfill(2) == target]
            print(f"Filtered to county {args.county}: {len(all_seeds)} seeds")

        # Show summary
        print(f"\nUnique (county, LD, area) tuples to probe: {len(all_seeds)}")
        est_seconds = len(all_seeds) * SUB_PRECINCT_MAX * DELAY_PROBE
        print(f"Estimated Phase B time: ~{est_seconds/60:.0f} min "
              f"({len(all_seeds) * SUB_PRECINCT_MAX} probes at {DELAY_PROBE}s each)")

        # Extract cookies for requests session
        print("\nExtracting session cookies...")
        cookies = await extract_cookies(context)
        print(f"  Cookies: {list(cookies.keys())}")
        await browser.close()

    # ---- Phase B (outside Playwright context, using requests) --------------
    print("\n=== Phase B: Probe sub-precinct IDs via requests ===")
    sess = make_requests_session(cookies)

    all_precincts: list[dict] = []
    start_time = time.time()
    probe_count = 0

    for i, seed in enumerate(all_seeds):
        county_name = seed.get("County", "")
        county_num = seed.get("County Number", "").zfill(2)
        ld = seed.get("Legislative District", "").zfill(2)
        area = seed.get("Precinct Number", "").zfill(2)

        found, actual_probes = discover_precincts_for_area(sess, county_name, county_num, ld, area)
        probe_count += actual_probes

        for pid in found:
            all_precincts.append({
                "precinct_id": pid,
                "county": county_name,
                "county_number": county_num,
                "legislative_district": ld,
            })

        elapsed = time.time() - start_time
        rate = probe_count / elapsed * 60
        status = f"+{len(found)}" if found else "none"
        print(
            f"[{i+1:>4}/{len(all_seeds)}] {county_num} {county_name} "
            f"LD={ld} area={area} → {status} "
            f"(total={len(all_precincts)}, {rate:.0f} probes/min)"
        )

        # Session health check every 200 areas: re-verify a known-good ID
        if (i + 1) % 200 == 0:
            test_valid, test_reason = probe_precinct_id(sess, "47125001")
            if not test_valid:
                print(f"\n[WARNING] Session may be stale ({test_reason}). "
                      f"Re-establishing is not supported in requests mode. "
                      f"Continuing anyway...")

    # Save output
    OUTPUT_FILE.write_text(json.dumps(all_precincts, indent=2))

    elapsed_total = time.time() - start_time
    print(f"\n=== Done ===")
    print(f"Total valid precinct IDs: {len(all_precincts)}")
    print(f"Total probes: {probe_count}")
    print(f"Time: {elapsed_total/60:.1f} minutes")
    print(f"Saved to {OUTPUT_FILE}")

    # Summary by county
    by_county: dict[str, int] = {}
    for entry in all_precincts:
        by_county[entry["county"]] = by_county.get(entry["county"], 0) + 1
    print("\nBy county:")
    for county, count in sorted(by_county.items()):
        print(f"  {county}: {count}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--test", action="store_true",
        help="Phase A only: paginate first 3 pages, no Phase B probing"
    )
    parser.add_argument(
        "--skip-a", action="store_true", dest="skip_a",
        help="Skip Phase A and load existing precinct_seeds.json"
    )
    parser.add_argument(
        "--county", type=int, default=None,
        help="Only process one county number (e.g. --county 2 for Barnes)"
    )
    args = parser.parse_args()
    asyncio.run(main(args))
