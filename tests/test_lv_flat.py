import subprocess
import sys
from pathlib import Path


def test_vendored_lv_flat_selftest():
    root = Path(__file__).resolve().parents[1]
    r = subprocess.run([sys.executable, str(root / "tests" / "lv_flat_selftest.py")], cwd=root,
                       capture_output=True, text=True, env={"PYTHONPATH": str(root)})
    assert r.returncode == 0, r.stdout + r.stderr
