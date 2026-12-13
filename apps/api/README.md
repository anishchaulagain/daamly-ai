# Bhau API

FastAPI service carrying the Bhau pipeline: ingest → vision → OCR → metadata extraction → search → matching → price intelligence.

## Layout

```
src/bhau/
├─ ingest/        Stage 0 — upload handling, PDF/image routing, fingerprinting
├─ vision/        Stage 1 — OpenRouter client, runtime model registry
├─ ocr/           Stage 2 — PaddleOCR, barcode decoding
├─ extract/       Stage 3 — vision + OCR fusion into ProductQuery
├─ search/        Stage 4 — SearXNG client, retail and social adapters
├─ match/         Stage 5 — identifier, lexical, semantic and rerank signals
├─ reason/        Stage 6 — LLM price-difference explainer
└─ core/          Cross-cutting: config, db, auth, quota, rate limiting
```

Each stage is independently retryable and persists its own output. A failure in matching must never re-run the vision call — that would burn a request against the free-tier daily cap for no reason.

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
```

## Design notes

**The ingest stage is pure.** It takes bytes and returns a result; it performs no I/O of its own. Object storage and the database are injected at the edge. This keeps the whole stage testable offline with no containers running, which is why its tests execute in milliseconds.

**Fixtures are generated, not downloaded.** Test images and PDFs are constructed programmatically in `tests/ingest/conftest.py` so the suite has no binary blobs, no licensing questions, and no network dependency.
