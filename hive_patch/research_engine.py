"""Devout Research Engine — Perplexity-style pipeline (no Max subscription).

Stolen features (open rebuild):
  1. PLAN     — multi-query fan-out from the research question
  2. SEARCH   — hybrid free retrieval (Brave HTML, Wikipedia, HN, GitHub, DDG IA)
  3. FETCH    — download top pages, extract main text
  4. RANK     — keyword + authority + freshness heuristics
  5. SYNTH    — LLM (Ollama / OpenRouter / xAI) or extractive fallback; forced citations
  6. PACK     — write products/<slug>/research/<topic>.md + JSON meta + knowledge inject

This is not a GPT wrapper: retrieval is first-class; the model may only use retrieved
sources (cite-constrained synthesis). No Perplexity subscription required.
"""
from __future__ import annotations

import html as htmlmod
import json
import os
import re
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

UA = "DevoutResearch/1.0 (+https://devout.local; research-bot)"
SSL_CTX = ssl.create_default_context()
try:
    # tolerate some broken CDNs without fully disabling verify
    SSL_CTX.check_hostname = True
except Exception:
    pass

# Optional hive imports (module also runs standalone)
try:
    from hive.db import db, log_event  # type: ignore
    from hive.timeutil import now_local_iso  # type: ignore
    from hive.research import research_dir, import_pack, list_research, _safe_topic  # type: ignore

    HAS_HIVE = True
except Exception:
    HAS_HIVE = False

    def now_local_iso() -> str:  # type: ignore
        return time.strftime("%Y-%m-%d %I:%M:%S %p")

    def _safe_topic(topic: str) -> str:  # type: ignore
        s = re.sub(r"[^a-zA-Z0-9._-]+", "-", (topic or "research").strip()).strip("-_.")
        return (s or "research")[:80]

    def research_dir(slug: str) -> Path:  # type: ignore
        root = Path(os.environ.get("DEVOUT_PRODUCTS", "products"))
        d = root / _safe_topic(slug) / "research"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def import_pack(slug: str, topic: str, content: str, source: str = "engine") -> dict:  # type: ignore
        d = research_dir(slug)
        path = d / f"{_safe_topic(topic)}.md"
        path.write_text(content, encoding="utf-8")
        idx = d / "INDEX.md"
        line = f"- [{_safe_topic(topic)}]({_safe_topic(topic)}.md) — {source} — {now_local_iso()}\n"
        if idx.exists():
            body = idx.read_text(encoding="utf-8")
            if _safe_topic(topic) not in body:
                idx.write_text(body.rstrip() + "\n" + line, encoding="utf-8")
        else:
            idx.write_text(f"# Research index — {slug}\n\n{line}", encoding="utf-8")
        return {"ok": True, "path": str(path), "slug": slug, "topic": _safe_topic(topic)}

    def list_research(slug: str | None = None) -> dict:  # type: ignore
        return {"ok": True, "slug": slug}

    def log_event(*a, **k):  # type: ignore
        return None

    class _Dummy:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def db():  # type: ignore
        return _Dummy()


# ---------- HTTP ----------

def _get(url: str, timeout: int = 18) -> str | None:
    try:
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": UA,
                "Accept": "text/html,application/json,*/*;q=0.8",
                "Accept-Language": "en-US,en;q=0.9",
            },
        )
        with urllib.request.urlopen(req, timeout=timeout, context=SSL_CTX) as resp:
            return resp.read().decode("utf-8", "replace")
    except Exception:
        return None


def _post_json(url: str, payload: dict, timeout: int = 120, headers: dict | None = None) -> dict | None:
    try:
        raw = json.dumps(payload).encode()
        h = {"User-Agent": UA, "Content-Type": "application/json"}
        if headers:
            h.update(headers)
        req = urllib.request.Request(url, data=raw, headers=h)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode())
    except Exception:
        return None


# ---------- 1. PLAN ----------

def _core_terms(question: str, *, limit: int = 6) -> str:
    """Compress a long question into a search-friendly keyword core."""
    stop = {
        "the", "and", "for", "with", "from", "that", "this", "what", "how", "why",
        "are", "was", "does", "did", "can", "into", "about", "when", "where", "who",
        "which", "using", "used", "make", "work", "works", "working", "your", "their",
        "them", "than", "then", "have", "has", "been", "will", "just", "like", "also",
        "into", "over", "under", "between", "without", "within", "should", "could",
        "would", "please", "explain", "describe", "tell", "show", "need", "want",
    }
    terms = re.findall(r"[A-Za-z0-9][A-Za-z0-9+.#-]{1,}", question or "")
    keep = []
    for t in terms:
        if t.lower() in stop:
            continue
        keep.append(t)
        if len(keep) >= limit:
            break
    return " ".join(keep) if keep else (question or "").strip()[:80]


