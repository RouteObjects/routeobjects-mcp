#!/usr/bin/env python3
"""Resolve the published SDK without changing the complete reviewed lock."""
import argparse
import json
from pathlib import Path
import subprocess

from pilot_provenance import require
from sdk_selection import load_selection, verify_sdk

root = Path(__file__).resolve().parents[1]
argparse.ArgumentParser(description=__doc__).parse_args()
selection = load_selection(root)
verify_sdk(root, selection, selection_only=True)
lock = root / 'Package.resolved'
original = lock.read_bytes()
state = root / '.build/workspace-state.json'
if state.exists():
    # An immutable build must not discard an operator's existing editable dependencies.
    dependencies = json.loads(state.read_bytes())['object']['dependencies']
    require(all(d['state']['name'] != 'edited' for d in dependencies),
            'Remove existing SwiftPM edits explicitly before configuring the pinned SDK.')
try:
    subprocess.run(['swift', 'package', '--force-resolved-versions', 'resolve'], cwd=root, check=True)
    require(lock.read_bytes() == original, 'Dependency lock changed during configuration.')
finally:
    if not lock.is_file() or lock.read_bytes() != original:
        lock.write_bytes(original)
require(load_selection(root) == selection, 'SDK selection changed during configuration.')
verify_sdk(root, selection)
print('Configured pinned SDK selection. Complete dependency lock retained.')
