"""Allow `python -m evaluation.live` to invoke the CLI."""

from evaluation.live.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
