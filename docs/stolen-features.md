# Stolen features — Perplexity → Devout Research Engine

## Product features ported

1. **Answer engine, not chat** — one research question → cited brief, not open-ended chat.
2. **Multi-query fan-out** — plan several search rewrites (overview, architecture, open source, year).
3. **Hybrid retrieval** — web + wiki + social/tech (HN) + code (GitHub).
4. **Source reading** — fetch pages and extract main text (not titles only).
5. **Ranking** — relevance × authority domain × engagement signals.
6. **Cite-constrained synthesis** — model (or extractive fallback) may only use retrieved sources; `[n]` citations required.
7. **Collections / packs** — durable markdown under `products/<slug>/research/`.
8. **Builder grounding** — packs inject into agent context (`context_snippet`) so builds don't invent requirements.
9. **Follow-up research** — re-run with new question on same slug accumulates INDEX.
10. **No Max tax** — free backends; optional local Ollama for synth.

## Explicitly NOT ported (out of scope)

- Consumer Pro UI / shopping / finance widgets
- Paid Sonar API dependency
- Real-time multiplayer spaces
- Perplexity Comet browser product

## Devout-native extras

- Hierarchy-friendly: research packs attach to product slugs used by visions
- Desk import + Run research button
- CLI `research-run` for operators
- Works under freeze (no agent spend) — pure local/VPS compute + public web
- Auto-heal friendly: empty/failed packs rejected by quality checks on content length

## Operator loop

```
idea → research-run → pack lands in product research/
     → outline/from-idea or improve uses packs via knowledge rebuild
     → builders read DECISIONS + research (no inventing)
```
