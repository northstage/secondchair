# Changelog

All notable changes to secondchair. Format follows Keep a Changelog; versions follow SemVer.
Every merged change adds a line under "Unreleased" in the same pull request. Work is tracked in the project tracker.

## [Unreleased]

- Starting a new call (a new session, a changed mode or language, or a Start from the Upcoming list for a different call than the last one, whatever the pause) now empties the Live page. Before, the last 50 events of the previous call stayed in the server and were shown again on any page that connected or reloaded, for example when the call was joined from another machine.
- The answers log and the whole-call transcript of one interview-mode call show as one past session ("29 answers · 59 lines") instead of two rows with the same title and start time. Opening it shows the answers, with the transcript under them. A call in transcribe mode is unchanged.
- The speech vocabulary of a call that is listed twice (a pipeline interview and a call added by hand with the same meeting link) is now merged. Before, only the first entry's terms were used, so terms typed on the second were ignored.
- A call's time can no longer drift by an hour. `POST /api/calls` reads a start with an offset (`Z`, `+01:00`) exactly, reads one without an offset as wall-clock time in the new optional `tz` (an IANA name such as `Europe/Zurich`) or else on this machine, stores one form (this machine's wall time plus its offset), answers `assumed_zone` when it had to assume, and refuses a start or zone it cannot read (422) instead of guessing. Tests cover every spelling through the shared list and through this device alone.

## [0.3.3] - 2026-12-08

- Transcribe mode on a wide screen shows the transcript as one wide, readable column that follows the newest line (older lines dimmed, no timing figures, no answer card or ask box). Before it sat in the narrow side column and did not scroll to the end.
- The live page now says what to do after 15 seconds without sound: choose the room microphone for a meeting in the room, or check that the microphone is not muted.
- Start and Stop in the live header fit their row again (the restyle had made them taller than the header and clipped them); a disabled Start is a quiet outline instead of a dull fill.
- Package drafts (Arch, Homebrew, Debian) point at the 0.3.3 release tarball.

## [0.3.2] - 2026-12-07

- Setting "Prepared answers only": no question text is sent to a model; a question without a prepared answer shows a note instead. Off by default, shown as `prepared_only` in `/api/state` (issue 20).
- Adding a call can name the shared list's namespace (`namespace` in `POST /api/calls`), so a call booked for a pipeline group lands in that group instead of "manual".
- The bundled fonts keep their licences: SIL OFL texts next to the files, entries in NOTICE and the Debian copyright file, and the Debian package now ships NOTICE (lintian error).
- Dashboard restyled to match northstage.io: Domine headings over Source Sans 3 (bundled, nothing loaded from outside), pill buttons, teal on light and amber on dark as the single accent.
- Debian packaging: the man page path in `secondchair.manpages` is now `debian/secondchair.1`, so the binary build finds it.
- Packaging fixes from the first Debian and Arch builds: the Debian build skips the test suite (needs pytest and a browser; CI runs it), a manual page, a watch file and python3-pydantic; the PKGBUILD depends on python-pydantic.
- The Homebrew formula draft installs and passes its test on a clean hosted Apple Silicon runner: Swift helpers built without SwiftPM's sandbox, the Python environment created on first run (Homebrew cannot relink compiled wheels in a keg).
- A manual `packaging` workflow installs the Homebrew formula draft on a hosted Apple Silicon runner and runs its test.
- Draft package definitions in `packaging/` (Arch PKGBUILD, Homebrew formula, Debian skeleton); none is built or tested yet.

## [0.3.1] - 2026-12-07

### Added

