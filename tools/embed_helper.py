#!/usr/bin/env python3
"""Embed agent-status.py into gokko-agent as a gzip+base64 constant.

Run this after editing agent-status.py:

    python3 tools/embed_helper.py
"""

from __future__ import annotations

import ast
import base64
import gzip
import re
import sys
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HELPER = ROOT / "agent-status.py"
INSTALLER = ROOT / "gokko-agent"
PATTERN = re.compile(r"HELPER_B64 = \(\n.*?\n\)\n", re.DOTALL)


def build_block(raw: bytes) -> str:
    blob = base64.b64encode(gzip.compress(raw, 9, mtime=0)).decode("ascii")
    body = "".join(f'    "{line}"\n' for line in textwrap.wrap(blob, 100))
    return f"HELPER_B64 = (\n{body})\n"


def embedded_bytes(source: str) -> bytes:
    for node in ast.parse(source).body:
        if isinstance(node, ast.Assign):
            targets = [t.id for t in node.targets if isinstance(t, ast.Name)]
            if targets == ["HELPER_B64"]:
                blob = ast.literal_eval(node.value)
                return gzip.decompress(base64.b64decode(blob, validate=True))
    raise SystemExit("HELPER_B64 assignment not found")


def main() -> int:
    raw = HELPER.read_bytes()
    text = INSTALLER.read_text(encoding="utf-8")
    if len(PATTERN.findall(text)) != 1:
        raise SystemExit("expected exactly one HELPER_B64 block in gokko-agent")
    new = PATTERN.sub(lambda _match: build_block(raw), text, count=1)
    if embedded_bytes(new) != raw:
        raise SystemExit("verification failed: embedded copy differs")
    INSTALLER.write_text(new, encoding="utf-8")
    print(f"embedded {len(raw)} bytes into {INSTALLER}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
