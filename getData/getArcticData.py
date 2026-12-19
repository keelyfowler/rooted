import json
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
import requests
import storage

POSTS_URL = "https://arctic-shift.photon-reddit.com/api/posts/search"
COMMENTS_URL = "https://arctic-shift.photon-reddit.com/api/comments/search"

# bump only when raw sampling rules change (window days or max comments/day)
FETCH_VERSION = 2
MAX_PER_DAY = 1500
WINDOW_BEFORE = 7
WINDOW_AFTER = 3


def to_timestamp(date_text):
    day = datetime.strptime(date_text[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc)
    return int(day.timestamp())


def local_jsonl(subreddit, kind, start_date, end_date):
    folder = Path("data/arcticShift") / subreddit.lower() / "bulk"
    path = folder / f"{kind}.jsonl"

    if not path.exists():
        return None

    days = set()
    with path.open(encoding="utf-8") as f:
        for line in f:
            row = json.loads(line)
            ts = row.get("created_utc")
            if ts is not None:
                day = datetime.fromtimestamp(
                    float(ts), tz=timezone.utc
                ).strftime("%Y-%m-%d")
                days.add(day)

    day = datetime.strptime(start_date, "%Y-%m-%d")
    last_day = datetime.strptime(end_date, "%Y-%m-%d")

    while day <= last_day:
        if day.strftime("%Y-%m-%d") not in days:
            print(f"(fetch) Unverified archive coverage: {path}")
            return None
        day += timedelta(days=1)

    return path


def shrink_limit(query):
    if query.get("limit") == "auto":
        query["limit"] = 100
    elif isinstance(query.get("limit"), int) and query["limit"] > 25:
        query["limit"] = max(25, query["limit"] // 2)


def get_data(url, params, tries=5):
    # returns list of rows, or None if all tries timed out/failed
    query = dict(params)
    for i in range(tries):
        try:
            response = requests.get(url, params=query, timeout=30)
        except requests.RequestException as exc:
            print(f"(fetch) attempt {i + 1}/{tries}: {type(exc).__name__}: {exc}")
            shrink_limit(query)
            time.sleep(2 ** i)
            continue

        if response.status_code == 200:
            try:
                payload = response.json()
            except ValueError:
                print("(fetch) invalid JSON")
                return None

            if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
                print("(fetch) invalid response data")
                return None
            return payload["data"]

        print(f"(fetch) attempt {i + 1}/{tries}: HTTP {response.status_code}, limit={query.get('limit')}")
        if response.status_code in (422, 429) or response.status_code >= 500:
            shrink_limit(query)
            delay = 2 ** i

            retry_after = response.headers.get("Retry-After", "")
            if retry_after.isdigit():
                delay = max(delay, int(retry_after))

            print(f"(fetch) waiting {delay} seconds")
            time.sleep(delay)
            continue

        response.raise_for_status()

    print(f"(fetch) gave up after {tries} tries")
    return None


def count_post_line(line, start_ts, end_ts, day_totals, max_ts):
    post = json.loads(line)
    raw_ts = post.get("created_utc")
    if raw_ts is None:
        return max_ts
    ts = int(float(raw_ts))
    if ts < start_ts or ts >= end_ts:
        return max_ts
    day = datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")
    day_totals[day] = day_totals.get(day, 0) + int(post.get("num_comments") or 1)
    return max(max_ts, ts)


def collect_posts(subreddit, start_date, end_date, local_posts):
    start_ts = to_timestamp(start_date)
    end_ts = to_timestamp(end_date) + 86400
    day_totals = {}

    if local_posts:
        print(f"(fetch) reading local posts: {local_posts}")
        with open(local_posts, "r", encoding="utf-8") as f:
            for line in f:
                count_post_line(line, start_ts, end_ts, day_totals, start_ts)
    else:
        # save posts as pages arrive so timeouts resume from saved progress
        posts_file = storage.period_folder("data/arcticShift", subreddit, start_date, end_date).parent / "api" / f"{subreddit}_{start_date}_{end_date}_posts.jsonl"
        posts_file.parent.mkdir(parents=True, exist_ok=True)
        done_flag = posts_file.with_suffix(".done")

        last_saved_ts = start_ts - 1
        if posts_file.exists():
            with open(posts_file, "r", encoding="utf-8") as f:
                for line in f:
                    if line.strip():
                        last_saved_ts = count_post_line(line, start_ts, end_ts, day_totals, last_saved_ts)

        if done_flag.exists() and not posts_file.exists():
            raise RuntimeError(f"missing completed posts file: {posts_file}")
        if done_flag.exists():
            print(f"(fetch) reusing saved posts: {posts_file}")
        else:
            cur_after = max(start_ts, last_saved_ts + 1)
            print(f"(fetch) scanning posts for r/{subreddit} from {datetime.fromtimestamp(cur_after, tz=timezone.utc).strftime('%Y-%m-%d')} to {end_date}...")
            complete = True

            with open(posts_file, "a", encoding="utf-8") as out:
                while cur_after < end_ts:
                    posts = get_data(
                        POSTS_URL,
                        {
                            "subreddit": subreddit,
                            "after": cur_after,
                            "before": end_ts,
                            "sort": "asc",
                            "limit": "auto",
                            "fields": "id,created_utc,num_comments",
                        },
                    )
                    if posts is None:
                        complete = False
                        break
                    if not posts:
                        break

                    # check that the page advances before saving it
                    last_ts = cur_after
                    for post in posts:
                        raw_ts = post.get("created_utc")
                        if raw_ts is not None:
                            ts = int(float(raw_ts))
                            if start_ts <= ts < end_ts:
                                last_ts = max(last_ts, ts)

                    if last_ts <= cur_after:
                        complete = False
                        break

                    for post in posts:
                        line = json.dumps(post, ensure_ascii=False)
                        out.write(line + "\n")
                        count_post_line(line, start_ts, end_ts, day_totals, cur_after)

                    cur_after = last_ts + 1
                    time.sleep(0.35)

            if complete:
                done_flag.write_text("ok", encoding="utf-8")
            else:
                return None

    return [{"date": day, "count": day_totals[day]} for day in sorted(day_totals)]


def fetch_day_comments(subreddit, day):
    cur_after = to_timestamp(day)
    end_ts = cur_after + 86400
    comments = []

    while cur_after < end_ts and len(comments) < MAX_PER_DAY:
        rows = get_data(
            COMMENTS_URL,
            {
                "subreddit": subreddit,
                "after": cur_after,
                "before": end_ts,
                "sort": "asc",
                "limit": "auto",
                "fields": "id,link_id,parent_id,author,body,created_utc,distinguished,score",
            },
        )
        if rows is None:
            return comments[:MAX_PER_DAY], False
        if not rows:
            break

        last_ts = cur_after
        for row in rows:
            if row.get("created_utc") is not None and int(row["created_utc"]) > last_ts:
                last_ts = int(row["created_utc"])
            body = (row.get("body") or "").strip()
            if body and body not in ("[deleted]", "[removed]"):
                comments.append(row)

        if last_ts <= cur_after:
            return comments[:MAX_PER_DAY], False
        cur_after = last_ts + 1
        time.sleep(0.35)

    return comments[:MAX_PER_DAY], True


def fetch_window_comments(subreddit, window_start, window_end, local_comments):
    fetch_window_comments.complete = True
    if local_comments:
        print(f"(fetch) reading local comments: {local_comments} ({window_start} to {window_end})")
        start_ts = to_timestamp(window_start)
        end_ts = to_timestamp(window_end) + 86400
        by_day = {}

        with open(local_comments, "r", encoding="utf-8") as f:
            for line in f:
                row = json.loads(line)
                ts = row.get("created_utc")
                if ts is None:
                    continue
                ts = int(float(ts))
                if ts < start_ts or ts >= end_ts:
                    continue
                body = (row.get("body") or "").strip()
                if not body or body in ("[deleted]", "[removed]"):
                    continue
                day = datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")
                by_day.setdefault(day, [])
                if len(by_day[day]) < MAX_PER_DAY:
                    by_day[day].append(row)

        comments = []
        for day in sorted(by_day.keys()):
            comments.extend(by_day[day])
        print(f"(fetch) done: {len(comments)} comments")
        return comments

    print(f"(fetch) pulling comments for r/{subreddit} ({window_start} to {window_end})...")
    day = datetime.strptime(window_start, "%Y-%m-%d")
    last_day = datetime.strptime(window_end, "%Y-%m-%d")
    comments = []

    while day <= last_day:
        day_text = day.strftime("%Y-%m-%d")
        day_comments, day_ok = fetch_day_comments(subreddit, day_text)
        if not day_ok:
            fetch_window_comments.complete = False
        print(f"(fetch) {day_text}: {len(day_comments)} comments")
        comments.extend(day_comments)
        day += timedelta(days=1)

    print(f"(fetch) done: {len(comments)} comments")
    return comments