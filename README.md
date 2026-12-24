<div align="center">

# दाम · Daamly

### Product Discovery & Price Intelligence for Nepal

*Photograph a product. Find out where to buy it in Nepal, and what it should actually cost.*

[![Status](https://img.shields.io/badge/status-in%20development-blue)](#roadmap)
[![License](https://img.shields.io/badge/license-MIT-green)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.12-3776AB)](https://www.python.org/)
[![Next.js](https://img.shields.io/badge/Next.js-15-black)](https://nextjs.org/)

</div>

---

> **दाम कति?** — *"Daam kati?"* — "What's the price?"
> The first question in every Nepali market transaction. That's the whole product.

---

## The problem

A Nepali shopper who sees a product — in a shop, in a friend's hand, in a PDF quotation, in a Facebook post — has no reliable way to answer *"where can I buy this, and who actually has the best price?"*

The market is fragmented across channels that no existing tool unifies:

| Channel | Players |
|---|---|
| **Marketplaces** | Daraz (dominant), Hamrobazaar (new + used classifieds) |
| **D2C retailers** | SmartDoko, Oliz Store, NeoStore, ITTI, Jeevee, BooksMandala, Muncha |
| **Social commerce** | Facebook pages & groups, Instagram shops, TikTok Shop — **growing 30–40% annually** |

Price spreads for an *identical* SKU routinely hit **20–40%**, driven by:

- official warranty vs grey/international import stock
- new vs used
- VAT-bill vs no-bill pricing
- inside-valley vs outside-valley delivery
- and plain variant confusion — 128GB vs 256GB listed under near-identical titles

## What Daamly does

Upload an **image, PDF, or screenshot**. Daamly identifies the product, finds every place it's sold in Nepal, normalizes the prices, and explains — in plain language — why they differ and which deal is genuinely best.

```
┌─────────────┐
│ photo / PDF │
└──────┬──────┘
       │
       ▼
  ① Vision model identifies the product
  ② PaddleOCR pulls visible text, model numbers, barcodes
  ③ Metadata fusion → canonical ProductQuery
  ④ SearXNG + store adapters sweep Nepali retail & social
  ⑤ Matching decides which listings are the SAME product
  ⑥ LLM explains the price spread, recommends the best deal
       │
       ▼
┌──────────────────────────┐
│  your personal dashboard │
└──────────────────────────┘
```

## What makes it different

[`paisabachau.com`](https://paisabachau.com) already does basic Nepali price comparison. Three things separate Daamly:

1. **Image/PDF input.** You photograph the thing — you don't type its name. Most people don't know the exact model string.
2. **Match confidence as a first-class output.** We show *why* two listings are the same product, and refuse to blend variants. A comparison table that silently prices a 128GB against a 256GB is worse than no table at all.
3. **Social commerce coverage** — the channel everyone else ignores because it's hard — approached through a legally defensible path rather than brute-force scraping.

---

## How it works

Seven stages, each a separately-retryable job that persists its own output. A failure in stage 5 never re-runs the expensive vision call from stage 1.

### ① Ingest
Accepts `image/*`, PDF, and HEIC. PDFs have their **embedded text layer extracted first** — free and perfectly accurate — so digital quotations skip OCR entirely. Images are EXIF-rotated, stripped of metadata, and resized.

Every upload is fingerprinted with a **perceptual hash**, so a duplicate or near-duplicate returns a cached result without spending a model request.

### ② Computer vision — identify the product
A vision model returns structured JSON, enforced by the provider's structured-output mode where it has one: brand, product type, model guess, color, visible logos, condition, and confidence.

The provider is a setting, not a dependency: **Anthropic** (Claude, the default), **OpenAI**, or any **OpenAI-compatible gateway** such as OpenRouter, LiteLLM or Vercel AI Gateway. All three sit behind one interface, so the vision, quotation-reading and explanation steps never know which one answered.

### ③ OCR — PaddleOCR
PP-OCRv5 runs **locally on CPU** — no quota, no cost, unlimited — with English and Devanagari recognition, since Nepali quotations and shop signage mix both.

Barcode decoding runs alongside. **An EAN/UPC turns matching from fuzzy into exact** — the single highest-value signal in the entire pipeline when one is present.

### ④ Metadata extraction
Vision output, OCR tokens, and filename are fused into a canonical `ProductQuery` — brand, model, variant (storage/RAM/color/size), identifiers, and a ranked set of Nepal-flavoured search strings.

When a key field is low-confidence, **the UI pauses and asks you to confirm before searching.** Cheap, and it improves results more than any model upgrade would.

### ⑤ Search & discovery
Two lanes run concurrently:

- **SearXNG** — self-hosted metasearch, JSON API, no key, no per-query bill. Finds products on sites we never wrote an adapter for.
- **Store adapters** — purpose-built parsers for each Nepali retailer, with **tiered fetching** (`httpx` → `curl_cffi` → `Playwright`) because modern anti-bot fingerprints TLS before JavaScript ever runs.

All prices normalize to integer paisa NPR, handling both `1,29,999` lakh grouping and `129,999`.

### ⑥ Matching — *is this actually the same product?*
The correctness core. Four signals, cheapest first:

| Signal | Method |
|---|---|
| **Deterministic** | EAN/UPC/MPN exact match → confidence 1.0, short-circuit |
| **Lexical** | Fuzzy title match + model-number match + **variant constraint check** |
| **Semantic** | pgvector cosine over local embeddings |
| **Rerank** | Cross-encoder over the top 20 only |

A conflicting storage/RAM/color is a **variant mismatch, never a match**. Results bucket into **Exact / Likely / Variant / Rejected** — only Exact and Likely enter the main price table, each with a confidence badge and a "why this matched" expander.

### ⑦ Price intelligence
Statistics are **computed, not generated**: min/median/max, spread %, outlier flags, landed cost including shipping, delta-vs-best per row.

The LLM receives **only the structured table** — never raw HTML — must cite listing IDs, and explains the spread using the Nepal-specific drivers above.

---

## Social commerce

Nepal's social commerce grows 30–40% a year, and for many categories it *is* the market. It's also the hardest channel to access legitimately, so the approach is tiered by legal risk:

**Tier S1 — Publicly indexed content.** Search engines index public Facebook page posts, Instagram posts, and TikTok videos. We reach them logged-out via SearXNG and read Open Graph meta tags. No login, no session cookies, no Meta API.

**Tier S2 — Official APIs where they genuinely exist.** TikTok Shop is live in Nepal and has a real sanctioned data path. Instagram and Facebook Graph APIs work only for accounts that connect to us — which is Tier S3.

**Tier S3 — Merchant opt-in.** Since **18 August 2026**, Nepal's Electronic Commerce Act 2081 requires every seller — explicitly including Facebook, Instagram, and TikTok sellers — to register on the Department of Commerce portal. That creates both a registry of legitimate social sellers *and* a compliance incentive for them to be discoverable. Merchants claim their shop, connect via official OAuth, and their inventory becomes first-party structured data.

### Not doing

Logged-in scraping, cookie/session reuse, automated Facebook Marketplace collection, or purchasing scraped datasets. **Facebook Marketplace has no sanctioned access route at any tier** — no API, deliberately excluded from Graph — so it is out of scope rather than attempted.

### Social data, handled honestly

Social listings are structurally messier than retail, and pretending otherwise produces confidently wrong prices:

| Reality | Handling |
|---|---|
| Sellers write *"price inbox"* / *"इनबक्स गर्नुहोस्"* instead of a number | Render **"Price on request"**. Never infer a number. |
| Price sits in comments, not the caption | Capture when publicly visible, else flag undisclosed |
| Posts go stale — a 2023 price is meaningless | Decay confidence with age, show a freshness badge |
| No structured variant data | Can reach *Likely*, **never** *Exact* without a model string |

**Social results render in their own panel, never blended into the verified retail price table.** They answer "where can I get this"; retail listings anchor "what should it cost".

---

## Tech stack

Local and self-hosted wherever the work allows; a hosted model only where it earns its cost.

| Layer | Choice | Why |
|---|---|---|
| **Vision & text models** | Anthropic, OpenAI, or an OpenAI-compatible gateway | Reliable structured output; provider is one setting |
| **OCR** | PaddleOCR PP-OCRv5 (local, CPU) | Free, unlimited, Devanagari support |
| **Search** | Self-hosted SearXNG | No API key, no per-query bill |
| **Embeddings** | BGE-M3 via sentence-transformers (local) | Unlimited, doesn't consume API quota |
| **Backend** | FastAPI · Python 3.12 · Celery | Where the OCR/scraping/ML ecosystem lives |
| **Frontend** | Next.js 15 · TypeScript · Tailwind · shadcn/ui | App Router, server components |
| **Data** | PostgreSQL + pgvector · Redis · MinIO | Vector search alongside relational data |

### Architecture

```
daamly/
├─ apps/
│  ├─ web/                    Next.js 15 · App Router · TS · Tailwind
│  └─ api/                    FastAPI (Python 3.12)
│     ├─ src/bhau/
│     │  ├─ ingest/           upload, PDF→images, perceptual hashing
│     │  ├─ llm/              provider interface · Anthropic · OpenAI/gateway
│     │  ├─ vision/           product identification from photos
│     │  ├─ ocr/              PaddleOCR + barcode decode
│     │  ├─ extract/          vision+OCR fusion → ProductQuery
│     │  ├─ search/           SearXNG · retail adapters · social adapters
│     │  ├─ match/            identifiers → lexical → semantic → rerank
│     │  ├─ reason/           LLM price-difference explainer
│     │  ├─ jobs/             scan jobs: progress board, thread or Celery worker
│     │  └─ core/             db, auth, quota, storage, rate limiting
├─ packages/schemas/          JSON Schema → generated TS + Pydantic types
└─ infra/                     docker-compose: postgres+pgvector, redis,
                              searxng, minio
```

---

## Getting started

> **Status:** Phase 1 in progress. These steps become functional as the vertical slice lands.

**Prerequisites:** Docker, Node 22+, Python 3.12+, [uv](https://docs.astral.sh/uv/)

```bash
git clone https://github.com/anishchaulagain/daamly-ai.git
cd daamly-ai

cp .env.example .env     # set BHAU_LLM_PROVIDER and BHAU_LLM_API_KEY
docker compose -f infra/docker-compose.yml up -d

uv sync && npm run api:dev
cd apps/web && npm install && npm run dev
```

The API applies database migrations when it starts. To run them on their own, use `npm run db:migrate`. After changing a model, add a revision with `npm run db:revision -- --rev-id 0002 -m "what changed"`. CI fails if the models and the migrations disagree.

### Running scans on a worker

By default a scan runs on a thread inside the API, which needs nothing else running. To run scans on a separate worker instead, so an API restart doesn't lose them and several API processes can share the work, set these in `.env` and start the worker next to the API:

```bash
BHAU_REDIS_URL=redis://localhost:6379/0
BHAU_SCAN_WORKER=true

npm run worker     # Celery; --concurrency sets how many scans run at once
```

Progress then goes through Redis, so the scan page keeps updating whichever API process it reaches, and picks up where it left off after a dropped connection. Sign-in limits are counted in Redis too. The upload reaches the worker through storage, so a worker on another machine needs `BHAU_STORAGE_BACKEND=s3`.

### A note on model cost

A scan makes at most two model requests: one to identify the product (or read the quotation) and one to explain the prices. With Claude Opus 5.5 that is roughly two to three US cents a scan; a cheaper model can be set per step. Duplicate uploads are answered from cache, and each user has a daily request limit (`BHAU_DAILY_REQUEST_LIMIT`, default 100). Original uploads are kept (in MinIO, or in `.data/uploads` without Docker), so a scan that stopped early can be retried from its page without choosing the file again. A retry reuses every step that already finished. Sign-in and sign-up are rate limited, per address and, for sign-in, per account, so new accounts can't be created in bulk to get more requests.

### Watching the models

Every model call is recorded with its step, model, tokens, estimated cost, latency and outcome. The **Usage** page in the dashboard shows the totals, a breakdown by step and model, and recent failures. Costs come from list prices; set `BHAU_MODEL_PRICES` for models Daamly doesn't know. Log lines carry the scan they belong to, and `BHAU_LOG_FORMAT=json` switches to one JSON object per line.

To see each scan as a trace, start Jaeger and point the API at it:

```bash
docker compose -f infra/docker-compose.yml --profile observability up -d jaeger
export OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4318   # then restart the API
# traces: http://localhost:16686, service "daamly-api"
```

### Checking model quality

`npm run eval` runs saved photos, quotations and price tables through the configured models. It scores identification, the extracted query and the price explanation, and saves each run so two runs can be compared before you switch model or prompt. It shows an estimated cost and asks before it spends anything. See [apps/api/evals/README.md](apps/api/evals/README.md).

---

## Roadmap

| Phase | Scope | Status |
|---|---|---|
| **1** | Vertical slice — upload → vision → OCR → one store → comparison table | 🔨 In progress |
| **2** | Retail breadth — SearXNG, tiered fetcher, Hamrobazaar/Oliz/NeoStore/ITTI, then Daraz | ⬜ Planned |
| **3** | Matching quality — pgvector, variant constraints, rerank, confidence buckets | ⬜ Planned |
| **4** | Users & dashboard — auth, SSE progress, scan history, quotas | ⬜ Planned |
| **5** | Social commerce — Tier S1 → TikTok Shop → merchant portal | ⬜ Planned |
| **6** | Intelligence & durability — verdict panel, price history, scraper health | ⬜ Planned |

**Phase 1 deliberately front-loads the two hardest problems — anti-bot fetching and product matching — rather than meeting them at the end.**

**Daraz is scheduled last in Phase 2** despite being the largest catalog: it's the hardest anti-bot target, and sequencing it first would block everything behind it.

---

## Development

Built test-first. Every scraper has committed HTML fixtures so parser tests run offline and **selector drift fails a test rather than silently returning zero results** — the classic scraper failure mode.

The matching module is gated on a labelled golden set of known product pairs, targeting **≥90% precision** on Exact+Likely matches. A wrong match costs far more user trust than a missed one.

```bash
cd apps/api && uv run pytest        # backend
cd apps/web && npm test             # frontend
```

---

## Scraping conduct

Public pages only · `robots.txt` respected per path · rate-limited per domain · identifying user-agent (`DaamlyBot`) · no authentication-walled content · **always links out to the seller**. The goal is to send traffic to Nepali retailers, not to replace them.

**Content Signals are honoured.** Nepali retailers behind Cloudflare publish machine-readable permissions alongside their crawl rules:

```
Content-Signal: search=yes, ai-train=no, use=reference
```

That is exactly the use this project makes of them — indexing, short excerpts, and linking back — and it is enforced in code rather than assumed:

| Signal | Our behaviour |
|---|---|
| `search=yes` | Index and return hyperlinks with short excerpts |
| `ai-train=no` | We never train on scraped content |
| `ai-input=no` | That site is **excluded from the LLM explainer prompt** |
| `use=reference` | Every listing links back to the seller |

An *absent* signal means the operator neither grants nor restricts, and is treated as such. Reading silence as refusal would mean declining the great majority of sites, which publish nothing at all.

---

## Documentation

**[`PLAN.md`](PLAN.md)** — the full technical plan: data model, per-stage detail, build phases, verification strategy, risk register, and the research sources behind every decision.

## License

MIT — see [LICENSE](LICENSE).
