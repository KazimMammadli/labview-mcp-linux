from pathlib import Path

import pytest

from lvmcp import catalog


@pytest.fixture
def lv(tmp_path):
    for rel in ("vi.lib/addons/pid/pid.llb/PID.vi", "vi.lib/addons/pid/pid.llb/PID Advanced.vi",
                "vi.lib/Utility/error.llb/Simple Error Handler.vi", "vi.lib/a/Twin.vi", "vi.lib/b/Twin.vi",
                "vi.lib/a/Gains.ctl", "examples/Control/PID Demo.vi", "vi.lib/a/readme.txt"):
        f = tmp_path / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(b"")
    return tmp_path


def test_search_finds_palette_and_library_items(lv):
    hits = catalog.search("pid", root=lv)
    assert [h[0] for h in hits][:2] == ["PID.vi", "PID Advanced.vi"]
    assert ("PID Demo.vi", "example", str(lv / "examples/Control/PID Demo.vi")) in hits
    assert catalog.search("while loop", root=lv)[0] == ("While Loop #1", "palette", "any:2003")
    assert catalog.search("error handler", root=lv)[0][0] == "Simple Error Handler.vi"
    assert all(h[0] != "readme.txt" for h in catalog.search("readme", root=lv))


def test_resolve_vi_by_name(lv):
    assert catalog.resolve_vi("PID", root=lv) == lv / "vi.lib/addons/pid/pid.llb/PID.vi"
    assert catalog.resolve_vi("Gains.ctl", root=lv) == lv / "vi.lib/a/Gains.ctl"
    assert catalog.resolve_vi("nothing", root=lv) is None
    with pytest.raises(ValueError, match="b/Twin.vi"):
        catalog.resolve_vi("Twin", root=lv)


def test_unplaceable_palette_entries_are_marked_and_ranked_last(lv, monkeypatch):
    monkeypatch.setattr(catalog, "PLACEABLE", {"Waveform Chart": "ERROR 1061", "Waveform Chart (modern)": True})
    hits = catalog.search("waveform chart", root=lv)
    assert hits[0] == ("Waveform Chart (modern)", "palette", "any:21717")
    assert ("Waveform Chart", "palette (cannot be placed: ERROR 1061)", "any:21010") in hits


def test_search_ignores_install_path_words(lv):
    assert catalog.search("natinst", root=lv) == [] and catalog.search("", root=lv) == []
