"""Self-contained, printable views. Only our own template is executable."""

import json
from pathlib import Path

from .present import view


def document(reports):
    reports = {
        name: dict(r, view=view(r)) if r.get("checks") else r
        for name, r in reports.items()
    }
    data = json.dumps(
        reports, ensure_ascii=True, separators=(",", ":"), allow_nan=False
    )
    # Keep data inert even when a collection name contains a closing script tag.
    data = data.replace("&", r"\u0026").replace("<", r"\u003c").replace(">", r"\u003e")
    return (
        Path(__file__).with_name("viewer.html").read_text().replace("__REPORTS__", data)
    )
