#!/usr/bin/env python3
"""zombie-cleanup: zcode-cjs uninjector for zcode-mod-kit.

Restores the original shutdown handler by removing the injected trigger.
Supports every known minified symbol generation (eNi <= 3.14.x, z7i 3.15.x,
TYi 3.16.2, RYi 3.16.3, Ios 3.17.2) and the pre-kit legacy unmarked patch.
"""
import argparse
import os
import re
import sys
from pathlib import Path

SLUG = "zombie-cleanup"
MARKER = b"zcode-zombie-cleanup"
ANCHOR_314 = b"f(),n(eNi(_))"
ANCHOR_315 = b"f(),n(z7i(_))"
ANCHOR_316 = b"f(),n(TYi(_))"
ANCHOR_3163 = b"f(),n(RYi(_))"
ANCHOR_3172 = b"f(),n(Ios(_))"
ANCHOR_3180 = b"d(),n(mgs(_))"
ANCHOR_3182 = b"d(),n(c0s(_))"
ANCHORS = (ANCHOR_314, ANCHOR_315, ANCHOR_316, ANCHOR_3163, ANCHOR_3172,
           ANCHOR_3180, ANCHOR_3182)

RUNTIME_DIR = Path(os.path.expanduser("~/.zcode/plugins/zombie-cleanup"))
CLEANUP_SCRIPT_NAME = "cleanup_mcp_zombies.ps1"
LAUNCHER_NAME = "launch-hidden.vbs"
LAUNCHER = str((RUNTIME_DIR / LAUNCHER_NAME).as_posix())
CLEANUP_SCRIPT = str((RUNTIME_DIR / CLEANUP_SCRIPT_NAME).as_posix())

# Path-agnostic, launcher-agnostic shape of the injected payload. Matching the
# exact current user's path is not enough: a payload injected under a different
# profile (or the pre-portability hardcoded one) carries a different -File
# argument and would stay behind forever, since uninstall is the only way to
# remove it. The launcher also changed (powershell -WindowStyle Hidden flashed a
# console window; conhost --headless does not), so both must be recognised or
# an older install can never be uninstalled.
PAYLOAD_RE = re.compile(
    rb"function\(\)\{try\{require\(\"child_process\"\)\.spawn\(\"\w+\","
    rb"\[[^\]]*\"-File\",\"[^\"]*cleanup_mcp_zombies\.ps1\"[^\]]*\],"
    # [^}]* so launcher-specific spawn options (windowsHide, cwd, ...) do not
    # stop an older payload from being recognised.
    rb"\{detached:true,stdio:\"ignore\"[^}]*\}\)\.unref\(\)\}"
    rb"catch\(e\)\{\}\}\(\)"
)


def _payload() -> bytes:
    """Current payload: wscript + launch-hidden.vbs (no window at all).

    `powershell -WindowStyle Hidden` flashed a console for ~5s, and
    `conhost --headless powershell` never survived being spawned from a
    job-owned parent, so neither ever ran the cleanup. The VBS launcher does.
    """
    args = ["//nologo", LAUNCHER, "powershell.exe", "-NoProfile",
            "-ExecutionPolicy", "Bypass", "-File", CLEANUP_SCRIPT,
            "-Tag", "zcode-exit", "-Trigger", "exit"]
    arr = b",".join(b'"' + a.encode("utf-8") + b'"' for a in args)
    return (b"function(){try{require(\"child_process\").spawn(\"wscript\",["
            + arr +
            b"],{detached:true,stdio:\"ignore\",windowsHide:true}).unref()}"
            b"catch(e){}}()")


POOLED = _payload()
LEGACY_314 = b"f()," + POOLED + b",n(eNi(_))"
LEGACY_315 = b"f()," + POOLED + b",n(z7i(_))"
LEGACY_316 = b"f()," + POOLED + b",n(TYi(_))"
LEGACY_3163 = b"f()," + POOLED + b",n(RYi(_))"
LEGACY_3172 = b"f()," + POOLED + b",n(Ios(_))"


def _strip_payloads(data: bytes) -> tuple[bytes, int]:
    """Remove every injected payload regardless of the -File path it carries.

    Two shapes exist:
      marked:  /*zcode-zombie-cleanup*/<payload>,<anchor>
      legacy:  f(),<payload>,<anchor>
    The anchoring punctuation is consumed so the original anchor stays intact.
    """
    removed = 0

    def drop_marked(m: re.Match) -> bytes:
        nonlocal removed
        removed += 1
        return b""

    data = re.sub(rb"/\*zcode-zombie-cleanup\*/" + PAYLOAD_RE.pattern + rb",",
                  drop_marked, data)
    # The unregister call's symbol rotates too (f on <=3.17.2, d on 3.18.0),
    # so the legacy shape match must not assume `f()`. Capture and replay it.
    data = re.sub(rb"([A-Za-z_$][\w$]*)\(\)," + PAYLOAD_RE.pattern + rb",",
                  lambda m: m.group(1) + b"(),", data)

    return data, removed


