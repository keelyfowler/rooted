# breaks any term into a tree of word parts down to morphemes & historical roots

import csv
import re
import pandas as pd
from wordfreq import zipf_frequency

from procWords import wiktionary

DERIVATION_FILE = "data/morphyDeriv.tsv"
INFLECTION_FILE = "data/morphyInflect.tsv"
SPECIALIST_DERIVATIONS = "data/specialistDeriv.txt"
SPECIALIST_INFLECTIONS = "data/specialistInflect.txt"
MORPHOLEX_FILE = "data/morphoLex.xlsx"

FAMILIAR_ZIPF = 4.0
MAX_DEPTH = 4

PRIMARY_LANGS = [
    "ancient greek", "koine greek", "byzantine greek", "greek",
    "classical latin", "late latin", "medieval latin", "new latin", "vulgar latin", "latin",
]
FALLBACK_LANGS = ["old french", "middle english", "old english", "proto-germanic"]

PRIMARY_ORIGIN_RE = re.compile(
    r"(?:from|via)\s+(" + "|".join(PRIMARY_LANGS) + r")\s+([^\s,;:.()]+)(?:\s*\(([^)]+)\))?",
    re.IGNORECASE,
)
FALLBACK_ORIGIN_RE = re.compile(
    r"(?:from|via)\s+(" + "|".join(FALLBACK_LANGS) + r")\s+([^\s,;:.()]+)(?:\s*\(([^)]+)\))?",
    re.IGNORECASE,
)

# load word lists once when pipeline starts
parents = {}

with open(DERIVATION_FILE, encoding="utf-8") as file:
    for row in csv.reader(file, delimiter="\t"):
        derived = row[1].lower()
        if derived not in parents:
            parents[derived] = (row[0].lower(), row[4], row[5])

with open(INFLECTION_FILE, encoding="utf-8") as file:
    for row in csv.reader(file, delimiter="\t"):
        derived = row[1].lower()
        if derived not in parents:
            parents[derived] = (row[0].lower(), "", "inflection")

with open(SPECIALIST_DERIVATIONS, encoding="utf-8") as file:
    for line in file:
        cols = line.rstrip("\n").split("|")
        derived = cols[0].lower()
        base = cols[3].lower()
        if len(base) < len(derived) and derived not in parents:
            parents[derived] = (base, cols[8], cols[7])

with open(SPECIALIST_INFLECTIONS, encoding="utf-8") as file:
    for line in file:
        cols = line.rstrip("\n").split("|")
        derived = cols[0].lower()
        base = cols[4].lower()
        if derived != base and derived not in parents:
            parents[derived] = (base, "", "inflection")

# morpholex words: used for compounds + fallback {prefix}(root)>suffix> morpheme splits
known_words = set()
morpholex_parts = {}
sheets = pd.read_excel(MORPHOLEX_FILE, sheet_name=None, engine="calamine")
for sheet in sheets.values():
    if "Word" in sheet.columns and "MorphoLexSegm" in sheet.columns:
        words = sheet["Word"].tolist()
        segments = sheet["MorphoLexSegm"].tolist()
        for i in range(len(words)):
            word = words[i]
            seg = segments[i]
            w = str(word).strip().lower()
            if not w or w == "nan":
                continue
            known_words.add(w)
            parts = []
            for tok in re.findall(r"\{([a-z]+)\}|\(([a-z]+)\)|>([a-z]+)>", str(seg).lower()):
                if tok[0]:
                    parts.append((tok[0] + "-", "prefix"))
                elif tok[1]:
                    parts.append((tok[1], "base"))
                elif tok[2]:
                    parts.append(("-" + tok[2], "suffix"))
            if len(parts) >= 2 and w not in morpholex_parts:
                morpholex_parts[w] = parts


def split_compound(word):
    for i in range(3, len(word) - 2):
        left, right = word[:i], word[i:]
        if left in known_words and right in known_words:
            return left, right
    return None


