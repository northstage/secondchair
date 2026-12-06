# Research notes: self-training and evaluation (October 2026)

Written from web search snippets (the full-text tool was out of credits): check a source before relying on a number. Items marked (inference) are reasoning, not a source's claim. The cycle itself is in LEARNING-LOG.md.

**Summary.** The overnight harness already has the right skeleton: speak questions, log answers, score WER, key terms, KB hit and latency, then grade with an LLM. The main gaps are statistical and methodological. A single fixed set is used for every decision, so changes can overfit it. WER is not normalised for numbers and technical terms, and no confidence interval is reported, so small differences are noise. TTS audio is very clean, and no human-recorded subset exists to measure the gap. The LLM grader has no calibration against human ratings and no bias controls. Firecrawl was out of credits, so this rests on search snippets, not full papers. Anything marked (inference) is my reasoning, not a source's claim.

## 1. Evaluating domain ASR

- Normalisation changes WER a lot, so the normaliser must be the same for reference and hypothesis. "The Hidden Cost of Digits" reports the lowest WER when both sides are number-normalised, and notes Whisper sometimes emits Roman numerals where references use words (https://arxiv.org/pdf/2609.21084). Whisper's own normaliser is tuned to its quirks and differs from others on some datasets (https://arxiv.org/pdf/2212.04356). Freeze one normaliser.
- Plain bootstrap over utterances is wrong for speech, because utterances from one speaker or one session are correlated. Liu and Peng propose a blockwise bootstrap (https://arxiv.org/pdf/1912.09508). (inference) In secondchair, resample by question group or voice-session, not by row.
- The SpliceOut paper pairs a 1,000-replicate bootstrap CI with NIST SCTK's MAPSSWE matched-pairs test for significance (https://arxiv.org/pdf/2110.00046). Use paired tests on identical audio across builds.
- (inference) A separate technical-term error rate, computed as fuzzy match of the expected terms against the transcript, is more useful than WER for this product. The harness's exact-token `keyword_hits` undercounts inflected and differently cased terms, so use a fuzzy matcher with a fixed threshold.
- (inference) With n=50 questions and a WER standard deviation of several points, a change under about 3 to 5 points is not distinguishable. Size the test from a pilot run's variance.

## 2. Synthetic (TTS) speech vs real speech

- Clean TTS is a known robustness trap. Training on it hurts far-field performance, and the fix in one paper was convolving with measured room impulse responses and mixing in noise at about 20 dB SNR (https://arxiv.org/pdf/2011.12696).
- A 2026 preprint finds RIR convolution narrows the synthetic-to-real gap mainly by reproducing real recording irregularities, not by making speech more natural (https://arxiv.org/pdf/2606.29031). It is a preprint and not independently validated.
- Overfitting risk: a harness that only uses one TTS vendor's voices learns that vendor's prosody. (inference) Use at least three voices per language, two speaking rates, and one RIR plus noise condition. Report the clean and corrupted scores separately.
- Add a human-recorded subset: 30 to 50 questions read by native German and Italian speakers, including at least one non-native speaker. Use it as the decision metric.

## 3. Adapting Whisper without training

- The OpenAI cookbook says the prompt steers spelling through a "spelling guide" of names and terms, but that results are not reliable (https://developers.openai.com/cookbook/examples/whisper_prompting_guide). Only the last 224 tokens count, earlier tokens are silently dropped, and instructions are imitated rather than followed.
- Prompts can cause hallucinations. A 2025 non-native English study found that even a filler-word prompt inserted a sentence not in the audio (https://arxiv.org/pdf/2503.06924). Superwhisper's docs report that long vocabulary lists confuse the model (https://ai.superwhisper.com/docs/common-issues/hallucinations).
- Baseline hallucination exists without prompts: about 1% of transcriptions in one study contained hallucinated phrases, and some involved harmful content (https://arxiv.org/html/2402.08021v1). Keep the phantom filters in `stt/base.py`.
- Per-language data for large-v3-turbo German and Italian is thin. A third-party German fine-tune card reports turbo at about 8.3% on Tuda-De and 3.9% on Common Voice German, versus about 7.9% and 3.5% for large-v3 (https://huggingface.co/primeline/whisper-large-v3-turbo-german/blob/f5ca2391f855369871b62618fe654fb6abd53b18/README.md). Check Italian against the Whisper paper appendix.
- (inference) Post-correction is the lowest-risk lever: fuzzy-match the transcript's tokens against the lexicon of KB terms and replace only when the similarity is above a threshold.

## 4. Evaluating retrieval plus LLM answers

- Use gold questions with expected points, not a single reference answer. The grader checks each point as present, absent or contradicted, which is more stable than a holistic 1 to 5 score.
- LLM judges show position bias, verbosity bias and self-preference. Shi et al. found position bias is driven by the quality gap between candidates (https://arxiv.org/html/2406.07791v5). Verbosity and self-preference are documented in https://arxiv.org/pdf/2410.21819. Zheng et al. (MT-Bench, 2023) named these biases; not re-read here.
- A 2026 benchmark found all three biases persist in multimodal judges, and verbosity was stronger than position (https://arxiv.org/pdf/2604.18164).
- Practitioner blogs quote figures such as 20 to 40% of verdicts flipping on order swap. These are unverified and should not be used as numbers (https://tianpan.co/blog/2026-04-27-llm-judge-bias-audit-length-position-format).
- (inference) Mitigations: use a judge from a different model family than the answerer, blind the judge to the build name, score expected points rather than style, and grade with a rubric. Calibrate on 30 to 50 answers graded by a human, report agreement (Cohen's kappa), and re-check it after any judge change.

## 5. Safe self-improvement loops

- Keep a dev set for decisions and a held-out set that is touched only at release. Recht et al. found accuracy drops of 3 to 15% on fresh test sets, and gains on the old test set carried over, though they argue adaptive overfitting was not the main cause (https://arxiv.org/abs/1902.10811). (inference) A fixed test set goes stale, so rotate in new questions.
- Use a fixed seed for question order, voice choice and noise, and run each build on identical audio. Paired comparison beats two separate runs.
- Latency: report p50, p90 and p99 with counts, never means. Means are dominated by a few slow requests (https://clickhouse.com/resources/engineering/percentiles-vs-averages). With few samples p99 is noise; report the maximum and the count.
- (inference) Stop rules: stop when two consecutive changes fail to beat the CI on the held-out set, or when the human-subset score stops moving. Log every change and revert in LEARNING-LOG.md.

## 6. Realistic test questions

- Interviewer phrasing varies by level: recruiters ask broad screening questions and rarely go deep, engineers ask implementation questions, staff and principal interviewers ask open design questions with explicit trade-offs and multi-year evolution (https://ramendraparmar.substack.com/p/system-design-interviews-uplevel, https://igotanoffer.com/en/advice/staff-system-design-interview). Blog sources, so the mapping is informal (inference).
- (inference) Add a variant set per question: a short form, a long form with context, a vague form ("how would you think about…"), a multi-part form, a follow-up that depends on the first answer, and an interruption with a partial question.
- Validate generated questions by a leak check: the question must not contain the KB entry's key terms beyond what a real interviewer would say, and a human must read each one. Keep generated and human-written questions in separate sets.

## What I would change in secondchair's harness

1. **Freeze a held-out question set and a dev set with a fixed seed.** Decide on the dev set only; touch the held-out set at release.
2. **Report WER and key-term scores with a bootstrap CI resampled by question group, and compare builds with paired tests.** A change under the CI is noise.
3. **Apply one normaliser to both reference and hypothesis, including digits versus words and technical spellings.** Otherwise the WER moves for reasons unrelated to recognition.
4. **Add a fuzzy technical-term error rate beside the exact keyword hits.** It measures what the product needs: the right term, not the right token.
5. **Render every question in at least three voices, two speeds, and one RIR plus noise condition, and report clean and corrupted scores separately.** Clean TTS flatters the system.
6. **Record 30 to 50 human-spoken questions in German and Italian, including one non-native speaker, and make them the decision metric.** This measures the TTS-to-human gap directly.
7. **Calibrate the LLM grader on 30 to 50 answers graded by a human, use expected-point checklists, and report Cohen's kappa.** Without calibration the grade is an unknown quantity.
8. **Change the LLM grader to a different model family than the answerer, and test for verbosity and position effects with a swapped-order check.**
9. **Report latency as p50, p90 and p99 with sample counts, and drop means.** Means hide the slow answers that matter in a live interview.
10. **Add phantom and repetition counts to the per-run report, and gate on them.** Prompt and model changes raise insertions, which WER alone under-weights.
