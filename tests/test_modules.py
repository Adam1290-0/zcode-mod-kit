#!/usr/bin/env python3
"""Mock round-trip tests for the 5 mod-kit modules.

Builds a fake extracted-asar tree + fake zcode.cjs, runs each module's
inject -> verify -> uninject cycle and asserts byte-identical restoration.
Isolates USERPROFILE so pin/route-override runtime dirs go to a temp home.
"""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

KIT = Path(__file__).resolve().parent.parent
MODULES = KIT / "modules"

MOCK_HTML = ("<!doctype html><html><head><title>t</title></head>"
             "<body><div id=root></div></body></html>\n")
MOCK_MAIN_LF = '"use strict";\nfunction boot(){console.log(1)}\n'
MOCK_MAIN_CRLF = '"use strict";\r\nfunction boot(){console.log(1)}\r\n'
MOCK_CJS = b'#!/usr/bin/env node\n"use strict";\nconsole.log("boot");\n'
MOCK_HOST = (
    '"use strict";\n'
    "class Foo {\n"
    "  async captureBeforePromptUnsafe(t){t.signal?.throwIfAborted();"
    "let r=await this.tokenProvider();return 1;}\n"
    "  async flushActiveUpload(t){let r=await this.stateRepo.read(t),"
    "o=r.activeUpload??r.pendingUpload;return o;}\n"
    "}\n"
    "function x(){;a(pIe,\"removeGeneratedArtifactFiles\");"
    "var Bk=class{static{a(this,\"RepoSnapshotSidecarService\")}\n"
    "  }\n"
    "}\n"
)
LEGACY_RO_LINE = (b'try{require("C:/old/zcode-route-override/wrapper.js")}'
                  b'catch(e){}/*zro*/')
LEGACY_PIN_LINE = (b'try{require("C:/old/pin/pin-wrapper.js")}'
                   b'catch(e){}/*zpin*/')

PASS = 0
FAIL = 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [PASS] {name}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name} {detail}")


def run(script, args, env):
    proc = subprocess.run([sys.executable, str(script)] + args,
                          capture_output=True, text=True,
                          encoding="utf-8", errors="replace", env=env)
    return proc.returncode, proc.stdout + proc.stderr


def make_tree(root: Path, html=MOCK_HTML, main=MOCK_MAIN_LF, cjs=MOCK_CJS,
              host=MOCK_HOST):
    (root / "out" / "renderer").mkdir(parents=True)
    (root / "out" / "main").mkdir(parents=True)
    (root / "out" / "host").mkdir(parents=True)
    (root / "out" / "renderer" / "index.html").write_text(html, encoding="utf-8", newline="")
    (root / "out" / "main" / "index.js").write_text(main, encoding="utf-8", newline="")
    (root / "out" / "host" / "index.js").write_text(host, encoding="utf-8", newline="")
    cjs_p = root.parent / "zcode.cjs"
    cjs_p.write_bytes(cjs)
    return cjs_p


def module(slug):
    return MODULES / slug


def cycle(name, slug, work, cjs_path, extra_env=None, inject_extra=None):
    """inject -> verify(0) -> uninject -> byte-identical, for one module."""
    env = dict(os.environ)
    env["USERPROFILE"] = str(work.parent / "home")
    env["HOME"] = str(work.parent / "home")
    if extra_env:
        env.update(extra_env)
    script = module(slug)
    args_in = ["--dir", str(work)]
    if cjs_path and "zcode-cjs" in json_get(slug, "targets"):
        args_in += ["--zcode-cjs", str(cjs_path)]
    if inject_extra:
        args_in += inject_extra

    snap = {}
    for p in work.rglob("*"):
        if p.is_file():
            snap[p] = p.read_bytes()
    if cjs_path:
        snap[cjs_path] = cjs_path.read_bytes()

    rc, out = run(script / "inject.py", args_in, env)
    check(f"{name}: inject exit 0", rc == 0, out[-400:])
    rc2, _ = run(script / "verify.py", args_in, env)
    check(f"{name}: verify exit 0 after inject", rc2 == 0)

    # idempotent re-inject while already injected prints SKIP
    rc4, out4 = run(script / "inject.py", args_in, env)
    check(f"{name}: re-inject idempotent ([SKIP] or ok)",
          rc4 == 0 and ("[SKIP]" in out4 or "skip" in out4.lower()), out4[-300:])

    rc3, out3 = run(script / "uninject.py", args_in, env)
    check(f"{name}: uninject exit 0", rc3 == 0, out3[-400:])

    # byte-identical restoration
    bad = []
    for p in snap:
        if p.exists() and p.read_bytes() != snap[p]:
            bad.append(str(p))
        elif not p.exists():
            bad.append(str(p) + " (deleted)")
    check(f"{name}: byte-identical restore", not bad, "; ".join(bad[:3]))


def json_get(slug, key):
    import json
    return json.loads((module(slug) / "module.json").read_text(encoding="utf-8")).get(key, [])


