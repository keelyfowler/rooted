from datetime import datetime, timedelta

import pandas as pd
from wordfreq import zipf_frequency

from getData.getArcticData import WINDOW_BEFORE, WINDOW_AFTER


MINCount = 5
MAXZipf = 3.5


def identify_candidates(term_counts):
    candidates = []
    for term, occurrences in sorted(term_counts.items()):
        zipf = zipf_frequency(term, "en")
        if occurrences >= MINCount and zipf < MAXZipf:
            candidates.append({
                "term": term,
                "occurrences": occurrences,
                "zipf_frequency": zipf
            })

    # sort by highest count first (zipf already filtered)
    # keep the original order when scores tie
    ordered = []
    position = 0
    for item in candidates:
        ordered.append([-item["occurrences"], position, item])
        position += 1
    ordered.sort()
    candidates = []
    for item in ordered:
        candidates.append(item[2])

    print(f"(baseline) candidate terms: {len(candidates)}")
    return candidates


def score_counts(daily_counts, daily_totals, window=7, z_thresh=2.0):
    dates = sorted(daily_counts.keys())

    # use the same eligibility as baseline
    term_counts = {}
    for date in dates:
        for term, count in daily_counts[date].items():
            term_counts[term] = term_counts.get(term, 0) + count

    terms = set()
    for term, count in term_counts.items():
        if count >= MINCount and zipf_frequency(term, "en") < MAXZipf:
            terms.add(term)

    # compare each day to previous days
    rows = []
    for term in sorted(terms):
        freqs = []
        counts = []
        for date in dates:
            count = daily_counts[date].get(term, 0)
            total = daily_totals[date]
            counts.append(count)
            if total > 0:
                freqs.append(count / total * 10000.0)
            else:
                freqs.append(0.0)

        # shift(1) -> exclude current day from rolling baseline
        series = pd.Series(freqs)
        rollMean = series.shift(1).rolling(window=window, min_periods=2).mean()
        rollStd = series.shift(1).rolling(window=window, min_periods=2).std().fillna(0.0)

        for i in range(len(dates)):
            if counts[i] == 0:
                continue

            meanVal = rollMean.iloc[i]
            stdVal = rollStd.iloc[i]
            freq = freqs[i]

            # no baseline yet on the first days of the window
            if pd.isna(meanVal):
                zScore = 0.0
                isCandidate = False
            else:
                zScore = (freq - meanVal) / max(stdVal, 0.05)
                isCandidate = zScore >= z_thresh

            rows.append({
                "term": term,
                "z_score": round(float(zScore), 4),
                "temporal_candidate": isCandidate,
            })

    candidateTerms = set()
    for row in rows:
        if row["temporal_candidate"]:
            candidateTerms.add(row["term"])
    print(f"(temporal) daily windows: {len(dates)}")
    print(f"(temporal) candidate terms: {len(candidateTerms)}")
    return rows


def find_spikes(daily_counts, max_events=5, window=7, z_thresh=2.0):
    if not daily_counts:
        return []

    df = pd.DataFrame(daily_counts).sort_values("date").reset_index(drop=True)

    # z-score vs previous 7 days
    rollMean = df["count"].shift(1).rolling(window=window, min_periods=3).mean()
    rollStd = df["count"].shift(1).rolling(window=window, min_periods=3).std().fillna(1.0)
    df["z"] = (df["count"] - rollMean) / rollStd.clip(lower=1.0)

    candidates = df[df["z"] >= z_thresh].sort_values("z", ascending=False)
    spikes = []
    pickedDays = []

    for _, row in candidates.iterrows():
        day = datetime.strptime(row["date"], "%Y-%m-%d")
        tooClose = False
        for picked in pickedDays:
            if abs((day - picked).days) < 10:
                tooClose = True
                break
        if tooClose:
            continue

        pickedDays.append(day)
        spikes.append({
            "spike_date": row["date"],
            "volume": int(row["count"]),
            "z_score": round(float(row["z"]), 2),
            "window_start": (day - timedelta(days=WINDOW_BEFORE)).strftime("%Y-%m-%d"),
            "window_end": (day + timedelta(days=WINDOW_AFTER)).strftime("%Y-%m-%d"),
        })
        if len(spikes) >= max_events:
            break

    print(f"(temporal) found {len(spikes)} spike(s)")
    return spikes



def compare_candidates(static_rows, temporal_rows, top_k=30):
    staticCandidates = {}
    staticRanked = []
    temporalCandidates = {}

    for row in static_rows:
        term = row["term"]
        staticCandidates[term] = row
        staticRanked.append(term)

    for row in temporal_rows:
        if not row["temporal_candidate"]:
            continue
        term = row["term"]
        z = row["z_score"]
        if term not in temporalCandidates:
            temporalCandidates[term] = {"max_z": z, "term": term}
        else:
            temporalCandidates[term]["max_z"] = max(temporalCandidates[term]["max_z"], z)

    # rank temporal by peak z-score, highest first
    peaks = list(temporalCandidates.values())
    # keep the original order when scores tie
    ordered = []
    position = 0
    for item in peaks:
        ordered.append([-item["max_z"], position, item])
        position += 1
    ordered.sort()
    peaks = []
    for item in ordered:
        peaks.append(item[2])
    temporalRanked = []
    for item in peaks:
        temporalRanked.append(item["term"])

    staticTerms = set(staticCandidates)
    temporalTerms = set(temporalCandidates)

    both = staticTerms & temporalTerms
    staticOnly = staticTerms - temporalTerms
    temporalOnly = temporalTerms - staticTerms
    allTerms = staticTerms | temporalTerms

    # combine top terms from both rankings
    topStatic = staticRanked[:top_k]
    topTemporal = temporalRanked[:top_k]
    pooledTerms = sorted(set(topStatic) | set(topTemporal))

    print(f"(compare) both: {len(both)}, static only: {len(staticOnly)}, temporal only: {len(temporalOnly)}")

    # keep ranks for all candidates
    staticRanks = {}
    rank = 1
    for term in staticRanked:
        staticRanks[term] = rank
        rank += 1

    temporalRanks = {}
    rank = 1
    for term in temporalRanked:
        temporalRanks[term] = rank
        rank += 1

    rankings = []
    for term in sorted(allTerms):
        staticRow = staticCandidates.get(term, {})
        temporalRow = temporalCandidates.get(term, {})
        rankings.append({
            "term": term,
            "static_rank": staticRanks.get(term),
            "temporal_rank": temporalRanks.get(term),
            "static_occurrences": staticRow.get("occurrences"),
            "zipf_frequency": staticRow.get("zipf_frequency"),
            "temporal_max_z": temporalRow.get("max_z")
        })
    return rankings, pooledTerms