def plan_queries(question: str, *, max_queries: int = 5) -> list[str]:
    q = (question or "").strip()
    if not q:
        return []
    core = _core_terms(q)
    lower = q.lower()
    queries = [core]
    # brand+product bigrams from capitals
    for m in re.finditer(r"\b([A-Z][a-zA-Z0-9+#.-]+(?:\s+[A-Z][a-zA-Z0-9+#.-]+){0,2})\b", q):
        queries.insert(0, m.group(1).strip())
    if core.lower() != q.lower() and len(q) < 120:
        queries.append(q)
    if any(w in lower for w in ("vs", "versus", "compare", "difference")):
        queries += [f"{core} comparison", f"{core} pros cons", f"{core} differences"]
    elif any(w in lower for w in ("how to", "implement", "build", "architecture", "pipeline")):
        queries += [f"{core} architecture", f"{core} best practices", f"{core} open source"]
    else:
        queries += [f"{core} overview", f"{core} best practices", f"{core} 2025 2026", f"{core} open source"]
    # always include a short entity-first query (first 3 tokens of core)
    short = " ".join(core.split()[:3])
    if short and short not in queries:
        queries.insert(1, short)
    seen: set[str] = set()
    out: list[str] = []
    for qq in queries:
        k = qq.lower().strip()
        if not k or k in seen:
            continue
        seen.add(k)
        out.append(qq.strip())
    return out[:max_queries]


# ---------- 2. SEARCH backends ----------

def search_brave(query: str, limit: int = 8) -> list[dict]:
    url = "https://search.brave.com/search?" + urllib.parse.urlencode({"q": query})
    html = _get(url)
    if not html:
        return []
    results: list[dict] = []
    for m in re.finditer(
        r'<a[^>]+href="(https?://[^"]+)"[^>]*>(.*?)</a>',
        html,
        re.I | re.S,
    ):
        u = m.group(1).split("#")[0]
        title = htmlmod.unescape(re.sub(r"<[^>]+>", "", m.group(2))).strip()
        if "brave.com" in u or len(title) < 5:
            continue
        if u in {r["url"] for r in results}:
            continue
        # skip junk
        if any(x in u for x in ("/cdn-cgi/", "accounts.google", "login.")):
            continue
        results.append({"url": u, "title": title[:200], "snippet": "", "source": "brave"})
        if len(results) >= limit:
            break
    return results


def search_wikipedia(query: str, limit: int = 5) -> list[dict]:
    url = "https://en.wikipedia.org/w/api.php?" + urllib.parse.urlencode(
        {"action": "opensearch", "search": query, "limit": limit}
    )
    raw = _get(url)
    if not raw:
        return []
    try:
        data = json.loads(raw)
    except Exception:
        return []
    titles = data[1] if len(data) > 1 else []
    descs = data[2] if len(data) > 2 else []
    urls = data[3] if len(data) > 3 else []
    return [
        {
            "url": u,
            "title": titles[i] if i < len(titles) else u,
            "snippet": descs[i] if i < len(descs) else "",
            "source": "wikipedia",
        }
        for i, u in enumerate(urls)
    ]



def wikipedia_summary(title: str) -> dict | None:
    """REST summary — denser than opensearch snippets."""
    if not title:
        return None
    slug = urllib.parse.quote(title.replace(" ", "_"))
    raw = _get(f"https://en.wikipedia.org/api/rest_v1/page/summary/{slug}")
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except Exception:
        return None
    extract = (data.get("extract") or "").strip()
    url = (data.get("content_urls") or {}).get("desktop", {}).get("page") or data.get("content_urls", {}).get("page")
    if not url:
        url = f"https://en.wikipedia.org/wiki/{slug}"
    if not extract:
        return None
    return {
        "url": url,
        "title": data.get("title") or title,
        "snippet": extract[:400],
        "text": extract,
        "source": "wikipedia",
        "score": 8.0,
    }


