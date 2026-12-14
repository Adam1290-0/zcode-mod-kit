#!/usr/bin/env python3
"""zombie-cleanup: zcode-cjs injector for zcode-mod-kit.

Injects a fire-and-forget cleanup trigger into the CLI shutdown handler so
orphaned MCP child processes (wigolo / filesystem / memory / github /
sequential-thinking / acct.cjs) are killed when ZCode exits.

The injected code runs powershell cleanup_mcp_zombies.ps1 detached. The
anchor (shutdown handler body `f(),n(eNi(_))`) is byte-unique in the
clean 3.14.4 bundle; the patch is raw-byte and idempotent.
"""
import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

SLUG = "zombie-cleanup"
# Runtime home for the cleanup script. It must NOT point into this repository
# (the kit folder is movable and, for every other user, is somewhere else
# entirely) and it must NOT be an absolute path into one person's profile -
# the previous hardcoded C:/Users/<name>/... made the module silently do
# nothing on any other machine, because the spawned powershell simply failed
# to find the script.
RUNTIME_DIR = Path(os.path.expanduser("~/.zcode/plugins/zombie-cleanup"))
CLEANUP_SCRIPT_NAME = "cleanup_mcp_zombies.ps1"
DAEMON_SCRIPT_NAME = "mcp-cleanup-daemon.ps1"
# Task created by earlier module versions. Removed on sight: it flashed a
# console window every hour and its orphan rule could never match.
LEGACY_TASK_NAME = "ZCode-MCP-Zombie-Cleanup"
CLEANUP_SCRIPT = str((RUNTIME_DIR / CLEANUP_SCRIPT_NAME).as_posix())

# ZCode renames minified symbols between releases; the shutdown call shape is
# <unregister>(),n(<exitCodeForSignal>(_)) — both symbols change:
# eNi/f (<= 3.14.x) -> z7i (3.15.x) -> TYi (3.16.2) -> RYi (3.16.3)
# -> Ios (3.17.2) -> mgs/d (3.18.0) -> c0s/d (3.18.2) -> Rws/p (3.19.1).
# All known generations are supported; exactly one must match.
ANCHOR_314 = b"f(),n(eNi(_))"
ANCHOR_315 = b"f(),n(z7i(_))"
ANCHOR_316 = b"f(),n(TYi(_))"
ANCHOR_3163 = b"f(),n(RYi(_))"
ANCHOR_3172 = b"f(),n(Ios(_))"
ANCHOR_3180 = b"d(),n(mgs(_))"
ANCHOR_3182 = b"d(),n(c0s(_))"
ANCHOR_3191 = b"p(),n(Rws(_))"
ANCHOR_420 = b"p(),n(Q1s(_))"
ANCHORS = (ANCHOR_314, ANCHOR_315, ANCHOR_316, ANCHOR_3163, ANCHOR_3172,
           ANCHOR_3180, ANCHOR_3182, ANCHOR_3191, ANCHOR_420)
MARKER = b"zcode-zombie-cleanup"


def _payload_for(script: str) -> bytes:
    """The injected function(){}() snippet for a given script path.

    Launched through `conhost.exe --headless`: `powershell -WindowStyle Hidden`
    still creates the console window before applying the style, so the shutdown
    path flashed a window too (measured 2026-11-25). `--headless` was measured
    at 0 visible windows.
    """
    return (
        b"function(){try{require(\"child_process\").spawn(\"conhost\","
        b"[\"--headless\",\"powershell.exe\",\"-NoProfile\","
        b"\"-ExecutionPolicy\",\"Bypass\","
        b"\"-File\",\"" + script.encode() + b"\",\"-Tag\",\"zcode-exit\","
        b"\"-Trigger\",\"exit\"],"
        b"{detached:true,stdio:\"ignore\"}).unref()}catch(e){}}()"
    )


def _payload() -> bytes:
    """The injected snippet pointing at the portable runtime script."""
    return _payload_for(CLEANUP_SCRIPT)


