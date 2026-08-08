# Devout Research Engine — stolen Perplexity pipeline (open rebuild)

## What we stole

| Perplexity feature | Devout implementation |
|---|---|
| Multi-query planning | `plan_queries` + `_core_terms` + brand entity extraction |
| Hybrid retrieval | Brave HTML + Wikipedia + HN + GitHub + DDG IA (free) |
| Page reading | concurrent fetch + main/article text extract |
| Ranking | keyword overlap × authority domain × engagement |
| Cite-constrained answer | LLM (Ollama/OpenRouter/xAI) or extractive fallback |
| Source list | always forced `[n]` sources section |
| Collections / packs | `products/<slug>/research/<topic>.md` + JSON meta |
| Builder grounding | `context_snippet(slug)` injects packs into agent context |

## Why this is not a GPT wrapper

1. **Retrieval is first-class** — search runs even if no LLM is configured.
2. **Answer may only use retrieved text** — synth prompt forbids invention; extractive mode cannot invent.
3. **Citations are structural** — sources array is part of the pack schema, not optional decoration.
4. **Multiple free backends** — no Perplexity Max, no single paid search API required.
5. **Packs are durable product memory** — NotebookLM-style grounding for later build steps.

## Pipeline stages

```
question
  → PLAN   multi-query fan-out
  → SEARCH hybrid free retrieval
  → FETCH  top pages, extract text
  → RANK   score + authority
  → SYNTH  Ollama | OpenRouter | xAI | extractive
  → PACK   markdown + json under products/<slug>/research/
```

## CLI / API

```bash
python3 -m hive.cli research run --slug crearte "competitor multipage design studios"
# or
python3 -m hive.cli research-run --slug devout "Perplexity RAG architecture"
```

```http
POST /devout/api/research/run
{"question":"...","slug":"devout","topic":"optional-key"}
```

## Install on VPS

```bash
cd /tmp && curl -fsSL https://raw.githubusercontent.com/zorbon24/devout-research-engine/main/install_on_vps.sh | bash
```

## Disk note

Engine uses stdlib only. Prefer Ollama small models (`llama3.2`, `qwen2.5:3b`) on the VPS when free disk allows; otherwise extractive mode is correct and safe.
