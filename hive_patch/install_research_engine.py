#!/usr/bin/env python3
"""Install Devout Research Engine into /opt/hive (run ON the VPS).

Idempotent. Wires:
  - hive/research_engine.py  (pipeline)
  - hive/research.py         (run_research re-export + CLI helpers)
  - hive/cli.py              (research run / ask subcommands)
  - hive/console_server.py   (POST /api/research/run, /api/research/ask)
  - console/static/console.js + index (Run research button)
  - desk allowlist for research (if present)

Usage:
  sudo python3 install_research_engine.py
  # or: curl -fsSL ... | python3
"""
from __future__ import annotations

import ast
import json
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

HIVE = Path("/opt/hive")
PKG = Path(__file__).resolve().parent
ENGINE_SRC = PKG / "research_engine.py"
if not ENGINE_SRC.exists():
    ENGINE_SRC = Path("/opt/hive/hive/research_engine.py")


def die(msg: str, code: int = 1) -> None:
    print("ERROR:", msg, file=sys.stderr)
    raise SystemExit(code)


def backup(p: Path) -> None:
    if p.exists():
        b = p.with_suffix(p.suffix + f".bak-{int(time.time())}")
        shutil.copy2(p, b)
        print("backup", b)


def write_engine() -> Path:
    dest = HIVE / "hive" / "research_engine.py"
    dest.parent.mkdir(parents=True, exist_ok=True)
    src = ENGINE_SRC.read_text(encoding="utf-8")
    if "def run_research" not in src:
        die("research_engine.py missing run_research")
    backup(dest)
    dest.write_text(src, encoding="utf-8")
    ast.parse(src)
    print("wrote", dest)
    return dest


def patch_research_py() -> None:
    p = HIVE / "hive" / "research.py"
    if not p.exists():
        die(f"missing {p}")
    t = p.read_text(encoding="utf-8")
    if "from hive.research_engine import run_research" in t or "run_research_pack" in t:
        print("research.py already wired")
        return
    backup(p)
    hook = '''

# --- Devout Research Engine (Perplexity-style) ---
def run_research_pack(question: str, slug: str = "devout", topic: str | None = None, **kwargs):
    """Plan → search → fetch → rank → synth → pack. Free backends; no Max sub."""
    from hive.research_engine import run_research
    return run_research(question, slug=slug, topic=topic, **kwargs)


def ask(question: str, slug: str = "devout", **kwargs):
    return run_research_pack(question, slug=slug, **kwargs)
'''
    t = t.rstrip() + "\n" + hook
    ast.parse(t)
    p.write_text(t, encoding="utf-8")
    print("patched research.py")