- `scripts/install-linux.sh` (venv, speech extras, audio check, skill, optional systemd user unit) and a release workflow: pushing a tag `vX.Y.Z` publishes a GitHub release with the source tarball and `SHA256SUMS`.
- Issue templates (bug, idea, question); a five-minute try-it section and the limits at the top of the README, and a README line that says what leaves the machine.
- A Claude Code skill (`skills/secondchair/SKILL.md`) that the Mac installer copies to `~/.claude/skills/secondchair`; the logo and brand files in `docs/brand/`, the logo in the README.
- Install with your Claude: a ready-made text to paste into Claude Code (`docs/INSTALL-WITH-CLAUDE.md`); the setup guide no longer calls the repository private.
- A manual `screenshots` CI job draws the website screenshots from made-up data (Acme Web, Example Corp, invented people) and uploads them as an artifact; `live_app` accepts a custom answer for it.
- Meetings in person: speaker labels. Type who is in the room before Start; at Stop, a local voice model (TitaNet-small via sherpa-onnx, optional extra `.[speakers]`, downloaded once after turning it on in Settings) groups the speech into speakers, names the user from an opt-in voice profile (`~/.config/secondchair/voiceprint.json`, mode 600, one-click delete) and calls the others "Speaker 2", "Speaker 3" ...; overlapping or distant speech is "unclear". Rows that hold two speakers are split using word timings. Past sessions show who was there with colours and sample sentences, and renaming a speaker rewrites the stored transcript. Comparison and licences: `docs/DIARIZATION.md`; attribution: `NOTICE`; evaluation: `scripts/speaker_eval.py`.
- Meetings in person: on a call page, "People in the room" starts with the invite's attendee names (display names only; rooms, resources and declines left out) or the interviewers, without your own name; above 8 people it stays empty and says how many were invited. The audio choice on a call page is now kept when the page draws itself again.
- Open source under the Apache License 2.0: `LICENSE`, `NOTICE`, `CONTRIBUTING.md` (including contributing with an AI assistant), `SECURITY.md` and `CODE_OF_CONDUCT.md`.

### Changed

- The consent text says "the other side's audio" (it was "the interviewer's"), and the Settings link no longer sits under the fold-away button of the left bar.
- A call added in secondchair reached the shared list an hour late: the app sent its local time without an offset and the pipeline reads that as UTC. The time now goes out as UTC.
- Security and conduct reports can also go to devops+secondchair@northstage.io; the code of conduct no longer starts with a stray metadata block.
- Description: the README, the package description and the repository description now present secondchair as a live assistant for any call or meeting (customer calls, interviews, meetings in the room), with its features and what it improves; the install text no longer says the repository is private.
- CI: the macOS job runs only when started by hand, so a push to main does not wait for a self-hosted Mac runner.
- Knowledge base: 162 entries that cited two question collections without a permissive licence are removed, with their translations and test questions; `kb/sources.json` and `kb/README.md` no longer say "private use".
- Preparing for open source: `CLAUDE.md` is now public (no private notes, no tracker ids); a maintainer's private notes go in `CLAUDE.internal.md`, which is git-ignored and never committed. Real names and companies are gone from the tests (made-up ones), the company logo list that shipped built in is empty (each user adds their own websites in Settings), private addresses are gone from the docs and scripts, and `tests/unit/test_public_repo.py` fails when tracker ids, private addresses or private mail domains come back.
- Upcoming and Past sessions: right after a machine boots (its clock below the cache time, a few minutes), Upcoming stayed empty and Past sessions showed no suggested call, because the caches started at zero instead of long ago.
- CI: the unit and browser tests run on GitHub-hosted runners, so a pull request from a fork never runs on a self-hosted machine; the Mac, serve, quality and live jobs stay manual. The public-repo test reads private patterns from a git-ignored `internal/denylist.txt` instead of listing them.
- CI: the macOS job runs only when started by hand, so a push to main does not wait for a self-hosted Mac runner.
- CI: a new push to a pull request cancels the run it replaces, so the shared runners do not finish checks nobody reads.

## [0.3.0] - 2026-12-06

### Added

- Home: the Quick start choice (mode, language, audio) is kept when the page draws itself again (every minute and when the calendar loads); before, it fell back to the defaults, which with the room microphone would have recorded the wrong audio.
- Meetings in person: "Audio: room microphone (in person)" next to the mode (Home and the call page; `--source mic` on the command line) records the default microphone instead of the call audio, so an onsite meeting can be transcribed. A note reminds you to tell everyone in the room first. No speaker names.

### Changed