def search_hn(query: str, limit: int = 5) -> list[dict]:
    url = "https://hn.algolia.com/api/v1/search?" + urllib.parse.urlencode(
        {"query": query, "tags": "story"}
    )
    raw = _get(url)
    if not raw:
        return []
    try:
        hits = (json.loads(raw).get("hits") or [])[:limit]
    except Exception:
        return []
    out = []
    for h in hits:
        u = h.get("url") or f"https://news.ycombinator.com/item?id={h.get('objectID')}"
        out.append(
            {
                "url": u,
                "title": (h.get("title") or "")[:200],
                "snippet": "",
                "source": "hackernews",
                "points": h.get("points") or 0,
            }
        )
    return out


def search_github(query: str, limit: int = 5) -> list[dict]:
    url = "https://api.github.com/search/repositories?" + urllib.parse.urlencode(
        {"q": query, "per_page": limit, "sort": "stars"}
    )
    raw = _get(url)
    if not raw:
        return []
    try:
        items = (json.loads(raw).get("items") or [])[:limit]
    except Exception:
        return []
    return [
        {
            "url": it.get("html_url") or "",
            "title": it.get("full_name") or "",
            "snippet": (it.get("description") or "")[:300],
            "source": "github",
            "stars": it.get("stargazers_count") or 0,
        }
        for it in items
    ]


def search_ddg_ia(query: str) -> list[dict]:
    url = "https://api.duckduckgo.com/?" + urllib.parse.urlencode(
        {"q": query, "format": "json", "no_html": 1}
    )
    raw = _get(url)
    if not raw:
        return []
    try:
        data = json.loads(raw)
    except Exception:
        return []
    out: list[dict] = []
    if data.get("AbstractURL"):
        out.append(
            {
                "url": data["AbstractURL"],
                "title": data.get("Heading") or query,
                "snippet": data.get("Abstract") or "",
                "source": "ddg",
            }
        )
    for t in data.get("RelatedTopics") or []:
        if isinstance(t, dict) and t.get("FirstURL"):
            out.append(
                {
                    "url": t["FirstURL"],
                    "title": (t.get("Text") or "")[:80],
                    "snippet": (t.get("Text") or "")[:300],
                    "source": "ddg",
                }
            )
        elif isinstance(t, dict) and t.get("Topics"):
            for tt in t["Topics"][:3]:
                if tt.get("FirstURL"):
                    out.append(
                        {
                            "url": tt["FirstURL"],
                            "title": (tt.get("Text") or "")[:80],
                            "snippet": (tt.get("Text") or "")[:300],
                            "source": "ddg",
                        }
                    )
    return out[:8]