def patch_cli() -> None:
    p = HIVE / "hive" / "cli.py"
    if not p.exists():
        die(f"missing {p}")
    t = p.read_text(encoding="utf-8")
    if "research_engine" in t and "run_research_pack" in t and "cmd_research_run" in t:
        print("cli.py already has research run")
        return
    backup(p)

    # Ensure research subparser has run/ask if research command exists
    if "add_parser(\"research\"" in t or "add_parser('research'" in t:
        # inject handler functions near other cmd_ helpers
        if "def cmd_research_run" not in t:
            helper = '''
def cmd_research_run(args):
    from hive.research import run_research_pack
    out = run_research_pack(
        getattr(args, "question", None) or " ".join(getattr(args, "q", []) or []) or getattr(args, "text", "") or "",
        slug=getattr(args, "slug", None) or "devout",
        topic=getattr(args, "topic", None),
        max_queries=int(getattr(args, "queries", 4) or 4),
        max_pages=int(getattr(args, "pages", 8) or 8),
        fetch=not getattr(args, "no_fetch", False),
        save=not getattr(args, "no_save", False),
    )
    print(json.dumps(out, indent=2))
    return 0 if out.get("ok") else 1
'''
            # append before main if possible
            if "\ndef main(" in t:
                t = t.replace("\ndef main(", helper + "\ndef main(", 1)
            else:
                t = t + "\n" + helper

        # Try to extend research subparser block with run
        if "research_run" not in t and "set_defaults" in t:
            # soft: add top-level alias parsers
            inject = '''
    # research engine shortcuts (desk + CLI)
    p_rr = sub.add_parser("research-run", help="Perplexity-style research → pack")
    p_rr.add_argument("question", nargs="+")
    p_rr.add_argument("--slug", default="devout")
    p_rr.add_argument("--topic", default=None)
    p_rr.add_argument("--queries", type=int, default=4)
    p_rr.add_argument("--pages", type=int, default=8)
    p_rr.add_argument("--no-fetch", action="store_true")
    p_rr.add_argument("--no-save", action="store_true")
    p_rr.set_defaults(_fn=cmd_research_run)

    p_ask = sub.add_parser("research-ask", help="Alias of research-run")
    p_ask.add_argument("question", nargs="+")
    p_ask.add_argument("--slug", default="devout")
    p_ask.add_argument("--topic", default=None)
    p_ask.set_defaults(_fn=cmd_research_run)
'''
            # find sub = parser.add_subparsers
            m = re.search(r"(\n\s*sub\s*=\s*.*add_subparsers[^\n]*\n)", t)
            if m:
                # insert near end of main argparse setup — before parse_args
                if "parse_args(" in t and "research-run" not in t:
                    t = t.replace(
                        "args = parser.parse_args()",
                        inject + "\n    args = parser.parse_args()",
                        1,
                    )
                    if "args = parser.parse_args()" not in t:
                        t = t.replace(
                            "args=parser.parse_args()",
                            inject + "\n    args=parser.parse_args()",
                            1,
                        )
    else:
        # no research parser — still add research-run
        inject = '''
    p_rr = sub.add_parser("research-run", help="Perplexity-style research → pack")
    p_rr.add_argument("question", nargs="+")
    p_rr.add_argument("--slug", default="devout")
    p_rr.add_argument("--topic", default=None)
    p_rr.add_argument("--queries", type=int, default=4)
    p_rr.add_argument("--pages", type=int, default=8)
    p_rr.add_argument("--no-fetch", action="store_true")
    p_rr.add_argument("--no-save", action="store_true")
    p_rr.set_defaults(_fn=cmd_research_run)
'''
        if "def cmd_research_run" not in t:
            t = t.replace(
                "\ndef main(",
                '''
def cmd_research_run(args):
    from hive.research import run_research_pack
    q = " ".join(getattr(args, "question", []) or [])
    out = run_research_pack(q, slug=getattr(args, "slug", "devout"), topic=getattr(args, "topic", None),
                            max_queries=int(getattr(args, "queries", 4) or 4),
                            max_pages=int(getattr(args, "pages", 8) or 8),
                            fetch=not getattr(args, "no_fetch", False),
                            save=not getattr(args, "no_save", False))
    print(json.dumps(out, indent=2))
    return 0 if out.get("ok") else 1

def main(''',
                1,
            )
        if "research-run" not in t and "parse_args" in t:
            t = t.replace(
                "args = parser.parse_args()",
                inject + "\n    args = parser.parse_args()",
                1,
            )

    # dispatch via _fn if pattern used
    if "_fn" in t and "research-run" in t:
        pass
    # also handle argv research run
    if "research" in t and "run_research_pack" not in t.split("def main")[-1]:
        # add early dispatch
        early = '''
    # direct: devout research run "question"
    if len(sys.argv) >= 3 and sys.argv[1] == "research" and sys.argv[2] in ("run", "ask"):
        from hive.research import run_research_pack
        rest = sys.argv[3:]
        slug = "devout"
        topic = None
        qparts = []
        i = 0
        while i < len(rest):
            if rest[i] == "--slug" and i + 1 < len(rest):
                slug = rest[i + 1]; i += 2; continue
            if rest[i] == "--topic" and i + 1 < len(rest):
                topic = rest[i + 1]; i += 2; continue
            qparts.append(rest[i]); i += 1
        out = run_research_pack(" ".join(qparts), slug=slug, topic=topic)
        print(json.dumps(out, indent=2))
        return 0 if out.get("ok") else 1
'''
        if 'sys.argv[1] == "research" and sys.argv[2]' not in t:
            t = t.replace("def main(", "def main(")  # noop
            # insert at start of main body
            t2 = re.sub(
                r"(def main\([^\)]*\):\n)",
                r"\1" + early,
                t,
                count=1,
            )
            if t2 != t:
                t = t2

    try:
        ast.parse(t)
    except SyntaxError as e:
        die(f"cli.py patch syntax error: {e}")
    p.write_text(t, encoding="utf-8")
    print("patched cli.py")


