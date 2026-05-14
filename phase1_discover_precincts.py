"""
Phase 1: Precinct Discovery for Stutsman County (county 47)
ND Secretary of State VIP site: vip.sos.nd.gov

Strategy: Address-grid scraping (much more reliable than ID enumeration)
- The address search results page embeds all precinct IDs in the HTML
- Search various house numbers across all Stutsman County zip codes
- Extract 8-digit precinct IDs (pattern: 47XXXXXX) from the result grid
- For each discovered precinct, fetch and save Candidates + Contests tab HTML

Stutsman County zip codes:
  58401, 58402, 58405 - Jamestown
  58422 - Courtenay
  58424 - Cleveland
  58467 - Medina
  58472 - Montpelier
  58479 - Pingree
  58480 - Spiritwood Lake
  58484 - Streeter
"""

import asyncio
import csv
import json
import re
from pathlib import Path

from playwright.async_api import async_playwright

BASE_URL = "https://vip.sos.nd.gov"
WHERE_TO_VOTE_URL = f"{BASE_URL}/wheretovote.aspx"
DETAIL_URL = f"{BASE_URL}/WhereToVoteDetail.aspx"

RAW_DIR = Path("data/raw")
RAW_DIR.mkdir(parents=True, exist_ok=True)

# All Stutsman County zip codes
STUTSMAN_ZIPS = [
    "58401",  # Jamestown
    "58402",  # Jamestown (PO boxes / alternate)
    "58405",  # Jamestown (James Valley)
    "58422",  # Courtenay
    "58424",  # Cleveland
    "58467",  # Medina
    "58472",  # Montpelier
    "58479",  # Pingree
    "58480",  # Spiritwood Lake
    "58484",  # Streeter
]

# House numbers to probe per zip — mix of small (rural towns) and large (Jamestown)
HOUSE_NUMBERS = [
    "1", "2", "3", "4", "5", "10", "11", "12", "21", "22",
    "100", "200", "300", "400", "500", "600", "700", "800",
    "101", "201", "301", "401", "501", "601",
]

DELAY_BETWEEN_SEARCHES = 1.5  # seconds
DELAY_BETWEEN_PRECINCT_FETCHES = 1.5  # seconds


def extract_precinct_ids(html: str) -> set:
    """
    Extract all 8-digit precinct IDs starting with '47' from search result HTML.
    The grid stores them in hidden <td> cells and in link hrefs.
    """
    ids = set()

    # Pattern 1: 8-digit IDs starting with 47 in href/value attributes
    for m in re.finditer(r'(?:part=|Part=|value="|>)(47\d{6})(?:[&"<]|$)', html):
        ids.add(m.group(1))

    # Pattern 2: bare 8-digit numbers starting with 47 anywhere
    for m in re.finditer(r'\b(47\d{6})\b', html):
        candidate = m.group(1)
        # Sanity check: county 47, last 2 digits as precinct number (01-99)
        last_two = int(candidate[-2:])
        if 1 <= last_two <= 99:
            ids.add(candidate)

    return ids


async def search_and_extract_precincts(page, house_num: str, zip_code: str) -> set:
    """
    Search the address form and extract all precinct IDs from the result grid.
    Returns set of precinct IDs found.
    """
    try:
        await page.goto(WHERE_TO_VOTE_URL, wait_until="networkidle", timeout=20000)
        await page.fill("#ctl00_ContentPlaceHolder1_txtHouseNumber", house_num)
        await page.fill("#ctl00_ContentPlaceHolder1_txtZip", zip_code)
        await page.click("#ctl00_ContentPlaceHolder1_btnSearch")
        await page.wait_for_load_state("networkidle", timeout=20000)

        html = await page.content()
        found = extract_precinct_ids(html)

        if found:
            print(f"  {house_num}/{zip_code}: found {len(found)} precinct IDs: {sorted(found)}")
        else:
            print(f"  {house_num}/{zip_code}: no results")

        return found
    except Exception as e:
        print(f"  {house_num}/{zip_code}: error - {e}")
        return set()


async def establish_session(context) -> str:
    """
    Do the address lookup to get a valid ASP.NET session.
    Returns the session precinct URL.
    """
    page = await context.new_page()
    await page.goto(WHERE_TO_VOTE_URL, wait_until="networkidle")
    await page.fill("#ctl00_ContentPlaceHolder1_txtHouseNumber", "723")
    await page.fill("#ctl00_ContentPlaceHolder1_txtZip", "58401")
    await page.click("#ctl00_ContentPlaceHolder1_btnSearch")
    await page.wait_for_load_state("networkidle")

    # Click Select on any result to establish session
    rows = await page.query_selector_all("tr")
    for row in rows:
        text = await row.inner_text()
        if "723" in text and "ND" in text:
            btn = await row.query_selector("input[type=submit], button, a")
            if btn:
                await btn.click()
                await page.wait_for_load_state("networkidle")
                break

    session_url = page.url
    cookies = await context.cookies()
    sos_cookies = {c["name"]: c["value"] for c in cookies if "sos.nd.gov" in c.get("domain", "")}
    ndvip = sos_cookies.get("NDVIP", "")
    print(f"Session established: {session_url}")
    print(f"NDVIP cookie: {ndvip[:80]}")
    await page.close()
    return session_url


