# r/ooted

A tool for identifying and explaining potentially unfamiliar subreddit vocabulary. Terms are ranked based on frequency, rarity and changes in usage around spikes in community activity, with word breakdowns (morphology/etymology) and definitions.

Developed as part of my undergraduate research at the University of Rhode Island (Fall 2026).


## Demo

[Interactive r/ooted viewer](https://rooted-viewer-production.up.railway.app/) for exploring previously collected subreddit data, comparing rankings and viewing word breakdowns, definitions & changes in term usage over time. Data collection & analysis run locally, the Railway hosted viewer is read-only.

Requests for additional subreddits/months can be made through GitHub Issues.

## Setup

Developed & tested on Apple Silicon (Python 3.12, MLX). Git also required for install.

**1. Environment**

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
mkdir -p data
```

**2. Resources**

Download the following files, rename them accordingly & place in `data/`.

| Resource | Original filename | Local filename |
|---|---|---|
| [MorphyNet](https://github.com/kbatsuren/MorphyNet) | `eng.derivational.v1.tsv` | `morphyDeriv.tsv` |
| MorphyNet | `eng.inflectional.v1.tsv` | `morphyInflect.tsv` |
| [SPECIALIST Lexicon](https://lhncbc.nlm.nih.gov/LSG/Projects/lexicon/current/web/release/index.html) | `DM.DB` | `specialistDeriv.txt` |
| SPECIALIST Lexicon | `inflVars.data` | `specialistInflect.txt` |
| [MorphoLex](https://github.com/hugomailhot/MorphoLex-en) | `MorphoLEX_en.xlsx` | `morphoLex.xlsx` |
| [RedditTaxonomy](https://github.com/liamhebert/RedditTaxonomy) | `subreddit_taxonomy.csv` | `taxonomy.csv` |

Both SPECIALIST files can be found in `LEX.tgz`

Other resources:

- [SemIf](https://github.com/TheoLeeCJ/SemIf-OpenJev) (installed through `requirements.txt`)
- [Qwen3.5-4B](https://huggingface.co/Qwen/Qwen3.5-4B) (4-bit MLX)
- [Arctic Shift](https://github.com/ArthurHeitmann/arctic_shift) for Reddit data
- [Wiktionary](https://en.wiktionary.org/) for lexical information (cached locally)

For subreddits without a category in the taxonomy, the subreddit name alone is used as context.

**3. Run an analysis**

From the root of the repo:

```bash
python main.py covid19 2020-03
```

Arguments: subreddit, month (`YYYY-MM`)

If interrupted, rerun the same command to pick up where it left off. Completed analyses are skipped.

If using Arctic Shift bulk downloads, place the decompressed `posts.jsonl` and `comments.jsonl` files in `data/arcticShift/<subreddit>/bulk/`. Both archives must cover the requested month.

## Results

CSVs are saved in `data/arcticShift/` by subreddit, month and spike. Both rankings (static and temporal) are saved, with the top 30 terms from each pooled for classification, deconstruction, and definition.

Example commands:

```bash
python main.py covid19 2020-03
python main.py cybersecurity 2024-07
python main.py geopolitics 2026-07
```

*To regenerate an analysis from scratch, use a fresh clone w/ required resources*

## Limitations

Differences in sampling, archive coverage and lexical resource versions may affect reproducibility. Classification, acronym expansion and word breakdowns may be inaccurate.

Data acquisition depends on the availability of Arctic Shift, which may be affected by [changes to Reddit API access](https://developers.reddit.com/app-registration).

## License

See [LICENSE.md](LICENSE.md)