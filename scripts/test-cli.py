#!/usr/bin/env python3
"""CLI contract checks, for native and JVM launchers."""
import os
import tempfile
import json
from pathlib import Path
import subprocess
import sys

root = Path(__file__).resolve().parents[1]
command = sys.argv[1:] or [str(root / 'dist' / 'awssim')]

def run(args, code=0, env=None):
    p = subprocess.run(command + args, capture_output=True, text=True, timeout=30, env=env)
    assert p.returncode == code, (args, p.returncode, p.stdout, p.stderr)
    return p.stdout

assert run(['--version']).strip() == 'awssim ' + (root / 'VERSION').read_text().strip() + ' (floci 2.3.0)'
assert '127.0.0.1' in run(['--help'])
for args in [[], ['bogus'], ['serve', '--port'], ['serve', '--port', '0'],
             ['serve', '--port', '65536'], ['serve', '--port', 'x'],
             ['serve', '--wat', 'x'], ['start', '--data-dir', ''],
             ['serve', '--port', '1234', '--port', '1235']]:
    assert json.loads(run(args, 2))['ok'] is False
with tempfile.TemporaryDirectory(prefix='awssim-cli-') as tmp:
    config = Path(tmp) / 'auth.json'
    config.write_text('{"credentials":[{"accessKeyId":"test","secretAccessKey":"test"}]}')
    clean = {k: v for k, v in os.environ.items() if not k.startswith('SIM_')}
    for args, env in [
        (['serve', '--auth', 'open', '--auth-config', str(config)], clean),
        (['serve', '--auth', 'open', '--auth-config', str(config) + '.missing'], clean),
        (['serve', '--auth-config', str(config)], clean),
        (['serve'], {**clean, 'SIM_AUTH': 'open', 'SIM_AUTH_CONFIG': str(config)}),
    ]:
        result = json.loads(run(args, 2, env))
        assert result == {'ok': False, 'error': {'kind': 'usage', 'message': 'auth config requires --auth enforce'}}, result
print('CLI: 15 checks passed')
