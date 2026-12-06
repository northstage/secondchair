# Contributing to secondchair

Thanks for helping. secondchair is a local-first tool that listens to a call or a meeting, transcribes it on your machine
and, in interview mode, shows a short answer you can say aloud. Read `README.md` for the overview and
`docs/ARCHITECTURE.md` before changing the pipeline.

## Rules that do not change

- **Nothing that hides the tool.** No stealth window, no capture exclusion, no process disguise, nothing that helps it
  evade interviewers, screen sharing or proctoring software. Such pull requests are closed.
- **Consent and a visible Listening state.** Listening starts only after consent and an explicit Start. Everyone on a call
  or in a room must be told that it is transcribed.
- **Everything stays local.** Raw audio never leaves the machine. Anything that sends data out is opt-in, off by default and
  documented.
- **No personal data in the repository:** no real recordings or transcripts, no keys or meeting links, no names of real people or
  companies from real calls (use Acme and Example Corp), no addresses of private machines. `tests/unit/test_public_repo.py` checks
  part of this.

## Working with an AI coding assistant

`CLAUDE.md` is written for assistants such as Claude Code: setup, architecture, tests, conventions and the rules above. Point your
assistant at it. You stay responsible for what you submit: read the diff, run the tests, and do not paste real call content or keys into
a prompt. A maintainer may keep private notes in `CLAUDE.internal.md`; it is git-ignored and never part of the repository, so do not
reference it.

## Setup and tests

See `docs/SETUP-NEW-USER.md` and the "Setup" and "Tests and evals" sections of `CLAUDE.md`. Fast checks:

```bash
python3 kb/validate.py
.venv/bin/pytest tests/unit -q
```

Do not run the live or quality evals (`tests/live`, `scripts/quality_eval.py`): they spend real API money and need
`SECONDCHAIR_ALLOW_SPEND=1`.

## Pull requests

1. Branch from `main`; one change per pull request.
2. Add a test for every gate, parser, budget or filter change, and a line under "Unreleased" in `CHANGELOG.md`.
3. Match the surrounding code: small functions, type hints, short docstrings that say why.
4. Sign off your commits (`git commit -s`): this is the Developer Certificate of Origin (https://developercertificate.org), your statement
   that you may submit the change under the project's licence (Apache-2.0).
5. Knowledge base changes: keep `kb/validate.py` green, mark entries that depend on personal experience `needs_experience`, and record the
   source and its licence in `kb/sources.json`. Do not copy text from sources whose licence does not allow it.

## Licence

By contributing you agree that your contribution is licensed under the Apache License 2.0, as in `LICENSE`.
