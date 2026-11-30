# Contributing

Issues and pull requests are welcome.

## Setup

```bash
python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/pytest
```

Unit tests mock LabVIEW and run anywhere. Changes that touch LabVIEW behaviour also need the end-to-end check on a
Linux machine with LabVIEW 2026 Q3 or newer:

```bash
.venv/bin/python -m tools.live_check
```

## Guidelines

- Each tool is a plain function in `lvmcp/server.py` registered in `TOOLS`; its docstring is what the AI client
  reads, so keep it exact and short.
- New LabVIEW knowledge an AI client needs (terminal orders, value formats, recipes) goes into `lvmcp/guide.md`.
- Helper VIs are built by code at first use and cached; prefer that over committing new VIs to `lvmcp/vendor/`.
- VIs in `lvmcp/vendor/` are saved with LabVIEW 2026; do not re-save them with a newer version unless the release notes say
  so.