# Any previously injected payload - whatever launcher it used (plain
# powershell with -WindowStyle Hidden, or the current conhost --headless) and
# whatever script path it pointed at. Every match is rewritten to the current
# payload, so old installs get both the portable path AND the non-flashing
# launcher on the next run. A payload already current matches and is replaced
# with identical bytes (no-op), so running twice is safe.
LEGACY_PAYLOAD_RE = re.compile(
    rb"function\(\)\{try\{require\(\"child_process\"\)\.spawn\(\"(\w+)\","
    rb"\[[^\]]*\"-File\",\"[^\"]*cleanup_mcp_zombies\.ps1\"[^\]]*\],"
    rb"\{detached:true,stdio:\"ignore\"\}\)\.unref\(\)\}catch\(e\)\{\}\}\(\)"
)


def migrate_legacy_payload(data: bytes) -> tuple[bytes, bool]:
    """Repoint an already-injected payload at the portable script path.

    Returns (new_data, changed). Handles both the marked form and the older
    unmarked patches. A payload already carrying the portable path matches the
    regex but is left untouched (replace with identical bytes is a no-op), so
    running twice is safe.
    """
    current = _payload()
    changed = False
    for m in list(LEGACY_PAYLOAD_RE.finditer(data)):
        found = m.group(0)
        if found != current:
            data = data.replace(found, current)
            changed = True
    return data, changed


# Pre-kit manual patch (scripts/patch_zcode_mcp_cleanup.py) injected the same
# payload WITHOUT the marker, wedged between f() and n(...). It is functionally
# identical; treat it as already-injected so a reinstall skips instead of
# failing on "anchor matched 0 times".
LEGACY_INSERT_314 = b"f()," + _payload() + b",n(eNi(_))"
LEGACY_INSERT_315 = b"f()," + _payload() + b",n(z7i(_))"
LEGACY_INSERT_316 = b"f()," + _payload() + b",n(TYi(_))"
LEGACY_INSERT_3163 = b"f()," + _payload() + b",n(RYi(_))"
LEGACY_INSERT_3172 = b"f()," + _payload() + b",n(Ios(_))"


def find_anchor(data: bytes) -> bytes:
    """Return the matching anchor bytes, or None when neither matches."""
    for anchor in ANCHORS:
        if data.count(anchor) >= 1:
            return anchor
    return None


def log(msg: str) -> None:
    print(f"[{SLUG}] {msg}")


def fail(msg: str, code: int = 1) -> None:
    log(f"[ERROR] {msg}")
    sys.exit(code)


def node_check(data: bytes) -> bool:
    with tempfile.NamedTemporaryFile("wb", suffix=".js", delete=False) as tf:
        tf.write(data)
        path = tf.name
    try:
        proc = subprocess.run(["node", "--check", path], capture_output=True,
                              text=True, timeout=120)
        if proc.returncode != 0:
            log(f"node --check failed: {proc.stderr[:500]}")
            return False
        return True
    except FileNotFoundError:
        log("node not found, skipping syntax check")
        return True
    finally:
        Path(path).unlink(missing_ok=True)


def deploy_script() -> Path:
    """Copy the cleanup script into the persistent runtime dir.

    The injected powershell call has to resolve on every machine, so the
    script ships with the module and is copied somewhere stable rather than
    being referenced from a per-user path in the repo.
    """
    src = Path(__file__).resolve().parent / "assets" / CLEANUP_SCRIPT_NAME
    if not src.is_file():
        fail(f"cleanup script asset missing: {src}")
    RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    dst = RUNTIME_DIR / CLEANUP_SCRIPT_NAME
    shutil.copy2(src, dst)
    log(f"deployed cleanup script -> {dst}")

    # Ship it unconditionally: verify.py requires this file to exist, so a
    # missing asset would make verify fail forever and (worse) make uninstall
    # read the module as "not injected" and skip the cjs cleanup. A missing
    # asset is a broken checkout, not a reason to degrade silently.
    daemon_src = (Path(__file__).resolve().parent / "assets"
                  / DAEMON_SCRIPT_NAME)
    if not daemon_src.is_file():
        fail(f"daemon script asset missing: {daemon_src}")
    daemon_dst = RUNTIME_DIR / DAEMON_SCRIPT_NAME
    shutil.copy2(daemon_src, daemon_dst)
    start_daemon(daemon_dst)
    return dst


