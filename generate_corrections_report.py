#!/usr/bin/env python3
"""Phase 4: Corrections Report — user-edited master list vs SOS data.

Outputs:
  - corrections_needed.csv     Category B (real volunteer VoteX errors)
  - split_races_audit.csv      every SOS split-race grouping + ML handling
  - votex_still_blank.csv      ML rows missing VoteX, with SOS VF where matched

See /Users/robertpuffe/.claude/plans/phase-4-corrections-peppy-journal.md
"""

import re
from collections import defaultdict

import pandas as pd

SOS_FILE = "parsed_ballots.csv"
# User-edited master list CSV. Contains candidate PII and is gitignored;
# a redacted schema sample lives at data/sample/candidate_master_list_sample.csv.
# Override by editing this constant or symlinking your own file at the repo root.
UE_FILE = "data/sample/candidate_master_list_sample.csv"

CORRECTIONS_OUT = "corrections_needed.csv"
SPLITS_OUT = "split_races_audit.csv"
BLANKS_OUT = "votex_still_blank.csv"
ENRICHED_OUT = "enriched_master_list.csv"

# ── Helpers duplicated from validate_master_list.py ──────────────────

EXCLUDE_PATTERNS = ["newspaper", "minutes", "publication of"]

KNOWN_SOS_GAPS = {
    ("Burleigh", "Wing", "Wing Council Member"),
    ("Burleigh", "Wing", "Wing Mayor"),
    ("Burleigh", "Regan", "Regan Council Member"),
}


def is_excluded_contest(name):
    n = str(name).lower()
    return any(p in n for p in EXCLUDE_PATTERNS)


def normalize(s):
    s = str(s).lower().strip()
    s = re.sub(r"[\'\".,;:!?()#]", "", s)
    # Treat hyphens as spaces so "At-Large" matches "At Large".
    s = s.replace("-", " ")
    s = re.sub(r"\s+", " ", s)
    # Strip leading zeros from district numbers ("district 01" -> "district 1")
    s = re.sub(r"\bdistrict 0+(\d+)", r"district \1", s)
    return s


def parse_candidates(cand_str):
    if pd.isna(cand_str):
        return []
    out = []
    for c in str(cand_str).split(";"):
        c = re.sub(r"\s*\([^)]*\)\s*$", "", c.strip()).strip()
        if c:
            out.append(c)
    return out


def expand_party(code):
    return {
        "rep": "Republican Party",
        "dnpl": "Democratic-NPL Party",
        "non": "",
        "": "",
    }.get(str(code).lower().strip(), str(code))


# ── Variant detection ────────────────────────────────────────────────


def detect_variant(racename):
    """Return 'unexpired' | 'city' | 'rural' | 'regular'."""
    r = str(racename).lower()
    if re.search(r"\bunexpired\b", r) or re.search(r"\b\d+-year term\b", r):
        return "unexpired"
    if "city position" in r:
        return "city"
    if "rural position" in r or "rural seat" in r:
        return "rural"
    return "regular"


def strip_base(contest_name):
    """Strip SOS / ML variant suffixes to get the base contest name."""
    n = str(contest_name)
    n = re.sub(r"\s*Unexpired\s+\d+-Year Term\s*$", "", n, flags=re.I)
    n = re.sub(r"\s+\d+-Year Term\s*$", "", n, flags=re.I)
    n = re.sub(r"\s*-\s*(Unexpired\s+)?\d+-Year Term\s*$", "", n, flags=re.I)
    n = re.sub(r"\s*-\s*City Position\s*$", "", n, flags=re.I)
    n = re.sub(r"\s*-\s*Rural Position\s*$", "", n, flags=re.I)
    return n.strip()


def sos_variant(contest_name):
    n = str(contest_name).lower()
    if "unexpired" in n:
        return "unexpired"
    if "city position" in n:
        return "city"
    if "rural position" in n:
        return "rural"
    return "regular"


# ── Load SOS ─────────────────────────────────────────────────────────

sos_raw = pd.read_csv(SOS_FILE)
sos = sos_raw[
    (sos_raw["is_ballot_measure"] == False)  # noqa: E712
    & (~sos_raw["contest_name"].apply(is_excluded_contest))
].copy()

