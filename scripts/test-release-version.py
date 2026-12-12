#!/usr/bin/env python3
"""Automatic AWS simulator releases retain 0.2 and derive patch from run number."""
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parents[1]
current = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
match = re.fullmatch(r"(0\.2)\.(\d+)", current)
assert match, current
patch = int(match[2])

def derive(*args):
    return subprocess.check_output(["bash", ROOT / "scripts/derive-release-version.sh", *args], text=True).strip()

assert derive("--diagnostic") == current
assert derive("1") == f"0.2.{patch + 1}"
assert derive("19") == f"0.2.{patch + 19}"
assert derive("19") == f"0.2.{patch + 19}"

workflow = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
assert "branches: [main]" in workflow
# Release contract (2026-12-12): pushes to main build Linux/Windows and never
# release; a release comes only from a v* tag or a dispatch with release_tag.
assert "tags: ['v*']" in workflow
assert "release_tag:" in workflow
assert "refs/tags/v*" in workflow
version_step = workflow.split("- id: version", 1)[1].split("native:", 1)[0]
assert 'GITHUB_REF" == refs/heads/main' not in version_step, "a push to main must not release"
assert "derive-release-version.sh --diagnostic" in version_step
assert "release: ${{ steps.version.outputs.release }}" in workflow
assert "needs: [version, native, parity-ddb]" in workflow
assert "scripts/publish-release.sh" in workflow
assert "gh release create \"$tag\"" in (ROOT / "scripts/publish-release.sh").read_text(encoding="utf-8")
release_job = workflow.split("  release:", 1)[1]
assert release_job.count("\n    env:") == 1, "release job must have a single env mapping"
print("PASS awssim automatic version and tag-or-dispatch publisher contract")
