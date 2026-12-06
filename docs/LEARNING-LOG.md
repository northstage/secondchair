# Learning log

How secondchair gets better at understanding spoken questions and answering them fast, and the proof for each step.
One entry per cycle. The numbers come from `scripts/overnight.py` (see `docs/MAC-SIMULATION-TESTING.md`); the
per-run history is `~/Documents/secondchair/overnight/history.jsonl` on the Mac, and `overnight.py trend` prints it.

## The cycle

1. **Measure** on the current build: `run`, `grade`, `report --note "what changed"`. The build label (`0.2.0+<commit>`)
   is on every log line, so a result is always tied to its code.
2. **Read** the report: which languages hear worst, which key terms are lost, which questions get no answer, which
   are slow. Ids only; look up the question in the KB.
3. **Hypothesis**: one change for one cause (a vocabulary hint, a model, a gate rule, a prompt length).
4. **Change** it on a branch, add a unit test, merge on the owner's word, `scripts/sync-mac.sh`, restart.
5. **Re-measure** with the same question set and seed. Keep the change only if the numbers improve and nothing else
   gets worse; otherwise revert and say so here.
6. **Write the entry** below, with the before and after.

What counts as better: more questions heard, lower word error rate (WER), more key terms kept, more KB matches,
a lower headline and full-answer time (median and the slowest tenth), a higher grade. English and German come first.

## Training for the next real interviews

Tonight's runs use two kinds of questions: the 150 KB questions (general, public) and a **tailored set** for the
interviews in the Pipeline system in the next three weeks. The tailored set is written by subagents on the Max
subscription from the role title, the prep notes and the interviewer's role: how a recruiter, a senior consultant, an
engineering manager or a director formulates questions (length, vagueness, two-part questions, follow-ups, scenario
versus definition). It stays on the Mac (`~/Documents/secondchair/overnight/tailored-questions.json`, mode 600) and is
never committed; reports name question ids and numbers only. After each real interview, add what was actually asked
to the next tailored set, and use the Correct button on misheard questions.

## Next steps from the research (docs/SELF-TRAINING-RESEARCH.md)

Held-out and dev split, bootstrap confidence intervals, one text normaliser, a fuzzy technical-term score, noise and
room conditions, 30 to 50 human-spoken questions, a calibrated grader (the maintainer grades 30 to 50 answers, report kappa),
p50/p90/p99 latency with counts, phantom and repetition counts.

## Entries