# Deduplicate: one row per (county, contest_name, sub, vote_for, party)
# then union candidates across precincts.
sos_contests = []
group_cols = ["county", "contest_name", "contest_sub_designation", "vote_for_count"]
for key, grp in sos.groupby(group_cols, dropna=False):
    county, contest_name, sub, vf = key
    cands = set()
    parties = set()
    for _, r in grp.iterrows():
        cands.update(parse_candidates(r["candidates"]))
        if pd.notna(r["party"]) and str(r["party"]).strip():
            parties.add(str(r["party"]).strip())
    raw_vf = int(vf) if pd.notna(vf) else 0
    cand_count = len(cands)
    # Volunteers enter VoteX capped at the number of filed candidates because
    # VOTE411 will only accept that many. If SOS says VF=3 but only 2 filed,
    # the correct value for the master list is 2.
    effective_vf = min(raw_vf, max(1, cand_count)) if cand_count > 0 else 0
    sos_contests.append({
        "county": county,
        "contest_name": contest_name,
        "sub": "" if pd.isna(sub) else str(sub),
        "vote_for": raw_vf,
        "effective_vf": effective_vf,
        "candidate_count": cand_count,
        "parties": parties,
        "candidates": sorted(cands),
    })
sos_df = pd.DataFrame(sos_contests)
print(f"SOS unique contests (non-measure, non-newspaper): {len(sos_df)}")

# Indices
# county-specific: (county_norm, base_contest_norm, sub_norm) -> list of sos_df idx
sos_by_county_base = defaultdict(list)
# wildcard (federal/statewide/state-leg): (base_contest_norm, sub_norm) -> idx list
sos_by_base = defaultdict(list)
for idx, row in sos_df.iterrows():
    base = strip_base(row["contest_name"])
    sos_by_county_base[(normalize(row["county"]), normalize(base), normalize(row["sub"]))].append(idx)
    sos_by_base[(normalize(base), normalize(row["sub"]))].append(idx)


# ── Load user-edited master list ─────────────────────────────────────

ue = pd.read_csv(UE_FILE)
ue = ue.iloc[4:].reset_index(drop=True)
for col in ["Type/Location", "racename", "VoteX", "race type", "district",
            "county", "fullname", "party"]:
    if col in ue.columns:
        ue[col] = ue[col].fillna("") if col != "VoteX" else ue[col]

print(f"User-edited data rows: {len(ue)}")


# ── Build candidate SOS keys for an ML row ───────────────────────────

COUNTY_RACE_TYPES = {
    "county commissioner", "county auditor", "county treasurer", "county sheriff",
    "county states attorney", "county state's attorney", "county recorder",
    "county clerk of district court", "county auditor/treasurer",
    "county treasurer/recorder", "county recorder/clerk of district court",
    "county treasurer/recorder/clerk of district court",
    "county commissioner at large by district", "county commissioner by district",
}