- Gate: the rest of a question cut by a pause also joins when Whisper ended the first half with "?", if the rest starts with a word that carries the sentence on (tra, di, between, of, zwischen, ...). A cut follow-up is completed the same way.
- `serve` without `--provider` reads `"provider"` from `~/.config/secondchair/settings.json` (default `claude-cli`), so a person who wants the faster API answers sets it once. The flag still wins, training always stays on the CLI, and the start line says which provider answers.
- Gate: a question cut in two by a pause longer than 700 ms is joined again. When a question stops mid-sentence and the next words, no question on their own, start within 2.5 s, they complete it in the same slot and the answer starts again (before, the second half was ignored and the half question got a vague answer).
- Company logos: the logo URL carries the company's website, so a browser that kept an older, wrong image for the same name (the cache was 24 hours, now 1 hour) asks again; a real logo keeps its white tile in the dark theme, where dark-on-transparent logos were hard to see.
- `docs/SETUP-NEW-USER.md`: set up, update and configure secondchair for one person on their own machine, written so their Claude can follow it. The installer no longer asks for an API key (live answers use the Claude CLI login) and starts with `--provider claude-cli`. Test fixtures use made-up names.
- A Start more than 10 minutes after the last Stop begins a new session with its own files (before, Stop and Start always continued the same transcript, so two calls ended up in one row). A shorter pause still continues it.
- `serve` now answers through the Claude CLI by default. The Anthropic API provider stays in the code but runs only with an explicit `--provider api` (and a key), for a remote machine or phone where the CLI cannot run. A start without the flag no longer reaches for a key.

### Added

