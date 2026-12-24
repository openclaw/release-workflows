#!/usr/bin/env python3
"""Exercise the shared-workflow trust check through its executable entry point."""

from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent.parent
CALLEE = 'openclaw/release-workflows/.github/workflows/release-source.yml'
PIN = 'e8219d04aef4d5ce2257d8adb1625da9b6de3339'

with tempfile.TemporaryDirectory() as directory:
    root = Path(directory)
    shutil.copytree(ROOT / '.github/workflows', root / '.github/workflows')
    shutil.copytree(ROOT / 'examples', root / 'examples')
    for relative, jobs in [
        ('examples/quoted.yml', 'jobs:\n  release:\n    "uses": {callee}@{ref}\n'),
        ('examples/.yml', 'jobs:\n  release:\n    uses: {callee}@{ref}\n'),
        ('examples/float.yml', 'env:\n  MISSING_VALUE: .nan\njobs:\n  release:\n    uses: {callee}@{ref}\n'),
        ('examples/case.yml', 'JOBS:\n  release:\n    USES: {callee}@{ref}\n'),
        ('examples/typed-ids.yml', 'jobs:\n  on:\n    uses: {callee}@{ref}\n  yes:\n    uses: {callee}@{pin}\n'),
        ('examples/nested/caller.yml', 'jobs:\n  release:\n    uses: {callee}@{ref}\n'),
    ]:
        caller = root / relative
        caller.parent.mkdir(parents=True, exist_ok=True)
        for ref, expected in [('v1', 1), (PIN, 0)]:
            caller.write_text('name: Pin policy\non: workflow_dispatch\n' + jobs.format(callee=CALLEE, ref=ref, pin=PIN))
            result = subprocess.run(
                [sys.executable, str(ROOT / 'scripts/validate-workflow-contracts.py')],
                cwd=root, text=True, capture_output=True,
            )
            if result.returncode != expected or expected and 'uses an unpinned shared release workflow' not in result.stderr:
                raise SystemExit(f'{relative}@{ref}: expected {expected}, got {result.returncode}\n{result.stderr}')
        caller.unlink()

print('shared workflow pin contracts passed')
