# Install secondchair with your Claude

Copy the text in the box below, open Claude Code (`claude`) in any folder on the machine where the calls happen, paste it and
press enter. Claude installs secondchair, checks it, and tells you what is left for you to do. It asks before anything that
needs your decision.

```text
Install secondchair on this machine and get it running. secondchair is an open-source (Apache-2.0) local-first assistant for
calls and meetings: https://github.com/northstage/secondchair . Read its README.md and docs/SETUP-NEW-USER.md after you clone it,
and follow them instead of guessing.

Do this in order, and tell me in one line what you did after each step:

1. Detect the system (macOS on Apple Silicon, or Linux) and say what you found. Stop and tell me if it is neither.
2. Check what is missing: git, Python 3.12 (or uv), and on a Mac the Xcode command line tools. Tell me what you want to install
   and ask before installing system software. Never use sudo without asking me first.
3. Clone https://github.com/northstage/secondchair into ~/secondchair (git clone, no login needed). If it is already there,
   run git pull --ff-only instead.
4. Mac: run ~/secondchair/scripts/install-mac.sh. Linux: create the virtual environment with Python 3.12 and run
   .venv/bin/pip install -e ".[stt-linux]" inside ~/secondchair; for hearing a call it needs PipeWire or PulseAudio and the parec
   command (package pulseaudio-utils or pipewire-pulse).
5. Check that Claude Code is logged in on this machine (live answers use my own Claude login, never an API key). Do not create,
   request or store any API key, and do not use --provider api.
6. Start the server from my own desktop session with the start command the installer prints (Mac: add --launchagent only if I say
   yes). Do not use --assume-consent.
7. Verify: curl -s http://127.0.0.1:8765/api/state must answer, and the build shown must match git -C ~/secondchair rev-parse
   --short HEAD. If something fails, read docs/SETUP-NEW-USER.md section 8 and fix the cause. Do not retry blindly.
8. Copy ~/secondchair/skills/secondchair/SKILL.md to ~/.claude/skills/secondchair/SKILL.md (the Mac installer does it already) so
   you can start, update and fix secondchair later.
9. Finish with a short list for me: open http://127.0.0.1:8765, accept the consent dialog, press Start; on a Mac allow the
   audio-capture permission (System Settings, Privacy & Security, Screen & System Audio Recording, System Audio Recording Only)
   for the app that started the server; tell everyone on a call or in a room that it is transcribed.

Rules: install only into ~/secondchair and ~/.config/secondchair. Do not run the live tests or the quality eval (they cost
money). Do not send anything anywhere and do not turn on any optional setting (transcript upload, company logos, pipeline
system): they are off by default and stay off. Do not change anything that hides secondchair from other people on a call.
```

## What Claude will and will not do

- It clones the public repository over HTTPS and installs into `~/secondchair`. Nothing is uploaded; raw audio never leaves the machine.
- It uses your own Claude login for live answers. There is no API key to set up.
- It does not start listening: you accept the consent dialog and press Start yourself.

## Update

Paste this into Claude Code on the same machine:

```text
Update secondchair: git -C ~/secondchair pull --ff-only, then on a Mac rerun ~/secondchair/scripts/install-mac.sh, on Linux
rerun .venv/bin/pip install -e ".[stt-linux]" inside ~/secondchair. Restart the server the same way it was started, then check
that the build in curl -s http://127.0.0.1:8765/api/state matches git -C ~/secondchair rev-parse --short HEAD.
```

Other ways to install (Homebrew, Debian and Arch packages) are planned; see the issues labelled `packaging`.
