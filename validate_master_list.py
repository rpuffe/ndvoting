#!/usr/bin/env python3
"""Phase 3: Master List Validation & Enrichment

Compares the manually-maintained candidate master list against
authoritative data scraped from the ND Secretary of State website.
"""

import pandas as pd
import re
from collections import defaultdict

# ── Load data ──────────────────────────────────────────────────────────

SOS_FILE = "parsed_ballots.csv"
# Master list CSV. The real list contains candidate PII and is gitignored;
# a redacted schema sample lives at data/sample/candidate_master_list_sample.csv.
# Override by editing this constant or symlinking your own file at the repo root.
ML_FILE = "data/sample/candidate_master_list_sample.csv"

# (county, district, racename) tuples where the SOS site does not surface a
# ballot page for the city. ML is treated as authoritative for these.
# Confirmed via brute-force probe of Burleigh LDs 07/08/30/32/35/47 across
# areas 01-20, subs 01-50 (probe_burleigh_wide.py) — no Wing/Regan precincts
# exist in the expected ID space.
KNOWN_SOS_GAPS = {
    ('Burleigh', 'Wing', 'Wing Council Member'):
        'SOS does not publish a ballot page for Wing (pop. ~150); ML authoritative',
    ('Burleigh', 'Wing', 'Wing Mayor'):
        'SOS does not publish a ballot page for Wing (pop. ~150); ML authoritative',
    ('Burleigh', 'Regan', 'Regan Council Member'):
        'SOS does not publish a ballot page for Regan (pop. ~30); ML authoritative',
}

sos_raw = pd.read_csv(SOS_FILE)
ml_raw = pd.read_csv(ML_FILE, header=0)
ml_raw = ml_raw.iloc[4:].reset_index(drop=True)  # skip legend rows

# ── Deduplicate SOS to unique contests ─────────────────────────────────
# Group by county + contest_name + contest_sub_designation + vote_for_count + party
# Aggregate candidates (union across precincts)

def parse_candidates(cand_str):
    """Extract candidate names from semicolon-separated string, stripping party labels."""
    if pd.isna(cand_str):
        return set()
    names = set()
    for c in str(cand_str).split(";"):
        c = c.strip()
        # Remove party suffix like "(Republican Party)"
        c = re.sub(r'\s*\([^)]*\)\s*$', '', c).strip()
        if c:
            names.add(c)
    return names

# Filter out ballot measures and newspaper/minutes races
EXCLUDE_PATTERNS = [
    'newspaper', 'minutes', 'publication of',
]

def is_excluded_contest(name):
    """Return True for newspaper/minutes/publication races."""
    n = str(name).lower()
    return any(p in n for p in EXCLUDE_PATTERNS)

sos = sos_raw[
    (sos_raw['is_ballot_measure'] == False) &
    (~sos_raw['contest_name'].apply(is_excluded_contest))
].copy()

# Build unique contests: group by county, contest_name, contest_sub_designation, vote_for_count, party
# Then aggregate candidates
sos_groups = sos.groupby(
    ['county', 'contest_name', 'contest_sub_designation', 'vote_for_count', 'party'],
    dropna=False
).agg({'candidates': lambda x: x}).reset_index()

# Now deduplicate further: for each unique contest (ignoring party for now),
# collect all candidates across all precincts
contest_key_cols = ['county', 'contest_name', 'contest_sub_designation', 'vote_for_count']

sos_contests = []
for key, group in sos.groupby(
    ['county', 'contest_name', 'contest_sub_designation', 'vote_for_count'],
    dropna=False
):
    county, contest_name, sub_desig, vote_for = key
    all_candidates = set()
    parties = set()
    candidates_by_party = defaultdict(set)
    for _, row in group.iterrows():
        cands = parse_candidates(row['candidates'])
        all_candidates |= cands
        party = str(row['party']).strip() if pd.notna(row['party']) else ''
        if party:
            parties.add(party)
            candidates_by_party[party] |= cands
        else:
            candidates_by_party[''] |= cands

    sos_contests.append({
        'county': county,
        'contest_name': contest_name,
        'contest_sub_designation': sub_desig if pd.notna(sub_desig) else '',
        'vote_for_count': int(vote_for) if pd.notna(vote_for) else 0,
        'parties': parties,
        'candidates': all_candidates,
        'candidates_by_party': dict(candidates_by_party),
        'candidate_count': len(all_candidates),
    })

sos_df = pd.DataFrame(sos_contests)
print(f"SOS unique contests (non-measure): {len(sos_df)}")

# ── Build master list race-level view ──────────────────────────────────

ml = ml_raw.copy()
ml['Type/Location'] = ml['Type/Location'].fillna('')
ml['racename'] = ml['racename'].fillna('')
ml['race type'] = ml['race type'].fillna('')
ml['district'] = ml['district'].fillna('')
ml['county'] = ml['county'].fillna('')
ml['fullname'] = ml['fullname'].fillna('')
ml['party'] = ml['party'].fillna('')

# Build race-level grouping from master list
# Group by racename + party (for partisan races)
ml_races = []
for (racename, party), group in ml.groupby(['racename', 'party']):
    if not racename.strip():
        continue
    row0 = group.iloc[0]
    candidates = set(group['fullname'].dropna().str.strip()) - {''}
    # Some cities (Lehr, Wilton, Enderlin, ...) straddle a county line and
    # appear in ML under two county labels. Track every county represented
    # so the validation report can emit one row per county.
    counties_present = sorted({
        str(c).strip() for c in group['county'].dropna() if str(c).strip()
    })
    ml_races.append({
        'racename': racename,
        'party_code': party,
        'race_type': str(row0['race type']).strip(),
        'district': str(row0['district']).strip(),
        'county': str(row0['county']).strip() if pd.notna(row0['county']) and str(row0['county']).strip() else str(row0['Type/Location']).strip(),
        'counties_present': counties_present,
        'type_location': str(row0['Type/Location']).strip(),
        'votex': row0['VoteX'] if pd.notna(row0['VoteX']) else None,
        'candidates': candidates,
        'candidate_count': len(candidates),
        'candidate_indices': group.index.tolist(),
    })

