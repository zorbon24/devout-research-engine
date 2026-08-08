# Devout Research Engine

Perplexity-style research pipeline for [Devout](https://github.com/zorbon24) — **no Max subscription**.

## Pipeline

```
PLAN → SEARCH → FETCH → RANK → SYNTH → PACK
```

| Stage | Free backends |
|---|---|
| Plan | multi-query fan-out + brand entity extract |
| Search | Brave HTML, Wikipedia, Hacker News, GitHub, DuckDuckGo IA |
| Fetch | concurrent page download + main text extract |
| Rank | keyword × authority × engagement |
| Synth | Ollama / OpenRouter / xAI **or** extractive (no LLM) |
| Pack | `products/<slug>/research/<topic>.md` + JSON meta |

## Why not a GPT wrapper

Retrieval is first-class. Synthesis is **cite-constrained**. Packs are durable product memory for builders (NotebookLM-style grounding).

## Install on Devout VPS

```bash
curl -fsSL https://raw.githubusercontent.com/zorbon24/devout-research-engine/main/install_on_vps.sh | bash
```

## CLI

```bash
python3 -m hive.cli research-run --slug crearte "competitor multipage design studios"
python3 -m hive.cli research run --slug devout "Perplexity RAG architecture"
```

## API

```http
POST /devout/api/research/run
Content-Type: application/json

{"question":"How does X work?","slug":"devout","topic":"optional-key"}
```

## Env (optional LLM synth)

```bash
OLLAMA_HOST=http://127.0.0.1:11434
OLLAMA_MODEL=llama3.2
# or
OPENROUTER_API_KEY=...
# or
XAI_API_KEY=...
```

Without any LLM key, **extractive mode** still produces cited packs.
