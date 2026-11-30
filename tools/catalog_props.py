"""Write lvmcp/properties.json and lvmcp/methods.json: every property and method of each class template in
lvmcp/vendor/tpl, read from LabVIEW with lvmcp/vendor/PropList.vi and lvmcp/vendor/MethodList.vi.
Run: .venv/bin/python -m tools.catalog_props [Class ...]"""
import json
import sys
import re
import shutil
from pathlib import Path

from lvmcp import server as s

CACHE = s.config.CACHE / "catalog"


def names(helper: str, target: str) -> list[str]:
    dst = CACHE / helper
    if not dst.exists():
        shutil.copy(s.VENDOR / helper, dst)
    vi = str(dst)
    s.open(vi)
    s.set_value(vi + "%Control|target", target)
    s.run(vi, 1.5)
    rows = re.findall(r'list_e_1="([^"]*)", list_e_2="([^"]*)", list_e_3="([^"]*)"', s.get_value(vi + "%Control|list"))
    s.close(vi)
    return [long for _, _, long in rows]


def main(only: list[str]):
    """Catalog every class template, or only the named ones (merged into the existing files)."""
    CACHE.mkdir(parents=True, exist_ok=True)
    props, meths = ({}, {}) if not only else (dict(s.PROPERTIES), dict(s.METHODS))
    for tpl in sorted(s.TPL.glob("*.vi")):
        if tpl.stem in ("Chain", "EventBase", "MoveBase") or (only and tpl.stem not in only):
            continue
        p, m = CACHE / f"p_{tpl.stem}.vi", CACHE / f"m_{tpl.stem}.vi"
        s.close(str(p))
        shutil.copy(tpl, p)
        props[tpl.stem] = names("PropList.vi", f"{p}%GObject|PN")
        s._invoke_base(tpl.stem, m)
        meths[tpl.stem] = names("MethodList.vi", f"{m}%GObject|IV")
        print(tpl.stem, len(props[tpl.stem]), len(meths[tpl.stem]), flush=True)
    if not only or "App" in only:  # the application: an Invoke Node on VI.vi's "Owning Application"
        m = CACHE / "m_App.vi"
        s._invoke_base("App", m)
        meths["App"] = names("MethodList.vi", f"{m}%GObject|IV")
        print("App", len(meths["App"]), flush=True)
    for name, data in (("properties", props), ("methods", meths)):
        (Path(s.__file__).with_name(f"{name}.json")).write_text(json.dumps(data, indent=0) + "\n")


if __name__ == "__main__":
    main(sys.argv[1:])
