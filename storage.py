import csv
import json
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path


def read_jsonl(path):
    with open(path, encoding='utf-8') as source:
        for line in source:
            if line.strip():
                yield json.loads(line)


def get_date(record):
    return datetime.fromtimestamp(float(record['created_utc']), timezone.utc).strftime('%Y-%m-%d')


def order_rows(rows, key, path):
    keys = set()
    ordered = []
    for row in rows:
        values = []
        for field in key:
            values.append(str(row[field]))
        recordKey = tuple(values)
        if recordKey in keys:
            raise ValueError(f'duplicate records: {path}')
        keys.add(recordKey)
        date = row.get('date', row.get('start_date', row.get('created_utc', '')))
        ordered.append([str(date), recordKey, row])
    ordered.sort()
    result = []
    for item in ordered:
        result.append(item[2])
    return result


def recover_pending(root):
    # single writer -> finish staged replacements in their original order
    root = Path(root)
    marker = root / '.pending.json'
    if not marker.exists():
        return
    for name in json.loads(marker.read_text()):
        path = root / name
        partial = path.with_suffix('.partial')
        if partial.exists():
            partial.replace(path)
        elif not path.exists():
            raise RuntimeError(f'missing recovery file: {path}')
    marker.unlink()


def period_folder(root, sub, start, end):
    last = datetime.strptime(end, '%Y-%m-%d')
    period = start + '_' + end
    if start[:7] == end[:7] and start.endswith('-01'):
        if (last + timedelta(days=1)).month != last.month:
            period = start[:7]
    return Path(root) / sub / period / 'results'


def collection_folder(sub, collection_id, root='data/arcticShift'):
    for row in load_collections(sub, root):
        if row['collection_id'] == collection_id:
            return period_folder(root, sub, row['start_date'], row['end_date'])
    raise ValueError('unknown collection')


def save_collection(settings, posts_file, clean_file, source_log, preprocessing_version,
                    root='data/arcticShift', *, completed_days, posts_complete):
    # inputs must represent a completed collection, including empty days
    sub = settings['subreddit'].lower()
    if not sub or not sub.isascii() or not sub.replace('_', '').isalnum():
        raise ValueError('invalid subreddit')
    start = datetime.strptime(settings['start_date'], '%Y-%m-%d')
    end = datetime.strptime(settings['end_date'], '%Y-%m-%d')
    if end < start:
        raise ValueError('invalid date range')
    config = json.dumps(settings, sort_keys=True, separators=(',', ':'))
    collection_id = sub + "_" + settings["start_date"] + "_" + settings["end_date"]
    daily = {}
    day = start
    while day <= end:
        date = day.strftime('%Y-%m-%d')
        daily[date] = dict(collection_id=collection_id, date=date, activity=0,
                           sampled_comments=0, kept_comments=0, total_tokens=0)
        day += timedelta(days=1)

    if posts_complete is not True or set(completed_days) != set(daily):
        raise ValueError('incomplete collection')
    root = Path(root)
    recover_pending(root)
    for row in load_collections(sub, root):
        if (row['collection_id'] != collection_id
                and row['start_date'] <= settings['end_date']
                and row['end_date'] >= settings['start_date']):
            raise ValueError('overlapping collection')

    posts = []
    post_ids = set()
    for record in read_jsonl(posts_file):
        date = get_date(record)
        if date not in daily:
            continue
        ident = record['id']
        if not ident or ident in post_ids:
            raise ValueError(f'missing or duplicate post ID: {ident}')
        post_ids.add(ident)
        count = record.get('num_comments')
        daily[date]['activity'] += int(count or 1)
        posts.append(dict(collection_id=collection_id, id=ident,
                          created_utc=record['created_utc'], num_comments=count))

    comments = []
    sources = {}
    for record in read_jsonl(source_log):
        ident = record['id']
        if not ident or ident in sources:
            raise ValueError(f'missing or duplicate comment ID: {ident}')
        date = get_date(record)
        if date not in daily:
            raise ValueError(f'comment outside collection: {ident}')
        kept = record['kept']
        if not isinstance(kept, bool) or kept == bool(record['exclusion_reason']):
            raise ValueError(f'invalid exclusion status: {ident}')
        sources[ident] = (date, kept)
        daily[date]['sampled_comments'] += 1
        comment = {'collection_id': collection_id}
        for field in ('id', 'link_id', 'parent_id', 'created_utc', 'kept', 'exclusion_reason'):
            comment[field] = record.get(field)
        comments.append(comment)

    occurrences = Counter()
    frequency = Counter()
    seen = set()
    for record in read_jsonl(clean_file):
        ident = record['id']
        date = get_date(record)
        if ident in seen or sources.get(ident) != (date, True) or record['date'] != date:
            raise ValueError(f'clean/source mismatch: {ident}')
        seen.add(ident)
        tokens = record['tokens']
        daily[date]['kept_comments'] += 1
        daily[date]['total_tokens'] += len(tokens)
        for token in tokens:
            occurrences[date, token] += 1
        for token in set(tokens):
            frequency[date, token] += 1
    retained = set()
    for ident in sources:
        if sources[ident][1]:
            retained.add(ident)
    if seen != retained:
        raise ValueError('missing retained comments')
    terms = []
    for date, term in occurrences:
        terms.append(dict(collection_id=collection_id, date=date, term=term,
                          occurrences=occurrences[date, term], comment_frequency=frequency[date, term]))
    folder = period_folder(root, sub, settings['start_date'], settings['end_date'])
    metadata = dict(collection_id=collection_id, subreddit=sub, start_date=settings['start_date'],
                    end_date=settings['end_date'], settings_json=config,
                    preprocessing_version=preprocessing_version)
    tables = [
        (folder / 'daily.csv', list(daily.values()), ['collection_id','date','activity','sampled_comments','kept_comments','total_tokens'], ['collection_id','date']),
        (folder / 'terms.csv', terms, ['collection_id','date','term','occurrences','comment_frequency'], ['collection_id','date','term']),
        (folder / 'comments.csv', comments, ['collection_id','id','link_id','parent_id','created_utc','kept','exclusion_reason'], ['collection_id','id']),
        (folder / 'posts.csv', posts, ['collection_id','id','created_utc','num_comments'], ['collection_id','id']),
        (folder / 'collection.csv', [metadata], list(metadata), ['collection_id']),
    ]
    write_tables(root, tables, collection_id)
    print(f'(storage) {sub}: {len(daily)} days, {len(comments)} comments, {len(terms)} term-day rows')
    return collection_id