async def fetch_precinct_html(context, precinct_id: str) -> dict:
    """
    Fetch Candidates + Contests tab HTML for a precinct.
    Returns result dict; saves HTML to data/raw/.
    """
    result = {
        "precinct_id": precinct_id,
        "valid": False,
        "reason": "not_tried",
        "candidates_url": None,
        "contests_url": None,
        "candidates_size": 0,
        "contests_size": 0,
    }
    page = await context.new_page()
    try:
        # Candidates tab
        cand_url = f"{DETAIL_URL}?ID=&part={precinct_id}&ptlPKID=&ptlhPKID=&tab=Candidates"
        await page.goto(cand_url, wait_until="networkidle", timeout=30000)
        cand_html = await page.content()
        actual_url = page.url

        # Valid if stayed on detail page and has ballot content
        if "portallist" in actual_url.lower():
            result["reason"] = "redirected_to_portal"
            return result

        if "vote for" in cand_html.lower() and "party" in cand_html.lower():
            result["valid"] = True
            result["reason"] = "has_ballot_data"
        elif len(cand_html) > 50000:
            result["valid"] = True
            result["reason"] = "detail_page_present"
        else:
            result["reason"] = f"small_page_{len(cand_html)}"
            return result

        result["candidates_url"] = actual_url
        result["candidates_size"] = len(cand_html)
        (RAW_DIR / f"precinct_{precinct_id}_candidates.html").write_text(cand_html, encoding="utf-8")

        # Contests tab
        await asyncio.sleep(DELAY_BETWEEN_PRECINCT_FETCHES)
        cont_url = f"{DETAIL_URL}?ID=&part={precinct_id}&ptlPKID=&ptlhPKID=&tab=Contests"
        await page.goto(cont_url, wait_until="networkidle", timeout=30000)
        cont_html = await page.content()
        result["contests_url"] = page.url
        result["contests_size"] = len(cont_html)
        (RAW_DIR / f"precinct_{precinct_id}_contests.html").write_text(cont_html, encoding="utf-8")

        print(f"  [SAVED] {precinct_id}  candidates={len(cand_html):,}  contests={len(cont_html):,}")

    except Exception as e:
        result["reason"] = f"exception: {type(e).__name__}: {e}"
        print(f"  [ERROR] {precinct_id}: {e}")
    finally:
        await page.close()

    return result


async def main():
    print("=== Phase 1: Stutsman County Precinct Discovery ===")
    print(f"Zip codes: {STUTSMAN_ZIPS}")
    print(f"House numbers per zip: {len(HOUSE_NUMBERS)}")
    print(f"Total searches: {len(STUTSMAN_ZIPS) * len(HOUSE_NUMBERS)}")
    print()

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        context = await browser.new_context(
            user_agent=(
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/120.0.0.0 Safari/537.36"
            )
        )

        # Step 1: Establish session
        print("=== Step 1: Establish session ===")
        await establish_session(context)
        print()

        # Step 2: Discover precinct IDs via address grid
        print("=== Step 2: Discover precincts via address search ===")
        all_precinct_ids: set = set()
        search_page = await context.new_page()

        for zip_code in STUTSMAN_ZIPS:
            for house_num in HOUSE_NUMBERS:
                found = await search_and_extract_precincts(search_page, house_num, zip_code)
                all_precinct_ids.update(found)
                await asyncio.sleep(DELAY_BETWEEN_SEARCHES)

        await search_page.close()

        # Save discovery log
        discovery_log = sorted(all_precinct_ids)
        Path("discovered_precinct_ids.json").write_text(
            json.dumps({"count": len(discovery_log), "precinct_ids": discovery_log}, indent=2),
            encoding="utf-8",
        )
        print(f"\nDiscovered {len(all_precinct_ids)} unique precinct IDs: {discovery_log}")
        print()

        # Step 3: Fetch HTML for each discovered precinct
        print(f"=== Step 3: Fetch ballot HTML for {len(all_precinct_ids)} precincts ===")
        valid_precincts = []
        all_results = []

        for i, pid in enumerate(sorted(all_precinct_ids)):
            result = await fetch_precinct_html(context, pid)
            all_results.append(result)
            if result["valid"]:
                valid_precincts.append({
                    "precinct_id": pid,
                    "county": "Stutsman",
                    "county_code": "47",
                    "candidates_url": result["candidates_url"],
                    "contests_url": result["contests_url"],
                    "candidates_html_size": result["candidates_size"],
                    "contests_html_size": result["contests_size"],
                })
            if i < len(all_precinct_ids) - 1:
                await asyncio.sleep(DELAY_BETWEEN_PRECINCT_FETCHES)

        await browser.close()

    # Write outputs
    Path("valid_precincts.json").write_text(
        json.dumps(valid_precincts, indent=2), encoding="utf-8"
    )
    with open("valid_precincts.csv", "w", newline="", encoding="utf-8") as f:
        fieldnames = ["precinct_id", "county", "county_code", "candidates_url",
                      "contests_url", "candidates_html_size", "contests_html_size"]
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(valid_precincts)

    Path("probe_results.json").write_text(
        json.dumps(all_results, indent=2), encoding="utf-8"
    )

    print(f"\n=== Summary ===")
    print(f"Unique precinct IDs discovered: {len(all_precinct_ids)}")
    print(f"Successfully fetched:           {len(valid_precincts)}")
    for vp in valid_precincts:
        print(f"  {vp['precinct_id']}  candidates={vp['candidates_html_size']:,}")
    print(f"\nOutputs: valid_precincts.json, valid_precincts.csv, probe_results.json")
    print(f"Raw HTML: data/raw/precinct_*.html ({len(valid_precincts) * 2} files)")


if __name__ == "__main__":
    asyncio.run(main())