| Date | Build | Change | Why | Before | After | Decision |
|---|---|---|---|---|---|---|
| 2026-10-28 | 0.1.0 | Claude CLI answers without thinking | the first word took 11 s | headline 11.1 s, 1,355 tokens | headline 1.7 s, 569 tokens | kept (PR #26) |
| 2026-10-28 | 0.1.0 | Topic buttons only above 20% coverage | wrong topics were offered | "kubernetes, git" for a Python question | "coding" only | kept (PR #28) |
| 2026-10-29 | 0.2.0+75bb77b | First overnight baseline (222 questions) | to have a number to beat | | EN heard 83% (KB) / 97% (tailored); DE WER 60% and IT 7% are not valid | invalid for DE and IT: the harness spoke them with the English default voice (voice names with brackets were not parsed) |
| 2026-10-29 | 0.2.0+e0212c5 | Harness finds German and Italian voices | the baseline measured the voice, not the listener | tailored DE WER 51% | tailored DE 6%, EN 5%; KB DE 22%, EN 18%, IT 25%; heard 91-93% | kept (PR #34) |
| 2026-10-29 | 0.2.0+9264ef7 | Same voice in every language; key-term score counts only terms the question says (v3) | the old score sat near 20% for every model | key terms ~20% | tailored 61%, KB 47% (DE 41%, EN 55%, IT 42%); WER median KB DE 24%, EN 11%, IT 22%; grade 3.3 / 3.4; 1 of 72 and 9 of 150 unanswered | kept (PRs #37, #38); the v1 and v2 key-term numbers are not comparable |
| 2026-10-29 | 0.2.0+9264ef7 | Ignored utterances are logged | unanswered questions left no trace | cause unknown | all 12 unanswered in v3 were stopped by the gate, none by an empty transcript; 3 were three-word definition questions ("What is X?"), the rest misheard or statements | kept (PR #35) |
| 2026-10-29 | 0.2.0+1d7e804 | Gate answers short definition questions that name a subject (v4) | "What is X?" has 3 words, the minimum was 4 | 3 definition questions dropped in v3 | to be measured in v4 | merged (PR #41), measuring |
| 2026-10-29 | next | German and Italian layers for 300 entries; language passed to the lookup; own stop words and columns | every German and Italian question went to the live model (8 s) because entries had no translated layer | DE top-5 29 of 60, prepared 0; IT top-5 15 of 25, prepared 0 (turbo transcripts) | DE top-5 41, prepared 22 (20 right); IT top-5 20, prepared 13 (11 right); independent lookup eval DE top-3 40%, IT 36.7% to 46.7%, EN 79.2% unchanged | to be confirmed in the overnight run. First attempt put the German wording in the shared alias column and cost German 13 points of top-3 (function words matched translated entries); separate columns and stop words fixed it |
| 2026-10-29 | 0.2.0+5bae7b3 | First run on the M5 (146 technical KB questions, German and Italian layers, no token) | the M5 is faster and now the test machine; DE/IT layers had only been measured on lookups | M4 v3 KB: heard 92-93%, WER median DE 24% / EN 11% / IT 22%, done median DE 8.2 s / IT 8.7 s, grade 3.1-3.5 | heard 97% (DE 100, EN 97, IT 87); WER median DE 9% / EN 0% / IT 7%; key terms 62%; prepared answers 76 of 146 (EN 40, DE 23, IT 13); done median DE 6.7 s / EN 0.3 s / IT 0.5 s; grade DE 3.85, EN 3.82, IT 3.90 | kept; not a like-for-like comparison (other machine, other voices) |
| 2026-10-29 | 0.2.0+5bae7b3 | Quiet tapped audio no longer cuts questions (floor 60, hold at half the threshold, lift quiet audio) | on the M5 the tap hears speech at RMS 200-800, at the old floor of 200: questions ended in the middle ("why is it ma-") and some voices were never heard | 6 of the first 16 questions without any transcript, several cropped | six test voices, the previously deaf ones included, heard in full (4.2 s of audio each); 97% heard in the full run | kept (PR #50) |
| 2026-10-29 | 0.2.0+a87f62d | The speech model's confidence travels with each transcript; an unsure first pass is heard again by the large model | a misheard question should be noticed, not answered | no signal | cut-off 0.55 is a first guess; calibration with `stt_compare.py calibrate` is still to do | merged (PR #47), to be calibrated |
| 2026-10-29 | | KB-term correction of the heard text (experiment) | German technical terms stay near 50% | DE key terms 50%, KB top-5 DE 26 of 60 | DE key terms 57% at the best cut-off, top-5 29 of 60 | not shipped: too small to carry the risk of changing a correct word |
| 2026-10-29 | 0.2.0+64ee65f | Simulation keeps the speech confidence and reports it against recognition (PR #62) | the 0.55 cut-off was a guess | no calibration table | synthetic voices: EN 0.55-0.70 n44, 18 wrong (WER>25%); 0.70-0.85 n17, 0 wrong. DE below 0.55 n8, 7 wrong; 0.55-0.70 n11, 6; 0.70-0.85 n33, 14; 0.85 and up n3, 0. IT below 0.55 n5, 4; 0.55-0.70 n6, 4; 0.70-0.85 n8, 1 | kept; the cut-off stays at 0.55 because synthetic voices score higher than real speech (0.48-0.62 on a real call) |
| 2026-10-29 | 0.2.0+fd96e34 | Noise floor: the same code run twice on the same 146 KB questions | to know what counts as a real change | | grade 3.58 vs 3.55, WER 3-6 points apart, headline 0.8 s apart | rule: a difference under about 4 points WER, 0.8 s or 0.15 grade is noise |
| 2026-10-29 | 0.2.0+64ee65f | Grades by source (Sonnet judge, 1-5) | where do low grades come from | | prepared answer from the right KB entry 4.1 (0% graded 2 or below); live answer 3.2-3.3 (24-30% at 2 or below); 18 of 22 low live answers began from a misheard technical term | finding: mishearing, not the model, is the main cause of weak live answers |
| 2026-10-29 | 0.2.0+64ee65f | Haiku against Sonnet on the same 90 questions (night3) | cost and speed | Sonnet grade 3.71, 11% at 2 or below, headline median 3.9 s | Haiku 3.33, 18% at 2 or below, worse on 28 of 84 paired answers; German headline median 12.5 s | rejected; default stays Sonnet (Ivo decides the model) |
| 2026-10-30 | a51ae3e | Live prompt tells the model the question may contain a misheard term (PR #63, two wordings, four runs) | misheard terms cause most weak live answers | main prompt over night3 + night4: all 3.72 (n168, 8% at 2 or below), misheard 3.61 (n36), correctly heard 3.75 (n132) | v2 prompt: all 3.72 (n170, 7%), misheard 3.56 (n39), correctly heard 3.77 (n131); paired -0.006 (19 better, 130 equal, 19 worse); assumed-term note on 9 answers, 4 on correctly heard questions. The first wording opened headlines with "Assuming" on 15 answers, mostly needlessly | rejected, PR closed. Night3 alone looked like +0.14 on misheard questions and night4 reversed it: one night is not enough |
| 2026-10-30 | 0.2.0+8e667d3 | Night5: 90 new questions (databases, security, Terraform, observability, Linux), main prompt | a fresh set, to see whether the numbers hold | night3 3.71 / night4 3.73 (other questions) | heard 84 of 90 (EN 35/36, DE 23/27, IT 26/27); WER median 15%; grade 3.87 (EN 3.77, DE 3.83, IT 4.04), 3% at 2 or below; live headline median 4.7 s, p90 14.4 s; done median 8.9 s, p90 18.2 s; misheard (WER>25%) n16 3.75, rest n68 3.90. Six questions got no answer, all stopped by the gate: four German (Wie heard as Wir, so a statement), one Italian opener, one English (How would you heard as I would) | finding; the gate fix is the next row |
| 2026-10-30 | 0.2.0+3166396 | Gate takes German "Wir ... Sie" and the Italian openers "su cosa", "in che modo", "come mai" as questions (PR #65) | 5 of 90 night5 questions were dropped by the gate | 6 of 6 ids unanswered | rerun of the same six ids: 5 answered (grades 4, 4, 4, 4, 3), 1 still ignored (Wie heard as Sie this time); the English one was heard correctly this time, so that was speech variation, not a fix | kept (PR #65); one German misheard opener remains |

### Per-night summary (synthetic macOS voices; grades are the Sonnet judge, 1-5)

| Night | Questions | Heard | WER median | Grade | Note |
|---|---|---|---|---|---|
| kb-night (146 KB) | 146 | 97% | 17% | 3.58 | baseline for prepared answers |
| night2 (live answers) | 90 new | EN 33/33, DE 20/21, IT 21/21 | EN 6%, DE 13%, IT 8% | 3.89 | first token median 3.65 s, p90 11.4 s |
| night3 Sonnet | 90 | 86 | 14% | 3.71 | headline median 3.9 s, p90 11.8 s |
| night3 Haiku | 90 | 85 | 13% | 3.33 | comparison only |
| night3 prompt v1 / v2 | 90 | | | 3.73 / 3.69 | no gain |
| night4 main prompt / v2 | 90 | | | 3.73 / 3.76 | within noise |
| night5 main | 90 | 84 | 15% | 3.87 | new topics; 6 gate drops, 5 fixed by PR #65 |

Status note: the scheduled check-ins stopped firing after 00:20 on 2026-10-30, so the night4 baseline run started at 12:57 instead of overnight.

## Speech model comparison (2026-10-29, M4, 150 KB questions, same audio, macOS voices Samantha / Anna / Alice)

| Model | WER median EN / DE / IT | Key terms EN / DE / IT | Seconds per question (median / p90) |
|---|---|---|---|
| whisper small (live EN default) | 0% / 18% / 17% | 77% / 34% / 48% | 0.26 / 0.30 |
| whisper large-v3-turbo (live DE and IT) | 0% / 14% / 7% | 71% / 50% / 50% | 0.85 / 0.89 |
| turbo without the vocabulary prompt | same as turbo within 1 point | same | 0.85 / 0.90 |
| parakeet-tdt-0.6b-v3 (mlx) | 0% / 17% / 7% | 71% / 41% / 52% | 0.14 / 0.17 |

- Key terms count only terms the question actually contains (the first version counted answer terms and was meaningless).
- Parakeet matches turbo on accuracy and is six times faster; small is clearly worse in German and Italian.
- The vocabulary prompt makes no measurable difference on these clean voices.
- No model gets German technical terms above about 50%: English terms spoken by a German voice. A transcript correction against the KB term list is the next lever.
- Not yet checked for Parakeet: behaviour on silence (phantoms), noise, human voices, memory next to the server. Switching the live model needs those checks first.
