"""Tiện ích dùng chung cho các script CLI."""

import sys


def configure_utf8_output() -> None:
    """Ép stdout/stderr dùng UTF-8 để in tiếng Việt được trên console Windows."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", errors="replace")
