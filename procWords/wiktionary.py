# wiktionary lookups (definition + etymology) & wikipedia summaries

import csv
import json
from pathlib import Path

import html
import os
import re
import time
from urllib.parse import quote
import requests

CACHE = Path("data/wiktionary.csv")
FIELDS = ["term", "definition", "etymology", "acronym_senses"]


def read_cache():
    if not CACHE.exists():
        return {}
    with CACHE.open(encoding="utf-8", newline="") as f:
        rows = {}
        for row in csv.DictReader(f):
            rows[row["term"]] = row
        return rows


def update_cache(term, definition="", etymology="", acronym_senses=""):
    rows = read_cache()
    if term not in rows:
        rows[term] = {"term": term, "definition": "", "etymology": "", "acronym_senses": ""}
    row = rows[term]
    if definition:
        row["definition"] = definition
    if etymology:
        row["etymology"] = etymology
    if acronym_senses:
        row["acronym_senses"] = acronym_senses
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    partial = CACHE.with_suffix(".partial")
    with partial.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDS)
        writer.writeheader()
        for key in sorted(rows):
            writer.writerow(rows[key])
    partial.replace(CACHE)

USER_AGENT = os.environ.get("ROOTED_UA", "Rooted/1.0 (keelyfowler112098@gmail.com)")
SESSION = requests.Session()
SESSION.headers.update({"User-Agent": USER_AGENT})
PAUSE = 0.3

DEF_URL = "https://en.wiktionary.org/api/rest_v1/page/definition/{}"
ETYM_URL = "https://en.wiktionary.org/w/api.php"
SUMMARY_URL = "https://en.wikipedia.org/api/rest_v1/page/summary/{}"

STYLE_RE = re.compile(r"<style[^>]*>.*?</style>", re.DOTALL | re.IGNORECASE)
TAG_RE = re.compile(r"<[^>]+>")
ISO_RE = re.compile(r"\bISO\s+\d+", re.IGNORECASE)
ACRONYM_RE = re.compile(r"^(?:initialism|acronym|abbreviation)\s+of\s+([^.,;:(]+)", re.IGNORECASE)
STOP_WORDS = {"of", "the", "and", "for", "in", "to", "a", "an", "by", "on", "or", "with", "as", "at"}


def get_page(url, params=None):
    response = SESSION.get(url, params=params, timeout=10)
    time.sleep(PAUSE)
    if response.status_code == 429:
        print(f"(wiki) rate limited (429): {url}")
    return response


def clean_html(text):
    text = STYLE_RE.sub("", text)
    text = TAG_RE.sub("", text)
    text = html.unescape(text)
    return " ".join(text.split())


def fetch_senses(term):
    # grab all english senses from wiktionary, skipping iso codes
    try:
        response = get_page(DEF_URL.format(quote(term)))
        if response.status_code != 200:
            return []
        data = response.json()
    except (requests.RequestException, ValueError) as err:
        print(f"(wiki) definition lookup failed for {term}: {err}")
        return []

    senses = []
    for entry in data.get("en", []):
        for d in entry.get("definitions", []):
            sense = clean_html(d.get("definition", ""))[:240]
            if sense and not ISO_RE.search(sense) and sense not in senses:
                senses.append(sense)
    return senses


def get_acronym_senses(term):
    # pull caps + lowercase senses so jev can pick the one that fits the sub
    term = term.strip().lower()
    if not term:
        return []
    cached = read_cache().get(term, {})
    try:
        senses = json.loads(cached.get("acronym_senses") or "[]")
        if isinstance(senses, list) and senses:
            valid = True
            for sense in senses:
                if not isinstance(sense, str) or not sense:
                    valid = False
                    break
            if valid:
                return senses
    except ValueError:
        pass
    senses = fetch_senses(term.upper())
    for s in fetch_senses(term.lower()):
        if s not in senses:
            senses.append(s)
    senses = senses[:6]
    if senses:
        update_cache(term, acronym_senses=json.dumps(senses, ensure_ascii=False))
    return senses


def fetch_etymology(term):
    params = {
        "action": "query",
        "prop": "extracts",
        "explaintext": 1,
        "titles": term,
        "format": "json",
    }
    try:
        response = get_page(ETYM_URL, params=params)
        if response.status_code != 200:
            return ""
        pages = response.json().get("query", {}).get("pages", {})
    except (requests.RequestException, ValueError) as err:
        print(f"(wiki) etymology lookup failed for {term}: {err}")
        return ""

    for page in pages.values():
        match = re.search(r"===+\s*Etymology[^=]*===+\s*\n+([^\n]+)", page.get("extract", ""))
        if match:
            return match.group(1).strip()[:280]
    return ""


def lookup(term):
    word = term.strip().lower()
    if not word:
        return {"definition": "", "etymology": ""}

    cached = read_cache().get(word)
    if cached and not ISO_RE.search(cached["definition"]):
        if cached["definition"] or cached["etymology"]:
            return {"definition": cached["definition"], "etymology": cached["etymology"]}

    senses = fetch_senses(word)
    definition = ""
    if senses:
        definition = senses[0]
    etymology = fetch_etymology(word)

    if definition or etymology:
        update_cache(word, definition=definition, etymology=etymology)
    return {"definition": definition, "etymology": etymology}


def extract_acronym_words(definition):
    # pull words out of "Initialism of case fatality rate." -> case, fatality, rate
    match = ACRONYM_RE.match(definition.strip())
    if not match:
        return []
    words = []
    for part in re.split(r"[\s\-/]+", match.group(1).strip()):
        word = re.sub(r"[^a-zA-Z]", "", part).lower()
        if len(word) >= 3 and word not in STOP_WORDS:
            words.append(word)
    return words[:4]


def fetch_wiki_summary(term):
    titles = [term.capitalize()]
    if 2 <= len(term) <= 4 and term.isalnum():
        titles = [term.upper(), term.capitalize()]

    for title in titles:
        try:
            response = get_page(SUMMARY_URL.format(quote(title)))
            if response.status_code != 200:
                continue
            data = response.json()
        except (requests.RequestException, ValueError) as err:
            print(f"(wiki) summary lookup failed for {term}: {err}")
            continue

        if data.get("type") == "disambiguation":
            continue

        url = None
        if "content_urls" in data and "desktop" in data["content_urls"]:
            url = data["content_urls"]["desktop"].get("page")

        text = (data.get("extract") or "").strip()
        sentences = re.split(r"(?<=[.!?])\s+", text)
        summary = " ".join(sentences[:2])[:320]
        return url, summary

    return None, ""