ml_races_df = pd.DataFrame(ml_races)
print(f"Master list unique races (by racename+party): {len(ml_races_df)}")

# ── Normalize names for matching ───────────────────────────────────────

def normalize(s):
    """Lowercase, strip extra whitespace, remove punctuation."""
    s = str(s).lower().strip()
    s = re.sub(r'[\'\".,;:!?()]', '', s)
    s = re.sub(r'\s+', ' ', s)
    return s

def expand_party(code):
    """Convert master list party codes to SOS party names."""
    mapping = {
        'rep': 'Republican Party',
        'dnpl': 'Democratic-NPL Party',
        'non': '',
        '': '',
    }
    return mapping.get(str(code).lower().strip(), str(code))

# ── Build matching keys ────────────────────────────────────────────────

# For SOS contests, build a key: county + normalized(contest_name + sub_designation)
def sos_match_key(row):
    parts = []
    county = normalize(row['county'])
    contest = normalize(row['contest_name'])
    sub = normalize(row['contest_sub_designation'])
    parts = [county, contest, sub]
    return '|'.join(parts)

sos_df['match_key'] = sos_df.apply(sos_match_key, axis=1)

# For master list races, we need to reverse-engineer the SOS key
# Patterns:
# 1. Federal/Statewide: "North Dakota Secretary of State" -> county=any, contest="Secretary of State"
# 2. State leg: "North Dakota State Senator District 3" -> contest="State Senator", sub="District 3"
# 3. County: "Stutsman County Commissioner" -> county="Stutsman", contest="County Commissioner"
# 4. Local: racename="Jamestown School Board Member", district="Jamestown School Dist #1"
#    -> contest="School Board Member", sub="Jamestown School Dist #1"
# 5. Local: racename="Jamestown Council Member", district="Jamestown"
#    -> contest="Council Member", sub="Jamestown"

STATEWIDE_PREFIXES = ['north dakota ']
COUNTY_RACE_TYPES = [
    'county commissioner', 'county auditor', 'county treasurer', 'county sheriff',
    'county states attorney', "county state's attorney", 'county recorder',
    'county official newspaper', 'county clerk of district court',
    'county auditor/treasurer', 'county treasurer/recorder',
    'county recorder/clerk of district court', 'county treasurer/recorder/clerk of district court',
    'county commissioner at large by district', 'county commissioner by district',
]