def stop_daemon() -> None:
    """Kill the resident cleanup loop via its lock file.

    The daemon writes its own PID to %TEMP%\\zcode-mcp-daemon.lock, so no
    process enumeration is needed. Best effort: a missing or stale lock is
    normal and must not fail the uninstall.
    """
    import os
    import tempfile
    from pathlib import Path as _Path

    lock = _Path(tempfile.gettempdir()) / "zcode-mcp-daemon.lock"
    if not lock.is_file():
        print(f"[{SLUG}] no resident daemon running")
        return
    try:
        pid = int(lock.read_text(encoding="ascii", errors="replace").strip())
        os.kill(pid, 9)
        print(f"[{SLUG}] resident daemon stopped (pid {pid})")
    except Exception as exc:                       # noqa: BLE001 - best effort
        print(f"[{SLUG}] warn: could not stop daemon: {exc}")
    finally:
        try:
            lock.unlink()
        except OSError:
            pass


def main() -> None:
    ap = argparse.ArgumentParser(description=f"{SLUG}: uninjector")
    ap.add_argument("--dir", default=None, help=argparse.SUPPRESS)
    ap.add_argument("--zcode-cjs", default=None, help="path to resources/glm/zcode.cjs")
    ap.add_argument("--install-root", default=None, help=argparse.SUPPRESS)
    args = ap.parse_args()
    if not args.zcode_cjs:
        print(f"[{SLUG}] missing --zcode-cjs path")
        sys.exit(1)
    tpath = Path(args.zcode_cjs).resolve()
    if not tpath.is_file():
        print(f"[{SLUG}] target file not found: {tpath}")
        sys.exit(1)
    data = tpath.read_bytes()

    new_data, removed = _strip_payloads(data)
    if removed == 0:
        # Fall back to exact-match passes for any anchor generation whose
        # surrounding text differs from the generalised shape.
        for anchor in ANCHORS:
            marked_insert = b"/*zcode-zombie-cleanup*/" + POOLED + b","
            if marked_insert + anchor in data:
                new_data = data.replace(marked_insert + anchor, anchor, 1)
                removed = 1
                break
            # The unregister symbol rotates (f on <=3.17.2, d on 3.18.0):
            # rebuild the legacy shape from the anchor's own prefix.
            prefix, _, rest = anchor.partition(b"(),n(")
            legacy = prefix + b"()," + POOLED + b",n(" + rest
            if legacy in data:
                new_data = data.replace(legacy, anchor, 1)
                removed = 1
                break

    if removed == 0:
        print(f"[{SLUG}] [SKIP] not injected")
        return
    if MARKER in new_data:
        print(f"[{SLUG}] [ERROR] marker still present after uninject")
        sys.exit(1)
    tpath.write_bytes(new_data)
    print(f"[{SLUG}] restored: cleanup trigger removed from shutdown handler")

    # Stop the resident daemon and remove the legacy hourly task BEFORE deleting
    # the script they point at. A leftover timer would otherwise keep firing at
    # a path that no longer exists.
    try:
        import subprocess
        subprocess.run(
            ["schtasks.exe", "/Delete", "/TN", "ZCode-MCP-Zombie-Cleanup", "/F"],
            capture_output=True, text=True, timeout=60,
            encoding="utf-8", errors="replace")
        print(f"[{SLUG}] legacy hourly task removed (if present)")
    except Exception as exc:                       # noqa: BLE001 - best effort
        print(f"[{SLUG}] warn: could not remove legacy task: {exc}")

    stop_daemon()

    # Remove the runtime files this module deployed. Leaving them behind means
    # a "removed" install still has a daemon pointing at a script that outlived
    # its module. Best effort: a locked file must not fail the uninstall, but
    # it must be reported.
    for name in ("cleanup_mcp_zombies.ps1", "mcp-cleanup-daemon.ps1",
                 LAUNCHER_NAME, "install-scheduled-task.ps1"):
        f = RUNTIME_DIR / name
        if f.is_file():
            try:
                f.unlink()
                print(f"[{SLUG}] removed runtime file: {f}")
            except OSError as exc:
                print(f"[{SLUG}] warn: could not remove {f}: {exc}")


if __name__ == "__main__":
    main()