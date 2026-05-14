# ND Voting — 2026 Primary Election Ballot Scraper

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python: 3.10+](https://img.shields.io/badge/Python-3.10%2B-blue.svg)](https://www.python.org/)

Scrapes ballot data for every precinct in North Dakota from the Secretary of State's [Voter Information Portal](https://vip.sos.nd.gov/) for the **2026 Primary Election** (June 9, 2026, `Key_Election=346`).

Discovers all valid precinct IDs statewide, fetches raw ballot HTML for each, and parses it into structured CSV files with candidate races, ballot measures, and district metadata.

## Results

| Metric | Count |
|--------|-------|
| Counties | 53 |
| Precincts | 933 |
| Raw HTML files | 1,866 |
| Parsed ballot rows | 28,305 |
| Unique contests | 177 |

## How It Works

The ND SOS VIP site is an ASP.NET WebForms app. A session is established by performing an address lookup (any valid ND address), which sets `ASP.NET_SessionId` and `NDVIP` cookies. Once the session exists, any precinct's ballot can be retrieved by changing the `part=` URL parameter — no re-authentication needed.

### Precinct ID Structure

Each precinct has an 8-digit ID: `CCLLAASS`

| Digits | Meaning | Example |
|--------|---------|---------|
| `CC` | County number (01–53) | `09` = Cass |
| `LL` | Legislative district | `22` = District 22 |
| `AA` | Area code (from precincts.aspx table) | `03` |
| `SS` | Sub-precinct within area | `01` |

These IDs are not published directly. They're discovered by paginating the Statewide Polling Places table on `precincts.aspx` (which provides county, LD, and area) and then probing sub-precinct suffixes `01`–`15` against the live site to find which return real ballot data.

## Pipeline

The scraper runs in three stages:

```
1. Discovery       2. Scrape           3. Parse
precincts.aspx  →  HTML per precinct  →  CSV files
(~12 min)          (~100 min)            (~2 min)
```

### Step 1: Discover Precincts

```bash
python3 all_precincts_discovery.py
```

- **Phase A**: Paginates the Statewide Polling Places table (149 pages, ~0.5s/page) via Playwright
- **Phase B**: Probes sub-precinct IDs using `requests` (~170 probes/min with early-stop optimization)
- Outputs: `precinct_seeds.json`, `all_valid_precincts.json`

Flags:
- `--test` — Phase A limited to 3 pages, Phase B runs on those seeds only
- `--county N` — Only discover precincts for county number N (e.g., `--county 9` for Cass)
- `--skip-a` — Skip pagination, reuse existing `precinct_seeds.json`

### Step 2: Scrape Ballot HTML

```bash
python3 statewide_scrape.py
```

For each precinct, fetches both the **Candidates** tab (races with candidates) and **Contests** tab (ballot measures) via Playwright. Saves raw HTML to `data/raw/`.

Features:
- Checkpoint/resume via `scrape_checkpoint.json` (saves every 25 precincts)
- Automatic session refresh every 150 fetches
- Random 1.5–2.0s delay between requests

Flags:
- `--test N` — Only fetch the first N precincts
- `--county Name` — Only fetch one county (e.g., `--county Cass`)
- `--resume` — Skip precincts already in the checkpoint file

To resume after an interruption:
```bash
python3 statewide_scrape.py --resume
```

### Step 3: Parse to CSV

```bash
python3 phase2_parse_ballots.py
```

Parses all `data/raw/precinct_*_{candidates,contests}.html` files into two CSVs:

**`parsed_ballots.csv`** — One row per contest per precinct:

| Column | Description |
|--------|-------------|
| `precinct_id` | 8-digit precinct ID |
| `county` | County name (from HTML district metadata) |
| `legislative_district` | e.g., "District 22" |
| `school_district` | School district name |
| `city_district` | City/township (if applicable) |
| `county_commissioner_district` | Commissioner district |
| `judicial_district` | Judicial district |
| `contest_name` | Race name (e.g., "Representative in Congress") |
| `party` | Party (e.g., "Republican Party") |
| `vote_for_count` | Number of candidates to vote for |
| `candidates` | Semicolon-separated candidate names |
| `is_ballot_measure` | True/False |
| `ballot_measure_title` | Measure title (if applicable) |

**`contest_comparison.csv`** — Pivot table showing which contests appear in which precincts:

| Column | Description |
|--------|-------------|
| `contest` | Contest key (name + party) |
| `precinct_count` | Number of precincts with this contest |
| `unique_to_precinct` | Precinct ID if contest appears in only one |
| `{precinct_id}` | "Y" if this precinct has this contest |

## Installation

Requires Python 3.10+.

```bash
git clone https://github.com/rpuffe/ndvoting.git
cd ndvoting
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
playwright install chromium
```

Dependencies (see [requirements.txt](requirements.txt) / [pyproject.toml](pyproject.toml)):
[Playwright](https://playwright.dev/python/) (Chromium), [BeautifulSoup4](https://pypi.org/project/beautifulsoup4/),
[Requests](https://pypi.org/project/requests/), [pandas](https://pandas.pydata.org/), [openpyxl](https://openpyxl.readthedocs.io/).

## Project Structure

```
ndvoting/
├── all_precincts_discovery.py   # Step 1: Discover precinct IDs
├── statewide_scrape.py          # Step 2: Fetch ballot HTML
├── phase2_parse_ballots.py      # Step 3: Parse HTML → CSV
├── phase1_discover_precincts.py # (legacy) Stutsman-only discovery
├── distill_ballot_measures.py   # Distill parsed_ballots → one row per measure
├── validate_master_list.py      # Compare master list vs SOS data (Phase 3)
├── generate_corrections_report.py # User-edited master list vs SOS (Phase 4)
├── all_valid_precincts.json     # 933 precinct IDs with metadata
├── precinct_seeds.json          # Raw table data from precincts.aspx
└── data/
    ├── raw/                     # 1,866 HTML files (gitignored — regenerable)
    └── sample/
        └── candidate_master_list_sample.csv  # Redacted schema example
```

## Data Note

The large output files (`parsed_ballots.csv`, `parsed_ballots.xlsx`, `contest_comparison.csv`,
`enriched_master_list*.csv`) and the 336 MB of raw scraped HTML under `data/raw/` are **not**
committed — they are regenerated by running the pipeline (`all_precincts_discovery.py` →
`statewide_scrape.py` → `phase2_parse_ballots.py`).

The candidate master list used by `validate_master_list.py` and `generate_corrections_report.py`
contains volunteer-collected PII (email, phone, address) and is gitignored. A redacted
schema-only example is provided at `data/sample/candidate_master_list_sample.csv` so the
scripts run out-of-the-box; supply your own master list at the path referenced by `ML_FILE` /
`UE_FILE` to do real validation.

## Full Run Instructions

To run the entire pipeline from scratch:

```bash
# 1. Discover all precinct IDs (~12 min)
nohup python3 -u all_precincts_discovery.py > /tmp/disc.log 2>&1 &
tail -f /tmp/disc.log

# 2. Scrape ballot HTML (~100 min)
nohup python3 -u statewide_scrape.py > /tmp/scrape.log 2>&1 &
tail -f /tmp/scrape.log

# 3. Parse into CSVs (~2 min)
python3 phase2_parse_ballots.py
```

## Notes

- The site uses Telerik RadGrid (paginated tables) and RadPanelBar (ballot measure accordions)
- The generic fallback page (returned for invalid precinct IDs) is consistently 124,848 bytes with 18 `candidateHeader` divs — used to distinguish real ballot data from invalid responses
- Some precincts have gaps in sub-precinct numbering (e.g., Stutsman area 40 has subs 01 and 04 but not 02–03), so the prober uses an early-stop window of 3 consecutive misses before moving on
- Session cookies expire after ~10 minutes of inactivity; the scraper refreshes every 150 fetches

## Disclaimer

This scraper hits a public North Dakota government site. The code rate-limits itself
(1.5–2.0s random delay between requests, session refresh every 150 fetches), and you
should keep it that way — please be a good citizen and don't hammer the SOS server.
Use of this data is your responsibility; the author makes no claim of accuracy or fitness
for any official purpose.

## License

[MIT](LICENSE) © 2026 Robert Puffe