def ml_match_keys(row):
    """Generate possible SOS match keys for a master list race.
    Returns list of (county, contest_name, sub_designation) tuples to try."""
    racename = str(row['racename']).strip()
    race_type = str(row['race_type']).strip()
    district = str(row['district']).strip()
    county = str(row['county']).strip()
    type_loc = str(row['type_location']).strip()

    racename_lower = racename.lower()
    race_type_lower = race_type.lower()

    keys = []

    # Federal races
    if type_loc == '____FEDERAL':
        # "Representative in Congress" -> contest="Representative in Congress", sub=""
        keys.append(('*', normalize(racename), ''))
        return keys

    # Statewide races
    if type_loc == '___STATEWIDE':
        # Strip "North Dakota " prefix
        contest = racename
        for prefix in ['North Dakota ']:
            if contest.startswith(prefix):
                contest = contest[len(prefix):]
                break
        keys.append(('*', normalize(contest), ''))
        # Master list often spells unexpired terms as "2-year Term"; SOS now
        # surfaces them as "Unexpired 2-Year Term" (post-parser-fix).
        if '2-year term' in contest.lower():
            alt = re.sub(r'2-[Yy]ear [Tt]erm', 'Unexpired 2-Year Term', contest)
            keys.append(('*', normalize(alt), ''))
        if '8-year term' in contest.lower():
            alt = re.sub(r'8-[Yy]ear [Tt]erm', 'Unexpired 8-Year Term', contest)
            keys.append(('*', normalize(alt), ''))
        return keys

    # Judicial races
    if type_loc == '__JUDICIAL':
        # e.g. race_type = "Judge of the District Court East Central District 1"
        # SOS: contest_name = "Judge of the District Court No. 1",
        #      sub = "East Central" (judicial district name)
        # The same court "No." can recur across multiple judicial districts,
        # so we MUST disambiguate by the district name in race_type.
        m = re.match(
            r'^Judge of the District Court\s+(.+?)\s+District\s+(\d+)\s*$',
            race_type, re.IGNORECASE,
        )
        if m:
            jud_district = m.group(1).strip()
            num = m.group(2)
            for variant in (
                f'judge of the district court no {num}',
                f'judge of the district court no {num} unexpired 4-year term',
            ):
                keys.append(('*', normalize(variant), normalize(jud_district)))
        else:
            # Fallback: if race_type doesn't match the expected shape, fall
            # back to "any sub" matching by trailing number only.
            m2 = re.search(r'(\d+)\s*$', race_type)
            if m2:
                num = m2.group(1)
                keys.append(('*', normalize(f'judge of the district court no {num}'), ''))
                keys.append(('*', normalize(f'judge of the district court no {num} unexpired 4-year term'), ''))
        return keys

    # State legislature
    if type_loc in ('_STATE REP', '_STATE _SEN'):
        # "North Dakota State Senator District 3" -> "State Senator", sub="District 3"
        contest = racename
        for prefix in ['North Dakota ']:
            if contest.startswith(prefix):
                contest = contest[len(prefix):]
                break
        # Extract district number
        m = re.match(r'(State (?:Senator|Representative))\s+(District\s+\d+)', contest, re.IGNORECASE)
        if m:
            contest_name = m.group(1)
            sub = m.group(2)
            keys.append(('*', normalize(contest_name), normalize(sub)))
            # Also try "State Representative Unexpired 2-Year Term"
            keys.append(('*', normalize(contest_name + ' unexpired 2-year term'), normalize(sub)))
        return keys

    # County-level races: "Stutsman County Commissioner"
    # type_loc is the county name
    for ct in COUNTY_RACE_TYPES:
        if race_type_lower == ct or race_type_lower.startswith(ct):
            # contest_name in SOS is the race_type itself
            # Some county races have districts as sub_designation
            if district:
                keys.append((normalize(type_loc), normalize(race_type), normalize(district)))
            keys.append((normalize(type_loc), normalize(race_type), ''))
            return keys

    # Special county races like "Director, Garrison Diversion Conservancy"
    if race_type_lower.startswith('director,') or race_type_lower.startswith('sales &') or race_type_lower == 'rural fire protection district representative':
        keys.append((normalize(type_loc), normalize(race_type), ''))
        return keys

    # Local races: racename = "Jamestown School Board Member"
    # SOS: contest_name = "School Board Member", sub = district or sub_designation
    # The racename typically starts with the district/location name followed by race_type
    contest = race_type  # e.g., "School Board Member", "Council Member", "Mayor"
    sub = district  # e.g., "Jamestown School Dist #1", "Jamestown", "Jamestown Park"

    # Some ML racenames carry a position/term qualifier the race_type column
    # doesn't ("Hettinger School Board Member - City Position",
    # "Columbus Park Board Member 2-Year Term"). Detect those so we can
    # prefer the matching SOS variant rather than collapsing them together.
    is_unexpired = bool(
        re.search(r'\b(unexpired|2-year term)\b', racename_lower)
    )
    is_city_position = bool(re.search(r'\bcity position\b', racename_lower))
    is_rural_position = bool(re.search(r'\brural position\b|\brural seat\b', racename_lower))

    # If the racename specifies an unexpired/short term, ONLY try that SOS
    # variant — adding the regular-term key would falsely combine the two.
    if is_unexpired and sub:
        keys.append((
            normalize(type_loc),
            normalize(contest + ' Unexpired 2-Year Term'),
            normalize(sub),
        ))
    else:
        # Primary match: use county from type_location + contest + sub
        if sub:
            keys.append((normalize(type_loc), normalize(contest), normalize(sub)))

        # Also try just county + contest (for city-level races where sub matches)
        keys.append((normalize(type_loc), normalize(contest), ''))

    # For park board, the sub might be "Jamestown Park" in SOS
    if 'park' in race_type_lower and sub and 'park' not in sub.lower():
        keys.append((normalize(type_loc), normalize(contest), normalize(sub + ' park')))

    # School board races: SOS often splits a single ML "School Board Member"
    # race into positional contests like "School Board Member-City Position",
    # "School Board Member-Rural Position", "City School Board Member", etc.
    if 'school board' in race_type_lower and sub:
        sub_norm = normalize(sub)
        county_norm = normalize(type_loc)
        # If the racename specifies a position, ONLY add that variant so we
        # don't accidentally collapse city + rural seats into one match.
        if is_city_position:
            variants = (
                'School Board Member-City Position',
                f'School Board Member-{type_loc} City Position',
                'City School Board Member',
            )
        elif is_rural_position:
            variants = (
                'School Board Member-Rural Position',
                'Rural School Board Member',
                'School Board Member Rural',
            )
        else:
            variants = (
                'School Board Member-City Position',
                'School Board Member-Rural Position',
                'City School Board Member',
                'Rural School Board Member',
                'School Board Member at Large',
                'School Board Member At-Large',
            )
        for variant in variants:
            keys.append((county_norm, normalize(variant), sub_norm))

    return keys


# ── Perform matching ──────────────────────────────────────────────────

# Build SOS lookup indices
# Key: (county, contest_name_normalized, sub_normalized) -> list of sos_df rows
sos_by_key = defaultdict(list)
for idx, row in sos_df.iterrows():
    key = (normalize(row['county']), normalize(row['contest_name']), normalize(row['contest_sub_designation']))
    sos_by_key[key].append(idx)

# Also build a wildcard index for statewide/federal
# For statewide, same contest appears in all counties - store ALL indices grouped by contest
sos_by_contest = defaultdict(list)
for idx, row in sos_df.iterrows():
    key = (normalize(row['contest_name']), normalize(row['contest_sub_designation']))
    sos_by_contest[key].append(idx)

def find_sos_matches(ml_row):
    """Find matching SOS contests for a master list race.
    Returns (match_indices, all_sos_indices_to_mark_matched).
    For statewide races, all_sos_indices includes ALL county copies."""
    keys = ml_match_keys(ml_row)
    matches = []
    all_indices = []  # all SOS indices that this race accounts for
    seen = set()

    for county_key, contest_key, sub_key in keys:
        if county_key == '*':
            # Statewide/federal: use first as representative, but track ALL
            candidates_in_key = sos_by_contest.get((contest_key, sub_key), [])
            if candidates_in_key:
                idx = candidates_in_key[0]
                if idx not in seen:
                    seen.add(idx)
                    matches.append(idx)
                # Mark all county copies as matched
                all_indices.extend(candidates_in_key)
        else:
            for idx in sos_by_key.get((county_key, contest_key, sub_key), []):
                if idx not in seen:
                    seen.add(idx)
                    matches.append(idx)
                    all_indices.append(idx)

    return matches, set(all_indices)