def ml_candidate_keys(row):
    """Return list of (scope, base_contest, sub) tuples to probe.

    scope: either a county name (normalized) or '*' for statewide.
    """
    racename = str(row["racename"]).strip()
    race_type = str(row.get("race type", "")).strip()
    district = str(row.get("district", "")).strip()
    county = str(row.get("county", "")).strip()
    type_loc = str(row["Type/Location"]).strip()
    rn_lower = racename.lower()
    rt_lower = race_type.lower()

    keys = []

    if type_loc == "____FEDERAL":
        keys.append(("*", normalize(strip_base(racename)), ""))
        return keys

    if type_loc == "___STATEWIDE":
        contest = re.sub(r"^North Dakota\s+", "", racename, flags=re.I)
        keys.append(("*", normalize(strip_base(contest)), ""))
        return keys

    if type_loc == "__JUDICIAL":
        m = re.match(
            r"^Judge of the District Court\s+(.+?)\s+District\s+(\d+)\s*$",
            race_type, re.I,
        )
        if m:
            jud, num = m.group(1).strip(), m.group(2)
            keys.append(("*", normalize(f"judge of the district court no {num}"), normalize(jud)))
        return keys

    if type_loc in ("_STATE REP", "_STATE _SEN"):
        contest = re.sub(r"^North Dakota\s+", "", racename, flags=re.I)
        m = re.match(r"(State (?:Senator|Representative))\s+(District\s+\d+)",
                     contest, re.I)
        if m:
            keys.append(("*", normalize(m.group(1)), normalize(m.group(2))))
        return keys

    # County-level race
    if rt_lower in COUNTY_RACE_TYPES or any(rt_lower.startswith(ct) for ct in COUNTY_RACE_TYPES):
        c = normalize(type_loc)
        if district:
            keys.append((c, normalize(race_type), normalize(district)))
            # "County Commissioner At Large By District" in SOS is just
            # "County Commissioner" with sub=district.
            if "county commissioner" in rt_lower:
                keys.append((c, normalize("County Commissioner"), normalize(district)))
                # Cass uses "County Commissioner Cass" as the contest name.
                keys.append((c, normalize(f"County Commissioner {type_loc}"), normalize(district)))
        keys.append((c, normalize(race_type), ""))
        return keys

    # Local (city / school / park) race
    c = normalize(type_loc)
    base = race_type if race_type else racename
    sub_candidates = []
    if district:
        sub_candidates.append(normalize(district))
    sub_candidates.append("")
    if "park" in rt_lower and district and "park" not in district.lower():
        sub_candidates.append(normalize(district + " park"))
    for sub in sub_candidates:
        keys.append((c, normalize(base), sub))

    # If the racename has an "at Large" qualifier the race_type column
    # doesn't, the variant suffix ("2-Year Term" etc.) might look like an
    # unexpired-only race when it's really "School Board Member at Large
    # Unexpired 2-Year Term". Add that variant explicitly.
    if "at large" in rn_lower and "at large" not in rt_lower:
        for sub in sub_candidates:
            keys.append((c, normalize(base + " at Large"), sub))
            keys.append((c, normalize(base + " at Large Unexpired 2-Year Term"), sub))

    # Alderperson Ward N: ML racename "Mott City Alderperson-Ward 1"
    # → SOS contest_name "Alderperson Ward 1", sub = city.
    if "alderperson" in rt_lower:
        m = re.search(r"ward\s*(\d+)", racename, re.I)
        if m and district:
            keys.append((c, normalize(f"Alderperson Ward {m.group(1)}"), normalize(district)))

    # School-board qualifier variants: racename may encode the sub-contest in
    # a trailing area/position fragment that the SOS contest_name absorbs.
    # Examples:
    #   "Billings County School Board Member District 2" (SOS contest:
    #       "School Board Member District 2")
    #   "Bowman School Board Member Bowman Area"         (SOS contest:
    #       "School Board Member Representative from the Bowman Area")
    #   "Central Cass School Board Member At-Large"      (SOS contest:
    #       "School Board Member at Large" / "School Board Member At-Large")
    if "school board" in rt_lower and racename.lower() != rt_lower:
        # Pull the fragment of racename that trails the race_type.
        m = re.search(re.escape(race_type) + r"\s*[-:]?\s*(.+?)\s*$", racename, re.I)
        qualifier = m.group(1).strip() if m else ""
        if qualifier:
            # Extract district's leading word ("Killdeer School" → "Killdeer")
            dist_lead = district.split()[0] if district else ""
            q_variants = [
                f"{race_type} {qualifier}",
                f"{race_type} Representative from the {qualifier}",
                f"{race_type} Representative from the {qualifier.replace(' Area', '')} Area",
                # Killdeer pattern: SOS prefixes qualifier with district lead word
                f"{race_type} {dist_lead} {qualifier}" if dist_lead else "",
            ]
            q_variants = [v for v in q_variants if v]
            if qualifier.lower() in ("at-large", "at large", "rural-at-large", "rural at-large"):
                q_variants.extend([
                    f"{race_type} at Large",
                    f"{race_type} At-Large",
                ])
            if district:
                for v in q_variants:
                    keys.append((c, normalize(v), normalize(district)))
                # Oliver "Center/Stanton" pattern: SOS encodes the seat in
                # sub_designation as "{Seat} - {district}", leaving contest_name
                # as plain "School Board Member".
                keys.append((c, normalize(race_type),
                             normalize(f"{qualifier} - {district}")))

    return keys


# ── Match an ML row to a specific SOS contest (variant-aware) ────────


