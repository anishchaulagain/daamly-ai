# Bhau API

FastAPI service carrying the Bhau pipeline: ingest → vision → OCR → metadata extraction → search → matching → price intelligence.

## Layout

```
src/bhau/
├─ ingest/        Stage 0 — upload handling, PDF/image routing, fingerprinting
├─ llm/           Model providers — Anthropic, OpenAI, OpenAI-compatible gateways
├─ vision/        Stage 1 — product identification from photos
├─ ocr/           Stage 2 — PaddleOCR, barcode decoding
├─ extract/       Stage 3 — vision + OCR fusion into ProductQuery
├─ search/        Stage 4 — SearXNG client, retail and social adapters
├─ match/         Stage 5 — identifier, lexical, semantic and rerank signals
├─ reason/        Stage 6 — LLM price-difference explainer
├─ migrations/    Alembic revisions; v0001 is the baseline schema
├─ observe/       Model-call recording, tracing, scan-tagged logs, usage summaries
├─ evals/         Eval harness and `npm run eval` CLI (cases live in ../../evals/)
└─ core/          Cross-cutting: config, db, auth, quota, rate limiting
```

Each stage is independently retryable and persists its own output. A failure in matching must never re-run the vision call — that would pay for a model request a second time for no reason.

## Development

All commands run from the **repository root**, which is the uv workspace root:

```bash
uv sync                           # install into the shared .venv
uv run pytest                     # run the test suite
uv run pytest apps/api/tests/ingest -v
uv run ruff check .               # lint
uv run ruff format .              # format
uv run mypy                       # type-check
uv run uvicorn bhau.main:app --reload --app-dir apps/api/src

npm run db:migrate                # apply migrations (the API also does this on start)
npm run db:revision -- --rev-id 0002 -m "add listings table"   # after a model change
```

## OCR setup

PaddleOCR downloads its PP-OCR models on first use (~130MB). By default they
land in `~/.paddlex`, which is the wrong drive if your system disk is tight:

```bash
# Windows
setx PADDLE_PDX_CACHE_HOME "D:\.cache\paddlex"

# macOS / Linux
export PADDLE_PDX_CACHE_HOME=~/.cache/paddlex
```

**MKLDNN must stay disabled.** `PaddleEngine` sets `enable_mkldnn=False`, and
that is not a performance preference. With oneDNN enabled, paddle 3.x raises
`ConvertPirAttribute2RuntimeAttribute not support
[pir::ArrayAttribute<pir::DoubleAttribute>]` during text detection on Windows
CPU builds, and inference fails outright.

Integration tests load the real models and are deselected by default:

```bash
uv run pytest -m integration
```

## Design notes

**The ingest stage is pure.** It takes bytes and returns a result; it performs no I/O of its own. Object storage and the database are injected at the edge. This keeps the whole stage testable offline with no containers running, which is why its tests execute in milliseconds.

**Fixtures are generated, not downloaded.** Test images and PDFs are constructed programmatically in `tests/ingest/conftest.py` so the suite has no binary blobs, no licensing questions, and no network dependency.
