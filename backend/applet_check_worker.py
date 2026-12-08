#!/usr/bin/env python3
"""Run one local update snapshot for the tray applet and print one JSON result."""
from __future__ import annotations

import json
import logging
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

# Backend diagnostics go to stderr; stdout is reserved for the machine result.
logging.basicConfig(level=logging.WARNING, stream=sys.stderr)


def main() -> int:
    try:
        from backend.repo_sync import refresh_pending_updates_local
        ok, updates, error = refresh_pending_updates_local()
        result = {
            "ok": bool(ok),
            "updates": updates if isinstance(updates, list) else [],
            "error": str(error or ""),
        }
        print(json.dumps(result, ensure_ascii=False), flush=True)
        return 0 if ok else 1
    except BaseException as exc:
        print(json.dumps({"ok": False, "updates": [], "error": str(exc)},
                         ensure_ascii=False), flush=True)
        return 1


if __name__ == "__main__":
    _code = main()
    try:
        sys.stdout.flush()
        sys.stderr.flush()
    except Exception:
        pass
    # Salida inmediata: no esperar hilos de red colgados (ThreadPoolExecutor,
    # etc.) que retendrían al applet en "comprobando" tras tener ya el resultado.
    os._exit(_code)