def match_sos(row):
    """Return (sos_idx, confidence, group_vf_set) or (None, None, set()).

    `group_vf_set` = all vote_for values among candidate SOS contests for this
    ML row's (county, base, sub). Used to suppress false-positive corrections
    when SOS has a split race whose contests share contest_name but differ by
    vote_for_count (e.g. Belfield Park Board VF=2 + VF=3, both "Park Board
    Member") — volunteers with either VoteX are considered correct.
    """
    variant = detect_variant(row["racename"])
    ml_party = expand_party(row.get("party", ""))

    candidates = []
    for scope, base, sub in ml_candidate_keys(row):
        if scope == "*":
            idxs = sos_by_base.get((base, sub), [])
        else:
            idxs = sos_by_county_base.get((scope, base, sub), [])
        for i in idxs:
            if i not in candidates:
                candidates.append(i)

    if not candidates:
        return None, None, set()

    # Party filter (keep all if it would zero out matches)
    if ml_party:
        filtered = [i for i in candidates if ml_party in sos_df.at[i, "parties"] or not sos_df.at[i, "parties"]]
        if filtered:
            candidates = filtered

    # Use effective_vf (candidate-count-capped) and exclude empty contests so
    # we don't treat a SOS slot with zero filed candidates as a legitimate
    # alternative when suppressing "ambiguous split" corrections.
    group_vf_set = {
        int(sos_df.at[i, "effective_vf"])
        for i in candidates
        if int(sos_df.at[i, "candidate_count"]) > 0
    }

    # Variant filter
    variant_matches = [i for i in candidates if sos_variant(sos_df.at[i, "contest_name"]) == variant]

    def pick(idx, conf):
        return idx, conf, group_vf_set

    if variant == "city":
        if variant_matches:
            return pick(variant_matches[0], "high")
        if len(candidates) >= 2:
            vfs = sorted(candidates, key=lambda i: -sos_df.at[i, "vote_for"])
            return pick(vfs[0], "medium")
        return pick(candidates[0], "medium")

    if variant == "rural":
        if variant_matches:
            return pick(variant_matches[0], "high")
        if len(candidates) >= 2:
            vfs = sorted(candidates, key=lambda i: sos_df.at[i, "vote_for"])
            return pick(vfs[0], "medium")
        return pick(candidates[0], "medium")

    if variant_matches:
        if len(variant_matches) == 1:
            return pick(variant_matches[0], "high")
        return pick(variant_matches[0], "medium")

    return pick(candidates[0], "medium")


# ── Build outputs ────────────────────────────────────────────────────

corrections = []
blanks = []
enrich_status = [""] * len(ue)
enrich_contest = [""] * len(ue)
enrich_vf = [""] * len(ue)
enrich_notes = [""] * len(ue)

for idx, row in ue.iterrows():
    racename = str(row["racename"]).strip()
    fullname = str(row["fullname"]).strip()
    county = str(row.get("county", "")).strip() or str(row["Type/Location"]).strip()
    district = str(row.get("district", "")).strip()
    race_type = str(row.get("race type", "")).strip()

    if not racename:
        enrich_status[idx] = "no_racename"
        continue

    # Exclusions: newspaper, Wing/Regan
    if is_excluded_contest(race_type) or is_excluded_contest(racename):
        enrich_status[idx] = "excluded"
        enrich_notes[idx] = "newspaper/minutes race — not candidate-based"
        continue
    if (county, district, racename) in KNOWN_SOS_GAPS:
        enrich_status[idx] = "excluded"
        enrich_notes[idx] = "SOS does not publish a ballot page for this city; ML authoritative"
        continue

    votex_raw = row["VoteX"]
    has_votex = pd.notna(votex_raw) and str(votex_raw).strip() != ""
    try:
        current_votex = int(float(votex_raw)) if has_votex else None
    except (TypeError, ValueError):
        current_votex = None

    sos_idx, confidence, group_vf_set = match_sos(row)
    if sos_idx is None:
        enrich_status[idx] = "unmatched"
        if not has_votex:
            blanks.append({
                "county": county, "fullname": fullname, "racename": racename,
                "sos_votex": "", "sos_contest_name": "",
            })
        continue

    sos_row = sos_df.loc[sos_idx]
    # Use the candidate-count-capped effective vote-for. If SOS says vote-for-3
    # but only 1 candidate filed, volunteers correctly enter 1.
    sos_vf = int(sos_row["effective_vf"])
    sos_contest = sos_row["contest_name"]

    enrich_status[idx] = "matched" if confidence == "high" else "matched_fuzzy"
    enrich_contest[idx] = sos_contest
    enrich_vf[idx] = sos_vf
    if len(group_vf_set) > 1:
        enrich_notes[idx] = f"ambiguous split: SOS VFs in group = {sorted(group_vf_set)}"

    if not has_votex:
        blanks.append({
            "county": county, "fullname": fullname, "racename": racename,
            "sos_votex": sos_vf, "sos_contest_name": sos_contest,
        })
        continue

    if current_votex is None or current_votex == sos_vf:
        continue

    # Empty SOS contest — shouldn't happen because match_sos would have
    # preferred a non-empty sibling, but guard anyway.
    if sos_vf == 0:
        continue

    # Ambiguous split: SOS has multiple contests for this (county, base, sub)
    # with different effective VFs. If the volunteer's VoteX matches any of
    # them, they are correct — we just can't tell which SOS contest this
    # candidate belongs to without more info. Suppress the correction.
    if len(group_vf_set) > 1 and current_votex in group_vf_set:
        continue

    # Classify the correction
    is_state_rep = "state representative" in racename.lower() or race_type.lower() == "state representative"
    if is_state_rep and current_votex == 2 and sos_vf == 1:
        ctype = "unexpired_term_confusion"
    elif current_votex < sos_vf:
        ctype = "votex_too_low"
    else:
        ctype = "votex_too_high"

    corrections.append({
        "county": county,
        "fullname": fullname,
        "racename": racename,
        "current_votex": current_votex,
        "correct_votex": sos_vf,
        "correction_type": ctype,
        "sos_contest_name": sos_contest,
        "confidence": confidence,
    })