# Also need fuzzy matching for races that don't match exactly
# Let's first do exact matching, then handle unmatched

match_results = []
matched_sos_indices = set()

for ml_idx, ml_row in ml_races_df.iterrows():
    sos_indices, all_sos_indices = find_sos_matches(ml_row)
    ml_party = expand_party(ml_row['party_code'])

    # Filter by party if partisan
    if ml_party:
        filtered = []
        for si in sos_indices:
            sos_row = sos_df.loc[si]
            if ml_party in sos_row['parties'] or not sos_row['parties']:
                filtered.append(si)
        # If no party-filtered results, keep all (might be nonpartisan)
        if filtered:
            sos_indices = filtered

    if sos_indices:
        # Mark ALL SOS indices as accounted for (including statewide duplicates)
        matched_sos_indices.update(all_sos_indices)

        if len(sos_indices) == 1:
            si = sos_indices[0]
            sos_row = sos_df.loc[si]
            match_results.append({
                'ml_idx': ml_idx,
                'status': 'matched',
                'sos_indices': sos_indices,
                'sos_contest_name': sos_row['contest_name'],
                'sos_sub': sos_row['contest_sub_designation'],
                'sos_vote_for': int(sos_row['vote_for_count']),
                'notes': '',
            })
        else:
            # Multiple matches - could be split race
            sos_rows = sos_df.loc[sos_indices]
            vote_fors = sos_rows['vote_for_count'].unique()
            contest_names = sos_rows['contest_name'].unique()

            if len(vote_fors) > 1 or len(contest_names) > 1:
                # Split race!
                notes = f"SPLIT: {len(sos_indices)} SOS contests: " + "; ".join(
                    f"{r['contest_name']} (VF={int(r['vote_for_count'])})"
                    for _, r in sos_rows.iterrows()
                )
                total_vf = int(sos_rows['vote_for_count'].sum())
                match_results.append({
                    'ml_idx': ml_idx,
                    'status': 'split_race',
                    'sos_indices': sos_indices,
                    'sos_contest_name': '; '.join(str(c) for c in contest_names),
                    'sos_sub': sos_rows.iloc[0]['contest_sub_designation'],
                    'sos_vote_for': total_vf,
                    'notes': notes,
                })
            else:
                # Multiple matches but same vote_for - pick first
                si = sos_indices[0]
                sos_row = sos_df.loc[si]
                match_results.append({
                    'ml_idx': ml_idx,
                    'status': 'matched',
                    'sos_indices': sos_indices,
                    'sos_contest_name': sos_row['contest_name'],
                    'sos_sub': sos_row['contest_sub_designation'],
                    'sos_vote_for': int(sos_row['vote_for_count']),
                    'notes': f'{len(sos_indices)} matching SOS entries (same vote_for)',
                })
    else:
        match_results.append({
            'ml_idx': ml_idx,
            'status': 'no_match',
            'sos_indices': [],
            'sos_contest_name': '',
            'sos_sub': '',
            'sos_vote_for': None,
            'notes': 'No SOS match found',
        })

match_df = pd.DataFrame(match_results)

# ── Fuzzy matching for unmatched races ─────────────────────────────────
# Try candidate-name matching for remaining unmatched

unmatched_ml = match_df[match_df['status'] == 'no_match'].copy()
print(f"\nAfter exact matching: {(match_df['status']=='matched').sum()} matched, "
      f"{(match_df['status']=='split_race').sum()} split, "
      f"{(match_df['status']=='no_match').sum()} unmatched")

# Build SOS candidate name index
sos_by_candidate = defaultdict(list)
for idx, row in sos_df.iterrows():
    for cand in row['candidates']:
        sos_by_candidate[normalize(cand)].append(idx)

