"""Roda uma rodada de distribuicoes pelo terminal: python -m distribuicoes [--dry-run]."""

import sys

from . import runner

if __name__ == "__main__":
    r = runner.run(trigger="cli", dry_run="--dry-run" in sys.argv)
    sys.exit(0 if r.get("status") == "ok" else 1)
