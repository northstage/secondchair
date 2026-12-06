"""Command line: `secondchair serve`, `secondchair kb-check`, `secondchair version`."""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

from secondchair import usersettings
from secondchair.server import Config, _version, create_app, is_loopback

KB_DIR = Path(__file__).resolve().parent.parent / "kb"


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="secondchair", description="Live assistant for calls and meetings")
    sub = parser.add_subparsers(dest="command", required=True)

    serve = sub.add_parser("serve", help="run the local dashboard and the listening pipeline")
    serve.add_argument("--language", choices=["en", "de", "it"], default="en")
    serve.add_argument("--source", choices=["file", "device", "tap", "blackhole", "monitor", "mic"], default="file",
                       help="tap = macOS Core Audio tap helper, blackhole = BlackHole loopback via sounddevice, monitor = Linux speaker monitor via parec, mic = the default microphone (meetings in the room)")
    serve.add_argument("--audio", dest="audio_path", help="audio file to replay when --source file")
    serve.add_argument("--realtime", action="store_true", help="replay the audio at real speed")
    serve.add_argument("--stt", default="faster-whisper", help="speech-to-text backend")
    serve.add_argument("--model", default="claude-sonnet-5-5", help="Claude model for live answers")
    serve.add_argument("--provider", choices=["api", "claude-cli"], default=None,
                       help="live answers through the Claude CLI on your subscription (default, no key, no API spend) or, only when asked for, the Anthropic API (a key, billed; faster first words). Without the flag: \"provider\" in ~/.config/secondchair/settings.json, else claude-cli; training always uses claude-cli")
    serve.add_argument("--host", default="127.0.0.1", help="bind address; 0.0.0.0 serves the local network, which has no login")
    serve.add_argument("--mode", choices=["interview", "transcribe"], default="interview",
                       help="transcribe: show and save the transcript only, no answers")
    serve.add_argument("--purpose", choices=["live", "training"], default="live",
                       help="training: practice and simulation, logs go to a training folder, needs --provider claude-cli (no API spend)")
    serve.add_argument("--screenshots", action="store_true",
                       help="take 5 screenshots of the whole screen during a live call, kept beside the answer log (needs the Screen Recording permission)")
    serve.add_argument("--transcript-dir", help="transcribe mode: folder for the transcript files (default ~/Documents/secondchair/transcripts)")
    serve.add_argument("--assume-consent", action="store_true",
                       help="skip the consent dialog (you confirm recording is permitted); Start is still required")
    serve.add_argument("--vocab", help="transcribe mode: comma-separated names and terms the speech model should know")
    serve.add_argument("--stt-model", help="transcribe mode, mlx: Whisper model repo (default whisper-large-v3-turbo)")
    serve.add_argument("--log-dir", help="interview mode: folder for the answer and rating log (default ~/Documents/secondchair/interviews)")
    serve.add_argument("--no-log", action="store_true", help="interview mode: do not write the answer log")
    serve.add_argument("--port", type=int, default=8765)
    serve.add_argument("--kb", dest="kb_path", help="knowledge-base index (default kb/build/kb.sqlite)")

    calibrate = sub.add_parser("calibrate", help="benchmark speech models on this machine and write the defaults")
    calibrate.add_argument("--clips", help="directory of 16 kHz or any WAV clips (default tests/fixtures/speech)")
    calibrate.add_argument("--config-path", help="config file to write (default ~/.config/secondchair/config.json)")
    calibrate.add_argument("--dry-run", action="store_true", help="measure and print, do not write the config")
    calibrate.add_argument("--answer-ratings", help="JSON {model: human rating 1-5}; a model needs a rating of at least 4 to be chosen on speed")
    calibrate.add_argument("--answer-models", action="store_true", help="also measure answer-model time to first token (needs ANTHROPIC_API_KEY)")

    sub.add_parser("kb-check", help="validate kb/entries against the schema and readability budgets")
    sub.add_parser("version", help="print the version")
    return parser


def _provider(args: argparse.Namespace) -> str:
    """The flag wins; otherwise the personal setting, except for training, which never spends API money."""
    if args.provider:
        return args.provider
    if args.purpose == "training":
        return "claude-cli"
    return usersettings.provider(usersettings.default_path())


def _serve(args: argparse.Namespace) -> int:
    if not is_loopback(args.host):
        print(f"note: {args.host} is reachable from the network and has no login; use it only on a network you control", file=sys.stderr)
    if args.source == "file" and not args.audio_path:
        print("--source file needs --audio PATH", file=sys.stderr)
        return 2
    config = Config(
        host=args.host,
        port=args.port,
        language=args.language,
        source=args.source,
        audio_path=args.audio_path,
        stt=args.stt,
        model=args.model,
        provider=_provider(args),
        kb_path=args.kb_path,
        replay_realtime=args.realtime,
        mode=args.mode,
        purpose=args.purpose,
        screenshots=args.screenshots,
        interview_log_dir=None if args.no_log else (args.log_dir or str(Path.home() / "Documents" / "secondchair" / "interviews")),
        vocab=args.vocab,
        stt_model=args.stt_model,
        assume_consent=args.assume_consent,
        transcript_dir=args.transcript_dir,
    )
    import uvicorn  # imported here so `version` and `kb-check` stay light

    app = create_app(config)
    print(f"secondchair {_version()} on http://{args.host}:{args.port}/ (language {args.language}, answers via {config.provider})")
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")
    return 0


def _kb_check() -> int:
    validate = KB_DIR / "validate.py"
    if not validate.is_file():
        print(f"knowledge base not found at {KB_DIR} (installed package without the kb/ directory?)", file=sys.stderr)
        return 2
    result = subprocess.run([sys.executable, "-I", str(validate)], cwd=KB_DIR, check=False)
    return result.returncode


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    if args.command == "serve":
        return _serve(args)
    if args.command == "kb-check":
        return _kb_check()
    if args.command == "calibrate":
        from secondchair.calibrate import run_calibrate  # lazy: keeps other commands light

        return run_calibrate(args)
    print(_version())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
