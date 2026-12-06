# Knowledge base

Source for questions and prepared answers. A spoken question is matched against this bank first; a
confident match shows the prepared answer immediately, a miss goes to Claude.

## Layout

- `entries/*.jsonl`: one JSON object per line, one file per topic area (`pilot.jsonl` is the first batch).
- `research/*.md`: study notes behind the entries (networking series `net-1` to `net-7`): concepts, worked examples, commands, sources actually opened and open doubts. Read these to learn the topic, not to answer live.
- `sources.json`: every source repo with its license as reported by the GitHub API on 2026-10-26, and how
  it may be used.
- `validate.py`: checks the schema and the readability budgets (standard library only).
- `eval/`: the lookup evaluation set (`lookup_eval.jsonl`), its runner (`run_eval.py`) and the results (`RESULTS.md`).

## Fast lookup

The JSONL entries are the source of truth. `python3 build_index.py` generates `build/` (not committed):

- `build/kb.sqlite`: an FTS5 (BM25) index over question, aliases, keywords, headline, bullets, approach, detail and
  followups, plus the full entries by id. Field weights favour the question and its spoken rewordings.
- `build/digest.txt`: one line per entry (`id | topic | question | headline`), small enough to sit in the
  cached prefix of a Claude call so the model can name the best entry id instead of writing a new answer.
- `build/stats.json`: counts per topic and type.

`python3 query.py "spoken question" [--lang de]` (or `from query import Bank`) returns the best candidates in about a
millisecond and a decision: `prepared` (one entry clearly matches, show its layered answer at once) or
`live` (send the question to Claude with the top candidates as context).

Matching (`query.py`): filler words and stop words are dropped, German and Italian nouns are mapped to English
technical terms (`GLOSSARY`), a few spoken DevOps synonyms are added (`SYNONYMS`), and a light stemmer is used for
the coverage check. `prepared` needs token coverage >= 0.5 (share of question words found in the entry's question,
aliases and keywords) and a BM25 lead of >= 25% over the runner-up, or coverage >= 0.9. The thresholds are in
`THRESHOLDS`, one pair per language, and are the same for all three for now.

Measured on `eval/lookup_eval.jsonl` (700 rows: 300 sampled entries with two spoken paraphrases each, 60 German and
Italian paraphrases, 40 off-topic questions; details and the before/after table in `eval/RESULTS.md`):

| | before | after |
|---|---|---|
| English top-3 | 78.5% | 79.0% |
| German / Italian top-3 | 36.7% / 36.7% | 40.0% / 36.7% |
| Prepared precision (English on-topic plus off-topic) | 85.9% | 95.6% (dev 96.6%, test 94.4%) |
| Prepared recall, English | 11.2% | 18.0% |
| False-prepared on off-topic questions | 0% | 0% |

The top-3 targets (90% English, 75% German and Italian) are not met. About a fifth of spoken paraphrases share no
vocabulary with their entry, and German and Italian have no entry-side vocabulary yet, so the stdlib lexical index
is the limit. Next steps are the `aliases_i18n` layer, de-duplicating about 59 near-duplicate entry questions (the
main cause of wrong prepared answers), and a semantic retrieval decision. `python3 eval/run_eval.py --split test`
reports the held-out split, and `tests/unit/test_lookup_quality.py` asserts the numbers above minus 2 points.

Runtime flow: question text -> `Bank.lookup` -> `prepared`: show the entry, refine in the background;
`live`: stream a Claude answer with the top 3 candidates as context. The retrieval step is meant to run in
parallel with the question gate and costs no model call.

## Languages (planned)

Interviews can be in English, German or Italian. Entries are English today. Planned optional fields, same
budgets as the English layers: `aliases_i18n` (`{"de": [...], "it": [...]}`, spoken rewordings used for
matching) and `i18n` (`{"de": {"headline", "bullets", "detail", "followups"}, "it": {...}}`). Technical
terms stay in English in all languages. `query.py` tokenizes umlauts and accents, drops common German and Italian
stop words and maps common German and Italian nouns through `GLOSSARY`. German and Italian questions reach the right
entry often enough to show up as candidates (top-3 about 40%), but a `prepared` answer needs the `aliases_i18n`
layer: no per-language threshold gave a useful `prepared` rate without it (see `eval/RESULTS.md`).

## Entry schema

| Field | Rule |
|---|---|
| `id` | unique, kebab-case |
| `topic` | kubernetes, aws, terraform, observability-sre, incidents, ci-cd, linux, networking, behavioral, coding, ansible, docker, security, databases, system-design, git, devops-practices, gpu-ml-infra |
| `type` | concept, troubleshooting, design, incident, behavioral, coding |
| `question` | the canonical question |
| `aliases` | 3 or more rewordings, used for matching |
| `keywords` | terms for keyword matching and speech-recognition hints |
| `headline` | at most 12 words, states the answer |
| `bullets` | at most 3, each at most 12 words, complete spoken sentences (older entries may still start with a bold key term) |
| `approach` | optional, 2 to 5 steps of at most 14 words: how to reason aloud (clarify, hypothesise, check in order, trade-off, decide). Interviewers judge reasoning more than the exact answer, so every entry should get one |
| `detail` | at most 60 words (layer 2) |
| `commands` | list of shell, PromQL or code lines (layer 2) |
| `followups` | likely next questions (layer 3) |
| `needs_experience` | true when the answer must be backed by the user's real experience |
| `sources` | `generated` plus the ids of inspiring sources from `sources.json` |
| `status` | `draft` until reviewed by the user, then `reviewed` |

## Rules

- Licences: the knowledge base is published under the project licence, so only write entries from sources you may use.
  Sources without a permissive licence give topic ideas only, never text, and no entry cites them. Licensed sources keep
  their notice if their text is copied verbatim (MIT notice, CC-BY-SA attribution). Every entry records its sources.
- No invented personal experience. Entries with `needs_experience: true` carry a generic frame only; the
  user's real stories come from the personal knowledge base.
- Entries stay `draft` until the user reviews them. Wrong or too long answers found in simulated sessions
  are fixed here.
- Run `python3 validate.py` from this directory before committing a change.


## German and Italian layers (`kb/i18n/*.jsonl`)

One line per entry id: `{"id", "de": {...}, "it": {...}}` with `question`, `aliases` (4 to 6 spoken rewordings), `headline`,
`bullets`, `approach` and `detail`. The English entry stays the source of truth; `build_index.py` merges the layers into
`i18n` (the answer shown in that language) and `aliases_i18n` (searched in the columns `aliases_de` and `aliases_it`, only for
a question in that language). Budgets are the English ones times 1.3 (`kb/validate.py` checks them). Technical terms stay in
English. `scripts/i18n_batches.py` picks the next entries to translate. Entries without a layer are answered live in German
and Italian.
