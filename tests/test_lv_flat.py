import subprocess
import sys
from pathlib import Path
from lvmcp import lv_flat


def test_vendored_lv_flat_selftest():
    root = Path(__file__).resolve().parents[1]
    r = subprocess.run([sys.executable, str(root / "tests" / "lv_flat_selftest.py")], cwd=root,
                       capture_output=True, text=True, env={"PYTHONPATH": str(root)})
    assert r.returncode == 0, r.stdout + r.stderr


def test_refnum_decodes_as_cookie():
    td = lv_flat.TD(0x70, 0)
    assert lv_flat.dec_data(td, bytes.fromhex("C7A01D20"), 0) == ("ref:c7a01d20", 4)


def test_path_round_trips():
    td = lv_flat.TD(0x32, 0)
    raw = lv_flat.enc_data(td, ("str", "/home/user/x.txt"))
    assert raw[:4] == b"PTH0" and lv_flat.dec_data(td, raw, 0) == ("/home/user/x.txt", len(raw))
    assert lv_flat.dec_data(td, bytes.fromhex("505448300000000400000000"), 0) == ("", 12)