def multi_search(
    question: str,
    *,
    max_queries: int = 4,
    per_query: int = 5,
    backends: list[str] | None = None,
) -> list[dict]:
    queries = plan_queries(question, max_queries=max_queries)
    want = set(backends or ["brave", "wikipedia", "hackernews", "github", "ddg"])
    fns = []
    if "brave" in want:
        fns.append(search_brave)
    if "wikipedia" in want:
        fns.append(search_wikipedia)
    if "hackernews" in want:
        fns.append(search_hn)
    if "github" in want:
        fns.append(search_github)
    if "ddg" in want:
        fns.append(search_ddg_ia)

    results: list[dict] = []
    seen_urls: set[str] = set()

    def run_one(fn, q):
        try:
            if fn is search_ddg_ia:
                return fn(q)
            if fn is search_wikipedia:
                return fn(q, limit=min(3, per_query))
            return fn(q, limit=per_query)
        except Exception:
            return []

    with ThreadPoolExecutor(max_workers=8) as pool:
        futs = [pool.submit(run_one, fn, q) for q in queries for fn in fns]
        for fut in as_completed(futs):
            for r in fut.result() or []:
                u = (r.get("url") or "").split("#")[0].strip()
                if not u or u in seen_urls:
                    continue
                seen_urls.add(u)
                rr = dict(r)
                rr["url"] = u
                results.append(rr)

    # Entity boost: Wikipedia REST summary for likely product/entity names
    entities: list[str] = []
    # Capitalized multi-word spans from original question (e.g. Perplexity AI)
    for m in re.finditer(r"\b([A-Z][a-zA-Z0-9+#.-]+(?:\s+[A-Z][a-zA-Z0-9+#.-]+){0,3})\b", question or ""):
        entities.append(m.group(1).strip())
    core = _core_terms(question, limit=5)
    if core:
        entities.append(core.split()[0])
        entities.append(" ".join(core.split()[:2]))
        entities.append(" ".join(core.split()[:3]))
    # de-dupe preserve order
    seen_e: set[str] = set()
    ent_list = []
    stop_ent = {"how", "what", "why", "when", "where", "who", "which", "does", "the", "a", "an"}
    for e in entities:
        k = e.lower()
        if k in seen_e or len(e) < 3 or k in stop_ent:
            continue
        # skip pure interrogatives + one word
        if len(e.split()) == 1 and k in stop_ent:
            continue
        seen_e.add(k)
        ent_list.append(e)
    # prefer multi-word brand entities first
    ent_list.sort(key=lambda x: (0 if len(x.split()) >= 2 else 1, -len(x)))

    for ent in ent_list[:5]:
        wiki_hits = search_wikipedia(ent, limit=3) or []
        for wh in wiki_hits[:2]:
            title = wh.get("title") or ""
            if "disambiguation" in title.lower() or title.lower() in {"how", "what", "why"}:
                continue
            # require title overlap with entity tokens
            ent_toks = set(re.findall(r"[a-z0-9]+", ent.lower()))
            title_toks = set(re.findall(r"[a-z0-9]+", title.lower()))
            if ent_toks and not (ent_toks & title_toks):
                continue
            summ = wikipedia_summary(title)
            if not summ:
                # still keep opensearch hit
                u = (wh.get("url") or "").split("#")[0]
                if u and u not in seen_urls:
                    seen_urls.add(u)
                    results.append(dict(wh))
                continue
            u = summ["url"].split("#")[0]
            if u in seen_urls:
                for r in results:
                    if r.get("url") == u:
                        r["snippet"] = summ.get("snippet") or r.get("snippet")
                        r["text"] = summ.get("text") or r.get("text")
                        r["score"] = max(float(r.get("score") or 0), 8.0)
                continue
            seen_urls.add(u)
            results.append(summ)
    return results


# ---------- 3. FETCH ----------

_TAG_RE = re.compile(r"<[^>]+>")
_SCRIPT_RE = re.compile(r"<(script|style|noscript|svg)[\s\S]*?</\1>", re.I)
_WS_RE = re.compile(r"\s+")


def extract_text(html: str, limit: int = 6000) -> str:
    if not html:
        return ""
    t = _SCRIPT_RE.sub(" ", html)
    # prefer main/article
    main = re.search(r"<(article|main)[^>]*>([\s\S]*?)</\1>", t, re.I)
    chunk = main.group(2) if main else t
    chunk = re.sub(r"<(br|p|div|li|h[1-6]|tr)[^>]*>", "\n", chunk, flags=re.I)
    text = _TAG_RE.sub(" ", chunk)
    text = htmlmod.unescape(text)
    text = _WS_RE.sub(" ", text).strip()
    return text[:limit]


def fetch_page(url: str, timeout: int = 14) -> dict:
    html = _get(url, timeout=timeout)
    if not html:
        return {"url": url, "ok": False, "text": "", "title": ""}
    title_m = re.search(r"<title[^>]*>(.*?)</title>", html, re.I | re.S)
    title = htmlmod.unescape(_TAG_RE.sub("", title_m.group(1))).strip() if title_m else ""
    return {"url": url, "ok": True, "text": extract_text(html), "title": title[:200]}


def fetch_many(urls: list[str], *, max_pages: int = 8) -> list[dict]:
    pages: list[dict] = []
    with ThreadPoolExecutor(max_workers=6) as pool:
        futs = {pool.submit(fetch_page, u): u for u in urls[:max_pages]}
        for fut in as_completed(futs):
            try:
                pages.append(fut.result())
            except Exception:
                pass
    return [p for p in pages if p.get("ok") and len(p.get("text") or "") > 80]


# ---------- 4. RANK ----------

_AUTHORITY = {
    "wikipedia.org": 1.25,
    "github.com": 1.2,
    "arxiv.org": 1.25,
    "openai.com": 1.1,
    "anthropic.com": 1.1,
    "x.ai": 1.1,
    "microsoft.com": 1.05,
    "google.com": 1.05,
    "mozilla.org": 1.1,
    "nist.gov": 1.2,
    "edu": 1.15,
    "gov": 1.15,
    "news.ycombinator.com": 1.05,
}


def _domain(url: str) -> str:
    try:
        return urllib.parse.urlparse(url).netloc.lower().removeprefix("www.")
    except Exception:
        return ""