def window_stats(sub, collection_id, start_date, end_date, root='data/arcticShift'):
    folder = collection_folder(sub, collection_id, root)
    daily_counts = {}
    daily_totals = {}
    term_counts = Counter()
    with (folder / 'daily.csv').open(encoding='utf-8', newline='') as source:
        for row in csv.DictReader(source):
            date = row['date']
            if row['collection_id'] != collection_id or not start_date <= date <= end_date:
                continue
            kept = int(row['kept_comments'])
            if kept:
                daily_counts[date] = {}
                daily_totals[date] = int(row['total_tokens'])
    with (folder / 'terms.csv').open(encoding='utf-8', newline='') as source:
        for row in csv.DictReader(source):
            date = row['date']
            if row['collection_id'] != collection_id or not start_date <= date <= end_date:
                continue
            term = row['term']
            count = int(row['occurrences'])
            daily_counts[date][term] = count
            term_counts[term] += count
    return term_counts, daily_counts, daily_totals


def write_tables(root, tables, collection_id):
    # validate and stage every table before replacing any existing file
    staged = []
    marker = root / '.pending.json'
    marker_partial = root / '.pending.partial'
    try:
        for path, rows, fields, key in tables:
            # each file belongs to one collection
            if path.exists():
                with path.open(encoding='utf-8', newline='') as source:
                    reader = csv.DictReader(source)
                    if reader.fieldnames != fields:
                        raise ValueError(f'unexpected columns: {path}')
                    for row in reader:
                        if path.name == 'rankings.csv' and row['spike_date'] != path.parent.name:
                            raise ValueError(f'unexpected spike: {path}')
                        if row['collection_id'] != collection_id:
                            raise ValueError(f'unexpected collection: {path}')
            ordered = order_rows(rows, key, path)
            path.parent.mkdir(parents=True, exist_ok=True)
            partial = path.with_suffix('.partial')
            staged.append((partial, path))
            with partial.open('w', encoding='utf-8', newline='') as output:
                writer = csv.DictWriter(output, fieldnames=fields)
                writer.writeheader()
                writer.writerows(ordered)
        names = []
        for partial, path in staged:
            names.append(str(path.relative_to(root)))
        marker_partial.write_text(json.dumps(names))
        marker_partial.replace(marker)
        recover_pending(root)
    finally:
        if not marker.exists():
            for partial, _ in staged:
                partial.unlink(missing_ok=True)
            marker_partial.unlink(missing_ok=True)


