"""Small, dependency-free checks for the published project."""

from __future__ import annotations

import ast
import base64
import gzip
import re
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def embedded_helper() -> bytes:
    source = (ROOT / "gokko-agent").read_text(encoding="utf-8")
    for node in ast.parse(source).body:
        if isinstance(node, ast.Assign):
            targets = [t.id for t in node.targets if isinstance(t, ast.Name)]
            if targets == ["HELPER_B64"]:
                blob = ast.literal_eval(node.value)
                return gzip.decompress(base64.b64decode(blob, validate=True))
    raise AssertionError("HELPER_B64 not found in gokko-agent")


class ProjectTests(unittest.TestCase):
    def test_embedded_helper_matches_source(self) -> None:
        self.assertEqual(embedded_helper(), (ROOT / "agent-status.py").read_bytes())

    def test_installer_help(self) -> None:
        result = subprocess.run(
            [sys.executable, str(ROOT / "gokko-agent"), "--help"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("install", result.stdout)
        self.assertIn("uninstall", result.stdout)

    def test_no_absolute_home_paths(self) -> None:
        for name in ("gokko-agent", "agent-status.py"):
            text = (ROOT / name).read_text(encoding="utf-8")
            self.assertIsNone(
                re.search(r"/home/[A-Za-z0-9._-]+", text),
                f"{name} contains an absolute home path",
            )

    def test_no_obvious_secrets(self) -> None:
        email = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
        for name in ("gokko-agent", "agent-status.py"):
            text = (ROOT / name).read_text(encoding="utf-8")
            self.assertIsNone(email.search(text), f"{name} contains an email address")
            for marker in ("gho_", "ghp_", "sk-", "ses_"):
                self.assertNotIn(marker, text, f"{name} contains {marker!r}")


if __name__ == "__main__":
    unittest.main()