# ── Split-race audit ─────────────────────────────────────────────────

# Group SOS contests by (county, sub, normalized base). Emit groups with >=2.
sos_groups = defaultdict(list)
for idx, row in sos_df.iterrows():
    base = strip_base(row["contest_name"])
    sos_groups[(row["county"], normalize(row["sub"]), normalize(base))].append(idx)

# Build ML index for audit: (county_norm, district_norm, base_norm) -> list of
# (racename, variant, votex, fullname).
# Use the MATCHED SOS contest's base as the grouping key when available —
# otherwise rows with slightly different `race type` values (e.g. "School
# Board Member" vs "School Board Member at Large") get split into sibling
# groups and the audit can't find them together.
ml_by_group = defaultdict(list)
for idx, row in ue.iterrows():
    racename = str(row["racename"]).strip()
    race_type = str(row.get("race type", "")).strip()
    district = str(row.get("district", "")).strip()
    if not racename:
        continue
    county = str(row.get("county", "")).strip() or str(row["Type/Location"]).strip()
    matched_contest = enrich_contest[idx]
    if matched_contest:
        base_guess = strip_base(matched_contest)
    else:
        base_guess = strip_base(race_type) if race_type else strip_base(racename)
    vx = row["VoteX"]
    try:
        vx_val = int(float(vx)) if pd.notna(vx) and str(vx).strip() != "" else None
    except (TypeError, ValueError):
        vx_val = None
    fullname = str(row.get("fullname", "")).strip()
    ml_by_group[(normalize(county), normalize(district), normalize(base_guess))].append(
        (racename, detect_variant(racename), vx_val, fullname)
    )


def name_tokens(full):
    """Return normalized first+last name set for overlap checks."""
    parts = [t for t in re.split(r"\s+", normalize(full)) if t and len(t) > 1]
    if not parts:
        return set()
    # Use first and last only — middle initials/names vary between sources.
    if len(parts) == 1:
        return {parts[0]}
    return {parts[0], parts[-1]}


def candidate_in_ml(cand_name, ml_fullnames):
    """True if cand_name's first+last tokens appear in any ML fullname."""
    cand_tokens = name_tokens(cand_name)
    if not cand_tokens:
        return False
    for ml_name in ml_fullnames:
        if cand_tokens.issubset(name_tokens(ml_name)):
            return True
    return False

