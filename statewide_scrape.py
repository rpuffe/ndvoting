"""
statewide_scrape.py — Fetch Candidates + Contests HTML for every precinct.

Reads all_valid_precincts.json (output of all_precincts_discovery.py),
fetches both tabs for each precinct, validates the response, and saves
HTML to data/raw/.

Features:
  - Checkpoint/resume: tracks completed IDs in scrape_checkpoint.json
  - Cookie refresh: re-establishes session if a redirect is detected
  - Progress logging: "Fetching X/Y (county: Z)"
  - 1.5–2s delay between requests

Usage:
  python3 statewide_scrape.py                  # full run
  python3 statewide_scrape.py --test 5         # first 5 precincts only
  python3 statewide_scrape.py --county Cass    # one county only
  python3 statewide_scrape.py --resume         # skip already-completed IDs
"""

import argparse
import asyncio
import json
import random
import time
from pathlib import Path

from playwright.async_api import async_playwright

WHERE_TO_VOTE_URL = "https://vip.sos.nd.gov/wheretovote.aspx"
DETAIL_URL = "https://vip.sos.nd.gov/WhereToVoteDetail.aspx"
PORTAL_URL_FRAGMENT = "portallist"

RAW_DIR = Path("data/raw")
RAW_DIR.mkdir(parents=True, exist_ok=True)

PRECINCTS_FILE = Path("all_valid_precincts.json")
CHECKPOINT_FILE = Path("scrape_checkpoint.json")

DELAY_MIN = 1.5
DELAY_MAX = 2.0
MAX_RETRIES = 2


# ---------------------------------------------------------------------------
# Session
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
        session = next((c["value"][:20] for c in cookies if c["name"] == "ASP.NET_SessionId"), "?")
        print(f"  Session refreshed (id prefix: {session})")
    finally:
        await page.close()


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------

def is_valid_ballot_page(html: str, url: str) -> tuple[bool, str]:
    """Returns (is_valid, reason)."""
    if PORTAL_URL_FRAGMENT in url.lower():
        return False, "redirect_to_portal"
    if "wheretovotedetail" not in url.lower():
        return False, f"unexpected_url: {url.split('/')[-1][:40]}"
    if html.count("candidateHeader") == 0:
        return False, "no_candidateHeader"
    return True, "ok"


# ---------------------------------------------------------------------------
# Checkpoint helpers
# ---------------------------------------------------------------------------

def load_checkpoint() -> set[str]:
    if CHECKPOINT_FILE.exists():
        data = json.loads(CHECKPOINT_FILE.read_text())
        return set(data.get("completed", []))
    return set()


def save_checkpoint(completed: set[str]) -> None:
    CHECKPOINT_FILE.write_text(json.dumps({"completed": sorted(completed)}, indent=2))


# ---------------------------------------------------------------------------
# Fetch one precinct
# ---------------------------------------------------------------------------

async def fetch_precinct(context, precinct_id: str, session_refreshed: bool = False) -> dict:
    """
    Fetch Candidates + Contests tab HTML for a precinct.
    Returns result dict; saves HTML to data/raw/.
    If we get a portal redirect, refreshes session and retries once.
    """
    result = {
        "precinct_id": precinct_id,
        "success": False,
        "reason": "not_tried",
        "candidates_size": 0,
        "contests_size": 0,
    }

    for attempt in range(MAX_RETRIES):
        page = await context.new_page()
        try:
            # --- Candidates tab ---
            cand_url = f"{DETAIL_URL}?ID=&part={precinct_id}&ptlPKID=&ptlhPKID=&tab=Candidates"
            await page.goto(cand_url, wait_until="networkidle", timeout=30000)
            cand_html = await page.content()
            actual_url = page.url

            valid, reason = is_valid_ballot_page(cand_html, actual_url)

            if not valid:
                await page.close()
                if reason.startswith("redirect") and attempt < MAX_RETRIES - 1:
                    print(f"    [REFRESH] Session expired for {precinct_id}, refreshing...")
                    await establish_session(context)
                    await asyncio.sleep(DELAY_MAX)
                    continue
                result["reason"] = reason
                return result

            # --- Save candidates HTML ---
            (RAW_DIR / f"precinct_{precinct_id}_candidates.html").write_text(
                cand_html, encoding="utf-8"
            )

            # --- Contests tab ---
            await asyncio.sleep(random.uniform(DELAY_MIN, DELAY_MAX))
            cont_url = f"{DETAIL_URL}?ID=&part={precinct_id}&ptlPKID=&ptlhPKID=&tab=Contests"
            await page.goto(cont_url, wait_until="networkidle", timeout=30000)
            cont_html = await page.content()
            (RAW_DIR / f"precinct_{precinct_id}_contests.html").write_text(
                cont_html, encoding="utf-8"
            )

            result["success"] = True
            result["reason"] = "ok"
            result["candidates_size"] = len(cand_html)
            result["contests_size"] = len(cont_html)
            return result

        except Exception as e:
            result["reason"] = f"exception: {type(e).__name__}: {e}"
            await page.close()
            if attempt < MAX_RETRIES - 1:
                print(f"    [RETRY] {precinct_id}: {e}")
                await asyncio.sleep(DELAY_MAX)
                continue
            return result
        finally:
            try:
                await page.close()
            except Exception:
                pass

    return result


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

