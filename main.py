import argparse
import csv
import json
import re
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path
from wordfreq import zipf_frequency
import time
import calendar
import shutil

import storage
from procWords import rankWords, classify, morphology, preprocess, wiktionary
from getData.getArcticData import FETCH_VERSION, MAX_PER_DAY, WINDOW_AFTER, WINDOW_BEFORE, fetch_window_comments, collect_posts, local_jsonl

TOTAL_STEPS = 10


def set_step(step, label):
    print(f"(step {step}/{TOTAL_STEPS}) {label}")


def find_acronyms(terms, month_file, spike):
    totalSeen = Counter()
    capsSeen = Counter()
    sampled = 0

    # Use the original casing within this spike's inclusive window.
    for comment in storage.read_jsonl(month_file):
        day = storage.get_date(comment)
        if not spike["window_start"] <= day <= spike["window_end"]:
            continue

        sampled += 1
        body = comment.get("body") or ""
        for token in re.findall(r"\b[A-Za-z0-9]{2,6}\b", body):
            if token.isdigit():
                continue
            lower = token.lower()
            totalSeen[lower] += 1
            if token.isupper():
                capsSeen[lower] += 1

    if sampled != spike["comment_count"]:
        raise RuntimeError("sampled comment count mismatch")
    if not sampled:
        raise RuntimeError("no sampled comments in analysis window")

    acronyms = []
    for term in terms:
        total = totalSeen[term]
        caps = capsSeen[term]
        if total and (caps / total >= 0.5 or (caps and zipf_frequency(term, "en") < 3.5)):
            acronyms.append(term)
    return sorted(acronyms)


def collect_month(sub, start_date, end_date, path, local_comments):
    # save each completed day atomically; empty files mark successful empty days
    progress = path.with_suffix(".days")
    day = datetime.strptime(start_date, "%Y-%m-%d")
    last_day = datetime.strptime(end_date, "%Y-%m-%d")
    completed = []

    while day <= last_day:
        date = day.strftime("%Y-%m-%d")
        daily = progress / f"{date}.jsonl"
        if daily.exists():
            print(f"(fetch) {date}: reusing completed day")
        else:
            for attempt in range(1, 4):
                comments = fetch_window_comments(sub, date, date, local_comments)
                if fetch_window_comments.complete:
                    break
                if attempt < 3:
                    print(f"(fetch) {date}: incomplete; waiting 600 seconds before attempt {attempt + 1}/3")
                    time.sleep(600)

            if not fetch_window_comments.complete:
                raise RuntimeError(f"Monthly comments incomplete on {date} after 3 attempts; completed days saved")

            partial = daily.with_suffix(".partial")
            with partial.open("w", encoding="utf-8") as f:
                for comment in comments:
                    f.write(json.dumps(comment, ensure_ascii=False) + "\n")
            partial.replace(daily)
        completed.append(daily)
        day += timedelta(days=1)

    # combine only after all days completed
    partial = path.with_suffix(".partial")
    with partial.open("w", encoding="utf-8") as output:
        for daily in completed:
            with daily.open(encoding="utf-8") as source:
                for line in source:
                    output.write(line)
    partial.replace(path)
    return path


def clean_month(month_file):
    clean = month_file.with_suffix(".clean.jsonl")
    log = month_file.with_suffix(".sources.jsonl")
    marker = month_file.with_suffix(".clean.done")
    version = preprocess.PREPROCESS_VERSION

    if clean.exists() and log.exists() and marker.exists():
        if marker.read_text() == version:
            if marker.stat().st_mtime >= month_file.stat().st_mtime:
                return clean

    marker.unlink(missing_ok=True)

    clean_partial = clean.with_suffix(".partial")
    log_partial = log.with_suffix(".partial")

    preprocess.process_comments(month_file, clean_partial, log_partial)

    clean_partial.replace(clean)
    log_partial.replace(log)
    marker.write_text(version)

    return clean