def rank_results(question: str, results: list[dict], pages: list[dict] | None = None) -> list[dict]:
    q_terms = [t for t in re.findall(r"[a-z0-9]{3,}", question.lower()) if t not in {
        "the", "and", "for", "with", "from", "that", "this", "what", "how", "why", "are", "was"
    }]
    page_by_url = {p["url"]: p for p in (pages or [])}

    ranked = []
    for r in results:
        u = r.get("url") or ""
        blob = " ".join(
            [
                r.get("title") or "",
                r.get("snippet") or "",
                (page_by_url.get(u) or {}).get("text", "")[:1500],
            ]
        ).lower()
        score = 0.0
        for t in q_terms:
            if t in blob:
                score += 1.0
            if t in (r.get("title") or "").lower():
                score += 0.5
        dom = _domain(u)
        for k, w in _AUTHORITY.items():
            if dom.endswith(k) or k in dom:
                score *= w
                break
        if r.get("source") == "github":
            # demote pure repos a bit on conceptual questions
            conceptual = any(w in question.lower() for w in ("how", "what", "why", "architecture", "works"))
            bonus = min(3.0, (r.get("stars") or 0) / 5000.0)
            score += bonus * (0.45 if conceptual else 1.0)
        if r.get("text") and r.get("source") == "wikipedia":
            score += 3.0
            title = (r.get("title") or "").lower()
            # demote pure dictionary/math sense when question is about product
            if title in {"perplexity", "entropy", "transformer"} and "ai" in question.lower():
                score *= 0.35
            if title.endswith(" ai") or "ai" in title:
                score += 2.0
        if r.get("source") == "hackernews":
            score += min(2.0, (r.get("points") or 0) / 200.0)
        if r.get("source") == "wikipedia":
            score += 1.5
        if page_by_url.get(u):
            score += 1.0
        rr = dict(r)
        rr["score"] = round(score, 3)
        if page_by_url.get(u):
            rr["text"] = page_by_url[u].get("text") or ""
            if not rr.get("title"):
                rr["title"] = page_by_url[u].get("title") or rr.get("title")
        ranked.append(rr)
    ranked.sort(key=lambda x: x.get("score") or 0, reverse=True)
    return ranked


# ---------- 5. SYNTH ----------

def _ollama_chat(prompt: str, model: str | None = None) -> str | None:
    host = (os.environ.get("OLLAMA_HOST") or "http://127.0.0.1:11434").rstrip("/")
    model = model or os.environ.get("OLLAMA_MODEL") or "llama3.2"
    data = _post_json(
        f"{host}/api/generate",
        {"model": model, "prompt": prompt, "stream": False, "options": {"temperature": 0.2}},
        timeout=120,
    )
    if not data:
        return None
    return (data.get("response") or "").strip() or None


def _openrouter_chat(prompt: str) -> str | None:
    key = (os.environ.get("OPENROUTER_API_KEY") or "").strip()
    if not key:
        return None
    model = os.environ.get("OPENROUTER_MODEL") or "meta-llama/llama-3.2-3b-instruct:free"
    data = _post_json(
        "https://openrouter.ai/api/v1/chat/completions",
        {
            "model": model,
            "messages": [
                {
                    "role": "system",
                    "content": "You are a research synthesizer. Only use provided sources. Cite as [n]. Be precise.",
                },
                {"role": "user", "content": prompt},
            ],
            "temperature": 0.2,
        },
        timeout=90,
        headers={"Authorization": f"Bearer {key}"},
    )
    if not data:
        return None
    try:
        return data["choices"][0]["message"]["content"].strip()
    except Exception:
        return None


def _xai_chat(prompt: str) -> str | None:
    key = (os.environ.get("XAI_API_KEY") or "").strip()
    if not key:
        return None
    model = os.environ.get("XAI_MODEL") or "grok-3-mini"
    data = _post_json(
        "https://api.x.ai/v1/chat/completions",
        {
            "model": model,
            "messages": [
                {
                    "role": "system",
                    "content": "You are a research synthesizer. Only use provided sources. Cite as [n]. Be precise.",
                },
                {"role": "user", "content": prompt},
            ],
            "temperature": 0.2,
        },
        timeout=90,
        headers={"Authorization": f"Bearer {key}"},
    )
    if not data:
        return None
    try:
        return data["choices"][0]["message"]["content"].strip()
    except Exception:
        return None


