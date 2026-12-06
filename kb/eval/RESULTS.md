# Lookup quality: results

Measured with `python3 kb/eval/run_eval.py` on `kb/eval/lookup_eval.jsonl` (700 rows, index built from 2740 entries).
Numbers are percentages. "Before" is the lookup as it was (6-column index, coverage 0.6 and margin 0.15);
"after" is the tuned lookup described below.

## Targets

| Target | Before (all) | After (all) | Status |
|---|---|---|---|
| top-3, English >= 90 | 78.5 | 79.0 | not met |
| top-3, German >= 75 | 36.7 | 40.0 | not met |
| top-3, Italian >= 75 | 36.7 | 36.7 | not met |
| false-prepared on off-topic = 0 | 0 | 0 | met |
| prepared precision >= 95 | 85.9 | 95.6 (dev 96.6, test 94.4) | met on all rows, 0.6 short on the test split |

## Whole evaluation set, by language

| lang | rows (on / off topic) | top-1 before -> after | top-3 before -> after | prepared precision before -> after | prepared recall before -> after | false-prepared |
|---|---|---|---|---|---|---|
| en | 630 (600 / 30) | 59.5 -> 58.2 | 78.5 -> 79.0 | 85.9 -> 95.6 | 11.2 -> 18.0 | 0 -> 0 |
| de | 35 (30 / 5) | 23.3 -> 26.7 | 36.7 -> 40.0 | none -> none | 0 -> 0 | 0 -> 0 |
| it | 35 (30 / 5) | 16.7 -> 20.0 | 36.7 -> 36.7 | none -> none | 0 -> 0 | 0 -> 0 |
| all | 700 (660 / 40) | 55.9 -> 55.0 | 74.7 -> 75.3 | 85.9 -> 95.6 | 10.2 -> 16.5 | 0 -> 0 |

Prepared recall and precision are over the on-topic rows; false-prepared is over the off-topic rows. German and Italian
never reach `prepared` after tuning (see below), so their precision is undefined.

## Dev and test splits

The split is by entry id (hash), so both paraphrases of an entry land in the same split. `dev` (361 rows) was used
while tuning; `test` (339 rows) was held out in the sense that no threshold was chosen on it. Both splits were
read for misses during the work, so `test` is an honest check on the thresholds but not a blind final exam.

| split | lang | top-1 before -> after | top-3 before -> after | prepared precision before -> after | prepared recall before -> after |
|---|---|---|---|---|---|
| dev | en | 58.3 -> 57.3 | 78.3 -> 79.3 | 85.7 -> 96.6 | 9.6 -> 18.2 |
| dev | de | 20.0 -> 26.7 | 26.7 -> 26.7 | none | 0 |
| dev | it | 13.3 -> 20.0 | 33.3 -> 33.3 | none -> 100 (1 prepared) | 0 -> 6.7 |
| test | en | 60.8 -> 59.1 | 78.7 -> 78.7 | 86.0 -> 94.4 | 12.9 -> 17.8 |
| test | de | 26.7 -> 26.7 | 46.7 -> 53.3 | none | 0 |
| test | it | 20.0 -> 20.0 | 40.0 -> 40.0 | none | 0 |

The English precision gain is the threshold change (below). The top-3 numbers did not move much; the retrieval
ceiling is discussed below.

## What the eval set is

- 300 entries sampled across all 18 topics, stratified by topic size with a minimum of 5 per topic and a seeded draw
  (`random.Random(20261026)`). That includes 36 networking entries (the `nr*` and `ns*` series and the net-research
  batches).
- Two English paraphrases per entry (600 rows). They are the model's own rewordings, not transcripts of real
  interviews. They are deliberately spoken and often long ("So, tell me about ...") and avoid the entry's aliases
  verbatim (checked: no alias longer than 12 characters appears in a paraphrase).
- 30 German and 30 Italian paraphrases of entries (technical terms kept in English).
- 40 off-topic questions (30 English, 5 German, 5 Italian) about cooking, sport, travel and history.

Caveat: the paraphrases are harder than most real spoken questions in one way (they share little vocabulary with the
entry) and easier in another (they are written as clean sentences). Treat the absolute numbers as a conservative
floor for lexical matching on this corpus, not as a forecast for live interviews.

## What changed in kb/query.py and kb/build_index.py

1. Filler words added to the stop list ("so", "tell", "walk through", "wondering", "deal", "happens" and similar).
   The question-side tokens drop them and the entry side drops them too.