def load_collection(sub, start_date, end_date):
    for row in storage.load_collections(sub):
        if row["start_date"] == start_date and row["end_date"] == end_date:
            return row
        if row["start_date"] <= end_date and row["end_date"] >= start_date:
            raise ValueError("overlapping collection")
    return None


def saved_activity(sub, collection):
    # retain observed post days for the existing spike algorithm
    folder = storage.collection_folder(sub, collection["collection_id"])
    dates = set()
    with (folder / "posts.csv").open(encoding="utf-8", newline="") as source:
        for row in csv.DictReader(source):
            if row["collection_id"] == collection["collection_id"]:
                dates.add(storage.get_date(row))
    with (folder / "daily.csv").open(encoding="utf-8", newline="") as source:
        activity = []
        for row in csv.DictReader(source):
            if row["collection_id"] == collection["collection_id"] and row["date"] in dates:
                activity.append({"date": row["date"], "count": int(row["activity"])})
        return activity


def prepare_collection(sub, start_date, end_date):
    collection = load_collection(sub, start_date, end_date)
    folder = storage.period_folder(
        "data/arcticShift", sub, start_date, end_date
    ).parent
    prefix = f"{sub}_{start_date}_{end_date}"
    filename = f"{prefix}_monthly_comments.jsonl"
    api_posts = folder / "api" / f"{prefix}_posts.jsonl"

    # reuse completed collections according to their recorded source
    if collection is not None:
        settings = json.loads(collection["settings_json"])
        source = "api" if settings["source"] == "arctic_shift_api" else "bulk"
        month_file = folder / source / filename

        print(f"(storage) reusing saved collection: {sub} {start_date} to {end_date}")
        return saved_activity(sub, collection), month_file

    # find existing acquisition settings
    checkpoints = []
    for source in ("api", "bulk"):
        path = folder / source / filename
        metadata = path.with_suffix(".days") / "settings.json"
        if metadata.exists():
            checkpoints.append(metadata)

        legacy = folder / source / f"{prefix}_monthly_comments_api.days" / "settings.json"
        if legacy.exists():
            checkpoints.append(legacy)

    if len(checkpoints) > 1:
        raise RuntimeError("Conflicting acquisition checkpoints; original source unclear")

    local_posts = None
    local_comments = None

    if checkpoints:
        metadata = checkpoints[0]
        settings = json.loads(metadata.read_text())
        month_file = metadata.parent.with_suffix(".jsonl")

        if settings["source"] != "arctic_shift_api":
            local_comments = Path(settings["source"])

        posts_source = settings.get("posts_source")
        if posts_source:
            if posts_source != "arctic_shift_api":
                local_posts = Path(posts_source)
        elif local_comments:
            raise RuntimeError("Original posts source unclear in saved bulk checkpoint")

    elif api_posts.exists() or api_posts.with_suffix(".done").exists():
        # resume existing API post acquisition
        month_file = folder / "api" / filename

    else:
        # use bulk only when both archives cover the requested period
        local_posts = local_jsonl(sub, "posts", start_date, end_date)
        local_comments = local_jsonl(sub, "comments", start_date, end_date)

        if not local_posts or not local_comments:
            local_posts = None
            local_comments = None

        source = "bulk" if local_comments else "api"
        month_file = folder / source / filename

    for path in (local_posts, local_comments):
        if path is not None and not path.exists():
            raise FileNotFoundError(f"Missing original archive: {path}")

    progress = month_file.with_suffix(".days")
    progress.mkdir(parents=True, exist_ok=True)
    metadata = progress / "settings.json"

    settings = {
        "subreddit": sub,
        "start_date": start_date,
        "end_date": end_date,
        "daily_cap": MAX_PER_DAY,
        "sampling": "archive_order" if local_comments else "chronological",
        "source": str(local_comments) if local_comments else "arctic_shift_api",
        "posts_source": str(local_posts) if local_posts else "arctic_shift_api",
        "fetch_version": FETCH_VERSION,
        "api_fields": "id,link_id,parent_id,author,body,created_utc,distinguished,score"
    }

    if metadata.exists():
        saved = json.loads(metadata.read_text())
        if "posts_source" not in saved:
            saved["posts_source"] = settings["posts_source"]
        if saved != settings:
            raise RuntimeError(f"collection settings differ: {progress}")
    else:
        if any(progress.iterdir()):
            raise RuntimeError(f"collection has no settings metadata: {progress}")
        metadata.write_text(json.dumps(settings, indent=2), encoding="utf-8")

    set_step(1, "collecting monthly posts")
    for attempt in range(1, 4):
        daily_counts = collect_posts(sub, start_date, end_date, local_posts)
        if daily_counts is not None:
            break
        if attempt < 3:
            print(f"(fetch) posts incomplete; waiting 600 seconds before attempt {attempt + 1}/3")
            time.sleep(600)

    if daily_counts is None:
        raise RuntimeError("Monthly posts incomplete after 3 attempts; progress saved")

    posts_file = local_posts or api_posts
    posts_complete = bool(local_posts) or api_posts.with_suffix(".done").exists()

    set_step(2, "collecting monthly comments")
    month_file = collect_month(sub, start_date, end_date, month_file, local_comments)

    set_step(3, "cleaning & saving monthly dataset")
    monthly_clean = clean_month(month_file)

    completedDays = []
    for path in progress.glob("*.jsonl"):
        completedDays.append(path.stem)

    version = preprocess.PREPROCESS_VERSION
    storage.save_collection(
        settings, posts_file, monthly_clean,
        month_file.with_suffix(".sources.jsonl"), version,
        completed_days=completedDays,
        posts_complete=posts_complete
    )

    return daily_counts, month_file