fuzzy_fixed = 0
for match_idx, match_row in unmatched_ml.iterrows():
    ml_idx = match_row['ml_idx']
    ml_row = ml_races_df.loc[ml_idx]
    ml_candidates = ml_row['candidates']

    if not ml_candidates:
        continue

    # Find SOS contests that share candidates
    candidate_sos_hits = defaultdict(int)
    for cand in ml_candidates:
        for si in sos_by_candidate.get(normalize(cand), []):
            candidate_sos_hits[si] += 1

    if not candidate_sos_hits:
        continue

    # Sort by number of matching candidates
    best_matches = sorted(candidate_sos_hits.items(), key=lambda x: -x[1])

    # Accept if best match shares at least 1 candidate
    best_si, best_count = best_matches[0]
    sos_row = sos_df.loc[best_si]

    # Check if this is also a party match
    ml_party = expand_party(ml_row['party_code'])
    if ml_party and ml_party not in sos_row['parties'] and sos_row['parties']:
        continue

    # Check if multiple SOS contests match (split race)
    # Get all SOS indices with at least 1 candidate match in same county
    ml_county = normalize(ml_row['county'])
    relevant = [(si, cnt) for si, cnt in best_matches
                if normalize(sos_df.loc[si]['county']) == ml_county or
                ml_row['type_location'] in ('____FEDERAL', '___STATEWIDE', '__JUDICIAL', '_STATE REP', '_STATE _SEN')]

    if len(relevant) > 1:
        # Filter to only SOS contests with related contest names
        ml_race_type_norm = normalize(ml_row['race_type'])
        related = [(si, cnt) for si, cnt in relevant
                   if normalize(sos_df.loc[si]['contest_name']).find(ml_race_type_norm) >= 0
                   or ml_race_type_norm.find(normalize(sos_df.loc[si]['contest_name'])) >= 0]
        if len(related) < 2:
            related = relevant[:1]  # just use best match

        if len(related) > 1:
            # Check if these are split races (different vote_for counts)
            sos_rows = sos_df.loc[[si for si, _ in related]]
            vote_fors = sos_rows['vote_for_count'].unique()
            if len(vote_fors) > 1:
                notes = f"SPLIT (fuzzy): {len(related)} SOS contests: " + "; ".join(
                    f"{r['contest_name']}+{r['contest_sub_designation']} (VF={int(r['vote_for_count'])})"
                    for _, r in sos_rows.iterrows()
                )
                match_df.loc[match_idx, 'status'] = 'split_race'
                match_df.loc[match_idx, 'sos_contest_name'] = '; '.join(sos_rows['contest_name'].unique())
                match_df.loc[match_idx, 'sos_sub'] = sos_rows.iloc[0]['contest_sub_designation']
                match_df.loc[match_idx, 'sos_vote_for'] = int(sos_rows['vote_for_count'].sum())
                match_df.loc[match_idx, 'notes'] = notes
                matched_sos_indices.update([si for si, _ in related])
                fuzzy_fixed += 1
                continue
        # Use best single match
        relevant = related if related else relevant

    matched_sos_indices.add(best_si)
    match_df.loc[match_idx, 'status'] = 'matched'
    match_df.loc[match_idx, 'sos_contest_name'] = sos_row['contest_name']
    match_df.loc[match_idx, 'sos_sub'] = sos_row['contest_sub_designation']
    match_df.loc[match_idx, 'sos_vote_for'] = int(sos_row['vote_for_count'])
    match_df.loc[match_idx, 'notes'] = f'Fuzzy match via {best_count} shared candidate(s)'
    fuzzy_fixed += 1

print(f"Fuzzy matching recovered: {fuzzy_fixed}")
print(f"Final: {(match_df['status']=='matched').sum()} matched, "
      f"{(match_df['status']=='split_race').sum()} split, "
      f"{(match_df['status']=='no_match').sum()} unmatched")

# ── Handle "Unexpired" contest variants ────────────────────────────────
# Some SOS contests have "Unexpired 2" that may match differently
# Check unmatched for these patterns

still_unmatched = match_df[match_df['status'] == 'no_match']
if len(still_unmatched) > 0:
    real_unmatched = []
    newspaper_unmatched = 0
    for _, mr in still_unmatched.iterrows():
        ml_row = ml_races_df.loc[mr['ml_idx']]
        if is_excluded_contest(ml_row['race_type']) or is_excluded_contest(ml_row['racename']):
            newspaper_unmatched += 1
        else:
            real_unmatched.append(ml_row)
    if newspaper_unmatched:
        print(f"\n({newspaper_unmatched} newspaper/minutes races excluded from unmatched)")
    if real_unmatched:
        print(f"\n=== Still unmatched master list races ({len(real_unmatched)}) ===")
        for ml_row in real_unmatched:
            print(f"  {ml_row['racename']} ({ml_row['party_code']}) | type: {ml_row['race_type']} | "
                  f"county: {ml_row['county']} | dist: {ml_row['district']} | "
                  f"cands: {len(ml_row['candidates'])}")


# ── Generate enriched master list ──────────────────────────────────────

# Map ml_races_df match results back to individual candidate rows
ml_out = ml_raw.copy()
ml_out['sos_match_status'] = ''
ml_out['sos_contest_name'] = ''
ml_out['sos_vote_for'] = pd.NA
ml_out['sos_notes'] = ''

for _, match_row in match_df.iterrows():
    ml_race = ml_races_df.loc[match_row['ml_idx']]
    indices = ml_race['candidate_indices']

    # County Official Newspaper races aren't candidate-based; mark them so
    # downstream tools don't treat them like regular contests.
    if is_excluded_contest(ml_race['race_type']) or is_excluded_contest(ml_race['racename']):
        for idx in indices:
            ml_out.loc[idx, 'sos_match_status'] = 'excluded_not_candidate_race'
            ml_out.loc[idx, 'sos_notes'] = 'Newspaper/minutes race — not a candidate contest'
        continue

    for idx in indices:
        ml_out.loc[idx, 'sos_match_status'] = match_row['status']
        ml_out.loc[idx, 'sos_contest_name'] = match_row['sos_contest_name']
        if match_row['sos_vote_for'] is not None and not pd.isna(match_row['sos_vote_for']):
            ml_out.loc[idx, 'sos_vote_for'] = int(match_row['sos_vote_for'])
        ml_out.loc[idx, 'sos_notes'] = match_row['notes']

        # Fill in VoteX if missing OR if SOS has a higher value (ML manually
        # set VoteX=1 for uncontested races, but SOS has the true seat count)
        if match_row['sos_vote_for'] is not None and not pd.isna(match_row['sos_vote_for']):
            sos_vf = int(match_row['sos_vote_for'])
            current_vx = ml_out.loc[idx, 'VoteX']
            if pd.isna(current_vx):
                ml_out.loc[idx, 'VoteX'] = sos_vf
            elif sos_vf > int(current_vx):
                ml_out.loc[idx, 'sos_notes'] = (
                    str(ml_out.loc[idx, 'sos_notes'] or '') +
                    f' VoteX corrected: was {int(current_vx)}, SOS says {sos_vf}'
                ).strip()
                ml_out.loc[idx, 'VoteX'] = sos_vf