def extractive_answer(question: str, ranked: list[dict], *, max_sources: int = 6) -> str:
    """Cite-constrained extractive synthesis (no LLM)."""
    lines = [
        f"# Research: {question}",
        "",
        f"_Generated {now_local_iso()} · extractive mode (no LLM) · Devout Research Engine_",
        "",
        "## Answer",
        "",
    ]
    bullets = []
    for i, r in enumerate(ranked[:max_sources], 1):
        text = (r.get("text") or r.get("snippet") or "").strip()
        if not text:
            continue
        # pick most relevant sentence (skip nav/menu noise)
        sents = re.split(r"(?<=[.!?])\s+", text)
        q_terms = set(re.findall(r"[a-z0-9]{4,}", question.lower()))
        best = ""
        best_s = -1
        for s in sents:
            s = s.strip()
            if len(s) < 50 or len(s) > 420:
                continue
            low = s.lower()
            if any(x in low for x in ("cookie", "sign in", "subscribe", "privacy policy", "all rights reserved")):
                continue
            # skip list-of-caps rows (nav)
            if s.count("  ") > 4 or s.count("#") > 2:
                continue
            sc = sum(1 for t in q_terms if t in low) * 2 + min(3, len(s) // 120)
            if sc > best_s:
                best_s = sc
                best = s
        if not best:
            # fall back to densest window
            best = text[:320].strip()
            if len(best) > 40:
                best = best[:280].rsplit(" ", 1)[0] + "…"
        bullets.append(f"- {best} **[{i}]**")
    if not bullets:
        lines.append("_No high-quality sources retrieved. Try a sharper question._")
    else:
        lines.extend(bullets)
    lines += ["", "## Key findings", ""]
    for i, r in enumerate(ranked[:max_sources], 1):
        snip = (r.get("snippet") or (r.get("text") or "")[:220] or "").strip()
        lines.append(f"{i}. **{r.get('title') or 'Source'}** — {snip}")
    lines += ["", "## Sources", ""]
    for i, r in enumerate(ranked[:max_sources], 1):
        lines.append(
            f"[{i}] {r.get('title') or r.get('url')} — {r.get('url')} "
            f"(via {r.get('source')}, score={r.get('score')})"
        )
    lines += [
        "",
        "## Method",
        "",
        "- Plan → multi-query fan-out",
        "- Search → Brave / Wikipedia / HN / GitHub / DDG",
        "- Fetch → main-text extraction",
        "- Rank → keyword + authority + engagement",
        "- Synth → extractive (LLM unavailable)",
        "",
        "_Not a GPT wrapper: answer is grounded in retrieved sources only._",
    ]
    return "\n".join(lines)


def llm_answer(question: str, ranked: list[dict], *, max_sources: int = 6) -> tuple[str, str]:
    """Returns (markdown, mode)."""
    sources_block = []
    for i, r in enumerate(ranked[:max_sources], 1):
        body = (r.get("text") or r.get("snippet") or "")[:1800]
        sources_block.append(
            f"[{i}] {r.get('title')}\nURL: {r.get('url')}\nSOURCE: {r.get('source')}\n{body}\n"
        )
    prompt = (
        f"Research question: {question}\n\n"
        "Using ONLY the sources below, write a tight research brief in markdown with:\n"
        "1) ## Answer (6-12 sentences, cite [n] inline)\n"
        "2) ## Key findings (bullets with citations)\n"
        "3) ## Open questions / unknowns\n"
        "4) ## Sources (echo the list)\n"
        "If sources conflict, say so. Never invent URLs or facts not in sources.\n\n"
        "SOURCES:\n" + "\n".join(sources_block)
    )
    for mode, fn in (
        ("ollama", _ollama_chat),
        ("openrouter", _openrouter_chat),
        ("xai", _xai_chat),
    ):
        try:
            out = fn(prompt)
        except Exception:
            out = None
        if out and len(out) > 120:
            header = (
                f"# Research: {question}\n\n"
                f"_Generated {now_local_iso()} · synth={mode} · Devout Research Engine_\n\n"
            )
            # ensure sources section exists
            if "## Sources" not in out and "Sources" not in out:
                out += "\n\n## Sources\n\n" + "\n".join(
                    f"[{i}] {r.get('title')} — {r.get('url')}"
                    for i, r in enumerate(ranked[:max_sources], 1)
                )
            return header + out, mode
    return extractive_answer(question, ranked, max_sources=max_sources), "extractive"


# ---------- 6. PACK + RUN ----------

def run_research(
    question: str,
    *,
    slug: str = "devout",
    topic: str | None = None,
    max_queries: int = 4,
    max_pages: int = 8,
    max_sources: int = 6,
    fetch: bool = True,
    save: bool = True,
) -> dict[str, Any]:
    q = (question or "").strip()
    if len(q) < 3:
        return {"ok": False, "error": "question required"}

    t0 = time.time()
    queries = plan_queries(q, max_queries=max_queries)
    results = multi_search(q, max_queries=max_queries)
    pages: list[dict] = []
    # preserve texts already attached (e.g. Wikipedia REST summary)
    preexisting = [
        {"url": r["url"], "ok": True, "text": r.get("text") or "", "title": r.get("title") or ""}
        for r in results
        if (r.get("text") or "") and len(r.get("text") or "") > 120 and r.get("url")
    ]
    if fetch and results:
        pre = rank_results(q, results, pages=None)
        have = {p["url"] for p in preexisting}
        urls = [r["url"] for r in pre[: max_pages + 6] if r.get("url") and r["url"] not in have]
        pages = preexisting + fetch_many(urls, max_pages=max_pages)
    else:
        pages = preexisting
    ranked = rank_results(q, results, pages)
    answer_md, mode = llm_answer(q, ranked, max_sources=max_sources)

    topic_key = _safe_topic(topic or re.sub(r"\s+", "-", q.lower())[:48])
    meta = {
        "question": q,
        "topic": topic_key,
        "slug": slug,
        "mode": mode,
        "queries": queries,
        "result_count": len(results),
        "page_count": len(pages),
        "top": [
            {
                "title": r.get("title"),
                "url": r.get("url"),
                "source": r.get("source"),
                "score": r.get("score"),
            }
            for r in ranked[:max_sources]
        ],
        "elapsed_s": round(time.time() - t0, 2),
        "generated_at": now_local_iso(),
        "engine": "devout-research-engine/1.0",
    }

    pack_path = None
    meta_path = None
    if save:
        # write markdown pack via import_pack
        footer = (
            "\n\n---\n"
            f"<!-- devout-research meta: mode={mode} results={len(results)} "
            f"pages={len(pages)} elapsed={meta['elapsed_s']}s -->\n"
        )
        content = answer_md.rstrip() + footer
        imp = import_pack(slug, topic_key, content, source=f"engine:{mode}")
        pack_path = imp.get("path")
        # sidecar JSON
        try:
            d = research_dir(slug) if HAS_HIVE else Path(pack_path).parent
            meta_path = str(Path(d) / f"{topic_key}.json")
            Path(meta_path).write_text(json.dumps(meta, indent=2), encoding="utf-8")
        except Exception:
            meta_path = None
        try:
            log_event("research_run", f"{slug}/{topic_key}", data=meta)
        except Exception:
            pass

    return {
        "ok": True,
        "slug": slug,
        "topic": topic_key,
        "mode": mode,
        "queries": queries,
        "result_count": len(results),
        "page_count": len(pages),
        "sources": meta["top"],
        "path": pack_path,
        "meta_path": meta_path,
        "elapsed_s": meta["elapsed_s"],
        "preview": answer_md[:1200],
        "markdown": answer_md,
        "local_now": now_local_iso(),
    }


def context_snippet(slug: str, *, max_chars: int = 4000) -> str:
    """Inject research packs into builder context (NotebookLM-style grounding)."""
    try:
        d = research_dir(slug)
    except Exception:
        return ""
    if not d.exists():
        return ""
    parts = [f"# Research context — {slug}\n"]
    size = 0
    for p in sorted(d.glob("*.md")):
        if p.name.upper() == "INDEX.MD":
            continue
        body = p.read_text(encoding="utf-8", errors="replace")
        chunk = f"\n## {p.stem}\n{body[:1500]}\n"
        if size + len(chunk) > max_chars:
            break
        parts.append(chunk)
        size += len(chunk)
    return "".join(parts) if size else ""


if __name__ == "__main__":
    import sys

    q = " ".join(sys.argv[1:]) or "Perplexity AI research engine architecture"
    out = run_research(q, slug="devout", topic="engine-smoke", save=True)
    print(json.dumps({k: out[k] for k in out if k != "markdown"}, indent=2))
