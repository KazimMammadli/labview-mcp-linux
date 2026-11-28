"""Ask Bridge.vi which Gateway verbs behind lvmcp tools are implemented; writes lvmcp/verbs.json."""
import json

from lvmcp import config
from lvmcp.client import send
from lvmcp.server import TOOLS, VERBS_FILE

if __name__ == "__main__":
    vi = str(config.CACHE / "probe.vi")
    send("newvi", "", vi)
    verbs = {v: "not implemented" not in send(v, vi) for v in TOOLS.values() if v}
    VERBS_FILE.write_text(json.dumps(verbs, indent=1) + "\n")
    print(verbs)