# Mark rows with no racename as skipped
for idx, row in ml_out.iterrows():
    if not str(row.get('racename', '')).strip():
        ml_out.loc[idx, 'sos_match_status'] = 'skipped'

# ── Fill in Contested column ─────────────────────────────────────────
# A race is contested if candidate_count > VoteX within same racename+party
contested_computed = 0
contested_already = 0
race_groups = ml_out[ml_out['racename'].fillna('').str.strip() != ''].groupby(['racename', 'party'])

for (racename, party), group in race_groups:
    votex = group['VoteX'].dropna()
    if votex.empty:
        continue
    vx = int(votex.iloc[0])
    cand_count = len(group)
    is_contested = cand_count > vx

    for idx in group.index:
        if is_contested:
            if pd.isna(ml_out.loc[idx, 'Contested']) or str(ml_out.loc[idx, 'Contested']).strip() == '':
                ml_out.loc[idx, 'Contested'] = 'x'
                contested_computed += 1
            else:
                contested_already += 1
        # Don't clear existing 'x' marks - they may reflect info we don't have

print(f"\nContested column: {contested_already} already marked, {contested_computed} newly filled")

# ── Report races still missing VoteX ─────────────────────────────────
still_missing_votex = ml_out[
    (ml_out['racename'].fillna('').str.strip() != '') &
    (ml_out['VoteX'].isna()) &
    (ml_out['sos_match_status'] != 'excluded_not_candidate_race')
]
if len(still_missing_votex) > 0:
    missing_races = still_missing_votex.groupby(['racename', 'party']).size().reset_index(name='cands')
    print(f"\nRaces STILL missing VoteX ({len(missing_races)} races, {len(still_missing_votex)} rows):")
    for _, r in missing_races.iterrows():
        print(f"  {r.racename} ({r.party}) - {r.cands} candidates")

# Also exclude newspaper/minutes from master list output stats
ml_out_excluded = ml_out[ml_out['race type'].apply(is_excluded_contest)]
if len(ml_out_excluded) > 0:
    print(f"\nNote: {len(ml_out_excluded)} rows are newspaper/minutes races (kept in output, excluded from SOS matching)")

ml_out.to_csv('enriched_master_list.csv', index=False)
print(f"\nWrote enriched_master_list.csv ({len(ml_out)} rows)")

# ── Generate validation report ─────────────────────────────────────────

validation_rows = []

# From matched/split master list races
for _, match_row in match_df.iterrows():
    ml_race = ml_races_df.loc[match_row['ml_idx']]

    # Skip newspaper/minutes races
    if is_excluded_contest(ml_race['race_type']) or is_excluded_contest(ml_race['racename']):
        continue

    status = match_row['status']
    ml_party_full = expand_party(ml_race['party_code'])

    # Compute SOS candidate count (party-aware)
    sos_cands = set()
    if match_row['sos_indices']:
        for si in match_row['sos_indices']:
            sos_row = sos_df.loc[si]
            if ml_party_full and ml_party_full in sos_row.get('candidates_by_party', {}):
                sos_cands |= sos_row['candidates_by_party'][ml_party_full]
            else:
                sos_cands |= sos_row['candidates']

    if status == 'matched':
        ml_count = len(ml_race['candidates'])
        sos_count = len(sos_cands)
        # SOS candidate parsing is unreliable (semicolons inconsistent),
        # so only flag when SOS has MORE candidates than ML
        if sos_count > ml_count:
            final_status = 'candidate_count_mismatch'
            notes = f"SOS has more candidates: ML={ml_count}, SOS={sos_count}"
        elif pd.isna(ml_race['votex']):
            final_status = 'votex_filled'
            notes = f"VoteX was blank, filled from SOS: {match_row['sos_vote_for']}"
        else:
            final_status = 'ok'
            if ml_count != sos_count:
                notes = f"Note: ML={ml_count} cands, SOS={sos_count} (SOS parsing may undercount)"
            else:
                notes = ''
    elif status == 'split_race':
        final_status = 'split_race'
        notes = match_row['notes']
    else:
        key = (ml_race['county'], ml_race['district'], ml_race['racename'])
        if key in KNOWN_SOS_GAPS:
            final_status = 'sos_no_ballot_page'
            notes = KNOWN_SOS_GAPS[key]
        else:
            final_status = 'missing_from_sos'
            notes = 'No matching SOS contest found'

    # Cross-county cities (e.g. Lehr in Logan+McIntosh, Wilton in
    # Burleigh+McLean, Enderlin in Cass+Ransom) appear in ML under multiple
    # county labels. Emit one validation row per county so neither county
    # silently drops out of the report.
    counties_for_row = ml_race.get('counties_present') or [ml_race['county']]
    for county_label in counties_for_row:
        validation_rows.append({
            'county': county_label,
            'district': ml_race['district'],
            'race_name_master_list': ml_race['racename'],
            'party': ml_race['party_code'],
            'race_name_sos': match_row['sos_contest_name'],
            'master_list_candidate_count': ml_race['candidate_count'],
            'sos_candidate_count': len(sos_cands),
            'master_list_votex': ml_race['votex'],
            'sos_votex': match_row['sos_vote_for'],
            'status': final_status,
            'notes': notes,
        })

validation_df = pd.DataFrame(validation_rows)
validation_df.to_csv('validation_report.csv', index=False)
print(f"Wrote validation_report.csv ({len(validation_df)} rows)")

# ── Generate missing races report ──────────────────────────────────────