async def main(args):
    if not PRECINCTS_FILE.exists():
        print(f"ERROR: {PRECINCTS_FILE} not found. Run all_precincts_discovery.py first.")
        return

    all_precincts = json.loads(PRECINCTS_FILE.read_text())

    # Filter
    if args.county:
        all_precincts = [p for p in all_precincts if p["county"].lower() == args.county.lower()]
        print(f"Filtered to county '{args.county}': {len(all_precincts)} precincts")

    if args.test:
        all_precincts = all_precincts[:args.test]
        print(f"Test mode: first {args.test} precincts")

    # Load checkpoint
    completed = load_checkpoint() if args.resume else set()
    remaining = [p for p in all_precincts if p["precinct_id"] not in completed]

    print(f"\nTotal precincts: {len(all_precincts)}")
    print(f"Already done:    {len(completed)}")
    print(f"To fetch:        {len(remaining)}")

    est_minutes = len(remaining) * 2 * (DELAY_MIN + DELAY_MAX) / 2 / 60
    print(f"Estimated time:  ~{est_minutes:.0f} minutes at {DELAY_MIN}-{DELAY_MAX}s delay per tab\n")

    if not remaining:
        print("Nothing to do.")
        return

    start_time = time.time()
    success_count = 0
    fail_count = 0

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

        for i, precinct in enumerate(remaining):
            pid = precinct["precinct_id"]
            county = precinct.get("county", "?")
            total = len(remaining)

            # Periodic session refresh (every 150 fetches ≈ 7-8 min)
            if i > 0 and i % 150 == 0:
                print(f"\n[Checkpoint] Refreshing session at precinct {i}/{total}...")
                await establish_session(context)
                save_checkpoint(completed)
                print()

            result = await fetch_precinct(context, pid)

            if result["success"]:
                completed.add(pid)
                success_count += 1
                elapsed = time.time() - start_time
                rate = success_count / elapsed * 60
                print(
                    f"[{i+1:>4}/{total}] {pid} ({county}) "
                    f"cand={result['candidates_size']:,} cont={result['contests_size']:,} "
                    f"| {rate:.1f}/min"
                )
            else:
                fail_count += 1
                print(
                    f"[{i+1:>4}/{total}] {pid} ({county}) FAILED: {result['reason']}"
                )

            # Save checkpoint every 25 precincts
            if (i + 1) % 25 == 0:
                save_checkpoint(completed)

            await asyncio.sleep(random.uniform(DELAY_MIN, DELAY_MAX))

        save_checkpoint(completed)
        await browser.close()

    elapsed_total = time.time() - start_time
    print(f"\n=== Done ===")
    print(f"Success: {success_count}")
    print(f"Failed:  {fail_count}")
    print(f"Time:    {elapsed_total/60:.1f} minutes")
    print(f"HTML files in data/raw/: {len(list(RAW_DIR.glob('precinct_*.html')))}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--test", type=int, default=None,
                        help="Only fetch first N precincts")
    parser.add_argument("--county", type=str, default=None,
                        help="Only fetch precincts for this county name (e.g. 'Cass')")
    parser.add_argument("--resume", action="store_true",
                        help="Skip precincts already in scrape_checkpoint.json")
    args = parser.parse_args()
    asyncio.run(main(args))