# Build statewide ML lookup: any ML row filed under a pseudo-county
# (___STATEWIDE / _STATE REP / _STATE _SEN / __JUDICIAL / ____FEDERAL) gets
# indexed by its base contest name for cross-county lookup, since SOS repeats
# the same contest in every county.
STATEWIDE_TYPE_LOCS = {"___STATEWIDE", "_STATE REP", "_STATE _SEN", "__JUDICIAL", "____FEDERAL"}
statewide_ml_by_base = defaultdict(set)
for _, row in ue.iterrows():
    type_loc = str(row["Type/Location"]).strip()
    if type_loc not in STATEWIDE_TYPE_LOCS:
        continue
    fullname = str(row.get("fullname", "")).strip()
    if not fullname:
        continue
    racename = str(row.get("racename", "")).strip()
    # Strip "North Dakota " prefix and variant suffixes to get the base
    rn = re.sub(r"^North Dakota\s+", "", racename, flags=re.I)
    base = strip_base(rn)
    # Also index by the contest half before " District N" for state-leg races
    m = re.match(r"(State (?:Senator|Representative))", base, re.I)
    if m:
        # Include district number to avoid cross-district mixing
        dm = re.search(r"District\s+\d+", base, re.I)
        if dm:
            key = f"{m.group(1)} {dm.group(0)}".lower()
            statewide_ml_by_base[key].add(fullname)
    statewide_ml_by_base[base.lower()].add(fullname)


def lookup_ml_candidates(county, sub_norm, base_norm, base_name):
    """Return set of ML fullnames associated with this SOS group.

    First checks the per-county/sub ML bucket; if empty, falls back to the
    statewide pool keyed by the base contest name."""
    local = {fn for _, _, _, fn in ml_by_group.get((normalize(county), sub_norm, base_norm), []) if fn}
    if local:
        return local
    # Statewide fallback
    return set(statewide_ml_by_base.get(base_name.lower(), set()))


# Detect statewide / state-leg groups for cross-county deduping.
STATEWIDE_BASE_PATTERNS = re.compile(
    r"^(justice of the supreme court|public service commissioner|"
    r"attorney general|secretary of state|governor|treasurer|"
    r"superintendent of public instruction|auditor|insurance commissioner|"
    r"agriculture commissioner|tax commissioner|representative in congress|"
    r"state (?:senator|representative)|judge of the district court)",
    re.I,
)


splits_rows = []
seen_statewide_signatures = set()

for (county, sub_norm, base_norm), idxs in sos_groups.items():
    if len(idxs) < 2:
        continue
    all_rows = [sos_df.loc[i] for i in idxs]
    # Drop SOS contests with zero filed candidates. The master list is for
    # voter info about who is running, not for cataloguing every theoretical
    # ballot position. If the unexpired-term slot has no one filed, the ML is
    # right to skip it.
    rows = [r for r in all_rows if int(r["candidate_count"]) > 0]
    if len(rows) < 2:
        continue  # no longer a real split once empties are removed
    rows.sort(key=lambda r: (sos_variant(r["contest_name"]) != "regular", r["contest_name"], r["vote_for"]))

    base_name = strip_base(rows[0]["contest_name"])
    sub_label = rows[0]["sub"]

    # Dedupe statewide-office splits across counties: same contest with same
    # candidate set appears in 53 counties; we only need one audit row.
    is_statewide = bool(STATEWIDE_BASE_PATTERNS.match(base_name))
    if is_statewide:
        sig = (
            base_name,
            tuple((r["contest_name"], tuple(r["candidates"])) for r in rows),
        )
        if sig in seen_statewide_signatures:
            continue
        seen_statewide_signatures.add(sig)
        county_label = "(statewide)"
    else:
        county_label = county

    # Coverage: does any of each SOS contest's candidates appear in the ML?
    ml_fullnames = lookup_ml_candidates(county, sub_norm, base_norm, base_name)
    missing_candidates = []
    covered_contests = 0
    for r in rows:
        contest_covered = False
        for cand in r["candidates"]:
            if candidate_in_ml(cand, ml_fullnames):
                contest_covered = True
                break
        if contest_covered:
            covered_contests += 1
        else:
            for cand in r["candidates"]:
                missing_candidates.append((r["contest_name"], cand))

    # Action classification
    if not ml_fullnames:
        action_needed = "yes"
        action_summary = "no ML rows found for this race — all candidates missing"
    elif covered_contests == len(rows):
        action_needed = "no"
        action_summary = "all SOS candidates appear in the master list"
    elif covered_contests == 0:
        action_needed = "yes"
        action_summary = "no overlap between ML candidates and SOS contests — review mapping"
    else:
        action_needed = "yes"
        missing_desc = "; ".join(f"{cn}: {cand}" for cn, cand in missing_candidates)
        action_summary = f"missing from ML — {missing_desc}"

    r1, r2 = rows[0], rows[1]
    extras = rows[2:]
    note = ""
    if extras:
        note = "additional SOS contests: " + "; ".join(
            f"{r['contest_name']} (VF={int(r['effective_vf'])})" for r in extras
        )

    splits_rows.append({
        "action_needed": action_needed,
        "county": county_label,
        "district": sub_label,
        "base_race_name": base_name,
        "sos_contest_1": r1["contest_name"],
        "sos_votex_1": int(r1["effective_vf"]),
        "sos_candidates_1": "; ".join(r1["candidates"]),
        "sos_contest_2": r2["contest_name"],
        "sos_votex_2": int(r2["effective_vf"]),
        "sos_candidates_2": "; ".join(r2["candidates"]),
        "action_summary": action_summary,
        "notes": note,
    })