unmatched_sos_indices = set(sos_df.index) - matched_sos_indices
missing_rows = []
for si in sorted(unmatched_sos_indices):
    row = sos_df.loc[si]
    missing_rows.append({
        'county': row['county'],
        'contest_name': row['contest_name'],
        'contest_sub_designation': row['contest_sub_designation'],
        'vote_for_count': int(row['vote_for_count']),
        'candidate_count': row['candidate_count'],
        'candidates': '; '.join(sorted(row['candidates'])),
        'parties': '; '.join(sorted(row['parties'])) if row['parties'] else 'Nonpartisan',
    })

missing_df = pd.DataFrame(missing_rows)
missing_df.to_csv('missing_races_report.csv', index=False)
print(f"Wrote missing_races_report.csv ({len(missing_df)} rows)")

# ── Summary statistics ─────────────────────────────────────────────────

print("\n" + "=" * 60)
print("SUMMARY STATISTICS")
print("=" * 60)

total_matched = (match_df['status'] == 'matched').sum()
total_split = (match_df['status'] == 'split_race').sum()
total_no_match = (match_df['status'] == 'no_match').sum()

# Count newspaper vs real unmatched
newspaper_no_match = 0
real_no_match = 0
for _, mr in match_df[match_df['status'] == 'no_match'].iterrows():
    ml_row = ml_races_df.loc[mr['ml_idx']]
    if is_excluded_contest(ml_row['race_type']) or is_excluded_contest(ml_row['racename']):
        newspaper_no_match += 1
    else:
        real_no_match += 1

votex_filled = 0
for _, match_row in match_df.iterrows():
    if match_row['status'] in ('matched', 'split_race'):
        ml_race = ml_races_df.loc[match_row['ml_idx']]
        if pd.isna(ml_race['votex']):
            votex_filled += len(ml_race['candidate_indices'])

# Also detect ALL SOS-side split races (same county+contest+sub, different vote_for)
sos_split_groups = sos_df.groupby(['county', 'contest_name', 'contest_sub_designation'])['vote_for_count'].apply(
    lambda x: sorted(x.unique())
).reset_index()
all_splits = sos_split_groups[sos_split_groups['vote_for_count'].apply(len) > 1]

print(f"Total master list races (by racename+party): {len(ml_races_df)}")
print(f"  Matched to SOS:        {total_matched}")
print(f"  Split races found (ML): {total_split}")
print(f"  Missing from SOS:      {real_no_match} (+ {newspaper_no_match} newspaper/minutes excluded)")
print(f"  VoteX values filled:   {votex_filled} candidate rows")
print(f"")
print(f"ALL split races in SOS data ({len(all_splits)} total):")
for _, r in all_splits.iterrows():
    print(f"  {r.county} | {r.contest_name} | sub={r.contest_sub_designation} | VFs={r.vote_for_count}")
print(f"")
print(f"SOS contests (non-measure): {len(sos_df)}")
print(f"  Matched to master list:   {len(matched_sos_indices)}")
print(f"  Missing from master list: {len(unmatched_sos_indices)}")
print(f"")

# Validation report status breakdown
print(f"Validation report breakdown:")
for status, count in validation_df['status'].value_counts().items():
    print(f"  {status}: {count}")

print(f"\nCounties with most issues:")
issues = validation_df[validation_df['status'].isin(['missing_from_sos', 'split_race', 'candidate_count_mismatch'])]
if len(issues) > 0:
    county_issues = issues.groupby('county').size().sort_values(ascending=False).head(10)
    for county, count in county_issues.items():
        print(f"  {county}: {count} issues")

print(f"\nMissing from master list - top contest types:")
if len(missing_df) > 0:
    missing_types = missing_df['contest_name'].value_counts().head(10)
    for contest, count in missing_types.items():
        print(f"  {contest}: {count}")

# ── Additional reports ─────────────────────────────────────────────────

# 1. SCRAPE GAPS REPORT - for the scraper thread
print(f"\n{'=' * 60}")
print("SCRAPE GAPS REPORT")
print("=" * 60)

# Find counties with missing city-level contests
city_contest_types = ['Mayor', 'Council Member', 'Commissioner', 'Commission President',
                      'Alderperson', 'Park Board Member', 'Municipal Judge',
                      'Park Board Commissioner', 'School Board Member']

scrape_gap_rows = []

# Check which counties have city precincts in SOS but are missing city contests
county_city_contests = sos_df[sos_df['contest_name'].isin(city_contest_types)]
counties_with_city_races = set(county_city_contests['county'].unique())
all_counties = set(sos_df['county'].dropna().unique())

# Counties with no city races at all
no_city_counties = all_counties - counties_with_city_races
for c in sorted(no_city_counties):
    precinct_count = sos_raw[sos_raw['county'] == c]['precinct_id'].nunique()
    scrape_gap_rows.append({
        'county': c,
        'issue_type': 'no_city_races',
        'detail': f'County has {precinct_count} precincts in SOS but zero city-level contests',
        'cities_affected': 'ALL',
        'severity': 'high',
    })

# ML cities with no SOS match (our unmatched list)
for _, mr in match_df[match_df['status'] == 'no_match'].iterrows():
    ml_row = ml_races_df.loc[mr['ml_idx']]
    if is_excluded_contest(ml_row['race_type']) or is_excluded_contest(ml_row['racename']):
        continue
    if (ml_row['county'], ml_row['district'], ml_row['racename']) in KNOWN_SOS_GAPS:
        continue
    scrape_gap_rows.append({
        'county': ml_row['county'],
        'issue_type': 'missing_city_contest',
        'detail': f'{ml_row["racename"]} ({ml_row["candidate_count"]} candidates in ML, not in SOS)',
        'cities_affected': ml_row['district'] if ml_row['district'] else ml_row['county'],
        'severity': 'high',
    })

