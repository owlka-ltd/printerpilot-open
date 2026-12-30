"""python -m printerpilot_hub.llm.evals --provider <id|fake>"""
from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

from ..errors import LLMError
from .runner import format_table, load_cases, run_all


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="printerpilot_hub.llm.evals")
    ap.add_argument("--provider", required=True, help="a configured provider id, or 'fake' (no network)")
    ap.add_argument("--cases", type=Path, help="alternative cases file")
    a = ap.parse_args(argv)
    if a.provider == "fake":
        from .fake import ScriptedProvider
        provider = ScriptedProvider()
    else:
        from ..config import LLMStore
        try:
            provider = LLMStore().provider(a.provider)
        except LLMError as e:
            print(f"{e.reason} {e.fix}", file=sys.stderr)
            return 2
    results = asyncio.run(run_all(provider, load_cases(a.cases)))
    print(format_table(results))
    return 0 if all(r.passed for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