def patch_console_server() -> None:
    p = HIVE / "hive" / "console_server.py"
    if not p.exists():
        # alternate path
        for alt in [HIVE / "console_server.py", HIVE / "hive" / "server_console.py"]:
            if alt.exists():
                p = alt
                break
    if not p.exists():
        print("WARN: console_server.py not found — skip API wire")
        return
    t = p.read_text(encoding="utf-8")
    if "/api/research/run" in t and "run_research_pack" in t:
        print("console_server already has research/run")
        return
    backup(p)

    block = '''
            if path in ("/api/research/run", "/api/research/ask", "/research/run"):
                from hive.research import run_research_pack
                body = data if isinstance(data, dict) else {}
                q = (body.get("question") or body.get("q") or body.get("text") or "").strip()
                if not q:
                    return self._json(400, {"ok": False, "error": "question required"})
                out = run_research_pack(
                    q,
                    slug=(body.get("slug") or "devout"),
                    topic=body.get("topic"),
                    max_queries=int(body.get("queries") or body.get("max_queries") or 4),
                    max_pages=int(body.get("pages") or body.get("max_pages") or 8),
                    fetch=body.get("fetch", True) is not False,
                    save=body.get("save", True) is not False,
                )
                return self._json(200 if out.get("ok") else 400, out)
'''
    # insert near existing research/import handler
    if 'path in ("/api/research/import"' in t or "/api/research/import" in t:
        # place before import handler or after
        idx = t.find("/api/research/import")
        # find start of that if block
        start = t.rfind("\n            if path", 0, idx)
        if start == -1:
            start = t.rfind("\n            if ", 0, idx)
        if start != -1:
            t = t[:start] + "\n" + block + t[start:]
        else:
            t = t.replace("/api/research/import", "/api/research/import")  # noop
            # append before class end - fallback: after first research path
            t = t.replace(
                'if path in ("/api/research"',
                block + '\n            if path in ("/api/research"',
                1,
            )
    else:
        # inject near api/research
        if 'if path in ("/api/research"' in t:
            t = t.replace(
                'if path in ("/api/research"',
                block + '\n            if path in ("/api/research"',
                1,
            )
        elif "def do_POST" in t:
            t = t.replace(
                "def do_POST",
                "# research run patched\ndef do_POST",
                1,
            )
            print("WARN: could not find ideal insert point; manual API wire may be needed")
            # still try generic
            t = block + "\n" + t

    # desk CLI allowlist: add research-run if allowlist exists
    if "command not allowed from desk" in t or "allowed" in t.lower():
        for needle in (
            '"doctor"',
            "'doctor'",
            '"catalog"',
            '"corpus"',
        ):
            if needle in t and "research-run" not in t:
                t = t.replace(needle, needle + ', "research-run", "research-ask", "research"', 1)
                break

    try:
        ast.parse(t)
    except SyntaxError as e:
        die(f"console_server patch syntax: {e}")
    p.write_text(t, encoding="utf-8")
    print("patched", p)


def patch_desk_ui() -> None:
    # console.js — add Run research button handler
    candidates = [
        HIVE / "console" / "static" / "console.js",
        HIVE / "console" / "public" / "console.js",
        HIVE / "public" / "console.js",
    ]
    js_path = next((p for p in candidates if p.exists()), None)
    if not js_path:
        print("WARN: console.js not found")
        return
    js = js_path.read_text(encoding="utf-8")
    if "btnResearchRun" in js and "/api/research/run" in js:
        print("console.js already has research run")
    else:
        backup(js_path)
        snippet = r'''
    if ($("btnResearchRun")) {
      $("btnResearchRun").onclick = function () {
        var slug = (($("researchSlug") && $("researchSlug").value) || "devout").trim();
        var topic = (($("researchTopic") && $("researchTopic").value) || "").trim();
        var q = (($("researchQuestion") && $("researchQuestion").value) || ($("researchContent") && $("researchContent").value) || "").trim();
        if (q.length < 5) { toast("Enter a research question"); return; }
        toast("Research running…");
        deskFetch("/api/research/run", {
          method: "POST",
          body: JSON.stringify({ question: q, slug: slug, topic: topic || undefined }),
        }).then(function (r) {
          if ($("researchOut")) $("researchOut").textContent = JSON.stringify(r, null, 2);
          showOut("research run", r);
          toast(r && r.ok ? ("Research packed · " + (r.mode || "ok")) : ((r && r.error) || "failed"));
        }).catch(function (e) { toast(e.message); });
      };
    }
'''
        # insert near btnResearchImport
        if "btnResearchImport" in js:
            js = js.replace(
                'if ($("btnResearchImport"))',
                snippet + '\n    if ($("btnResearchImport"))',
                1,
            )
        else:
            js = js + "\n" + snippet
        js_path.write_text(js, encoding="utf-8")
        print("patched", js_path)

    # HTML shell
    html_candidates = [
        HIVE / "console" / "static" / "index.html",
        HIVE / "console" / "index.html",
        HIVE / "public" / "index.html",
    ]
    # desk may be single file served from elsewhere
    for hp in list(HIVE.glob("**/index.html"))[:20]:
        try:
            h = hp.read_text(encoding="utf-8", errors="replace")
        except Exception:
            continue
        if "btnResearchImport" in h or "researchContent" in h:
            if "btnResearchRun" in h and "researchQuestion" in h:
                print("html already has research run", hp)
                continue
            backup(hp)
            # inject question field + button before import button
            if "researchQuestion" not in h:
                h = h.replace(
                    'id="researchContent"',
                    'id="researchQuestion" type="text" placeholder="Research question (engine)"/><label class="wide">Or paste pack markdown\n            <textarea id="researchContent"',
                    1,
                )
                # if that failed (textarea only), add before textarea
                if "researchQuestion" not in h and "Research markdown" in h:
                    h = h.replace(
                        "Research markdown",
                        'Research question <input id="researchQuestion" type="text" placeholder="e.g. Perplexity RAG architecture"/>\n          </label>\n          <label class="wide">Research markdown',
                        1,
                    )
            if "btnResearchRun" not in h:
                h = h.replace(
                    'id="btnResearchImport"',
                    'id="btnResearchRun">Run research</button>\n          <button type="button" class="primary" id="btnResearchImport"',
                    1,
                )
            hp.write_text(h, encoding="utf-8")
            print("patched html", hp)