def affix_label(affix, kind):
    affix = affix.strip().strip("-")
    if not affix:
        return ""
    if "prefix" in kind.lower():
        return affix + "-"
    if "suffix" in kind.lower():
        return "-" + affix
    return affix


def find_root(etymology, word):
    for regex in (PRIMARY_ORIGIN_RE, FALLBACK_ORIGIN_RE):
        for match in regex.finditer(etymology):
            root = match.group(2).strip(" \"'“”")
            if root.lower() == word.lower():
                continue

            inside = match.group(3) or ""
            meaning = re.search(r'["“]([^"”]+)["”]', inside)
            first_char = inside.strip()[:1]
            if "," in inside and first_char != "“" and first_char != '"':
                root = inside.split(",")[0].strip()

            definition = inside.strip()
            if meaning:
                definition = meaning.group(1)
            return {
                "text": root,
                "kind": "root",
                "lang": match.group(1).lower(),
                "definition": definition,
                "children": [],
            }
    return None


def make_affix_node(affix, kind):
    info = wiktionary.lookup(affix)
    node = {
        "text": affix,
        "kind": kind,
        "zipf": None,
        "definition": info["definition"],
        "etymology": info["etymology"],
        "children": [],
    }
    root = find_root(info["etymology"], affix)
    if root:
        node["children"].append(root)
    return node


def build_node(word, kind, depth, seen, is_acronym=False, acronym_def=""):
    word = word.lower()
    zipf = round(zipf_frequency(word, "en"), 2)
    node = {"text": word, "kind": kind, "zipf": zipf, "definition": "", "etymology": "", "children": []}

    if depth > 0 and zipf >= FAMILIAR_ZIPF:
        node["familiar"] = True

    if depth == 0 and is_acronym:
        # use jev's context-picked sense instead of guessing wiktionary's #1 sense
        node["definition"] = acronym_def or "acronym (no matching wiktionary sense)"
        nextSeen = set(seen)
        nextSeen.add(word)
        for part in wiktionary.extract_acronym_words(acronym_def):
            if part not in seen:
                node["children"].append(build_node(part, "expansion", depth + 1, nextSeen))
        return node

    info = wiktionary.lookup(word)
    node["definition"] = info["definition"]
    node["etymology"] = info["etymology"]

    if depth >= MAX_DEPTH or len(word) <= 3:
        return node
    for ch in word:
        if ch.isdigit():
            return node

    seen = set(seen)
    seen.add(word)

    # morphynet / specialist parent: affix + base word
    if word in parents:
        base, affix, affix_kind = parents[word]
        if base not in seen:
            affix = affix_label(affix, affix_kind)
            is_suffix = "suffix" in affix_kind.lower()
            if affix and not is_suffix:
                node["children"].append(make_affix_node(affix, affix_kind))
            node["children"].append(build_node(base, "base", depth + 1, seen))
            if affix and is_suffix:
                node["children"].append(make_affix_node(affix, affix_kind))
            return node

    # compound: two known words stuck together
    halves = split_compound(word)
    if halves:
        left, right = halves
        if left not in seen and right not in seen:
            node["children"].append(build_node(left, "compound", depth + 1, seen))
            node["children"].append(build_node(right, "compound", depth + 1, seen))
            return node

    # morpholex morpheme breakdown for common words
    if word in morpholex_parts:
        for part_text, part_kind in morpholex_parts[word]:
            if part_kind in ("prefix", "suffix"):
                node["children"].append(make_affix_node(part_text, part_kind))
            elif part_text not in seen:
                node["children"].append(build_node(part_text, "base", depth + 1, seen))
        if node["children"]:
            return node

    # historical root from etymology
    root = find_root(info["etymology"], word)
    if root:
        node["children"].append(root)
    return node


def analyze_term(word, is_acronym=False, acronym_def=""):
    return build_node(word, "word", 0, set(), is_acronym=is_acronym, acronym_def=acronym_def)