- Past sessions say what they were: each row shows the company icon, the call it belongs to (the linked pipeline call, or "Probably this call" when an interview of the pipeline was scheduled around the time the session began; nothing is linked or written by the guess), the length, the languages heard and the line count. The name you gave a session still wins. A session started from a call that is not a pipeline interview takes the call's title as its name. Sessions of two lines or fewer no longer take a slot on Home (they stay under "See all").
- Company logos in Upcoming (setting "Company logos", off by default): the logo of a call's company is taken once from the company's own website (the page's touch icon, icon link or favicon.ico), kept by domain in `~/.config/secondchair/logos` and shown instead of the initials. The website comes from the ones you add in Settings; a name is never guessed into a domain (the first version guessed a .com domain from the name, which can be another company, and showed its icon). A company with no known website keeps its initials. No third-party logo or favicon service is asked, a private address is never fetched, a miss is remembered for a week. The company is the pipeline's field, else the "... at Acme" of the title when the field holds the recruiter, else the part of the title before the first colon.
- Upcoming: every call has an icon drawn from its company (the pipeline's company field, else the part of the title before the first colon): coloured initials, a plain dot when no company is known. Nothing is fetched from the network, so no company name leaves the machine.
- Shared list of upcoming calls: with a pipeline system defined, "Upcoming" also shows the calls in its shared list (`GET /api/v1/calls`, every namespace, shown as "Shared · acme" and so on), so the list is the same on every device and other lanes can post calls through the API. "Add a call" writes to that list (`PUT /calls/{id}` with namespace `manual`) and keeps the call on this device only when the pipeline cannot take it (unreachable, or a token that may not write). Calls kept on this device are uploaded once and `calls.json` is set aside as `calls.json.imported`. The last synced list is kept in `shared_calls.json` (mode 600) and shown, marked as stale, when the pipeline cannot be reached. Writing uses an optional token that can only write calls (`pipeline_calls_token` or `SECONDCHAIR_PIPELINE_CALLS_TOKEN`); the reader token stays read-only. A call whose meeting link equals a pipeline interview is shown once, as the interview. Works with a pipeline that has no calls list yet: nothing changes.
- Optional transcript upload: with `upload_transcripts` on in Settings (off by default), the transcript of a session linked to a pipeline interview is sent to the pipeline system when the call ends, as plain text (`[m:ss] words`, one line per segment) in `PUT /interviews/{id}/transcript` with `{text, language}`. The pipeline keeps one transcript per interview, replaced on each upload, for 90 days, so every session linked to the call goes in one text (a call stopped and started again keeps its first half). A failure that may pass (unreachable, 5xx) is tried again (now, 30 s, 2 min, 10 min); a refusal (401, 403, 404, 413) is not. The local file always stays, and the header shows sent or not sent. Questions and answers are never part of it. Works with the reader token the call laptops already hold.

### Changed

- Live view: the Approach steps are no longer shown, and a new question no longer wipes the answer before it. The last three answers stay below the current one (question, headline, bullets, detail), newest first, so an answer the interviewer was still adding to can still be read.
- Linux capture: `--source monitor` reads the speaker output (the default sink's monitor) of PipeWire or PulseAudio with `parec`, the interviewer side only, never the microphone. It reuses the Mac tap's framing, restart and shutdown; `SECONDCHAIR_MONITOR` picks a specific monitor source. Not yet run on a ThinkPad.
- No token on the network: the LAN token is gone (`SECONDCHAIR_LAN_TOKEN`, `?token=`, the 401 on `/api/*` and `/ws`). `--host 0.0.0.0` is allowed without it and prints a note that the network has no login; use it only on a network you control. Consent, the explicit Start and the Listening indicator are unchanged.
- Training asks technical questions only: `scripts/overnight.py run` drops behavioural, personal-experience and logistics questions (and follow-ups of dropped ones); the candidate answers those on a live call. `--all-kinds` brings them back. Of the 72 tailored questions 30 stay.

### Fixed

- An empty rounded bar showed above "Who was there" on a transcript (a hidden panel was still drawn).
- The "Who was there" panel of a transcript printed the word "null" twice when everyone on the roster was heard.
- Shared calls: a call kept on this device is not uploaded when the shared list already has a call with the same meeting link (the same call added on two devices, or posted by another lane), so it is not listed twice.
- Stop answers with the state after the stop. It used to answer while the run was still ending, so the page took "listening: true" from that answer and could keep showing Listening for a session that had stopped (if the live update was missed). The server now waits for the run to end (up to 10 s), the page asks again if it still hears "listening", and the server log records every start and stop request.
- Upcoming: a call kept only on this device (added by hand while the shared list could not take it) shows a "This device only" badge, so it is not mistaken for one every device sees.
- Upcoming: an application whose title is really a message subject ("… via LinkedIn: … just messaged you", "Re: …") is shown as "Interview: Round 3 · names" instead, and every pipeline call shows a second line with its round, kind and interviewers.
- The question gate no longer answers a statement that carries a tag ("..., ok?") or a German relative clause (", was ich nicht glaube, ..."): on the CoreView call the interviewer's company introduction and a remark about a start date each got a made-up answer. A "?" that ends in ok, okay, right, vero, giusto, eh, ja, oder or wahr no longer makes a question by itself, and in German a clause after a comma that opens with a question word is not a question.
- The live view no longer shows the red banner "undefined is not an object (evaluating 'q.parent')": a question id that arrived twice (a new session numbering from 1 again, or a replay) left two slots in the history, and trimming the old slot deleted the newer question. A repeated id now replaces its slot, and the history skips ids it no longer holds.
- The question gate takes "Wir konfigurieren Sie …" (the speech model's "Wie" heard as "Wir") and the Italian openers "su cosa", "in che modo", "come mai" as questions: 5 of 90 night5 questions were stopped by the gate for these reasons.
- The question gate also takes "let's run through…", "take me through…", "walk us through…" as questions (found when a practice question of that shape got no answer).
- The practice set from a pipeline call speaks every "Likely questions" entry as a complete question (the model rewrites topic lines such as "Git commands, branching"), so the gate no longer ignores half of them.
- A session started from a pipeline call is linked to that call the moment it starts (answer log, whole-call transcript, and the numbers sent to the call), also when it ends without a single answer or runs as a transcript only. A bare Start (or a restart after changing the language) stays on the same call for three hours; the call page that names no call clears it. The live view shows "Linked: <call>", and Past sessions mark linked sessions. Before, the link was made only at the end and only when there were answers, so the CoreView call and the second half of a restarted call were not linked.
- Invented lines on call noise (Hangul, Thai, Devanagari, Whisper control tokens such as `<|da|>`, and subtitle credits like "Terima kasih telah menonton" or "Untertitelung des ZDF" in short lines) are dropped in interview mode too; before, only meeting transcription filtered them, so a real German call kept about 20 junk lines in 76.
- Home call page: prep notes render as Markdown (sections, bullets, checks, bold, https links) instead of raw `##` and dashes, and the stray word "null" no longer appears above and below the call (`append(null)` wrote it as text).
- Cropped questions ("... why is it ma-") on a Mac with a low output volume: the tap hears speech at RMS 200-800, right at the 200 floor, so dips inside a sentence counted as silence and the last words were lost. The floor is now 60, a frame above half the threshold keeps an utterance going, the noise floor no longer follows the tail of speech, and quiet audio is lifted (up to 20x) before the speech model. Answer and ignored log rows carry `audio_ms`, the length of the audio heard.
- The simulation harness drops a voice when nothing at all reached the speech model (no transcript, no ignored line) and repeats the question with the next voice, so a Mac whose tap is deaf to some voices no longer loses those questions.
- Simulation voices: macOS novelty voices (Bad News, Bells, Boing, Bubbles, Cellos, Albert ...) are never used. The harness rotated through every installed voice, so on a Mac with them half the questions were unintelligible and counted as "not heard".
- The knowledge-base index is rebuilt when an entry, a translated layer or the index code is newer than it. A Mac that had been synced kept an index from before the language columns, every lookup raised "no such column" and no question was answered.
- `scripts/overnight.py run --skip-voices REGEX` leaves voices out; on the M5 the British voices are not heard by the tap, and the run must be started from an SSH shell, not a LaunchAgent (the harness's speech was silent to the tap there).
- Gate: a short definition question that names its subject ("What is Terraform?", "Was ist Containerisierung?", "Che cos'è Kafka?") is answered. It was dropped as too short (4 word minimum); in the v3 simulation this was the cause of most unanswered questions. "What is that?" is still ignored.

### Added

- The simulation results keep the speech model's confidence, and the report shows a confidence-against-recognition table, so the "may be misheard" cut-off can be calibrated per language from a night run.
- Screenshots during a call (opt-in per call, tick the box on the call page or start with `--screenshots`): at most five of the whole screen, spread over the planned length (or at 1, 5, 12, 20, 30 minutes), one early when a coding or whiteboard screen is read. Kept beside the answer log in `<session>-shots/` (mode 600), never for practice runs, and the live view shows "Screenshots on 2/5" while it runs. Needs the Screen Recording permission of the app that started the server. Upload to the pipeline system follows once it has a place for them.
- A pipeline call whose prep note says "Likely German" or "The call is in German" (or Italian, English) starts with that language selected.
- `scripts/prep_questions.py`: a practice set from the "Likely questions" of upcoming pipeline calls (for a user with a pipeline system; local file, enrichment on the subscription, counts only on screen). Run it with `scripts/overnight.py run --questions <file>`.
- Learning log: first M5 run, the quiet-audio fix, the confidence signal and the term-correction experiment.
- Pipeline prep notes are read by section: the "Likely questions" bullets of a call come with it (kept local, for seeding practice questions).
- Pipeline calls on Home show the process step ("Step 2 of 4 · Hiring manager") from `GET /processes`. It is optional: a pipeline without that route still lists its calls.
- `docs/SETUP-MAC.md`: install, answer engine, audio permission, test and rules for a new Mac, written so Claude Code can follow it.
- The system knows when it may have misheard. The speech model's own score (mean log-probability, as a 0-1 confidence) travels with every transcript and is logged on answers and ignored rows. Under 0.55 the dashboard says "not sure I heard it right", and on the Mac (mlx) the larger model listens to the same audio again; its words replace the first pass only when it is more sure. `scripts/stt_compare.py calibrate` shows how well the score predicts a wrong question, so the cut-off can be tuned.
- German and Italian layers for the 300 most useful technical KB entries (`kb/i18n/*.jsonl`, written on the Max subscription, validated by `kb/validate.py` with the English budgets times 1.3): the question and 4 to 6 spoken rewordings per language, and the headline, bullets, approach steps and detail. The index searches them in separate columns, only for a German or Italian question, and German and Italian get their own stop words. On the 150 spoken simulation questions a German question now finds a prepared answer 22 times in 60 (20 right), an Italian one 13 in 25 (11 right); before, none. The lookup passes the question language to the index (it did not before), and a prepared German or Italian answer shows the translated approach. `scripts/i18n_batches.py` picks the next entries to translate.
- Live and training: `serve --purpose live|training`, `POST /api/start {"purpose": ...}` and `POST /api/purpose` (idle only) set whether a run is a real call or practice. `/api/state` carries `purpose`; the dashboard shows a Live or Training chip beside the language (Transcribe in transcribe mode) and an amber bar over the header while training. Training logs to `interviews/training/` and `transcripts/training/`, is not reported to a pipeline call, and refuses the API provider (practice runs on the subscription). The simulation harness starts in training.
- `scripts/stt_compare.py`: the same spoken questions through different speech models (Whisper small, turbo with and without the vocabulary prompt, Parakeet), scored on WER, key terms and seconds per language.
- Simulation voices: a voice that exists in English, German and Italian (for example Reed) is used first, so the speaker stays the same in every language.

- The interview log records utterances that got no answer (`ignored`, reason `empty` or `gate`, with the heard text) and the overnight results keep them, so a missing answer can be traced to the speech model or the gate.

- Working agreement: the assistant merges its own secondchair PRs once `unit-and-kb` and `e2e` have passed (CLAUDE.md).
- Simulation runs: `scripts/overnight.py` speaks 150 KB questions on a Mac (EN and DE first, varied voices and speeds), starts and stops listening through the API, scores recognition (word error rate, key terms), KB matches and speed, grades answers with Claude on the Max login, writes a report and keeps a history so improvement over time is visible. `docs/LEARNING-LOG.md` holds the cycle and the log of each change.

- Versioning: the version is 0.2.0 (`secondchair.__version__`, equal to pyproject, a test checks it) and the commit comes from `scripts/sync-mac.sh`, which stamps it when a Mac is updated. The dashboard footer shows `secondchair 0.2.0 · <commit>`, `/api/version` and `/api/state` (`build`) return it, and every line in the answer log carries `build`, so a measurement can be tied to the code that made it. Bump the version and add a release heading when a set of changes ships.

- Docs: `docs/MAC-SIMULATION-TESTING.md`, the process for testing and tuning on the M4 and M5 with spoken questions (remote dashboard with a LAN token, muted speakers, measured timings, lessons learned, what is not built yet).
- Gate: German and Italian function words (einem, würden, nella ...) no longer count as shared topic words, and a long self-contained question needs three shared words to count as a follow-up, so an unrelated question right after another is answered once, as a new question. A detached follow-up keeps its speech and gate times. The speech model of the current language loads when listening starts (and when the language changes), not at the first line.
- Claude subscription provider: `serve --provider claude-cli` answers through the Claude CLI on your Max login, with no API key and no API spend. A spare `claude -p` stream-json process is kept warm (first words in about 1 to 1.5 s measured), API variables are removed from its environment, Start checks the login (`claude auth status`, no model call) and Stop closes the spare. The default stays `api`.
- Start check: in interview mode, Start sends one 1-token request with the key and shows a warning before the call when the key is refused or the API credit is used up (prepared answers and the transcript still work); `/api/state` carries `key_problem`.
- Spend guard: the paid scripts and live tests need `SECONDCHAIR_ALLOW_SPEND=1`; the CI `live` job runs only with its own `live` input (before, every manual dispatch such as a serve start ran it); Opus is no longer a default of the live tests.
- Interview mode saves every heard line as a call transcript beside the answer log, so the whole call is kept and not only the questions; it keeps going when answers fail.
- Call plan: Home has "Add a call" (title, start, language, interviewers, technical or not) for everyone; interviewer names become speech-model vocabulary; a call marked "not technical" says so on its page; manual calls can be removed.
- Pipeline calls bring interviewers, company, technical flag and vocabulary. A session started from a pipeline call adds its numbers (answers, minutes, slow, unclear; never content) to the process timeline when it ends and is linked to the interview; the debrief can also set outcome and next step.
- Screenshots in the ask box: paste an image, drop a file or press Picture; thumbnails show what will be sent, Remove drops one, and nothing leaves the page until Ask. Pictures are shrunk in the page (long edge 1568 px, JPEG), at most 3 per question and 5 per session together with window pictures, never stored, and kept for the follow-ups of that question. A one-line note says they go to the Anthropic API. The log records only the number of pictures.
- Typed questions: key `/` (or Ctrl/Cmd+K) focuses the box, Enter sends, Shift+Enter adds a line; a selector sets Auto (by the words), Follow-up or New question for the typed text; a spoken follow-up now attaches to a typed question too. While you type, new spoken questions wait as chips like under Hold. "Correct" fills the box with a misheard question; sending replaces it and answers again in the same slot (logged as `corrected`).
- Hold (key P): keeps the current answer on screen while listening goes on. New spoken questions wait as chips ("Heard meanwhile") with Answer latest, click-to-answer and Dismiss all; nothing is sent to the model for them until picked. Spoken follow-ups of the held question, typed questions and screen readings still work and move the hold.
- Transcription backlog: capture and speech-to-text are now separate stages joined by a short queue, so audio is cut into utterances while the speech model is busy (before, the next question could be lost behind a slow transcription). A live call that falls more than 4 utterances behind skips the oldest, says so, and logs it; a file is played without loss. The status shows "Transcribing, N waiting".
- Coding mode, picture option: "Send picture" sends one downscaled JPEG of the watched window (Excalidraw diagram, whiteboard) to the model, on request only, at most 5 per session. The helper adds the image on the stdin line `image`; the picture is answered with what it shows and the weakest or missing part, and follow-ups reuse it until the screen is cleared.
- Audio level meter next to the Listening indicator: seven bars follow the sound arriving from the call (a `level` event every 100 ms, not kept in the event history), the dot pulses on speech, and after 8 s of silence it says "Listening, no sound" (a quick check for a missing audio permission).
- Optional pipeline system (off unless defined): with `~/.config/secondchair/pipeline.json` (`{"url": ...}`) and a token in `pipeline_token` (mode 600) or `SECONDCHAIR_PIPELINE_TOKEN`, Home lists the pipeline's scheduled interviews, a past session can be linked to its interview, and the user's own went-well and went-wrong text is written back on request. Without it nothing is called and nothing is shown.
- Coding mode reads a window by itself: `native/screen` (ScreenCaptureKit and on-device Vision text recognition) watches one window, reads it after it has stayed unchanged for 2 s (at most every 4 s), and the page offers Watch window, Read now (key R) and Stop. Video calls and secondchair are never read; only recognized text leaves the helper. Needs the Screen Recording permission once per Mac.
- Past sessions can be renamed (Rename on the session page, empty name goes back to the default); the name is stored in `session_titles.json` next to the settings, the logs are untouched.
- Coding and whiteboard interviews, first slice: paste the problem, your code or the last output into the new "Coding or whiteboard screen" box; only what is new gets an answer (approach and complexity for a new problem, a review for changed code, cause and fix for an error), spoken clarifications attach to the problem, tool profiles for CoderPad, HackerRank, CodeSignal, Excalidraw and others in `coding_tools.json`, tool names added to the speech hint.
- Follow-ups stay on the question they refine: a short clarification ("what if the logs are empty?", "can you elaborate?") is answered in a panel above the earlier answer, which stays on screen. "Next is a new topic" (N) and "New question" correct the guess.
- Home, call, past sessions and Settings pages with a sidebar; calendar import from iCal feeds; the rating bar is off by default and can be switched on in Settings.
- Interview practice session fixes: spoken-style answers in complete sentences, question detection after a lead-in
  sentence, 20 s segments, prompt-echo filter, live language switch from the dashboard badge, README with quick start.
- Live prompt: commands capped at 3 lines, follow-ups at 2, whole answer under 250 words (real answers ran
  600-900 tokens); an answer cut off after the headline is kept instead of failing.
- First measured API latency (CI runner, headline = first event): Haiku 5.5 1.0-1.1 s, Sonnet 5.5 1.2-1.7 s,
  Opus 5.5 1.8-2.5 s; full answers 4-9 s. Prices in `cost.py` verified; minimum cacheable prefix is 512 tokens
  on all three models.
- Live answers: thinking switched off per model family, 900 token budget (default thinking had used the whole 400 and cut the answer off).
- Live smoke and model-latency test (`tests/live`, manual `live` CI job, 0.25 USD cap) using the repo secret
  `ANTHROPIC_API_KEY`, which for now is a shared team key.
- API key configuration (`secondchair/credentials.py`): each user supplies their own key via `SECONDCHAIR_API_KEY`,
  `ANTHROPIC_API_KEY` or a `0600` key file (`SECONDCHAIR_API_KEY_FILE`, default `~/.config/secondchair/api_key`).
  Never read from argv, never logged; `/api/state` reports only the source.
- Knowledge base of interview questions with layered answers (`kb/`): schema, validator, SQLite FTS5
  index and lookup tool; entries in 25+ topics including Ansible, GPU/Triton and kernel tuning.
- Optional `approach` field: how to reason aloud, because interviewers judge reasoning.
- Language design for English, German and Italian, fixed per interview.
- Benchmark brief extended with streaming and capture candidates; prior-art notes.
- Networking research notes (`kb/research/`) and a large batch of networking entries.
- Project scaffold: `pyproject.toml`, shared types, system check plan (`docs/TEST-PLAN.md`).

- Engine scaffold: audio source, VAD endpointer, speech-to-text interface (scripted, faster-whisper, MLX),
  question gate (en/de/it), answer providers with an incremental JSON parser, cost meter, budget
  enforcement, pipeline, FastAPI/WebSocket server, dashboard.
- Tests: 141 unit tests, pipeline and browser E2E (23 passed, 2 skipped), fake Anthropic server.
- CI on a self-hosted runner: first green run 2026-10-26.

- `approach` (reasoning steps) added to all older KB entries; every entry now has one.
- Lookup evaluation set and tuned thresholds (`kb/eval/`): false-prepared on off-topic is 0; English top-3 79%,
  German/Italian about 40%, so translated aliases are the next lever.
- macOS: Core Audio tap helper (Swift, unbuilt), `TapSource`/`BlackHoleSource`, `calibrate` command, Mac CI job.

- KB gap fill: Git, GPU sharing/ROCm, cloud network services, transport second pass; 2,899 entries, all with `approach`.

### Fixed

- Simulation key-term score counted words that belong to the answer (for example `aws_ec2`) as terms the listener should have heard, which capped it near 20% for every speech model. It now counts only the terms the question contains.

- The version footer is part of the page flow at the very bottom, so it no longer covers answer text on a phone. The overnight harness stops when a language has no macOS voice, instead of speaking it with the default one.

- Overnight harness: voice names such as "Anna (German (Germany))" were not found, so German and Italian questions were spoken with the English default voice and recognition looked far worse than it is (`parse_voices`, with a test).
- Dashboard on a phone: the status text ("Listening, no sound") shrinks with an ellipsis and the level meter is hidden below 520 px, so nothing runs into the cost.
- Topic buttons ("About: ...") now appear only when a topic explains at least a fifth of the question; a Python garbage-collector question was offered kubernetes, observability-sre and git.
- Dashboard: while an answer is on its way the status line pulses and counts the seconds; the grey placeholder bars and the empty Approach/Commands box are gone. A question the KB knows nothing about (coverage under 5%) no longer offers topic buttons such as "terraform" for Dante.
- Claude subscription provider: thinking is switched off (as on the API path). A question outside the KB took 11 s to the first word because the CLI thought first (1,355 output tokens against about 530).
- Watching a window: one failed capture ("Failed to start stream due to audio/video capture failure") ended the watch. The helper now pauses and looks again, and gives up only after five failures in a row.
- Dashboard: the browser kept an old app.js beside the new page after an update ("null is not an object" on Start). Page and scripts are now sent with no-cache, and the Approach/Detail/Commands headings start hidden.
- Speech model warm-up failed on the Mac ("no Stream(cpu, 3) in current thread"): mlx work now runs on one dedicated thread, for the warm-up and for every line.
- Dashboard: Ask button was missing the id the script looks up (found by the first browser E2E run).

### Changed
- Dashboard (live view): the answer card comes first with a clearer hierarchy (heard question labelled, headline with an accent bar, dotted bullets, numbered approach steps, rating below the answer); on a wide window the typed-question box, screen reader, transcript and timings sit in a second column; the error bar is at the top and sticks; the ask row wraps instead of cutting a button; buttons, header and timing tiles are smaller; the left bar folds away (button or the [ key) and A- / A+ scale the answer text, both remembered per browser.
- Dashboard: the heard question is shown in full (it wrapped instead of being cut with "..."), and the approach, detail and commands are always visible: the "Show more (Space)" button and key are gone, so a call needs fewer clicks. Sections with nothing in them show no heading.
- Architecture doc: near-realtime budget, reasoning first, languages.