def patch_allowlist_file() -> None:
    """If desk allowlist is a separate module/file, extend it."""
    for p in [
        HIVE / "hive" / "desk_allowlist.py",
        HIVE / "hive" / "cli_allowlist.py",
        HIVE / "config" / "desk_allowlist.json",
    ]:
        if not p.exists():
            continue
        t = p.read_text(encoding="utf-8")
        if "research-run" in t:
            continue
        backup(p)
        if p.suffix == ".json":
            try:
                data = json.loads(t)
                if isinstance(data, list):
                    data.extend(["research", "research-run", "research-ask"])
                    p.write_text(json.dumps(data, indent=2), encoding="utf-8")
                elif isinstance(data, dict) and "allow" in data:
                    data["allow"] = list(set(data["allow"] + ["research", "research-run", "research-ask"]))
                    p.write_text(json.dumps(data, indent=2), encoding="utf-8")
            except Exception as e:
                print("allowlist json skip", e)
        else:
            p.write_text(t.rstrip() + '\nALLOW_EXTRA = ["research", "research-run", "research-ask"]\n', encoding="utf-8")
        print("patched allowlist", p)


def restart_console() -> None:
    # soft restart console_server if running
    try:
        out = subprocess.check_output(["ps", "aux"], text=True)
    except Exception:
        return
    for line in out.splitlines():
        if "hive.console_server" in line and "grep" not in line:
            parts = line.split()
            try:
                pid = int(parts[1])
            except Exception:
                continue
            try:
                import os
                import signal

                os.kill(pid, signal.SIGTERM)
                print("stopped console_server", pid)
            except Exception as e:
                print("kill fail", e)
    time.sleep(0.8)
    log = open("/tmp/console_server.log", "a")
    subprocess.Popen(
        [sys.executable, "-m", "hive.console_server"],
        cwd=str(HIVE),
        env={**dict(**{k: v for k, v in __import__("os").environ.items()}), "PYTHONPATH": str(HIVE)},
        stdout=log,
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )
    print("started console_server")


def smoke() -> None:
    sys.path.insert(0, str(HIVE))
    from hive.research_engine import plan_queries, multi_search, run_research

    qs = plan_queries("Perplexity research engine")
    assert qs, "plan_queries empty"
    print("plan_queries", qs)
    # light search only (no full fetch in install if disk tight)
    hits = multi_search("Perplexity AI", max_queries=2, per_query=3)
    print("search hits", len(hits))
    out = run_research(
        "What is Perplexity AI research engine architecture?",
        slug="devout",
        topic="perplexity-pipeline",
        max_queries=2,
        max_pages=4,
        fetch=True,
        save=True,
    )
    print("run_research", {k: out.get(k) for k in ("ok", "mode", "result_count", "path", "elapsed_s")})
    assert out.get("ok"), out


def main() -> int:
    if not HIVE.exists():
        die(f"{HIVE} not found — run on Devout VPS")
    print("=== Devout Research Engine install ===")
    write_engine()
    patch_research_py()
    patch_cli()
    patch_console_server()
    patch_desk_ui()
    patch_allowlist_file()
    try:
        smoke()
    except Exception as e:
        print("SMOKE WARN:", e)
    try:
        restart_console()
    except Exception as e:
        print("restart warn:", e)
    print("=== done ===")
    print("Try: python3 -m hive.cli research run --slug devout 'Perplexity RAG architecture'")
    print("API: POST /devout/api/research/run  {\"question\":\"...\",\"slug\":\"devout\"}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