# ── Write outputs ────────────────────────────────────────────────────

corr_df = pd.DataFrame(corrections, columns=[
    "county", "fullname", "racename", "current_votex", "correct_votex",
    "correction_type", "sos_contest_name", "confidence",
])
corr_df.to_csv(CORRECTIONS_OUT, index=False)

splits_df = pd.DataFrame(splits_rows)
# Sort so actionable rows come first, then by county for scanability.
if len(splits_df):
    splits_df = splits_df.sort_values(
        by=["action_needed", "county", "district", "base_race_name"],
        ascending=[False, True, True, True],
    ).reset_index(drop=True)
splits_df.to_csv(SPLITS_OUT, index=False)

blanks_df = pd.DataFrame(blanks, columns=[
    "county", "fullname", "racename", "sos_votex", "sos_contest_name",
])
blanks_df.to_csv(BLANKS_OUT, index=False)

# Enriched master list: user-edited file + sos_* columns.
enriched = ue.copy()
enriched["sos_match_status"] = enrich_status
enriched["sos_contest_name"] = enrich_contest
enriched["sos_vote_for"] = enrich_vf
enriched["sos_notes"] = enrich_notes
enriched.to_csv(ENRICHED_OUT, index=False)


# ── Summary ──────────────────────────────────────────────────────────

blank_with_sos = blanks_df[blanks_df["sos_votex"] != ""].shape[0] if len(blanks_df) else 0
blank_no_sos = len(blanks_df) - blank_with_sos
action_yes = (splits_df["action_needed"] == "yes").sum() if len(splits_df) else 0
action_no = (splits_df["action_needed"] == "no").sum() if len(splits_df) else 0

print()
print("── Summary ──")
print(f"Corrections needed (Category B):         {len(corr_df)}")
print(f"  votex_too_low:                         {(corr_df['correction_type']=='votex_too_low').sum()}")
print(f"  votex_too_high:                        {(corr_df['correction_type']=='votex_too_high').sum()}")
print(f"  unexpired_term_confusion:              {(corr_df['correction_type']=='unexpired_term_confusion').sum()}")
print(f"Split races with both sides populated:   {len(splits_df)}")
print(f"  action_needed=yes (ML missing rows):   {action_yes}")
print(f"  action_needed=no (already covered):    {action_no}")
print(f"Blank VoteX with SOS match:              {blank_with_sos}")
print(f"Blank VoteX with NO SOS data (gaps):     {blank_no_sos}")
print()
matched_high = (enriched["sos_match_status"] == "matched").sum()
matched_fuzzy = (enriched["sos_match_status"] == "matched_fuzzy").sum()
unmatched = (enriched["sos_match_status"] == "unmatched").sum()
excluded = (enriched["sos_match_status"] == "excluded").sum()
print(f"Enriched master list:                    {len(enriched)} rows")
print(f"  matched (high):                        {matched_high}")
print(f"  matched_fuzzy:                         {matched_fuzzy}")
print(f"  unmatched:                             {unmatched}")
print(f"  excluded:                              {excluded}")
print()
print(f"Wrote: {CORRECTIONS_OUT}, {SPLITS_OUT}, {BLANKS_OUT}, {ENRICHED_OUT}")