def enrich_terms(pooledTerms, monthFile, context, spike):
    spike_date = spike["spike_date"]
    acronyms = find_acronyms(pooledTerms, monthFile, spike)

    set_step(7, f"disambiguating {len(acronyms)} acronyms w/ jev")
    expansions = classify.expand_acronyms(acronyms, context, spike_date)

    set_step(8, f"classifying {len(pooledTerms)} terms w/ jev (jargon / entity / common)")
    labels = classify.classify_terms(pooledTerms, context, spike_date, expansions)

    set_step(9, f"building morphology trees & definitions ({len(pooledTerms)} terms)")
    records = []
    for term in pooledTerms:
        label = labels.get(term) or "common"
        tree = morphology.analyze_term(
            term, is_acronym=term in acronyms, acronym_def=expansions.get(term, "")
        )

        wikiUrl = None
        wikiSummary = ""
        if label == "entity":
            wikiUrl, wikiSummary = wiktionary.fetch_wiki_summary(term)

        records.append({
            "term": term,
            "jev_label": label,
            "morphology": tree,
            "wiki_url": wikiUrl,
            "wiki_summary": wikiSummary,
        })

    return records


def analyze_spike(cid, target, monthFile, context, settings):
    sub = target["subreddit"]

    print(f"\n(analysis) {target['spike_date']} ({target['window_start']} to {target['window_end']})")

    set_step(4, "scoring static frequency baseline")
    counts, daily_terms, totals = storage.window_stats(
        sub, cid, target["window_start"], target["window_end"])
    staticRows = rankWords.identify_candidates(counts)

    set_step(5, "scoring temporal spike trend")
    temporalRows = rankWords.score_counts(daily_terms, totals)

    set_step(6, "comparing baseline vs temporal rankings")
    rankings, pooledTerms = rankWords.compare_candidates(staticRows, temporalRows, top_k=settings["top_k"])

    # save research results before enrichment
    commentCount = storage.sampled_count(sub, cid, target["window_start"], target["window_end"])
    target["comment_count"] = commentCount
    target["analysis_settings"] = settings
    target["enrichment_status"] = "pending"
    storage.save_analysis(cid, target, rankings, [])

    records = enrich_terms(pooledTerms, monthFile, context, target)

    set_step(10, f"saving {len(records)} enriched terms")
    target["enrichment_status"] = "complete"
    storage.save_analysis(cid, target, rankings, records)
    print(f"(complete) {target['spike_date']}: {len(records)} enriched terms")


