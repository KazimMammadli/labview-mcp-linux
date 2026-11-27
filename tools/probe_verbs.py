"""Ask Bridge.vi which Gateway verbs behind lvmcp tools are implemented; writes lvmcp/verbs.json."""
import json
from pathlib import Path

from lvmcp.client import send
from lvmcp.server import TOOLS, VERBS_FILE

vi = str(Path("~/.cache/lvmcp-spike/probe.vi").expanduser())
send("newvi", "", vi)
verbs = {v: "not implemented" not in send(v, vi) for v in TOOLS.values() if v}
VERBS_FILE.write_text(json.dumps(verbs, indent=1) + "\n")
print(verbs)