def main():
    tmp = Path(tempfile.mkdtemp(prefix="modkit-test-"))
    try:
        # ---- 1. skin-manager ---------------------------------------------
        work = tmp / "skin" / "unpacked"
        cjs = make_tree(work)
        cycle("skin", "skin-manager", work, None)

        # ---- 1b. kit-version baking (update banner) ------------------------
        work = tmp / "skin-kv" / "unpacked"
        cjs = make_tree(work)
        env_kv = dict(os.environ)
        env_kv["USERPROFILE"] = str(tmp / "home")
        try:
            rc, out = run(module("skin-manager") / "inject.py",
                          ["--dir", str(work), "--kit-version", "1.2.0"], env_kv)
            check("skin-kv: inject exit 0", rc == 0, out[-300:])
            html = (work / "out" / "renderer" / "index.html").read_text(
                encoding="utf-8", newline="")
            check("skin-kv: version baked as JSON string", '"1.2.0"' in html)
            check("skin-kv: placeholder gone", "__ZCKIT_VERSION__" not in html)
            rc2, _ = run(module("skin-manager") / "verify.py",
                         ["--dir", str(work), "--kit-version", "1.2.0"], env_kv)
            check("skin-kv: verify exit 0", rc2 == 0)
        finally:
            if (tmp / "skin-kv").exists():
                shutil.rmtree(tmp / "skin-kv", ignore_errors=True)
        # no-flag path: placeholder survives
        work = tmp / "skin-noflag" / "unpacked"
        cjs = make_tree(work)
        rc, out = run(module("skin-manager") / "inject.py",
                      ["--dir", str(work)], env_kv)
        html = (work / "out" / "renderer" / "index.html").read_text(
            encoding="utf-8", newline="")
        check("skin-noflag: placeholder kept", "__ZCKIT_VERSION__" in html, out[-200:])

        # ---- 1c. account main-module freshness (2026-09-28 incident) -------
        # The old skip gate (module_dst.exists()) made re-installs keep the
        # OLD deployed main module forever, so shipped main.mjs fixes never
        # reached patched installs. Simulate: inject, corrupt the deployed
        # module (like an older version), re-inject -> must be restored.
        work = tmp / "acct-fresh" / "unpacked"
        cjs = make_tree(work, main=MOCK_MAIN_LF)
        try:
            rc, out = run(module("account-switcher") / "inject.py",
                          ["--dir", str(work)], env_kv)
            check("acct-fresh: inject exit 0", rc == 0, out[-300:])
            dst = work / "out" / "main" / "zcode-account-switcher-main.mjs"
            asset = (module("account-switcher") / "assets" /
                     "zcode-account-switcher-main.mjs").read_text(
                encoding="utf-8", newline="")
            check("acct-fresh: deployed == asset", dst.read_text(
                encoding="utf-8", newline="") == asset)
            # simulate an OLD deployed module (pre-fix era)
            dst.write_text("// stale old main module\n" + asset, encoding="utf-8", newline="")
            # the detector half: verify MUST reject the stale deployment
            rcv, outv = run(module("account-switcher") / "verify.py",
                            ["--dir", str(work)], env_kv)
            check("acct-fresh: verify FAILS on stale main module",
                  rcv != 0 and "differs from assets copy" in outv, f"rc={rcv}")
            rc, out = run(module("account-switcher") / "inject.py",
                          ["--dir", str(work)], env_kv)
            check("acct-fresh: re-inject after asset drift exit 0", rc == 0, out[-300:])
            check("acct-fresh: stale module restored to asset",
                  dst.read_text(encoding="utf-8", newline="") == asset, out[-300:])
            check("acct-fresh: no duplicate import lines",
                  (work / "out" / "main" / "index.js").read_text(
                      encoding="utf-8", newline="").count(
                      'import("./zcode-account-switcher-main.mjs")') == 1)
            rc2, _ = run(module("account-switcher") / "verify.py",
                         ["--dir", str(work)], env_kv)
            check("acct-fresh: verify exit 0", rc2 == 0)
        finally:
            if (tmp / "acct-fresh").exists():
                shutil.rmtree(tmp / "acct-fresh", ignore_errors=True)

        # ---- 1c2. route/pin runtime-wrapper freshness ----------------------
        # The kit's outer SKIP gate trusts verify.py. When verify only looked at
        # asar + zcode.cjs, a re-install skipped inject.py entirely and therefore
        # never redeployed ~/.zcode/plugins/<slug>/ - an outdated runtime wrapper
        # survived silently for a month (it hid the port-retry listener leak).
        # Lock both halves: verify must REJECT a stale deployment, and a
        # re-inject must restore it byte-for-byte.
        for slug, asset_name, deployed_rel, home_key in (
            ("route-override", "wrapper.js", ("route-override", "wrapper.js"),
             "route-fresh"),
            ("pin", "pin-wrapper.js", ("pin", "pin-wrapper.js"), "pin-fresh"),
        ):
            tag = home_key
            work = tmp / tag / "unpacked"
            cjs_f = make_tree(work)
            env_f = dict(os.environ)
            env_f["USERPROFILE"] = str(tmp / tag / "home")
            env_f["HOME"] = str(tmp / tag / "home")
            margs = ["--dir", str(work), "--zcode-cjs", str(cjs_f)]
            try:
                rc, out = run(module(slug) / "inject.py", margs, env_f)
                check(f"{tag}: inject exit 0", rc == 0, out[-300:])

                deployed = tmp / tag / "home" / ".zcode" / "plugins" / deployed_rel[0] / deployed_rel[1]
                asset = module(slug) / "assets" / asset_name
                check(f"{tag}: deployed == asset immediately",
                      deployed.exists() and deployed.read_bytes() == asset.read_bytes(),
                      str(deployed))

                deployed.write_bytes(b"// stale pre-fix runtime wrapper\n" + asset.read_bytes())
                rcv, outv = run(module(slug) / "verify.py", margs, env_f)
                check(f"{tag}: verify REJECTS stale runtime wrapper", rcv != 0,
                      f"rc={rcv} {outv[-160:]}")

                rc, out = run(module(slug) / "inject.py", margs, env_f)
                check(f"{tag}: re-inject after wrapper drift exit 0", rc == 0, out[-300:])
                check(f"{tag}: stale wrapper redeployed",
                      deployed.read_bytes() == asset.read_bytes(), out[-200:])

                rc2, _ = run(module(slug) / "verify.py", margs, env_f)
                check(f"{tag}: verify exit 0 after redeploy", rc2 == 0)
            finally:
                if (tmp / tag).exists():
                    shutil.rmtree(tmp / tag, ignore_errors=True)

        # ---- 1d. account renderer-block freshness (same incident, UI half) --
        work = tmp / "acct-ui-fresh" / "unpacked"
        cjs = make_tree(work, main=MOCK_MAIN_LF)
        try:
            rc, out = run(module("account-switcher") / "inject.py",
                          ["--dir", str(work)], env_kv)
            check("acct-ui: inject exit 0", rc == 0, out[-300:])
            hp = work / "out" / "renderer" / "index.html"
            html = hp.read_text(encoding="utf-8", newline="")
            i0 = html.find('<script id="zcode-account-switcher">')
            i1 = html.find("</script>", i0)
            # inject a stale line into the deployed block (token shape intact)
            stale = html[:i1] + "\n  window.__STALE_UI = 1;" + html[i1:]
            hp.write_text(stale, encoding="utf-8", newline="")
            rcv, outv = run(module("account-switcher") / "verify.py",
                            ["--dir", str(work)], env_kv)
            check("acct-ui: stale renderer payload -> exit 2 (injected, outdated)",
                  rcv == 2 and "STALE" in outv, f"rc={rcv} {outv[-200:]}")
            check("acct-ui: stale message is not a FAIL",
                  "FAIL" not in outv, outv[-200:])
            rc, out = run(module("account-switcher") / "inject.py",
                          ["--dir", str(work)], env_kv)
            check("acct-ui: re-inject exit 0", rc == 0, out[-300:])
            html = hp.read_text(encoding="utf-8", newline="")
            check("acct-ui: stale line gone after re-inject",
                  "__STALE_UI" not in html)
            check("acct-ui: block count still 1",
                  html.count('<script id="zcode-account-switcher">') == 1)
            rc2, _ = run(module("account-switcher") / "verify.py",
                         ["--dir", str(work)], env_kv)
            check("acct-ui: verify exit 0 after refresh", rc2 == 0)
        finally:
            if (tmp / "acct-ui-fresh").exists():
                shutil.rmtree(tmp / "acct-ui-fresh", ignore_errors=True)

        # ---- 1e. route-override CRLF byte-exact roundtrip -------------------
        work = tmp / "route-crlf" / "unpacked"
        cjs = make_tree(work, html=MOCK_HTML.replace("\n", "\r\n"))
        try:
            orig = (work / "out" / "renderer" / "index.html").read_bytes()
            rc, out = run(module("route-override") / "inject.py",
                          ["--dir", str(work), "--zcode-cjs", str(cjs)], env_kv)
            check("route-crlf: inject exit 0", rc == 0, out[-300:])
            run(module("route-override") / "uninject.py",
                ["--dir", str(work)], env_kv)
            check("route-crlf: byte-identical restore",
                  (work / "out" / "renderer" / "index.html").read_bytes() == orig)
        finally:
            if (tmp / "route-crlf").exists():
                shutil.rmtree(tmp / "route-crlf", ignore_errors=True)

        # ---- 1f. placeholder-condition baking guard (2026-09-28 root cause) --
        # The old global bake rewrote TOKEN.indexOf('__ZCA_TOKEN__') guards
        # into TOKEN.indexOf('<token>') — always false — so the renderer never
        # sent the token header and every call 401'd. The bake is now an exact
        # var-line replacement and the block must show the header-send branch
        # intact with ZERO placeholder-condition residue.
        work = tmp / "acct-bake-guard" / "unpacked"
        cjs = make_tree(work, main=MOCK_MAIN_LF)
        try:
            rc, out = run(module("account-switcher") / "inject.py",
                          ["--dir", str(work)], env_kv)
            check("bake-guard: inject exit 0", rc == 0, out[-300:])
            hp = work / "out" / "renderer" / "index.html"
            html = hp.read_text(encoding="utf-8", newline="")
            i0 = html.find('<script id="zcode-account-switcher">')
            i1 = html.find("</script>", i0)
            blk = html[i0:i1]
            check("bake-guard: no placeholder-condition residue",
                  "indexOf('__ZCA_TOKEN__')" not in blk and "__ZCA_TOKEN__" not in blk)
            check("bake-guard: header-send branch intact",
                  "x-zca-token'] = TOKEN" in blk and "/^[0-9a-f]{64}$/.test(TOKEN)" in blk)
            rcv, _ = run(module("account-switcher") / "verify.py",
                         ["--dir", str(work)], env_kv)
            check("bake-guard: verify exit 0", rcv == 0)
        finally:
            if (tmp / "acct-bake-guard").exists():
                shutil.rmtree(tmp / "acct-bake-guard", ignore_errors=True)

        # ---- 2. account-switcher (LF) ------------------------------------
        work = tmp / "acct-lf" / "unpacked"
        cjs = make_tree(work, main=MOCK_MAIN_LF)
        cycle("account(LF)", "account-switcher", work, None)

        # ---- 3. account-switcher (CRLF) -----------------------------------
        work = tmp / "acct-crlf" / "unpacked"
        cjs = make_tree(work, main=MOCK_MAIN_CRLF)
        cycle("account(CRLF)", "account-switcher", work, None)

        # ---- 4. route-override: legacy line replace + config migration ----
        work = tmp / "route" / "unpacked"
        cjs = make_tree(work)
        env = dict(os.environ)
        env["USERPROFILE"] = str(tmp / "home")
        cjs.write_bytes(MOCK_CJS[:MOCK_CJS.index(b'\n"use strict";') + len(b'\n"use strict";')]
                        + LEGACY_RO_LINE + b"\n" + MOCK_CJS[MOCK_CJS.index(b'\n"use strict";') + len(b'\n"use strict";'):])
        legacy_dir = Path("C:/old/zcode-route-override")
        legacy_dir.mkdir(parents=True, exist_ok=True)
        (legacy_dir / "route-overrides.json").write_text(
            '{"routes":[{"match":"x.example.com"}]}', encoding="utf-8")
        try:
            rc, out = run(module("route-override") / "inject.py",
                          ["--dir", str(work), "--zcode-cjs", str(cjs)], env)
            check("route: inject over legacy line", rc == 0, out[-500:])
            data = cjs.read_bytes()
            check("route: exactly one /*zro*/", data.count(b"/*zro*/") == 1)
            check("route: new line points at runtime dir",
                  b".zcode/plugins/route-override/wrapper.js" in data)
            rt = Path(env["USERPROFILE"]) / ".zcode" / "plugins" / "route-override"
            check("route: config migrated to runtime dir",
                  (rt / "route-overrides.json").exists())
            check("route: token generated at runtime dir",
                  (rt / "auth-token").exists())
            # token must not be the stale static one
            tok = (rt / "auth-token").read_text(encoding="utf-8").strip()
            check("route: token is fresh hex64", len(tok) == 64 and all(
                c in "0123456789abcdef" for c in tok))
            rc2, _ = run(module("route-override") / "verify.py",
                         ["--dir", str(work), "--zcode-cjs", str(cjs)], env)
            check("route: verify after legacy replace", rc2 == 0)
            # uninject removes the (replaced) line: file must end fully clean
            run(module("route-override") / "uninject.py",
                ["--dir", str(work), "--zcode-cjs", str(cjs)], env)
            check("route: cjs restored after uninject", cjs.read_bytes() == MOCK_CJS)
        finally:
            shutil.rmtree(legacy_dir, ignore_errors=True)
            cjs.write_bytes(MOCK_CJS)

        # ---- 5. pin + route together: order matters -----------------------
        work = tmp / "pinroute" / "unpacked"
        cjs = make_tree(work)
        env = dict(os.environ)
        env["USERPROFILE"] = str(tmp / "home2")
        rc, out = run(module("route-override") / "inject.py",
                      ["--dir", str(work), "--zcode-cjs", str(cjs)], env)
        check("combo: route inject first", rc == 0, out[-300:])
        rc, out = run(module("pin") / "inject.py",
                      ["--dir", str(work), "--zcode-cjs", str(cjs)], env)
        check("combo: pin inject second", rc == 0, out[-300:])
        data = cjs.read_bytes()
        i_ro = data.find(b"/*zro*/")
        i_pin = data.find(b"/*zpin*/")
        check("combo: pin wraps outside route (pin after zro)", 0 < i_ro < i_pin)
        check("combo: pin require points at runtime dir",
              b".zcode/plugins/pin/pin-wrapper.js" in data)
        check("combo: pin token in runtime dir",
              (Path(env["USERPROFILE"]) / ".zcode/plugins/pin/auth-token").exists())
        check("combo: pin-core.js deployed with wrapper",
              (Path(env["USERPROFILE"]) / ".zcode/plugins/pin/pin-core.js").exists())
        rc, _ = run(module("pin") / "verify.py",
                    ["--dir", str(work), "--zcode-cjs", str(cjs)], env)
        check("combo: pin verify", rc == 0)
        rc, _ = run(module("route-override") / "verify.py",
                    ["--dir", str(work), "--zcode-cjs", str(cjs)], env)
        check("combo: route verify", rc == 0)
        # UI token placeholder replaced
        html = (work / "out" / "renderer" / "index.html").read_text(encoding="utf-8")
        check("combo: pin token placeholder replaced",
              "__ZPIN_TOKEN__" not in html)
        check("combo: route token embedded", "ZRO_TOKEN" in html)
        # restore cjs exactly: uninject pin then route
        run(module("pin") / "uninject.py",
            ["--dir", str(work), "--zcode-cjs", str(cjs)], env)
        run(module("route-override") / "uninject.py",
            ["--dir", str(work), "--zcode-cjs", str(cjs)], env)
        check("combo: cjs byte-identical after both uninjects",
              cjs.read_bytes() == MOCK_CJS)

        # ---- 6. pin standalone (no route marker): fallback anchor ---------
        work = tmp / "pin-solo" / "unpacked"
        cjs = make_tree(work)
        env["USERPROFILE"] = str(tmp / "home3")
        rc, out = run(module("pin") / "inject.py",
                      ["--dir", str(work), "--zcode-cjs", str(cjs)], env)
        check("pin-solo: inject with fallback anchor", rc == 0, out[-300:])
        rc, _ = run(module("pin") / "verify.py",
                    ["--dir", str(work), "--zcode-cjs", str(cjs)], env)
        check("pin-solo: verify", rc == 0)
        run(module("pin") / "uninject.py",
            ["--dir", str(work), "--zcode-cjs", str(cjs)], env)
        check("pin-solo: cjs restored", cjs.read_bytes() == MOCK_CJS)

        # ---- 7. pin legacy line replace ------------------------------------
        work = tmp / "pin-legacy" / "unpacked"
        cjs = make_tree(work)
        cjs.write_bytes(MOCK_CJS[:MOCK_CJS.index(b'\n"use strict";') + len(b'\n"use strict";')]
                        + LEGACY_PIN_LINE + b"\n" + MOCK_CJS[MOCK_CJS.index(b'\n"use strict";') + len(b'\n"use strict";'):])
        rc, out = run(module("pin") / "inject.py",
                      ["--dir", str(work), "--zcode-cjs", str(cjs)], env)
        check("pin-legacy: replaced old line", rc == 0 and cjs.read_bytes().count(b"/*zpin*/") == 1,
              out[-300:])
        run(module("pin") / "uninject.py",
            ["--dir", str(work), "--zcode-cjs", str(cjs)], env)
        # the legacy line was replaced by inject and removed by uninject:
        # the file must end up fully clean (no pin line at all)
        check("pin-legacy: restored clean", cjs.read_bytes() == MOCK_CJS)

        # ---- 8. snapshot-kill ----------------------------------------------
        work = tmp / "snap" / "unpacked"
        cjs = make_tree(work)
        cycle("snapshot-kill", "snapshot-kill", work, None)

        # ---- 9. usage-bar ---------------------------------------------------
        work = tmp / "usage" / "unpacked"
        cjs = make_tree(work)
        cycle("usage-bar", "usage-bar", work, None)
        # config seeded with a WORKING python_path (not the example placeholder)
        seed_cfg = Path(tmp) / "usage-home-dummy"  # actual home is work.parent/"home"
        # cycle() isolates USERPROFILE to tmp/<case>/home; usage-bar case home:
        usage_home = tmp / "usage" / "home"
        seeded = usage_home / ".zcode" / "plugins" / "usage-bar" / "config.json"
        if seeded.exists():
            import json as _json
            v = _json.loads(seeded.read_text(encoding="utf-8")).get("python_path", "")
            check("usage-bar: config python_path seeded real", v and "path\\to" not in v, v)
        else:
            check("usage-bar: config python_path seeded real", False, "no config.json")

        # The injected import line must point at THIS profile's runtime dir.
        # A rename/move leaves an old file:// URI that still contains
        # "inject-main.cjs", so the marker-only check used to say "injected"
        # while the loader imported a path that no longer existed.
        work2 = tmp / "usage-uri" / "unpacked"
        make_tree(work2)
        envU = dict(os.environ)
        envU["USERPROFILE"] = str(tmp / "usage-uri" / "home")
        udir = module("usage-bar")
        uargs = ["--dir", str(work2)]
        rc, out = run(udir / "inject.py", uargs, envU)
        check("usage-uri: inject exit 0", rc == 0, out[-200:])
        rc, out = run(udir / "verify.py", uargs, envU)
        check("usage-uri: verify exit 0 after a clean inject", rc == 0, out[-200:])
        entry2 = work2 / "out" / "main" / "index.js"
        tampered = entry2.read_bytes().replace(
            b"plugins/usage-bar/inject-main.cjs",
            b"plugins/OLD-profile/inject-main.cjs")
        if tampered != entry2.read_bytes():
            entry2.write_bytes(tampered)
            rc, out = run(udir / "verify.py", uargs, envU)
            check("usage-uri: foreign URI -> exit 2 (not 0, not 1)",
                  rc == 2, "rc=%r %s" % (rc, out[-200:]))
            check("usage-uri: stale message names the expected path",
                  "expected" in out, out[-200:])
        else:
            check("usage-uri: could not tamper (fixture shape changed)", False)

        # ---- 10. zombie-cleanup ---------------------------------------------
        zpayload = (
            b"function(){try{require(\"child_process\").spawn(\"powershell\","
            b"[\"-NoProfile\",\"-ExecutionPolicy\",\"Bypass\",\"-WindowStyle\",\"Hidden\","
            b"\"-File\",\"C:/Users/<user>/.zcode/scripts/cleanup_mcp_zombies.ps1\","
            b"\"-Tag\",\"zcode-exit\"],"
            b"{detached:true,stdio:\"ignore\"}).unref()}catch(e){}}()"
        )
        # Needs the real shutdown-handler anchor context, unlike MOCK_CJS.
        ZOMBIE_CJS = (
            b'"use strict";'
            b'function rGe(e){let g=r(async _=>{u||(u=!0,e.abort?.(_),'
            b'await FL(e.cleanup,o),await oGe(),f(),n(eNi(_)))},"shutdown");'
            b'return g}\n'
        )
        work = tmp / "zombie" / "unpacked"
        cjs = make_tree(work, cjs=ZOMBIE_CJS)
        zdir = module("zombie-cleanup")
        zargs = ["--zcode-cjs", str(cjs)]
        env = dict(os.environ)
        env["USERPROFILE"] = str(tmp / "zombie" / "home")
        env["ZOMBIE_NO_DAEMON"] = "1"

        rc, out = run(zdir / "inject.py", zargs, env)
        check("zombie: inject exit 0", rc == 0, out[-300:])
        check("zombie: marker present", b"zcode-zombie-cleanup" in cjs.read_bytes())
        rc, out = run(zdir / "verify.py", zargs, env)
        check("zombie: verify exit 0", rc == 0, out[-300:])

        # Every asset inject.py deploys must be covered by verify.py. The skip
        # gate trusts the verifier, so an unchecked write target silently stays
        # at an old version forever (the stale-skin / stale-sidecar class).
        zh = Path(env["USERPROFILE"]) / ".zcode" / "plugins" / "zombie-cleanup"
        deployed = sorted(p.name for p in zh.iterdir() if p.is_file()) \
            if zh.is_dir() else []
        check("zombie: daemon script deployed",
              "mcp-cleanup-daemon.ps1" in deployed, str(deployed))
        check("zombie: hidden launcher deployed",
              "launch-hidden.vbs" in deployed, str(deployed))
        # The shutdown payload must go through wscript + the VBS: both earlier
        # launchers were measured to never run the cleanup (conhost died under a
        # job-owned parent; the hidden-window powershell flashed a window).
        _z = cjs.read_bytes()
        check("zombie: payload launches via wscript",
              b'spawn("wscript"' in _z, _z[_z.find(b"zcode-zombie-cleanup"):][:160])
        check("zombie: payload passes the VBS launcher path",
              b"launch-hidden.vbs" in _z)
        check("zombie: payload still carries the cleanup script path",
              b"cleanup_mcp_zombies.ps1" in _z)
        # corrupt it: verify must report STALE (2), not "fine" (0) or "absent" (1)
        if "mcp-cleanup-daemon.ps1" in deployed:
            (zh / "mcp-cleanup-daemon.ps1").write_bytes(b"# stale")
            rc, out = run(zdir / "verify.py", zargs, env)
            check("zombie: stale daemon script -> exit 2", rc == 2, out[-300:])
            check("zombie: stale report names the file",
                  "mcp-cleanup-daemon.ps1" in out, out[-300:])
            # restore and re-check
            run(zdir / "inject.py", zargs, env)
            rc, out = run(zdir / "verify.py", zargs, env)
            check("zombie: verify recovers after redeploy", rc == 0, out[-300:])

        rc, out = run(zdir / "inject.py", zargs, env)
        check("zombie: re-inject idempotent", rc == 0 and "[SKIP]" in out, out[-300:])
        rc, out = run(zdir / "uninject.py", zargs, env)
        check("zombie: uninject exit 0", rc == 0, out[-300:])
        check("zombie: byte-identical restore", cjs.read_bytes() == ZOMBIE_CJS)
        left = sorted(p.name for p in zh.iterdir()) if zh.is_dir() else []
        check("zombie: uninject removes deployed runtime files",
              not any(n.endswith(".ps1") for n in left), str(left))

        # legacy unmarked patch (scripts/patch_zcode_mcp_cleanup.py format):
        # payload present without the module marker -> inject SKIPs, verify ok,
        # uninject restores the bare anchor.
        LEGACY = (
            b'"use strict";'
            b'function rGe(e){let g=r(async _=>{u||(u=!0,e.abort?.(_),'
            b'await FL(e.cleanup,o),await oGe(),f(),'
            b'function(){try{require("child_process").spawn("powershell",'
            b'["-NoProfile","-ExecutionPolicy","Bypass","-WindowStyle","Hidden",'
            b'"-File","C:/Users/<user>/.zcode/scripts/cleanup_mcp_zombies.ps1",'
            b'"-Tag","zcode-exit"],{detached:true,stdio:"ignore"}).unref()}'
            b'catch(e){}}(),n(eNi(_)))},"shutdown");return g}\n'
        )
        work2 = tmp / "zombie-legacy" / "unpacked"
        cjs2 = make_tree(work2, cjs=LEGACY)
        zargs2 = ["--zcode-cjs", str(cjs2)]
        env2 = dict(os.environ)
        env2["USERPROFILE"] = str(tmp / "zombie-legacy" / "home")
        env2["ZOMBIE_NO_DAEMON"] = "1"
        rc, out = run(zdir / "inject.py", zargs2, env2)
        check("zombie-legacy: inject migrates legacy payload",
              rc == 0 and "migrat" in out.lower(), out[-300:])
        check("zombie-legacy: old absolute path repointed",
              b"C:/Users/<user>/.zcode/scripts/cleanup_mcp_zombies.ps1"
              not in cjs2.read_bytes())
        rc, out = run(zdir / "verify.py", zargs2, env2)
        check("zombie-legacy: verify exit 0", rc == 0, out[-300:])
        rc, out = run(zdir / "uninject.py", zargs2, env2)
        check("zombie-legacy: uninject exit 0", rc == 0, out[-300:])
        check("zombie-legacy: payload gone after uninject",
              b"cleanup_mcp_zombies.ps1" not in cjs2.read_bytes())
        check("zombie-legacy: anchor restored",
              cjs2.read_bytes().count(b"f(),n(eNi(_))") == 1)

        # 3.15.3 variant: shutdown handler uses n(z7i(_)) instead of n(eNi(_)).
        ZOMBIE_315 = (
            b'"use strict";'
            b'function rGe(e){let g=r(async _=>{u||(u=!0,e.abort?.(_),'
            b'await sF(e.cleanup,o),await sZe(),f(),n(z7i(_)))},"shutdown");'
            b'return g}\n'
        )
        work3 = tmp / "zombie-315" / "unpacked"
        cjs3 = make_tree(work3, cjs=ZOMBIE_315)
        zargs3 = ["--zcode-cjs", str(cjs3)]
        env3 = dict(os.environ)
        env3["USERPROFILE"] = str(tmp / "zombie-315" / "home")
        env3["ZOMBIE_NO_DAEMON"] = "1"
        rc, out = run(zdir / "inject.py", zargs3, env3)
        check("zombie-315: inject exit 0", rc == 0, out[-300:])
        check("zombie-315: marker present", b"zcode-zombie-cleanup" in cjs3.read_bytes())
        rc, out = run(zdir / "verify.py", zargs3, env3)
        check("zombie-315: verify exit 0", rc == 0, out[-300:])
        rc, out = run(zdir / "uninject.py", zargs3, env3)
        check("zombie-315: uninject byte-identical", cjs3.read_bytes() == ZOMBIE_315)

        # 3.15.3 legacy unmarked patch shape (z7i variant).
        LEGACY_315 = (
            b'"use strict";'
            b'function rGe(e){let g=r(async _=>{u||(u=!0,e.abort?.(_),'
            b'await sF(e.cleanup,o),await sZe(),f(),'
            b'function(){try{require("child_process").spawn("powershell",'
            b'["-NoProfile","-ExecutionPolicy","Bypass","-WindowStyle","Hidden",'
            b'"-File","C:/Users/<user>/.zcode/scripts/cleanup_mcp_zombies.ps1",'
            b'"-Tag","zcode-exit"],{detached:true,stdio:"ignore"}).unref()}'
            b'catch(e){}}(),n(z7i(_)))},"shutdown");return g}\n'
        )
        work4 = tmp / "zombie-legacy315" / "unpacked"
        cjs4 = make_tree(work4, cjs=LEGACY_315)
        zargs4 = ["--zcode-cjs", str(cjs4)]
        env4 = dict(os.environ)
        env4["USERPROFILE"] = str(tmp / "zombie-legacy315" / "home")
        env4["ZOMBIE_NO_DAEMON"] = "1"
        rc, out = run(zdir / "inject.py", zargs4, env4)
        check("zombie-legacy315: inject migrates legacy payload",
              rc == 0 and "migrat" in out.lower(), out[-300:])
        check("zombie-legacy315: old absolute path repointed",
              b"C:/Users/<user>/.zcode/scripts/cleanup_mcp_zombies.ps1"
              not in cjs4.read_bytes())

        # 3.16.2 variant: shutdown handler uses n(TYi(_)) (third generation).
        ZOMBIE_316 = (
            b'"use strict";'
            b'function dui(e){let t=e.process??process,n=e.exitProcess??(_=>process.exit(_)),'
            b'o=Math.max(0,Math.trunc(e.cleanupTimeoutMs??SYi)),i=xYi(t.platform),a=[],c=!1,u=!1,'
            b'f=r(()=>{if(!c){c=!0;for(let[_,b]of a)t.off(_,b)}},"unregister"),'
            b'h=r(async _=>{u||(u=!0,e.abort?.(_),await IF(e.cleanup,o),await PQe(),'
            b'f(),n(TYi(_)))},"shutdown");return h}\n'
        )
        work5 = tmp / "zombie-316" / "unpacked"
        cjs5 = make_tree(work5, cjs=ZOMBIE_316)
        zargs5 = ["--zcode-cjs", str(cjs5)]
        env5 = dict(os.environ)
        env5["USERPROFILE"] = str(tmp / "zombie-316" / "home")
        env5["ZOMBIE_NO_DAEMON"] = "1"
        rc, out = run(zdir / "inject.py", zargs5, env5)
        check("zombie-316: inject exit 0", rc == 0, out[-300:])
        check("zombie-316: marker present", b"zcode-zombie-cleanup" in cjs5.read_bytes())
        rc, out = run(zdir / "verify.py", zargs5, env5)
        check("zombie-316: verify exit 0", rc == 0, out[-300:])
        rc, out = run(zdir / "inject.py", zargs5, env5)
        check("zombie-316: re-inject idempotent", rc == 0 and "[SKIP]" in out, out[-300:])
        rc, out = run(zdir / "uninject.py", zargs5, env5)
        check("zombie-316: uninject byte-identical", cjs5.read_bytes() == ZOMBIE_316)

        # 3.16.2 legacy unmarked patch shape (TYi variant).
        LEGACY_316 = (
            b'"use strict";'
            b'function dui(e){let t=e.process??process,n=e.exitProcess??(_=>process.exit(_)),'
            b'o=Math.max(0,Math.trunc(e.cleanupTimeoutMs??SYi)),i=xYi(t.platform),a=[],c=!1,u=!1,'
            b'f=r(()=>{if(!c){c=!0;for(let[_,b]of a)t.off(_,b)}},"unregister"),'
            b'h=r(async _=>{u||(u=!0,e.abort?.(_),await IF(e.cleanup,o),await PQe(),f(),'
            b'function(){try{require("child_process").spawn("powershell",'
            b'["-NoProfile","-ExecutionPolicy","Bypass","-WindowStyle","Hidden",'
            b'"-File","C:/Users/<user>/.zcode/scripts/cleanup_mcp_zombies.ps1",'
            b'"-Tag","zcode-exit"],{detached:true,stdio:"ignore"}).unref()}'
            b'catch(e){}}(),n(TYi(_)))},"shutdown");return h}\n'
        )
        work6 = tmp / "zombie-legacy316" / "unpacked"
        cjs6 = make_tree(work6, cjs=LEGACY_316)
        zargs6 = ["--zcode-cjs", str(cjs6)]
        env6 = dict(os.environ)
        env6["USERPROFILE"] = str(tmp / "zombie-legacy316" / "home")
        env6["ZOMBIE_NO_DAEMON"] = "1"
        rc, out = run(zdir / "inject.py", zargs6, env6)
        check("zombie-legacy316: inject migrates legacy payload",
              rc == 0 and "migrat" in out.lower(), out[-300:])
        check("zombie-legacy316: old absolute path repointed",
              b"C:/Users/<user>/.zcode/scripts/cleanup_mcp_zombies.ps1"
              not in cjs6.read_bytes())
        rc, out = run(zdir / "uninject.py", zargs6, env6)
        check("zombie-legacy316: uninject exit 0", rc == 0, out[-300:])
        check("zombie-legacy316: anchor restored",
              cjs6.read_bytes().count(b"f(),n(TYi(_))") == 1)

        # 3.16.3 variant: shutdown handler uses n(RYi(_)) (fourth generation).
        ZOMBIE_3163 = (
            b'"use strict";'
            b'function PQe(e){let t=e.process??process,n=e.exitProcess??(_=>process.exit(_)),'
            b'o=Math.max(0,Math.trunc(e.cleanupTimeoutMs??CYi)),i=PYi(t.platform),a=[],c=!1,u=!1,'
            b'f=r(()=>{if(!c){c=!0;for(let[_,b]of a)t.off(_,b)}},"unregister"),'
            b'h=r(async _=>{u||(u=!0,e.abort?.(_),await CF(e.cleanup,o),await RQe(),'
            b'f(),n(RYi(_)))},"shutdown");return h}\n'
        )
        work7 = tmp / "zombie-3163" / "unpacked"
        cjs7 = make_tree(work7, cjs=ZOMBIE_3163)
        zargs7 = ["--zcode-cjs", str(cjs7)]
        env7 = dict(os.environ)
        env7["USERPROFILE"] = str(tmp / "zombie-3163" / "home")
        env7["ZOMBIE_NO_DAEMON"] = "1"
        rc, out = run(zdir / "inject.py", zargs7, env7)
        check("zombie-3163: inject exit 0", rc == 0, out[-300:])
        check("zombie-3163: marker present", b"zcode-zombie-cleanup" in cjs7.read_bytes())
        rc, out = run(zdir / "verify.py", zargs7, env7)
        check("zombie-3163: verify exit 0", rc == 0, out[-300:])
        rc, out = run(zdir / "inject.py", zargs7, env7)
        check("zombie-3163: re-inject idempotent", rc == 0 and "[SKIP]" in out, out[-300:])
        rc, out = run(zdir / "uninject.py", zargs7, env7)
        check("zombie-3163: uninject byte-identical", cjs7.read_bytes() == ZOMBIE_3163)

        # Portable runtime script (2026-10-23): the injected powershell call
        # used to hardcode an absolute per-user path - dead on every other machine.
        # The script now ships as a module asset and is deployed to
        # ~/.zcode/plugins/zombie-cleanup/, and an already-injected payload
        # that still carries the old absolute path is migrated in place.
        work8 = tmp / "zombie-portable" / "unpacked"
        cjs8 = make_tree(work8, cjs=ZOMBIE_3163)
        zargs8 = ["--zcode-cjs", str(cjs8)]
        env8 = dict(os.environ)
        env8["USERPROFILE"] = str(tmp / "zombie-portable" / "home")
        env8["ZOMBIE_NO_DAEMON"] = "1"
        env8["HOME"] = str(tmp / "zombie-portable" / "home")
        rc, out = run(zdir / "inject.py", zargs8, env8)
        check("zombie-portable: inject exit 0", rc == 0, out[-300:])
        injected = cjs8.read_bytes()
        # NB: the isolated HOME lives under this user's profile, so a bare
        # the per-user absolute path must never come back; what matters is
        # the specific legacy script path the old module hardcoded.
        check("zombie-portable: legacy hardcoded script path absent",
              b"C:/Users/<user>/.zcode/scripts/cleanup_mcp_zombies.ps1"
              not in injected, out[-200:])
        check("zombie-portable: points at the portable runtime dir",
              b"/.zcode/plugins/zombie-cleanup/cleanup_mcp_zombies.ps1" in injected)
        script = (tmp / "zombie-portable" / "home" / ".zcode" / "plugins" /
                  "zombie-cleanup" / "cleanup_mcp_zombies.ps1")
        check("zombie-portable: cleanup script deployed", script.is_file())
        rc, out = run(zdir / "verify.py", zargs8, env8)
        check("zombie-portable: verify exit 0", rc == 0, out[-300:])

        # legacy payload already in the file -> must be repointed, not skipped
        LEGACY_PAYLOAD = (
            b"function(){try{require(\"child_process\").spawn(\"powershell\","
            b"[\"-NoProfile\",\"-ExecutionPolicy\",\"Bypass\",\"-WindowStyle\",\"Hidden\","
            b"\"-File\",\"C:/Users/<user>/.zcode/scripts/cleanup_mcp_zombies.ps1\","
            b"\"-Tag\",\"zcode-exit\"],"
            b"{detached:true,stdio:\"ignore\"}).unref()}catch(e){}}()"
        )
        legacy = ZOMBIE_3163.replace(
            b"f(),n(RYi(_))",
            b"/*zcode-zombie-cleanup*/" + LEGACY_PAYLOAD + b",f(),n(RYi(_))")
        work9 = tmp / "zombie-migrate" / "unpacked"
        cjs9 = make_tree(work9, cjs=legacy)
        zargs9 = ["--zcode-cjs", str(cjs9)]
        env9 = dict(os.environ)
        env9["USERPROFILE"] = str(tmp / "zombie-migrate" / "home")
        env9["ZOMBIE_NO_DAEMON"] = "1"
        env9["HOME"] = str(tmp / "zombie-migrate" / "home")
        check("zombie-migrate: fixture really carries the old path",
              b"C:/Users/<user>/.zcode/scripts/cleanup_mcp_zombies.ps1" in cjs9.read_bytes())
        rc, out = run(zdir / "inject.py", zargs9, env9)
        check("zombie-migrate: inject exit 0", rc == 0, out[-300:])
        migrated = cjs9.read_bytes()
        check("zombie-migrate: old absolute path removed",
              b"C:/Users/<user>/.zcode/scripts/cleanup_mcp_zombies.ps1" not in migrated,
              out[-200:])
        check("zombie-migrate: portable path substituted",
              b"/.zcode/plugins/zombie-cleanup/cleanup_mcp_zombies.ps1" in migrated)
        check("zombie-migrate: marker still unique",
              migrated.count(b"zcode-zombie-cleanup") == 1)
        rc, out = run(zdir / "inject.py", zargs9, env9)
        check("zombie-migrate: second run is a clean no-op",
              rc == 0 and cjs9.read_bytes() == migrated, out[-200:])
        rc, out = run(zdir / "uninject.py", zargs9, env9)
        check("zombie-migrate: uninject restores pristine",
              rc == 0 and cjs9.read_bytes() == ZOMBIE_3163)

        # Uninstall must work from a DIFFERENT home than the one that injected:
        # the payload carries an absolute -File path, so an exact-path match
        # would leave the patch behind when the profile moved (or when the old
        # hardcoded-path build is being removed).
        workA = tmp / "zombie-crossA" / "unpacked"
        cjsA = make_tree(workA, cjs=ZOMBIE_3163)
        envA = dict(os.environ)
        envA["USERPROFILE"] = str(tmp / "zombie-crossA" / "home")
        envA["ZOMBIE_NO_DAEMON"] = "1"
        envA["HOME"] = str(tmp / "zombie-crossA" / "home")
        envB = dict(os.environ)
        envB["USERPROFILE"] = str(tmp / "zombie-crossB" / "home")
        envB["ZOMBIE_NO_DAEMON"] = "1"
        envB["HOME"] = str(tmp / "zombie-crossB" / "home")
        rc, out = run(zdir / "inject.py", ["--zcode-cjs", str(cjsA)], envA)
        check("zombie-crosshome: inject exit 0", rc == 0, out[-300:])
        check("zombie-crosshome: payload present",
              b"zcode-zombie-cleanup" in cjsA.read_bytes())
        rc, out = run(zdir / "uninject.py", ["--zcode-cjs", str(cjsA)], envB)
        check("zombie-crosshome: uninject from another home exit 0", rc == 0, out[-300:])
        check("zombie-crosshome: byte-identical restore",
              cjsA.read_bytes() == ZOMBIE_3163, out[-200:])

        # 3.17.2 variant: shutdown handler uses n(Ios(_)) (fifth generation).
        ZOMBIE_3172 = (
            b'"use strict";'
            b'function ptt(e){let t=e.process??process,n=e.exitProcess??(_=>process.exit(_)),'
            b'o=Math.max(0,Math.trunc(e.cleanupTimeoutMs??wos)),i=Tos(t.platform),a=[],c=!1,u=!1,'
            b'f=r(()=>{if(!c){c=!0;for(let[_,v]of a)t.off(_,v)}},"unregister"),'
            b'h=r(async _=>{u||(u=!0,e.abort?.(_),await e4(e.cleanup,o),await ftt(),'
            b'f(),n(Ios(_)))},"shutdown");return h}\n'
        )
        workB = tmp / "zombie-3172" / "unpacked"
        cjsB = make_tree(workB, cjs=ZOMBIE_3172)
        zargsB = ["--zcode-cjs", str(cjsB)]
        envB2 = dict(os.environ)
        envB2["USERPROFILE"] = str(tmp / "zombie-3172" / "home")
        envB2["ZOMBIE_NO_DAEMON"] = "1"
        envB2["HOME"] = str(tmp / "zombie-3172" / "home")
        rc, out = run(zdir / "inject.py", zargsB, envB2)
        check("zombie-3172: inject exit 0", rc == 0, out[-300:])
        check("zombie-3172: marker present", b"zcode-zombie-cleanup" in cjsB.read_bytes())
        rc, out = run(zdir / "verify.py", zargsB, envB2)
        check("zombie-3172: verify exit 0", rc == 0, out[-300:])
        rc, out = run(zdir / "inject.py", zargsB, envB2)
        check("zombie-3172: re-inject idempotent", rc == 0 and "[SKIP]" in out, out[-300:])
        rc, out = run(zdir / "uninject.py", zargsB, envB2)
        check("zombie-3172: uninject byte-identical", cjsB.read_bytes() == ZOMBIE_3172)

        # 3.17.2 legacy unmarked patch shape (Ios variant).
        LEGACY_3172 = ZOMBIE_3172.replace(
            b"f(),n(Ios(_))",
            b"f()," + zpayload + b",n(Ios(_))")
        workC = tmp / "zombie-legacy3172" / "unpacked"
        cjsC = make_tree(workC, cjs=LEGACY_3172)
        envC = dict(os.environ)
        envC["USERPROFILE"] = str(tmp / "zombie-legacy3172" / "home")
        envC["ZOMBIE_NO_DAEMON"] = "1"
        envC["HOME"] = str(tmp / "zombie-legacy3172" / "home")
        rc, out = run(zdir / "inject.py", ["--zcode-cjs", str(cjsC)], envC)
        check("zombie-legacy3172: inject migrates legacy payload",
              rc == 0 and "migrat" in out.lower(), out[-300:])
        rc, out = run(zdir / "uninject.py", ["--zcode-cjs", str(cjsC)], envC)
        check("zombie-legacy3172: uninject exit 0", rc == 0, out[-300:])
        check("zombie-legacy3172: anchor restored",
              cjsC.read_bytes().count(b"f(),n(Ios(_))") == 1)

        # ---- 11. voice-input (v0.2: renderer + main-process loader) ---------
        # asar-only module with TWO injection points: renderer script block
        # and the out/main/index.js dynamic-import line (usage-bar pattern).
        work = tmp / "voice" / "unpacked"
        cjs = make_tree(work)
        cycle("voice", "voice-input", work, None)
        # cycle() isolates USERPROFILE to tmp/voice/home; inspect deployment.
        vhome = tmp / "voice" / "home"
        vruntime = vhome / ".zcode" / "plugins" / "voice-input"
        vsidecar = vruntime / "server.js"
        vmanager = vruntime / "voice-main.cjs"
        vtoken = vruntime / "auth-token"
        check("voice: sidecar deployed to temp home", vsidecar.exists())
        check("voice: manager deployed to temp home", vmanager.exists())
        check("voice: token file in temp home", vtoken.exists() and
              len(vtoken.read_text(encoding="utf-8").strip()) >= 32)

        envV = dict(os.environ)
        envV["USERPROFILE"] = str(vhome)
        envV["HOME"] = str(vhome)

        # A stale deployed runtime must be REJECTED by verify. Otherwise the
        # mod-kit outer skip gate (which trusts verify) would never re-deploy
        # an updated server.js/voice-main.cjs - the v1.6.5 route/pin blind spot.
        vmanager.write_bytes(b"// stale deployed copy\n")
        rc, out = run(module("voice-input") / "verify.py",
                      ["--dir", str(work)], envV)
        check("voice: verify rejects stale runtime manager", rc != 0,
              out[-300:])
        check("voice: stale manager named in output", "STALE" in out, out[-300:])

        # Same blind spot on the renderer side: the HTML carries the whole UI
        # inlined, so a stale block must be rejected too, not just the runtime
        # files. Re-inject first (the cycle above already un-injected), then
        # tamper one byte inside the block.
        run(module("voice-input") / "inject.py", ["--dir", str(work)], envV)
        src_html = (work / "out" / "renderer" / "index.html").read_text(
            encoding="utf-8", newline="")
        vmgr = vhome / ".zcode" / "plugins" / "voice-input" / "voice-main.cjs"
        if vmgr.exists():
            vmgr.unlink()   # make sure ONLY the renderer can cause the failure
        (work / "out" / "renderer" / "index.html").write_text(
            src_html.replace("function ensureService()",
                             "function ensureServiceX()", 1),
            encoding="utf-8", newline="")
        rc, out = run(module("voice-input") / "verify.py",
                      ["--dir", str(work)], envV)
        check("voice: verify rejects stale renderer block", rc != 0, out[-300:])
        check("voice: stale renderer named in output",
              "renderer: UI block is STALE" in out, out[-300:])
        (work / "out" / "renderer" / "index.html").write_text(
            src_html, encoding="utf-8", newline="")
        run(module("voice-input") / "uninject.py", ["--dir", str(work)], envV)

        # re-inject once more (cycle already un-injected) to inspect baking
        rc, out = run(module("voice-input") / "inject.py",
                      ["--dir", str(work)], envV)
        check("voice: re-inject exit 0", rc == 0, out[-300:])
        vhtml = (work / "out" / "renderer" / "index.html").read_text(
            encoding="utf-8", newline="")
        vmain = (work / "out" / "main" / "index.js").read_bytes()
        tok = vtoken.read_text(encoding="utf-8").strip()
        check("voice: token baked quoted into block",
              f'var TOKEN = "{tok}"' in vhtml, "baked form not found")
        check("voice: sidecar port baked", "var SPORT = 47115" in vhtml)
        check("voice: manager port baked", "var MPORT = 47116" in vhtml)
        check("voice: no placeholder left",
              "__ZVOICE_" not in vhtml)
        # A failed /ensure must stay retryable. The old code cached the
        # rejected promise, so one bad first click killed local mode for the
        # whole session; every failure path now clears ensureOk.
        check("voice: ensureService failure re-arms (no permanent short-circuit)",
              vhtml.count("ensureOk = false") >= 2)
        # The appearance layer must work with no skin module installed.
        # --color-primary exists in ZCode itself, so a naive "read the theme
        # var" would inherit the app's dark surface colour and make the
        # waveform invisible on a voice-only install.
        check("voice: theme colours gated on skin module presence",
              "skinModulePresent" in vhtml and "if (!skinSeen) return null" in vhtml)
        check("voice: built-in fallback colours kept",
              "#22d3ee" in vhtml and "#8b5cf6" in vhtml)
        # --- regressions found in the 2026-11-23 audit ---------------------
        # The hotkey recorder arms a document-wide capture listener that
        # swallows every keystroke. Closing the menu must disarm it, or the
        # whole app stops accepting input with no visible cause.
        check("voice: closing the menu disarms the hotkey recorder",
              "if (recordingHotkey) stopHotkeyRecord();" in vhtml
              and vhtml.index("function closeMenu") <
              vhtml.index("if (recordingHotkey) stopHotkeyRecord();"))
        # IME Enter (candidate accept) must never be treated as "send".
        check("voice: send guard ignores IME composition Enter",
              "ev.isComposing || ev.keyCode === 229" in vhtml,
              "IME check missing")
        # A parked send must be cleared on EVERY early exit, or the next
        # successful recording replays a ghost Enter.
        check("voice: short-recording path clears pendingSend",
              "太短了，未转写" in vhtml,
              "short path missing")
        seg = vhtml[vhtml.index("function finishRecording"):]
        seg = seg[:seg.index("function releasePendingSend")]
        check("voice: finishRecording clears pendingSend on all three early exits",
              seg.count("pendingSend = null") >= 3, str(seg.count("pendingSend = null")))
        # Switching modes mid-recording must settle the local take first.
        check("voice: mode switch settles an in-flight recording",
              "if (recording) finishRecording();" in vhtml and
              "saveConfig({ mode: m[0] })" in vhtml)
        # Draft replacement must verify content before deleting, and the final
        # result must focus the composer before any execCommand.
        check("voice: draft selection is verified against injected text",
              "candidate !== lastDraftText" in vhtml)
        check("voice: a verified fallback deletes only the draft run",
              "function dropDraftRun" in vhtml)
        check("voice: final insertion focuses the composer first",
              "ed.focus();\n          injectedLen = lastDraftText.length;" in vhtml,
              "focus-before-delete missing")
        check("voice: look settings persisted in defaults",
              all(k in vhtml for k in ("lineWidth", "glow", "opacity", "tail")))

        def _cjs_defaults():
            cjs = (module("voice-input") / "assets" / "voice-main.cjs").read_text(
                encoding="utf-8")
            return cjs

        vcjs_src = _cjs_defaults()
        check("voice: manager defaults carry the look knobs",
              all(f"{k}:" in vcjs_src for k in
                  ("followSkin", "accent", "accent2", "lineWidth", "glow",
                   "opacity", "tail")))
        check("voice: accent defaults are null (follow, not baked)",
              "accent: null" in vcjs_src and "accent2: null" in vcjs_src)
        # 'default' was retired when the fused HUD landed. If the manager still
        # ships it as the default, a fresh install paints the halo fallback
        # until the user opens the menu and re-picks a skin.
        check("voice: manager default skin is a live one, not the retired 'default'",
              "skin: 'jarvis'" in vcjs_src and "skin: 'default'" not in vcjs_src)
        check("voice: the three Jarvis-family skins are selectable",
              all(k in vhtml for k in ("drawJarvis", "drawBars", "drawPulse")))
        check("voice: an unknown skin still paints something (halo fallback)",
              vhtml.count("else if (cctx) drawHalo") >= 1)
        check("voice: main import line present",
              vmain.count(b'voice-main.cjs")') == 1)
        check("voice: import points at temp runtime",
              (vruntime / "voice-main.cjs").as_uri().encode() in vmain
              or str(vruntime / "voice-main.cjs").encode() in vmain)
        # idempotent second run must not stack a second import line
        rc, out = run(module("voice-input") / "inject.py",
                      ["--dir", str(work)], envV)
        vmain2 = (work / "out" / "main" / "index.js").read_bytes()
        check("voice: main re-inject idempotent",
              vmain2.count(b'voice-main.cjs")') == 1, out[-200:])
        rc, out = run(module("voice-input") / "verify.py",
                      ["--dir", str(work)], envV)
        check("voice: verify exit 0", rc == 0, out[-300:])
        # final uninject leaves both files byte-identical (html vs MOCK_HTML;
        # main index.js vs MOCK_MAIN_LF bytes)
        rc, out = run(module("voice-input") / "uninject.py",
                      ["--dir", str(work)], envV)
        check("voice: final uninject exit 0", rc == 0, out[-300:])
        check("voice: renderer restored",
              (work / "out" / "renderer" / "index.html").read_bytes()
              == MOCK_HTML.encode())
        check("voice: main restored",
              (work / "out" / "main" / "index.js").read_bytes()
              == MOCK_MAIN_LF.encode())

        # ---- 12. zombie-cleanup 3.19.1 anchor (8th generation) -------------
        # shutdown handler became `p(),n(Rws(_))`. Pinned here because the
        # exit-code helper is re-minified on nearly every release; without a
        # case like this an upgrade silently stops cleaning orphan MCP procs.
        ZOMBIE_3191 = (
            b'"use strict";'
            b'function dui(e){let t=e.process??process,n=e.exitProcess??(_=>process.exit(_)),'
            b'o=Math.max(0,Math.trunc(e.cleanupTimeoutMs??Iws)),i=Aws(t.platform),a=[],c=!1,u=!1,'
            b'p=r(()=>{if(!c){c=!0;for(let[_,v]of a)t.off(_,v)}},"unregister"),'
            b'h=r(async _=>{u||(u=!0,e.abort?.(_),await rj(e.cleanup,o),await cst(),'
            b'p(),n(Rws(_)))},"shutdown");return h}\n'
        )
        workD = tmp / "zombie-3191" / "unpacked"
        cjsD = make_tree(workD, cjs=ZOMBIE_3191)
        envD = dict(os.environ)
        envD["USERPROFILE"] = str(tmp / "zombie-3191" / "home")
        envD["ZOMBIE_NO_DAEMON"] = "1"
        envD["HOME"] = str(tmp / "zombie-3191" / "home")
        rc, out = run(zdir / "inject.py", ["--zcode-cjs", str(cjsD)], envD)
        check("zombie-3191: inject exit 0", rc == 0, out[-300:])
        check("zombie-3191: marker present",
              b"zcode-zombie-cleanup" in cjsD.read_bytes())
        rc, out = run(zdir / "uninject.py", ["--zcode-cjs", str(cjsD)], envD)
        check("zombie-3191: uninject byte-identical", cjsD.read_bytes() == ZOMBIE_3191)

        # ---- 13. edit-resend-model-fix round-trip byte-exactness -----------
        # Regression for the comma bug: the injector widens the retryTurn zod
        # schema and the uninjector must consume the trailing
        # ",setAssistantFeedback" together with it. The earlier regex stopped
        # at `})`, so uninject left a duplicate key behind and zcode.cjs could
        # never be restored byte-exactly (which is what an uninstall needs).
        # Shaped like the CURRENT bundle (4.2.0): zod binding d, target nP,
        # modelSelection $c, mode Lj, gate var p. The module derives these
        # at run time, but the mock should exercise the newest whitelist
        # entry rather than a retired one.
        ER_CJS = (
            b'"use strict";'
            b'var d=require("x");'
            b'var T=d.object({editUserQuery:d.object({target:nP,newText:d.string(),'
            b'modelSelection:$c.optional(),mode:Lj.optional()}),'
            b'retryTurn:d.object({target:nP}),'
            b'setAssistantFeedback:d.object({target:nP,feedback:d.string()})});'
            b'function q(t){'
            b'let p=t.type==="editUserQuery"?t.payload:void 0;'
            b'return p}\n'
        )
        workE = tmp / "editresend" / "unpacked"
        cjsE = make_tree(workE, cjs=ER_CJS)
        # The module also patches a renderer chunk; give it a minimal one so the
        # cjs round-trip this case is really about can run to completion.
        rd = workE / "out" / "renderer" / "assets"
        rd.mkdir(parents=True, exist_ok=True)
        # The chunk must also carry the upstream edit-side spread; the module
        # refuses to patch when that guard is missing (it would mean the edit
        # path regressed upstream and the whole v7 assumption is void).
        # Wrapped in useMemo so the chunk stays valid JS for node --check AND
        # reproduces the module's byte-exact retry anchor
        # (`return Di(...)},[Di,t])`).
        (rd / "styles-test.js").write_text(
            "(function(){\n"
            # The chunk must also declare the draft-selection reader the module
            # derives at run time (4.2.0+): a HOF of the CLn shape plus the memo
            # that binds it. The reader name is no longer hardcoded, so the mock
            # has to carry the real shape or the guard (correctly) refuses.
            "function CLn(e){return()=>{let t=e.current,"
            "n=kt.safeParse(t.mode);return{t}}}\n"
            "var Cr={current:1};\n"
            "var Za=(0,Q.useMemo)(()=>CLn(Cr),[Cr]);\n"
            "var o=si();f({...o?{modelSelection:o.modelSelection,mode:o.mode,"
            "planEnabled:o.planEnabled}:{}});\n"
            "var h=useMemo(function(e){return Ni(`retryTurn`,{target:e},t,n.revision,n.logEpoch)},[Ni,t]);\n"
            "})();\n"
            + "//" + "x" * 110_000 + "\n",
            encoding="utf-8")
        envE = dict(os.environ)
        envE["USERPROFILE"] = str(tmp / "editresend" / "home")
        envE["HOME"] = str(tmp / "editresend" / "home")
        rc, out = run(module("edit-resend-model-fix") / "inject.py",
                      ["--dir", str(workE), "--zcode-cjs", str(cjsE)], envE)
        check("editresend: inject exit 0", rc == 0, out[-300:])
        if rc == 0:
            widened = cjsE.read_bytes()
            check("editresend: retryTurn schema widened",
                  b"retryTurn:d.object({target:nP,modelSelection:$c.optional()"
                  in widened, widened[300:520].decode("utf-8", "replace"))
            rc, out = run(module("edit-resend-model-fix") / "uninject.py",
                          ["--dir", str(workE), "--zcode-cjs", str(cjsE)], envE)
            check("editresend: uninject exit 0", rc == 0, out[-300:])
            check("editresend: byte-identical restore (comma regression)",
                  cjsE.read_bytes() == ER_CJS,
                  "leftover bytes: " + repr(cjsE.read_bytes()[len(ER_CJS):]))

    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print(f"\n===== {PASS} passed, {FAIL} failed =====")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