def run_pipeline(subreddit, start_date, end_date):
    sub = subreddit.strip().removeprefix("r/").lower()
    context = classify.subreddit_context(sub)

    if not shutil.which("semif-score"):
        raise RuntimeError("semif-score not found; check SemIf installation")

    print(f"(rooted) r/{sub}: {start_date} to {end_date}")
    dailyCounts, monthFile = prepare_collection(sub, start_date, end_date)

    print("(activity) identifying spikes")
    spikes = rankWords.find_spikes(dailyCounts)

    collection = load_collection(sub, start_date, end_date)
    cid = collection["collection_id"]
    folder = storage.collection_folder(sub, cid)
    saved = storage.load_spikes(sub, cid)

    unfinished = []
    skipped = 0
    for spike in spikes:
        if not (start_date <= spike["window_start"] and spike["window_end"] <= end_date):
            print(f"(skip) {spike['spike_date']}: incomplete analysis window ({spike['window_start']} to {spike['window_end']})")
            continue

        spike["subreddit"] = sub
        if saved.get(spike["spike_date"], {}).get("enrichment_status") == "complete":
            print(f"(skip) {spike['spike_date']}: already complete")
            skipped += 1
        else:
            unfinished.append(spike)

    if not unfinished and not skipped:
        print("(activity) no eligible spikes this month")

    settings = {
        "activity": {"window": 7, "z_threshold": 2.0, "min_periods": 3,
                     "std_floor": 1.0, "min_separation_days": 10, "max_events": 5,
                     "window_before": WINDOW_BEFORE, "window_after": WINDOW_AFTER},
        "eligibility": {"min_count": rankWords.MINCount, "max_zipf_exclusive": rankWords.MAXZipf},
        "static_rank": "occurrences_desc",
        "temporal": {"window": 7, "z_threshold": 2.0, "min_periods": 2,
                     "std_floor": 0.05, "normalization": 10000, "rank": "max_z_desc"},
        "top_k": 30,
        "jev_model": classify.MODEL,
        "jev_revision": classify.REVISION,
    }

    processed = 0
    try:
        if unfinished:
            if collection["preprocessing_version"] != preprocess.PREPROCESS_VERSION:
                raise RuntimeError("Preprocessing version differs. Use a clean working copy to regenerate this month.")
            if not monthFile.is_file():
                raise FileNotFoundError(f"Missing monthly comments: {monthFile}")

        for target in unfinished:
            analyze_spike(cid, target, monthFile, context, settings)
            processed += 1
    finally:
        print(f"\n(rooted) r/{sub}: {start_date[:7]}")
        print(f"Eligible spikes: {len(unfinished) + skipped}")
        print(f"Processed: {processed}")
        print(f"Previously completed: {skipped}")
        print(f"Remaining: {len(unfinished) - processed}")
        print(f"Results: {folder}")


def main():
    parser = argparse.ArgumentParser(description="Run Rooted for a subreddit and month.")
    parser.add_argument("subreddit", help="exact subreddit name")
    parser.add_argument("month", help="YYYY-MM")
    args = parser.parse_args()

    try:
        if not re.fullmatch(r"\d{4}-\d{2}", args.month):
            raise ValueError
        month = datetime.strptime(args.month, "%Y-%m")
    except ValueError:
        parser.error("month must be a valid YYYY-MM")

    last_day = calendar.monthrange(month.year, month.month)[1]
    start_date = f"{args.month}-01"
    end_date = f"{args.month}-{last_day:02d}"

    run_pipeline(args.subreddit, start_date, end_date)


if __name__ == "__main__":
    main()
