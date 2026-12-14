#!/usr/bin/env python3
"""usage-bar module - verify injection state (directory mode). Exit 0 = injected."""
import argparse
import os
import sys
from pathlib import Path

SLUG = "usage-bar"
LINE_ANCHOR = b'inject-main.cjs")'
RUNTIME_DIR = Path(os.path.expanduser("~/.zcode/plugins/usage-bar"))
RUNTIME_FILES = ("inject-main.cjs", "overlay.js", "zusage.py")


def main() -> int:
    ap = argparse.ArgumentParser(description=f"{SLUG}: verify injection state")
    ap.add_argument("--dir", required=True, help="extracted asar root")
    ap.add_argument("--zcode-cjs", default=None, help=argparse.SUPPRESS)
    ap.add_argument("--install-root", default=None, help=argparse.SUPPRESS)
    args = ap.parse_args()

    entry = Path(args.dir) / "out" / "main" / "index.js"
    if not entry.is_file():
        print(f"[{SLUG}] not injected (no index.js)")
        return 1
    data = entry.read_bytes()
    if LINE_ANCHOR not in data:
        print(f"[{SLUG}] not injected")
        return 1

    # The line must point at THIS user's runtime dir. A profile rename or a move
    # to another machine leaves an old file:// URI in the asar; the marker still
    # matches, so the old check reported "injected" while the loader imported a
    # path that no longer exists and the statusbar silently never appeared.
    import re
    m = re.search(rb'import\("([^"]+inject-main\.cjs)"\)', data)
    want_uri = (RUNTIME_DIR / "inject-main.cjs").as_uri().encode()
    if not m:
        print(f"[{SLUG}] STALE: injection line present but its URI is unreadable")
        return 2
    if m.group(1) != want_uri:
        print(f"[{SLUG}] STALE: injection line points at {m.group(1).decode()} "
              f"(expected {want_uri.decode()})")
        return 2

    # The injected line only points at the runtime dir. If those files are
    # missing or stale the module is broken while still reading as "injected",
    # and the skip gate would never re-deploy an updated overlay.
    assets = Path(__file__).resolve().parent / "assets"
    ok = True
    stale = False
    for name in RUNTIME_FILES:
        p = RUNTIME_DIR / name
        if not p.is_file():
            print(f"[{SLUG}] FAIL: runtime file missing: {p}")
            ok = False
            continue
        src = assets / name
        if src.is_file() and p.read_bytes() != src.read_bytes():
            print(f"[{SLUG}] STALE: runtime file differs from assets: {p}")
            stale = True
    if not ok:
        return 1
    if stale:
        return 2
    print(f"[{SLUG}] injected (runtime OK)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
