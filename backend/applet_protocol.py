"""JSON result framing for the tray applet's isolated check worker."""
from __future__ import annotations

import json
from typing import Optional


def decode_worker_result(output: str) -> Optional[dict]:
    """Return the last well-formed result record from worker stdout."""
    for line in reversed((output or "").splitlines()):
        try:
            result = json.loads(line)
        except (TypeError, ValueError):
            continue
        if isinstance(result, dict) and isinstance(result.get("ok"), bool):
            return result
    return None
