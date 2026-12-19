import csv
import json
import os
import subprocess
import tempfile
from pathlib import Path

from procWords import wiktionary

MODEL = os.environ.get("ROOTED_MODEL", "Qwen/Qwen3.5-4B")
REVISION = os.environ.get("ROOTED_REVISION", "851bf6e806efd8d0a36b00ddf55e13ccb7b8cd0a")

TAX_FILES = [Path("data/taxonomy.csv")]

OPTIONS = [
    {"id": "jargon", "description": "technical, scientific, or field-specific concept"},
    {"id": "entity", "description": "specific organization, product, person, or place tied to the topic"},
    {"id": "common", "description": "everyday word, Reddit/platform word (e.g. subreddit, upvote), celebrity, or forum noise"},
]


def subreddit_context(subreddit):
    # direct lookup -> full category path
    sub = subreddit.strip().lower().removeprefix("r/")
    context = f"r/{sub}"
    for src in TAX_FILES:
        if not src.exists():
            raise FileNotFoundError(f"Missing taxonomy file: {src}")
        paths = []
        with src.open(encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                cleanRow = {}
                for key, value in row.items():
                    if key is not None:
                        cleanRow[key.strip().lower()] = value
                row = cleanRow
                if (row.get("subreddit") or "").strip().lower() != sub:
                    continue
                path = []
                for key in ("primary", "secondary", "tertiary", "quadternary", "category"):
                    value = (row.get(key) or "").strip()
                    if value.lower() not in ("", "na", "none"):
                        path.append(value)
                if path:
                    category = " > ".join(path)
                    if category not in paths:
                        paths.append(category)
        if paths:
            return context + " (" + "; ".join(paths) + ")"
    print(f"(jev) No taxonomy category for {context}. Using subreddit name only.")
    return context


def best_option(row, fallback="common"):
    options = row.get("option_ids") or []
    probs = row.get("probabilities") or []
    if not options or len(options) != len(probs):
        return fallback

    best_id = options[0]
    best_prob = probs[0]
    for i in range(1, len(options)):
        if probs[i] > best_prob:
            best_prob = probs[i]
            best_id = options[i]
    return str(best_id)


def run_semif(rows):
    if not rows:
        return {}
    with tempfile.TemporaryDirectory() as tmp:
        in_path = Path(tmp) / "semif_in.jsonl"
        out_path = Path(tmp) / "semif_out.jsonl"

        with open(in_path, "w", encoding="utf-8") as f:
            for row in rows:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")

        cmd = [
            "semif-score",
            "--mode", "direct",
            "--backend", "mlx",
            "--mlx-bits", "4",
            "--model", MODEL,
            "--revision", REVISION,
            "--input", str(in_path),
            "--output", str(out_path),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True)
        if res.returncode != 0 or not out_path.exists():
            err = res.stderr.strip() or res.stdout.strip()
            raise RuntimeError("semif-score failed: " + err)

        out = {}
        with open(out_path, "r", encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    row = json.loads(line)
                    out[row["id"]] = row

        missing = [row["id"] for row in rows if row["id"] not in out]
        if missing:
            raise RuntimeError(f"semif-score missing results: {missing}")

        return out


def classify_terms(terms, context, spike_date, expansions=None):
    if not terms:
        return {}

    print(f"(jev) scoring {len(terms)} terms w/ semif-score (4-bit mlx)...")
    expansions = expansions or {}

    rows = []
    for term in terms:
        rows.append({
            "id": term,
            "state": {
                "context": context,
                "spike_date": spike_date,
                "term": term,
                "expansion": expansions.get(term, ""),
            },
            "question": "Classify this spiking term as jargon, entity, or common.",
            "options": OPTIONS,
        })

    scored = run_semif(rows)
    final = {}
    counts = {"jargon": 0, "entity": 0, "common": 0}
    for term in terms:
        lbl = best_option(scored.get(term, {}), "common").lower()
        if lbl not in counts:
            lbl = "common"
        final[term] = lbl
        counts[lbl] += 1

    print(f"(jev) done: {counts}")
    return final


def expand_acronyms(acronyms, context, spike_date):
    # subreddit context -> pick matching wiktionary expansion
    if not acronyms:
        return {}

    sense_map = {}
    for term in acronyms:
        senses = wiktionary.get_acronym_senses(term)
        if senses:
            sense_map[term] = senses

    if not sense_map:
        return {}


    rows = []
    for t, senses in sense_map.items():
        opts = []
        i = 0
        for sense in senses:
            opts.append({"id": str(i), "description": sense})
            i += 1
        opts.append({"id": "none", "description": "none of these match the domain or subreddit context"})
        rows.append({
            "id": t,
            "state": {
                "context": context,
                "spike_date": spike_date,
                "term": t,
            },
            "question": "Which definition matches this acronym in this domain and subreddit?",
            "options": opts,
        })

    print(f"(jev) disambiguating {len(rows)} acronyms w/ subreddit context...")
    scored = run_semif(rows)
    picked = {}
    for t, senses in sense_map.items():
        choice = best_option(scored.get(t, {}), "none")
        if choice != "none" and choice.isdigit() and int(choice) < len(senses):
            picked[t] = senses[int(choice)]
    return picked
