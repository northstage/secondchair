# Security policy

secondchair runs on your own machine, listens to audio only after consent and an explicit Start, and keeps audio and
transcripts local. Please report anything that weakens that.

## What to report

- Audio, transcripts, keys or meeting links leaving the machine without the user turning that on.
- The consent step or the "Listening" indicator being bypassed or hidden.
- A way to read or write files or call internal addresses through the dashboard, the logo fetcher or the optional
  pipeline link (server-side request forgery, path traversal, cross-site scripting).
- Secrets (API keys, tokens) appearing in logs, state, argv or the repository.

## How to report

Use the private reporting form of this repository (Security tab, "Report a vulnerability") or write to devops+secondchair@northstage.io. Please do not open a public issue
for a vulnerability and do not include real recordings or keys in a report. We aim to answer within a week.

## Supported versions

The latest release on the main branch.

## Not a vulnerability, and not accepted as a feature

secondchair never hides from the people on a call, from screen sharing or from proctoring software. Requests to add
such features are declined (see CONTRIBUTING.md).
