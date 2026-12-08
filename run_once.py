"""
Roda uma rodada do pipeline pelo terminal (uso local ou debug no Railway).

    python run_once.py                 # rodada completa (grava no lake)
    python run_once.py --dry-run       # calcula o delta e faz rollback
    python run_once.py --skip-lake --out saida/   # so steps 1-2.1, salva o CSV
"""

import argparse
import json
import sys

from pipeline import runner


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="nao grava no lake (rollback no fim)")
    ap.add_argument("--skip-lake", action="store_true", help="para depois do Step 2.1")
    ap.add_argument("--out", help="pasta para salvar o CSV de saida do Step 2.1")
    args = ap.parse_args()

    run = runner.run_pipeline(trigger="cli", dry_run=args.dry_run, skip_lake=args.skip_lake, out_dir=args.out)
    print(json.dumps({k: v for k, v in run.items() if k != "log"}, ensure_ascii=False, indent=2))
    return 0 if run.get("status") == "ok" else 1


if __name__ == "__main__":
    sys.exit(main())