def start_daemon(daemon: Path) -> None:
    """Start the resident cleanup loop with no visible window.

    Why not a scheduled task: `powershell -WindowStyle Hidden` creates the
    console window before applying the style, so a task entry flashes a window
    on every run (measured 2026-11-25: 1 visible window, ~5s, every hour).
    `conhost.exe --headless` was measured at 0 visible windows, and a resident
    loop leaves no Task Scheduler trace at all.

    Idempotent: the daemon holds a lock file and exits immediately when another
    instance is alive, so repeated installs do not stack loops.
    """
    try:
        subprocess.Popen(
            ["conhost.exe", "--headless", "powershell.exe", "-NoProfile",
             "-ExecutionPolicy", "Bypass", "-File", str(daemon)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "DETACHED_PROCESS", 0),
            close_fds=True,
        )
        log("resident cleanup daemon started (no window)")
    except Exception as exc:                      # noqa: BLE001 - best effort
        log(f"warn: could not start cleanup daemon: {exc}")


def remove_legacy_scheduled_task() -> None:
    """Delete the hourly scheduled task this module used to create.

    That task flashed a console window on every run and its orphan rule could
    never match, so it is removed on sight. Failure is logged, never fatal.
    """
    try:
        proc = subprocess.run(
            ["schtasks.exe", "/Delete", "/TN", LEGACY_TASK_NAME, "/F"],
            capture_output=True, text=True, timeout=60,
            encoding="utf-8", errors="replace",
        )
        if proc.returncode == 0:
            log(f"removed legacy scheduled task {LEGACY_TASK_NAME}")
    except Exception:                             # noqa: BLE001 - best effort
        pass


def main() -> None:
    ap = argparse.ArgumentParser(description=f"{SLUG}: inject cleanup trigger")
    ap.add_argument("--dir", default=None, help=argparse.SUPPRESS)
    ap.add_argument("--zcode-cjs", default=None, help="path to resources/glm/zcode.cjs")
    ap.add_argument("--install-root", default=None, help=argparse.SUPPRESS)
    args = ap.parse_args()
    if not args.zcode_cjs:
        fail("missing --zcode-cjs path")
    tpath = Path(args.zcode_cjs).resolve()
    if not tpath.is_file():
        fail(f"target file not found: {tpath}")
    log(f"target: {tpath}")
    remove_legacy_scheduled_task()
    deploy_script()
    data = tpath.read_bytes()

    # Migrate payloads that still point at a per-user hardcoded script path.
    # Must run BEFORE the idempotency gates, otherwise an old install skips
    # forever and the module stays dead on machines that are not the author's.
    data, migrated = migrate_legacy_payload(data)
    if migrated:
        if not node_check(data):
            fail("syntax check failed while migrating legacy payload; nothing written", 3)
        tpath.write_bytes(data)
        log("migrated injected payload to the portable runtime script path")

    if MARKER in data:
        log("[SKIP] already injected")
        return

    # Pre-kit manual patches: payload present without the marker (either
    # minified-symbol generation). Functionally identical — accept and SKIP.
    for legacy in (LEGACY_INSERT_314, LEGACY_INSERT_315, LEGACY_INSERT_316,
                   LEGACY_INSERT_3163, LEGACY_INSERT_3172):
        if legacy in data:
            log("[SKIP] legacy unmarked patch detected; functionally identical, "
                "leaving as-is")
            return

    anchor = find_anchor(data)
    if anchor is None or data.count(anchor) != 1:
        log("anchor probe: " + " ".join(
            f"{anchor[6:9].decode()}-version={data.count(anchor)}"
            for anchor in ANCHORS))
        fail("anchor matched 0 or >1 times (expected exactly 1); "
             "refusing to inject (version drift?)", 2)

    insert = b"/*zcode-zombie-cleanup*/" + _payload() + b","
    new = data.replace(anchor, insert + anchor, 1)

    if not node_check(new):
        fail("syntax check failed; nothing written", 3)
    if MARKER not in new:
        fail("post-inject marker check failed; nothing written", 4)

    tpath.write_bytes(new)
    log("injected: cleanup trigger added to CLI shutdown handler")


if __name__ == "__main__":
    main()