def save_analysis(collection_id, event, rankings, records, root='data/arcticShift'):
    # replace one spike only; other spikes and collections remain intact
    root = Path(root)
    recover_pending(root)
    sub = event['subreddit']
    date = event['spike_date']
    collection = None
    for row in load_collections(sub, root):
        if row['collection_id'] == collection_id:
            collection = row
            break
    if collection is None:
        raise ValueError('unknown collection')
    if not collection['start_date'] <= event['window_start'] <= date <= event['window_end'] <= collection['end_date']:
        raise ValueError('analysis window outside collection')
    spike = {'collection_id': collection_id, 'spike_date': date}
    for field in ('window_start', 'window_end', 'volume', 'z_score', 'comment_count'):
        spike[field] = event.get(field)
    spike['analysis_settings_json'] = json.dumps(event.get('analysis_settings', {}), sort_keys=True)
    spike['enrichment_status'] = event.get('enrichment_status', 'pending')
    # keep completed results until a rerun finishes
    folder = collection_folder(sub, collection_id, root)
    spikes_file = folder / 'spikes.csv'
    if spike['enrichment_status'] == 'pending' and spikes_file.exists():
        with spikes_file.open(encoding='utf-8', newline='') as source:
            for row in csv.DictReader(source):
                if row['collection_id'] == collection_id and row['spike_date'] == date and row['enrichment_status'] == 'complete':
                    print(f'(storage) {sub} {date}: keeping completed analysis during rerun')
                    return
    enriched = {}
    for row in records:
        enriched[row['term']] = row
    rankedTerms = set()
    for row in rankings:
        rankedTerms.add(row['term'])
    if len(enriched) != len(records) or not set(enriched).issubset(rankedTerms):
        raise ValueError('invalid enrichment records')
    rows = []
    for rank in rankings:
        rec = enriched.get(rank['term'], {})
        morphology = ''
        if rec.get('morphology'):
            morphology = json.dumps(rec['morphology'], ensure_ascii=False)
        rows.append(dict(collection_id=collection_id, spike_date=date,
                         term=rank['term'], static_rank=rank['static_rank'],
                         temporal_rank=rank['temporal_rank'],
                         static_occurrences=rank.get('static_occurrences'),
                         zipf_frequency=rank.get('zipf_frequency'),
                         temporal_max_z=rank.get('temporal_max_z'),
                         jev_label=rec.get('jev_label'),
                         morphology_json=morphology,
                         wiki_url=rec.get('wiki_url'), wiki_summary=rec.get('wiki_summary')))
    fields = ['collection_id', 'spike_date', 'term', 'static_rank', 'temporal_rank',
              'static_occurrences', 'zipf_frequency', 'temporal_max_z',
              'jev_label', 'morphology_json', 'wiki_url', 'wiki_summary']
    # only the spike index contains records from multiple spikes
    spikes = []
    if spikes_file.exists():
        with spikes_file.open(encoding='utf-8', newline='') as source:
            for row in csv.DictReader(source):
                if row['spike_date'] != date:
                    spikes.append(row)
    spikes.append(spike)
    tables = [(folder / date / 'rankings.csv', rows, fields, ['collection_id', 'spike_date', 'term']),
              (folder / 'spikes.csv', spikes, list(spike), ['collection_id', 'spike_date'])]
    write_tables(root, tables, collection_id)
    print(f'(storage) {sub} {date}: {len(rows)} ranked terms, {len(enriched)} enriched')


def sampled_count(sub, collection_id, start_date, end_date, root='data/arcticShift'):
    with (collection_folder(sub, collection_id, root) / 'daily.csv').open(encoding='utf-8', newline='') as source:
        count = 0
        for row in csv.DictReader(source):
            if row['collection_id'] == collection_id and start_date <= row['date'] <= end_date:
                count += int(row['sampled_comments'])
        return count


def load_spikes(sub, collection_id, root='data/arcticShift'):
    root = Path(root)
    recover_pending(root)
    path = collection_folder(sub, collection_id, root) / 'spikes.csv'
    if not path.exists():
        return {}
    with path.open(encoding='utf-8', newline='') as source:
        rows = {}
        for row in csv.DictReader(source):
            if row['collection_id'] == collection_id:
                rows[row['spike_date']] = row
    return rows


def load_collections(sub=None, root='data/arcticShift'):
    root = Path(root)
    recover_pending(root)
    rows = []
    ordered = []
    for path in root.glob('*/*/results/collection.csv'):
        with path.open(encoding='utf-8', newline='') as source:
            for row in csv.DictReader(source):
                if sub is None or row['subreddit'] == sub:
                    ordered.append([row['start_date'], row['collection_id'], row])
    ordered.sort()
    for item in ordered:
        rows.append(item[2])
    return rows
