"""Hand test: open the chemistry editor, print what comes back, reopen it with the same blob.

    python -m webhost.demo [--debug]

Needs the built host (build_webhost.ps1). Draw something and press Done; the editor
reopens with your drawing. Cancel (or close) the second window to stop.
"""
from __future__ import annotations

import sys
import threading

from webhost import WebHostClient, default_command


def main() -> int:
    client = WebHostClient(default_command(debug="--debug" in sys.argv))
    native = None
    try:
        for round_no in (1, 2):
            done = threading.Event()
            out = {}

            def submitted(r):
                out["r"] = r

            session = client.open_editor(
                "chemistry", native=native, title=f"Chemistry demo (round {round_no})",
                on_submitted=submitted, on_error=lambda m, fatal: print("error:", m, "(fatal)" if fatal else ""),
                on_closed=lambda reason: (print("closed:", reason), done.set()),
            )
            done.wait()
            r = out.get("r")
            if r is None or r.empty:
                print("nothing submitted")
                return 0
            print(f"changed={r.changed} native={len(r.native)} bytes svg={len(r.svg)} chars "
                  f"{r.text_format}={r.text!r} editor={r.editor_version}")
            if r.changed or native is None:
                native = r.native      # keep the old blob when nothing changed
        return 0
    finally:
        client.close()


if __name__ == "__main__":
    raise SystemExit(main())
