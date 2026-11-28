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


def test_variant_decodes_its_inner_value():
    # a Tab Control's Value: a variant holding an EU32 with the page names, value 1
    data = bytes.fromhex("2600800000000001001F40170003065061676520310650616765203206506167652033000001540001"
                         "00000000000100000000")
    td = lv_flat.TD(0x53, 4)
    value, _ = lv_flat.dec_data(td, data, 0)
    assert value == "Page 2"


def test_empty_2d_array_decodes():
    assert lv_flat.reshape([], [0, 0]) == []
    assert lv_flat.reshape([], [0, 3]) == []
