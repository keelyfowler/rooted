# r/ooted

identifying & explaining potentially unfamiliar subreddit vocabulary. ranks terms by frequency, rarity & changes in usage around spikes in community activity. includes word breakdowns (morphology/etymology) & definitions.

*developed as part of my undergraduate research at the university of rhode island (fall 2026)*

### [part a: live webpage demo (no new builds/arctic shift api calls)](#part-a-live-webpage-demo)
- [a.1 learn & build modes](#a1-learn--build-modes)
- [a.2 preloaded datasets](#a2-preloaded-datasets-view)
  - r/astronomy (april 2024)
  - r/covid19 (march 2020)
  - r/cybersecurity (july 2024)
  - r/geopolitics (july 2026)

### [part b: local setup & execution (api or bulk downloaded data)](#part-b-local-setup--execution)
- [b.1 clone repo](#b1-clone-repo)
- [b.2 install dependencies & ext. resources](#b2-install-dependencies--ext-resources)
- [b.3 run an analysis](#b3-run-an-analysis)
- [b.4 resuming & restarting](#b4-resuming--restarting)

### [part c: results & reproducibility](#part-c-results--reproducibility)
- [c.1 output files](#c1-output-files)
- [c.2 limitations](#c2-limitations)
- [c.3 ext. resources & attribution](#c3-ext-resources--attribution)

---

## part a: live webpage demo

[interactive r/ooted viewer (read only, hosted on railway)](https://rooted-viewer-production.up.railway.app/)

- explore previously generated results without local installation
- new local analyses (part b) are saved locally & do not update the hosted viewer

### a.1 learn & build modes

- static rank: ranks potentially unfamiliar terms by total occurrences w/in an analysis window
- temporal rank: ranks terms by spikes in normalized usage w/in that same window

*shared between learn & build mode:*
- choose a subreddit, month & activity spike under **select saved month**
- select a term to view its morphology/etymology tree
- expand nodes & hover over word parts for definitions & origins

- **learn mode**
    - filter by classification (`jargon`, `entity`, `common`)
    - default: temporal rank of "bursty" terms; can toggle to static rank
- **build mode**
    - search subreddits & browse by topic (categorical selection demo: select subreddit --> autofill search bar)
    - compare static & temporal rankings side by side
    - click a term to graph usage over time
        - comment frequency: # of comments containing the term
        - normalized frequency: # of occurrences per 10k tokens

    *note: ui build & rerun functionality currently disabled due to reddit api restrictions ([techcrunch: reddit is killing rss feeds and ending public api access because of ai bots](https://techcrunch.com/2026/09/30/reddit-is-killing-rss-feeds-ending-public-api-access-because-of-ai-bots/))*

### a.2 preloaded datasets (view)

*preloaded datasets are available on the hosted viewer & as csv files in `data/results/`; raw data for local analysis is acquired separately ([b.3](#b3-run-an-analysis))*

| subreddit | month | activity spikes |
|---|---|---|
| r/astronomy | april 2024 | april 8 |
| r/covid19 | march 2020 | march 10, 25 |
| r/cybersecurity | july 2024 | july 8, 19 |
| r/geopolitics | july 2026 | july 8 |

*request additional subreddits/months through [github issues](https://github.com/keelyfowler/rooted/issues)*

---

## part b: local setup & execution

developed & tested on apple silicon (macos, python 3.12, mlx) ~ other machines untested

git & internet connection required

the cli processes one subreddit/month per run:
1. collect posts & sample comments
2. identify spikes in post activity
3. rank candidate terms within each spike's analysis window
4. classify & explain the top-ranked terms
5. save results locally

### b.1 clone repo

```bash
git clone https://github.com/keelyfowler/rooted.git
cd rooted
```

### b.2 install dependencies & ext. resources

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
mkdir -p data
```

external data files required for word breakdowns & subreddit context:

- download, rename & place all six files directly in `data/`
- for specialist, extract both files from `LEX.tgz`

| resource | original filename | local filename |
|---|---|---|
| [morphynet](https://github.com/kbatsuren/MorphyNet/tree/main/eng) | `eng.derivational.v1.tsv` | `morphyDeriv.tsv` |
| morphynet | `eng.inflectional.v1.tsv` | `morphyInflect.tsv` |
| [specialist lexicon](https://lhncbc.nlm.nih.gov/LSG/Projects/lexicon/current/web/release/index.html) | `DM.DB` | `specialistDeriv.txt` |
| specialist lexicon | `inflVars.data` | `specialistInflect.txt` |
| [morpholex](https://github.com/hugomailhot/MorphoLex-en) | `MorphoLEX_en.xlsx` | `morphoLex.xlsx` |
| [reddittaxonomy](https://github.com/liamhebert/RedditTaxonomy) | `subreddit_taxonomy.csv` | `taxonomy.csv` |

**verify installation**

```bash
python -m pip check
python main.py --help
semif-score --help
```

*qwen3.5-4b model files are downloaded automatically the first time the model is needed for classification or acronym expansion*

### b.3 run an analysis

from repo root with virtual environment active:

`python main.py <subreddit> <yyyy-mm>`

```bash
python main.py astronomy 2024-04
```

r/ooted selects the data source automatically:

- previous run for the same subreddit/month: reuse saved data & resume unfinished work (see [b.4](#b4-resuming--restarting))
- complete local bulk archives: collect from local files (no arctic shift api calls)
- missing bulk files or incomplete daily coverage: collect posts & comments through the arctic shift api

**bulk downloads (optional)**

use local bulk archives to avoid collecting posts & comments through the api.

- download subreddit posts & comments by date range via [arctic shift](https://arctic-shift.photon-reddit.com/download-tool)
    - archives can span multiple months; r/ooted processes the requested month
    - decompress if needed
    - save as `posts.jsonl` and `comments.jsonl` in `data/arcticShift/<subreddit>/bulk/` before running
    - both files must contain records for every day of the requested month (utc)

**api collection**

automatic collection through the [arctic shift api](https://github.com/ArthurHeitmann/arctic_shift) if local bulk archives are unavailable or lack daily coverage.

- collection time varies w/ subreddit activity
- requests subject to timeouts / rate limits
- [changes to reddit api access](https://developers.reddit.com/app-registration) could affect arctic shift availability

### b.4 resuming & restarting

rerun same command for the subreddit/month (reactivate .venv if needed)

- incomplete collection: resumes using original data source (bulk or api)
    - reuses saved api posts & completed days of comment collection
- completed collection: reuses saved monthly data (no additional arctic shift api calls)
- incomplete analysis: reprocesses unfinished spikes
- completed analysis: skips all completed spikes

keep original bulk files & generated data/checkpoints when resuming

to start over, use a fresh clone w/ required resources

---

## part c: results & reproducibility

### c.1 output files

- previously generated results for the four datasets in [a.2](#a2-preloaded-datasets-view) are included in `data/results/`
- original posts, comments & their record-level metadata are excluded from redistribution
- new local analyses are saved separately in `data/arcticShift/<subreddit>/<yyyy-mm>/results/`
- one results folder per subreddit/month, w/ a subfolder for each analyzed activity spike

files generated by local analysis:
| file | contents |
|---|---|
| `collection.csv` | collection dates & settings |
| `posts.csv` | post ids, timestamps & comment counts |
| `comments.csv` | comment, post & parent ids, timestamps & exclusion details |
| `daily.csv` | activity, comment & token counts by day |
| `terms.csv` | daily term occurrences & comment frequency |
| `spikes.csv` | activity spikes, analysis windows & enrichment status |
| `<spike_date>/rankings.csv` | static & temporal rankings, classifications, word breakdowns & definitions |

- analysis window: 7 days before through 3 days after each activity spike
- `rankings.csv` contains all ranked candidates
    - only the top 30 terms from each ranking (per spike) get processed through classification, deconstruction & definition
    - terms appearing in both top 30 lists are processed once

a completed run reports `Remaining: 0`. months without eligible spikes won't generate rankings (analysis windows must fit within the requested month)

### c.2 limitations

- tested model runs on apple silicon (4-bit mlx); other hardware requires a compatible backend (untested)
    - parts of system affected: classification & acronym expansion
- comment sampling capped at 1,500/day
    - bulk: archive order
    - api: chronological order
- complete live api month unverified
- reproducibility dependent on sampling, archive coverage & lexical resource versions
- potential inaccuracies in classification, acronym expansion & word breakdowns
- uncategorized subreddits (`taxonomy.csv`): only the subreddit name is used as context

### c.3 ext. resources & attribution

- [arctic shift](https://github.com/ArthurHeitmann/arctic_shift) for reddit data acquisition
- [semif](https://github.com/TheoLeeCJ/SemIf-OpenJev) for classification & acronym expansion
- [qwen3.5-4b](https://huggingface.co/Qwen/Qwen3.5-4B) (model used by semif)
- [wordfreq](https://pypi.org/project/wordfreq/) for rarity filtering
- [wiktionary](https://en.wiktionary.org/) for definitions & etymology (locally cached)
- [wikipedia](https://en.wikipedia.org/) for entity information

[license](LICENSE.md)