scrape_gaps_df = pd.DataFrame(scrape_gap_rows)
scrape_gaps_df.to_csv('scrape_gaps_report.csv', index=False)
print(f"Wrote scrape_gaps_report.csv ({len(scrape_gaps_df)} rows)")

# Summary of scrape gaps by county
if len(scrape_gaps_df) > 0:
    by_county = scrape_gaps_df.groupby('county').size().sort_values(ascending=False)
    print("Scrape gaps by county:")
    for county, count in by_county.items():
        print(f"  {county}: {count} gaps")

# 2. STATEWIDE RACES TO ADD - deduplicated
statewide_contest_names = [
    'Representative in Congress', 'Secretary of State', 'Attorney General',
    'Agriculture Commissioner', 'Public Service Commissioner',
    'Public Service Commissioner Unexpired 2-Year Term', 'Tax Commissioner',
    'Justice of the Supreme Court',
    'Justice of the Supreme Court Unexpired 8-Year Term',
    'Superintendent of Public Instruction Unexpired 2-Year Term',
    'State Senator', 'State Representative',
    'State Representative Unexpired 2-Year Term',
]
judicial_prefix = 'Judge of the District Court'

statewide_to_add = []
for si in sorted(unmatched_sos_indices):
    row = sos_df.loc[si]
    cn = row['contest_name']
    is_statewide = cn in statewide_contest_names or cn.startswith(judicial_prefix)
    is_legislative = cn in ('State Senator', 'State Representative', 'State Representative Unexpired 2-Year Term')
    if is_statewide or is_legislative:
        # Deduplicate: use contest_name + sub_designation as unique key
        statewide_to_add.append({
            'contest_name': cn,
            'sub_designation': row['contest_sub_designation'],
            'vote_for_count': int(row['vote_for_count']),
            'candidates': '; '.join(sorted(row['candidates'])) if row['candidates'] else '(write-in only)',
            'candidate_count': row['candidate_count'],
            'parties': '; '.join(sorted(row['parties'])) if row['parties'] else 'Nonpartisan',
            'category': 'judicial' if cn.startswith(judicial_prefix) else ('legislative' if is_legislative else 'statewide'),
            'sample_county': row['county'],
        })

statewide_add_df = pd.DataFrame(statewide_to_add)
# Deduplicate by contest+sub
if len(statewide_add_df) > 0:
    statewide_add_df = statewide_add_df.drop_duplicates(subset=['contest_name', 'sub_designation', 'parties'])
statewide_add_df.to_csv('races_to_add_statewide.csv', index=False)
print(f"\nWrote races_to_add_statewide.csv ({len(statewide_add_df)} unique races)")

# 3. LOCAL RACES TO ADD
local_to_add = []
for si in sorted(unmatched_sos_indices):
    row = sos_df.loc[si]
    cn = row['contest_name']
    if cn in statewide_contest_names or cn.startswith(judicial_prefix):
        continue
    if cn in ('State Senator', 'State Representative', 'State Representative Unexpired 2-Year Term'):
        continue
    local_to_add.append({
        'county': row['county'],
        'contest_name': cn,
        'sub_designation': row['contest_sub_designation'],
        'vote_for_count': int(row['vote_for_count']),
        'candidates': '; '.join(sorted(row['candidates'])) if row['candidates'] else '(write-in only)',
        'candidate_count': row['candidate_count'],
        'has_filed_candidates': row['candidate_count'] > 0,
    })

local_add_df = pd.DataFrame(local_to_add)
local_add_df.to_csv('races_to_add_local.csv', index=False)
print(f"Wrote races_to_add_local.csv ({len(local_add_df)} races)")

if len(local_add_df) > 0:
    with_cands = local_add_df[local_add_df['has_filed_candidates']]
    without_cands = local_add_df[~local_add_df['has_filed_candidates']]
    print(f"  With filed candidates: {len(with_cands)}")
    print(f"  Write-in only (no candidates): {len(without_cands)}")

# 4. VOTEX CORRECTIONS REPORT
votex_corrections = []
for _, match_row in match_df.iterrows():
    if match_row['status'] not in ('matched', 'split_race'):
        continue
    ml_race = ml_races_df.loc[match_row['ml_idx']]
    if ml_race['votex'] is not None and not pd.isna(ml_race['votex']):
        original_vx = int(ml_race['votex'])
        sos_vf = match_row['sos_vote_for']
        if sos_vf is not None and not pd.isna(sos_vf):
            sos_vf = int(sos_vf)
            if sos_vf != original_vx:
                votex_corrections.append({
                    'racename': ml_race['racename'],
                    'party': ml_race['party_code'],
                    'county': ml_race['county'],
                    'original_votex': original_vx,
                    'sos_vote_for': sos_vf,
                    'candidate_count': ml_race['candidate_count'],
                    'direction': 'SOS higher' if sos_vf > original_vx else 'SOS lower',
                })

votex_corr_df = pd.DataFrame(votex_corrections)
votex_corr_df.to_csv('votex_corrections.csv', index=False)
print(f"\nWrote votex_corrections.csv ({len(votex_corr_df)} corrections)")
if len(votex_corr_df) > 0:
    print(f"  SOS higher than ML: {(votex_corr_df['direction']=='SOS higher').sum()}")
    print(f"  SOS lower than ML:  {(votex_corr_df['direction']=='SOS lower').sum()}")