2. Light suffix stemmer (`stem`) used for the coverage check on both sides, so "replicas" matches "replica" and
   "tests" matches "test". (A further rule dropping a trailing "e" was a wash on both splits and was left out.)
3. Spoken DevOps synonyms (`SYNONYMS`): a question word also matches listed entry terms. Kept deliberately generic
   (k8s, cost/spend, replica/standby, alert/alertmanager, and similar). A question word matches an entry when it or any
   of its synonyms appears in the entry.
4. German and Italian glossary (`GLOSSARY`): common IT nouns mapped to their English technical terms, about 40 words
   per language. Applied only when `language` is `de` or `it`.
5. FTS5 receives the unstemmed, glossary-mapped terms (porter does the stemming on the index side). Sending
   stemmed terms broke "containercreating" (it stemmed to "containercreat", which did not match the index) and
   the existing German test case; this was caught by replaying `tests/unit/test_kbindex.py`.
6. The index also covers `approach`, `detail` and `followups` (weights 1.0, 0.5, 0.5). Ablation: all three at 0 gives
   dev top-3 78.3 and test 78.7; 0.5/0.25/0.25 gives 80.3 and 78.3; the chosen 1.0/0.5/0.5 gives 79.3 and 78.7. These
   differences are three or four rows, so the expansion is kept for the vocabulary it adds, not for the numbers.
7. Thresholds: English coverage 0.6 and margin 0.15 before; now coverage 0.5 and margin 0.25 (both languages, see
   below). The margin is the change that matters: the coverage gate alone could not reach 95% precision without
   losing most of the prepared answers.
8. `Bank.candidates(text, k, language)` and `Bank.lookup(text, k, min_coverage, min_margin, language)` take an
   optional `language`. The default is `en`, so existing callers keep working. `KnowledgeBase` in
   `secondchair/answer/kbindex.py` is unchanged and still returns a live answer for German and Italian unless an
   entry has an `i18n` layer for that language.

Per-language thresholds: the sweep (`dev`) shows no coverage or margin setting that gives German or Italian a
prepared recall above a few percent, because the entries have no German or Italian vocabulary to match against. The
German and Italian thresholds therefore stay equal to English. Changing them only adds noise.

## What tried and rejected

- Re-ranking the BM25 top 20 by token coverage (`coverage + alpha * score / best`, alpha 0.5, 1.0, 2.0): dev top-3
  76.1 to 77.4 against 77.7 for plain BM25 (measured before the index expansion). Removed.
- Stemming the FTS5 terms on the query side: breaks exact-stem matches (see point 5 above). Rejected.
- Trailing-"e" stripping in the stemmer: within about one point on top-3 and within a row or two on precision, on both
  splits. Left out.

## What limits further gains

1. **Vocabulary, not ranking.** About a fifth of the English on-topic paraphrases do not have the right entry in the
   top three because the paraphrase shares no word with the entry or its aliases ("bring down cloud spend" for an
   AWS cost entry, "fix themselves" for self-healing infrastructure, "a fake machine to catch intruders" for a
   honeypot). Only a lexical match with a larger alias set, or a semantic model, closes that gap. This stdlib-only
   index cannot go past about 80% top-3 on this kind of input.
2. **German and Italian need vocabulary on the entry side.** The glossary helps a little (German top-3 26.7 to 40.0
   on all rows), but the real fix is the planned `aliases_i18n` layer in the entries. That is an entries change and
   was out of scope here.
3. **Near-duplicate entries.** 59 pairs of entries have question word sets with Jaccard overlap of at least 0.8 (for
   example `ns1-waf` and `ns2-waf`, `ct1-k8s-job-cronjob` and `ct3-k8s-job-cronjob`, `cc1-jenkins-multibranch`
   and `cc2-multibranch-pipeline`). Most wrong `prepared` answers on the test split are one of these pairs, so part
   of the remaining precision gap is a corpus problem, not a matching one. Deduplicating those pairs is the cheapest
   precision gain available, but it edits entries and is left for the user.
4. **Measurement size.** The prepared decision rests on about 45 on-topic prepared answers per split, so one row moves
   precision by about two points. The 95% precision target is set against that noise.

## Reproduce

```
cd kb
python3 build_index.py                  # build/kb.sqlite, digest, stats
python3 eval/run_eval.py --split dev    # numbers while tuning
python3 eval/run_eval.py --split test   # held-out check
python3 eval/run_eval.py --json         # all rows, machine-readable
```

`tests/unit/test_lookup_quality.py` asserts the whole-set numbers above minus 2 points.
