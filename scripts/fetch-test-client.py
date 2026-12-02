#!/usr/bin/env python3
"""Fetch the optional, pinned lmaws SDK acceptance client (never used at runtime)."""
import json
import hashlib
import os
from pathlib import Path
import platform
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
LOCK = json.loads((ROOT / 'test-tools.lock.json').read_text())['lmaws']
HASHES = LOCK['sha256']
system = {'Linux': 'linux', 'Darwin': 'macos'}[platform.system()]
arch = {'aarch64': 'arm64', 'arm64': 'arm64', 'x86_64': 'x64', 'AMD64': 'x64'}[platform.machine()]
name = f'lmaws-{system}-{arch}'
path = ROOT / '.cache' / 'lmaws' / LOCK['version'] / name
path.parent.mkdir(parents=True, exist_ok=True)
if not path.exists():
    with urllib.request.urlopen(f"https://github.com/lmctl-ai/lmaws/releases/download/{LOCK['version']}/{name}", timeout=120) as response:
        path.write_bytes(response.read())
if hashlib.sha256(path.read_bytes()).hexdigest() != HASHES[f'{system}-{arch}']:
    raise SystemExit('lmaws checksum mismatch')
path.chmod(0o755)
if os.environ.get('GITHUB_ENV'):
    with open(os.environ['GITHUB_ENV'], 'a') as env:
        env.write(f'LMAWS_BINARY={path}\n')
print(path)
