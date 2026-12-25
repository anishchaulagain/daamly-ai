# भाउ · Bhau — Nepal Product Discovery & Price Intelligence

> *"Bhau kati?"* — "What's the rate?" The first question in every Nepali market transaction.

**Name rationale:** `भाउ / bhau` is the everyday Nepali word for *market rate* — not the formal `मूल्य/mulya` (price) but the word you actually say to a shopkeeper. Short, one syllable, bilingual-friendly, unclaimed in Nepali tech, and it means exactly what the product does. Runner-ups if you want to swap: **Kati** (कति, "how much") or **KhojBhau** (खोज + भाउ, "find the rate"). The name appears only in `package.json`, the header component, and docs — trivial to change later.

---

## 1. Context

A Nepali shopper who sees a product — in a shop, in a friend's hand, in a PDF quotation, in a Facebook post — has no reliable way to answer *"where can I buy this, and who actually has the best price?"*

The market is fragmented across four channels that no existing tool unifies:

1. **Marketplaces** — Daraz dominates; Hamrobazaar covers new + used classifieds.
2. **D2C electronics retailers** — SmartDoko, Oliz, NeoStore, ITTI, each with its own pricing.
3. **Social commerce** — Facebook pages/groups, Instagram shops, TikTok Shop. **Growing 30–40% annually for five years running**, and for many categories this is where the actual market is.
4. **Physical retail** — out of scope, but the uploaded photo often comes from here.

Price spreads for an identical SKU routinely hit 20–40%, driven by grey-import vs official-warranty stock, used vs new, VAT-bill vs no-bill, and variant confusion (128GB vs 256GB under near-identical titles).

**Bhau** takes an image, PDF, or screenshot and returns: what the product is, where it's available across all four channels, a normalized price comparison, and an LLM explanation of why prices differ and which deal is genuinely best.

**Current state:** `D:\side-projects\search-products` is empty. Greenfield.

---

## 2. What makes this different

`paisabachau.com` already does basic Nepali price comparison across Daraz/Jeevee/Hamrobazar. Three things separate Bhau:

1. **Image/PDF input** — you photograph the thing, you don't type its name. Most people don't know the exact model string.
2. **Match confidence as a first-class output** — we show *why* two listings are the same product, and refuse to blend variants. A comparison table that silently prices a 128GB against a 256GB is worse than no table.
3. **Social commerce coverage** — the channel everyone else ignores because it's hard, approached through a legally defensible path (§6) rather than brute-force scraping.

---

## 3. Research findings that shaped this plan

Verified against live sources, December 2026. Several of these invalidate assumptions that would have cost real build time.

| Finding | Impact |
|---|---|
| **SastoDeal closed (2023); Gyapu inactive (2025)** — both still appear on every "top Nepali e-commerce" listicle | Do not build those adapters. Live targets listed in §5 Stage 4. |
| **Nepal E-Commerce Act 2081: since 18 Aug 2026, every seller — including Facebook/Instagram/TikTok sellers — must register on `online.doc.gov.np`** | Creates a government registry of legitimate social sellers *and* gives sellers a compliance incentive to be discoverable. Foundation of the merchant opt-in strategy (§6). |
| **TikTok Shop is operational in Nepal** (TikTok unbanned Aug 2024; sellers actively trading, feature set reduced vs major markets) | Worth building. Not a dead end. |
| **No Facebook Marketplace API exists and never has** — deliberately excluded from Graph API. Meta Content Library *does* now cover Marketplace search but is restricted to approved academic/nonprofit researchers | Marketplace is not accessible to a commercial product by any sanctioned route. Excluded from scope. |
| **Instagram Basic Display API shut down 4 Dec 2024.** Graph API serves Business/Creator accounts only, needs a linked Page + Meta app review, ~200 calls/hr/user | Official IG access only works for *merchant-connected* accounts — which is exactly the opt-in model. |
| **`:free` model IDs churn** — Qwen3-VL was free in July 2026, now paid | Never hardcode a model ID. Resolve at runtime. |
| **Current free image-input models:** `nvidia/nemotron-3.5-super-vl:free`, `google/gemma-4-31b-it:free`, `google/gemma-4-26b-a4b-it:free`, `meta/muse-ember-1.1:free` | Initial preference chain. |
| **`nvidia/nemotron-3.5-embed-8b:free` accepts image input; `nvidia/nemotron-3.5-rerank-8b:free` exists** | Free multimodal embeddings + reranking, landing directly on the matching stage. |
| **OpenRouter free tier: 20 req/min, 50 req/day until $10 lifetime credits (then 1,000/day)** | The single hardest scaling constraint. Drives caching, quotas, BYO-key. |
| **Cloudflare 2026 fingerprints TLS (JA3/JA4) before JS executes** — plain `httpx`/`requests` rejected instantly on protected sites | Scraping needs tiered fetching, not one client. Daraz needs the top tier. |

---

## 4. Architecture

```
bhau/
├─ apps/
│  ├─ web/                    Next.js 15 · App Router · TS · Tailwind · shadcn/ui
│  └─ api/                    FastAPI (Python 3.12)
│     ├─ app/
│     │  ├─ ingest/           upload, type routing, PDF→images, pHash
│     │  ├─ vision/           OpenRouter client + runtime model registry
│     │  ├─ ocr/              PaddleOCR (PP-OCRv5) + barcode decode
│     │  ├─ extract/          VLM+OCR fusion → canonical ProductQuery
│     │  ├─ search/
│     │  │  ├─ searxng.py     self-hosted meta-search client
│     │  │  ├─ retail/        per-store adapters
│     │  │  └─ social/        social-channel adapters (§6)
│     │  ├─ match/            identifiers → lexical → semantic → rerank
│     │  ├─ reason/           LLM price-difference explainer
│     │  └─ core/             db, auth, quota, SSE, rate limiting
│     └─ worker/              Celery tasks, one per pipeline stage
├─ packages/schemas/          JSON Schema → generated TS + Pydantic types
└─ infra/docker-compose.yml   postgres+pgvector · redis · searxng · minio
```

**Why split TS/Python:** PaddleOCR, pyzbar, curl_cffi, Playwright and sentence-transformers are Python-only; the dashboard wants Next.js. One shared schema package keeps the boundary honest.

---

## 5. The pipeline

Seven stages, each a separately-retryable Celery task that persists its output. A failure in stage 5 must never re-run the VLM call from stage 1 — non-negotiable given the 50 req/day cap.

### Stage 0 — Ingest
- Accept `image/*`, `application/pdf`, HEIC. Original to MinIO.
- **PDF:** PyMuPDF. Extract the embedded text layer first — free, perfect accuracy. Only render + OCR when no text layer exists. Most Nepali quotations are digital PDFs, so this skips OCR entirely for them.
- **Image:** EXIF-rotate, strip metadata, resize to 1536px longest edge.
- Compute `sha256` + perceptual `phash`. **A duplicate or near-duplicate upload returns the cached scan without spending an OpenRouter request** — the primary defense against the daily cap.

### Stage 1 — Computer vision (identify the product)
- OpenRouter call with forced JSON schema:
  `{brand, product_type, model_guess, color, visible_logos[], condition, distinguishing_features[], per_field_confidence}`
- **Model registry** (`vision/registry.py`): on boot and every 6h, fetch `/api/v1/models`, filter `id.endswith(":free")` AND `architecture.input_modalities` contains `image`, rank against a configured preference list, cache the chain. On 429/404, fail over to the next entry. This is what keeps the system running the day a model stops being free.
- Redis token bucket enforces 20 req/min; Celery backs off rather than erroring.

### Stage 2 — OCR (PaddleOCR)
- PP-OCRv5 locally on CPU — no quota, no cost, unlimited. English + Devanagari recognition models (Nepali quotations and shop signage mix both).
- **pyzbar barcode decode runs alongside.** An EAN/UPC converts matching from fuzzy to exact — the single highest-value signal in the pipeline when present.
- Regex harvest: model numbers `[A-Z]{2,}[-\s]?\d{3,}`, MPN/SKU, capacity `\d+\s?(GB|TB)`, NPR prices (`रु|Rs\.?|NPR`, handling both `1,29,999` lakh grouping and `129,999`).

### Stage 3 — Metadata extraction (fusion)
Text LLM fuses VLM output + OCR tokens + filename into the canonical **`ProductQuery`**:
```
brand, model, variant{storage, ram, color, size}, category,
identifiers{ean, upc, mpn}, keywords[], confidence_per_field,
query_strings[]        # ranked, Nepal-flavoured + channel-specific:
                       #  "iPhone 15 Pro 256GB price in Nepal"
                       #  "\"iPhone 15 Pro\" site:daraz.com.np"
                       #  "iPhone 15 Pro site:facebook.com Nepal"
```
**When any key field is low-confidence the UI pauses and asks the user to confirm before searching.** Cheap, and it lifts match quality more than any model upgrade would.

### Stage 4 — Search & discovery (retail channel)
Two lanes run concurrently:

- **Lane A — SearXNG** (self-hosted, JSON output enabled, no API key, no per-query bill). Engines: Google, Bing, DuckDuckGo, Brave. Fires templated `query_strings` plus `site:`-restricted variants. Finds products on sites we never wrote an adapter for.
- **Lane B — Retail store adapters**, each implementing `search(query) -> list[Listing]` and `fetch(url) -> Listing`:

  | Store | Domain | Notes |
  |---|---|---|
  | Daraz Nepal | daraz.com.np | Largest catalog; Cloudflare-protected, top fetch tier |
  | Hamrobazaar | hamrobazaar.com | Classifieds — new *and* used, must be condition-tagged |
  | SmartDoko | smartdoko.com | Electronics/appliances |
  | Oliz Store | olizstore.com | Electronics/peripherals |
  | NeoStore | neostore.com.np | Electronics |
  | ITTI | itti.com.np | Laptops/gaming |
  | Jeevee | jeevee.com | Pharmacy/wellness |
  | BooksMandala | booksmandala.com | Books |
  | Muncha | muncha.com | Gifting/diaspora |

- **Tiered fetching** (`search/fetch.py`): `httpx` → `curl_cffi` (TLS impersonation) → `Playwright`. Each adapter declares its minimum tier so we don't pay Playwright cost on simple sites. Per-domain rate limiting, robots.txt check, descriptive UA, 24h response cache in Postgres.
- **Normalization:** price → integer paisa NPR, plus stock status, seller, condition, shipping, warranty text, URL.

### Stage 5 — Matching (is this actually the same product?)
The correctness core. Four signals, cheapest first:

1. **Deterministic** — EAN/UPC/MPN exact match → confidence 1.0, short-circuit.
2. **Lexical** — RapidFuzz on normalized titles + model-number match + **variant constraint check**: conflicting storage/RAM/color is a *variant mismatch*, never a match.
3. **Semantic** — pgvector cosine over embeddings. Local `sentence-transformers` (BGE-M3, CPU, unlimited) by default; `nvidia/nemotron-3.5-embed-8b:free` available to embed the *uploaded image itself* against listing images.
4. **Rerank** — `nvidia/nemotron-3.5-rerank-8b:free` over the top 20 only.

Output: `match_confidence` + human-readable `match_reasons[]`, bucketed **Exact / Likely / Variant / Rejected**. Only Exact and Likely enter the main price table; Variant gets a separate "other variants & similar" section. Every row carries a confidence badge with a "why this matched" expander.

### Stage 6 — Price intelligence & LLM explanation
- **Computed, not generated:** min / median / max, spread %, outlier flags, **landed cost** (price + shipping), delta-vs-best per row, seller trust score.
- The LLM receives **only the structured table**, never raw HTML, and must cite listing IDs. It produces a best-deal recommendation and explains the spread.
- **Nepal-specific price drivers encoded explicitly** — these explain most real variance and are what make the output locally credible rather than generic:
  - official warranty vs grey/international import stock (the #1 driver for electronics)
  - new vs used (Hamrobazaar and social listings especially)
  - VAT bill vs no-bill pricing
  - inside-valley vs outside-valley delivery
  - cash-on-delivery availability

### Stage 7 — Per-user dashboard
- **Auth:** Auth.js (email+password + Google), Postgres sessions. Every query passes through a shared `current_user` dependency that scopes by `user_id` **at the repository layer, not per-route** — so a forgotten filter in a new endpoint can't leak another user's scans.
- **Pages:**
  - `/dashboard` — recent scans, tracked products, total savings identified
  - `/scan/new` — dropzone + **live SSE progress**: `ingested → identified → OCR → searched 9 retailers + 3 social channels → matched 23 listings → done`
  - `/scan/[id]` — editable product card · retail comparison table (store · price · condition · warranty · stock · Δ vs best · link out) · **separate social-sellers panel** (§6) · LLM verdict · confidence badges
  - `/products/[id]` — price history chart, tracking toggle
  - `/settings` — quota usage, bring-your-own OpenRouter key
- **Merchant mode** — a separate role for Nepali sellers to claim and manage their own listings (§6, Phase 5).

---

## 6. Social commerce layer

Nepal's social commerce grows 30–40% a year and for many categories *is* the market. It's also the single hardest channel to access legitimately. The approach is tiered by legal risk, strongest-footing first.

### Tier S1 — Publicly indexed social content *(primary; no login, no Meta API)*
Google and Bing index public Facebook page posts, public Instagram posts, and TikTok videos. We reach them through SearXNG with channel-scoped queries (`site:facebook.com`, `site:instagram.com`, `site:tiktok.com` + brand/model + Nepal terms), then fetch the **logged-out public page** and read Open Graph meta tags (`og:title`, `og:description`, `og:image`), which render without authentication.

This yields discovery and caption text — and captions are exactly where Nepali social sellers put prices. No login, no session cookies, no Meta API, no personal-data harvesting beyond the public shop name.

### Tier S2 — Official APIs, where they genuinely exist
- **TikTok Shop** — Partner/Display API. TikTok Shop is live in Nepal with active sellers; this is the one social channel with a real sanctioned product-data path.
- **Instagram Graph API** — Business/Creator accounts only, requires a linked Page and Meta app review (~200 calls/hr/user). Only usable for accounts that *connect to us*, which is precisely Tier S3.
- **Facebook Pages Graph API** — same: works for Pages a merchant connects.
- **Facebook Marketplace** — **no sanctioned route exists.** No API, deliberately excluded from Graph; Meta Content Library covers it only for approved academic/nonprofit researchers. **Out of scope.**

### Tier S3 — Merchant opt-in *(the strategic unlock)*
Since **18 August 2026**, Nepal's E-Commerce Act 2081 requires every seller — explicitly including Facebook, Instagram and TikTok sellers — to register on the Department of Commerce portal (`online.doc.gov.np`), with the Department warning of legal action against non-listed businesses.

Two consequences we can build on:
1. A **government registry of legitimate social sellers** exists to seed merchant outreach from.
2. Sellers now have a **compliance and visibility incentive** to be findable in a legitimate directory.

So we build a **merchant portal**: a Nepali social seller claims their shop, connects their Instagram/Facebook Page via official OAuth or uploads a catalog, and their inventory becomes first-party structured data. This converts the hardest-to-scrape channel into the *highest*-quality one, and it's a defensible moat — scraped competitors can't replicate consented data.

### Explicitly not doing
Logged-in scraping, cookie/session reuse, automated Facebook Marketplace collection, or purchasing scraped social datasets. Reasons: Meta's terms prohibit automated collection without permission, seller names and profile links are personal data, accounts get banned, and Nepal's own privacy regime applies. Courts have held logged-out public scraping isn't ToS "use" — that supports Tier S1 and nothing beyond it.

### Social listing data quality — handled honestly
Social listings are structurally messier than retail, and pretending otherwise would produce confidently wrong prices:

| Reality | Handling |
|---|---|
| Sellers write *"price inbox"*, *"PM for price"*, *"इनबक्स गर्नुहोस्"* instead of a number | Detect and render **"Price on request"**. Never infer a number. |
| Price sits in comments, not the caption | Capture when publicly visible; otherwise flag as undisclosed. |
| Posts go stale — a 2023 price is meaningless | Extract post date, **decay confidence with age**, show a freshness badge. |
| No structured variant data | Social listings can reach *Likely* but **never** *Exact* without an explicit model string. |

**Therefore: social results render in their own panel with freshness and confidence badges, never blended into the verified retail price table.** They inform the "where can I get this" question; retail listings anchor the "what should it cost" answer.

---

## 7. Data model (Postgres + pgvector)

`users` · `uploads` · `scans` · `product_queries` · `channels` · `stores` · `social_sellers` · `listings` · `listing_snapshots` (append-only price history) · `matches` · `verdicts` · `scrape_runs` · `tracked_products` · `quota_usage` · `merchants` · `merchant_connections`

`listings` carries a `channel` discriminator (`retail` | `social` | `merchant`) plus `price_disclosed: bool` and `observed_at` so the UI can apply the right trust treatment per row.

---

## 8. Build phases

**Phase 1 — Vertical slice, one store, end to end.** `docker compose up`; upload → VLM → PaddleOCR → ProductQuery → *one* adapter (SmartDoko: simple, unprotected, ideal for proving the loop) → naive match → table in a minimal Next.js page. **Deliberately front-loads the two hardest problems — anti-bot and matching — instead of meeting them at the end.**

**Phase 2 — Retail breadth.** SearXNG container with JSON output. Tiered fetcher. Adapters for Hamrobazaar, Oliz, NeoStore, ITTI. **Daraz last** — biggest catalog but hardest target; sequencing it first would block everything else.

**Phase 3 — Matching quality.** pgvector, embeddings, variant constraints, rerank, confidence buckets, "why this matched". Golden-fixture set of ~30 labelled product pairs.

**Phase 4 — Users & dashboard.** Auth, repository-layer user scoping, SSE progress, scan history, quotas, BYO key, full dashboard.

**Phase 5 — Social commerce.** Tier S1 (SearXNG + OG-tag extraction) → social panel with freshness/confidence badges → TikTok Shop API (Tier S2) → merchant portal with IG/FB OAuth (Tier S3).

**Phase 6 — Intelligence & durability.** LLM verdict panel with Nepal-specific drivers, scheduled re-scrapes, price history charts, adapter health monitoring, admin view.

### Status at 2026-12-24

Phases 1, 3, 4 and 6 are partly built. The pipeline runs end to end. Matching has a 43-pair golden set. Auth, user scoping, SSE, quotas and the dashboard work, and the verdict panel is done. Phase 2 has two store adapters. Phase 5 has not started.

Live runs gave 19 scans: 10 completed and 9 failed. Every failure came from the free models: a low-confidence identification (5), a missing key (2), and a music model being picked (2). The phases below put the model layer first for that reason.

**Phase 7 — Model providers, observability, evals.** *(Decided 2026-12-21; reverses the free-tier-only decision in §1 and the registry row in §10.)* Three PRs, in this order, because observability needs the provider layer and evals need both:

- **7a — Providers.** A new `bhau/llm/` package with one `LLMProvider` interface: messages made of text and image parts, plus an optional JSON schema, in; text, parsed JSON, token usage, model, latency and request id out. Three adapters:
  - **Anthropic**: the official `anthropic` SDK, Messages API, base64 image blocks, structured output through `output_config.format`. Default model `claude-opus-5-5` for both roles, overridable per role.
  - **OpenAI**: the official `openai` SDK with JSON-schema output. No default model: one must be set.
  - **Gateway**: the OpenAI adapter with a base URL, which covers OpenRouter, LiteLLM, Vercel AI Gateway and Cloudflare AI Gateway. No default model.

  Settings are `BHAU_LLM_PROVIDER`, `BHAU_LLM_API_KEY`, `BHAU_LLM_BASE_URL`, `BHAU_VISION_MODEL` and `BHAU_TEXT_MODEL`.

  The vision, reader and verdict clients keep their prompts and their grounding checks, and call the provider instead of building HTTP requests by hand. The SDKs' own retries replace the failover chain. A rejected key fails fast, and anything else fails once, with a message that names the provider. Delete `vision/catalog.py`, `vision/registry.py`, the preferred-model lists and their tests.

  The quota becomes an abuse limit rather than a free-tier budget: requests per user per day, default 100, set in the environment.
- **7b — Observability.**
  - A `model_calls` table records the scan, user, stage, provider, model, latency, input/output/cache tokens, estimated cost, outcome, error and request id. Cost comes from a per-model price table kept in code and overridable in settings; an unknown model records no cost rather than a guessed one.
  - Logs become JSON lines that carry the scan id.
  - OpenTelemetry adds a span per pipeline stage and per model call, using the `gen_ai.*` attributes. Traces export over OTLP only when `OTEL_EXPORTER_OTLP_ENDPOINT` is set, and otherwise cost nothing. Jaeger is added to docker-compose under an `observability` profile for local traces.
  - `GET /me/usage` and a **Usage** page in the dashboard show calls, tokens, cost, and p50/p95 latency by stage and model, with failures listed.
- **7c — Evals.** An `apps/api/evals/` package and an `npm run eval` CLI. Evals spend real money, so the CLI prints an estimated cost and asks for confirmation before it runs. Three suites:
  - **identify**: about 30 labelled photos and quotations. Scores brand, model and variant exact match, and whether the model is unsure when it should be: an unreadable photo should get low confidence, not a confident guess.
  - **extract**: field-level accuracy of the fused `ProductQuery` on the same inputs.
  - **verdict**: about 15 price tables saved from real scans, checked by deterministic rules: every citation exists, every price mentioned is in the table, and no field names appear in the prose. An LLM-judged helpfulness score comes later, and only if the rules stop catching regressions.

  Every run records its score, cost and latency to `evals/results/<provider>-<model>-<date>.json`, and `--compare` diffs two runs. Not in CI; a manual `workflow_dispatch` job can run them with a key from repository secrets.

  *As built (2026-12-24):* the harness is `bhau/evals/`, with cases and results in `apps/api/evals/`. The identify and extract suites share one model call per input. Eval calls are traced and logged through 7b's recorder, but they are not written to `model_calls`: that table is per user and evals belong to none, so their cost goes into the results file instead. Verdict cases are exported from completed scans with `npm run eval -- export-verdicts`.

  **Needs the user.** Original uploads are not kept (storage was never wired up), so the identify suite needs about 30 real photos and quotations. Claude drafts the labels and the user corrects them.

**Phase 8 — Durability and safety.**
- Rate limiting on `/auth/login` and `/auth/register`. *(Done 2026-12-24: sign-in per address (30 / 15 min) and per account (10 failures / 15 min, cleared by a success), sign-up per address (5 / hour). The dashboard forwards the browser's address, which the API trusts only from `BHAU_TRUSTED_PROXIES`. Counts are in-process, or in Redis when `BHAU_REDIS_URL` is set.)*
- Alembic, with a baseline migration of the current schema, replacing `create_all` on boot. *(Done 2026-12-24: revision `0001` is the baseline. A database made by `create_all` is stamped at it rather than rebuilt. CI checks that the migrations build exactly the models' schema, on SQLite and on Postgres.)*
- Uploads stored in MinIO, so originals are kept for rescans and eval fixtures. *(Done 2026-12-24: originals are kept per user, in MinIO (`s3`) or a folder (`local`). A failed scan can be retried from its original with `POST /scans/{id}/retry` and the "Try again" button, reusing finished stages. `npm run eval -- export-inputs` turns kept originals into identify cases with drafted labels.)*
- A Celery worker runs scans instead of API threads, with progress over Redis pub/sub so SSE survives restarts and works with more than one API process. *(Done 2026-12-24: with `BHAU_SCAN_WORKER` on, scans are queued for `npm run worker` and the upload is handed over through storage. Progress goes to a Redis stream rather than pub/sub: pub/sub drops whatever is published while nobody is subscribed, and a stream can be read again from the last event id, so a reconnecting browser sends `Last-Event-ID` and gets only what it missed. Without Redis, scans still run on API threads with an in-process board. Tasks are acknowledged on receipt, so a worker that dies mid-scan does not spend the allowance twice; the scan shows as failed and can be retried. Sign-in counts move to Redis with the same setting.)*

**Phase 9 — Search coverage.** This is the largest remaining quality limit, since most search engines block us.
- Store adapters for SmartDoko, Oliz, ITTI, Hamrobazaar, Jeevee and Muncha, then Daraz behind the Playwright tier. *(ITTI done 2026-12-24. A live check of the rest the same day, with the DaamlyBot user agent: SmartDoko answers 520 from Cloudflare and Oliz (olizstore.com) answers 403, and neither is worked around. Jeevee and Muncha disallow their search pages in robots.txt, and both sell outside electronics, so they wait until a product category needs them. Hamrobazaar allows `/search/product` but renders its results in the browser, so it waits for the Playwright tier along with Daraz. ITTI is a Next.js App Router site whose products are in the page's flight payload rather than in HTML cards; `bhau.search.flight` reads that payload, and any later Next.js store can reuse it. Fixed 2026-12-25: a scan fires six queries and ITTI's was seventh, so it was never searched. The readable stores now come first, SmartDoko and Oliz are dropped, NeoStore and BooksMandala product pages are read as well as their category pages, store blogs are not fetched, and results from sites with no sign of selling in Nepal are ignored. One live "Asus Vivobook 15" search went from 82 listings with 8 prices to 33 with 20.)*
- A structural `listings` table instead of listings held only in stage JSON.
- Scheduled re-scrapes and price-history charts (the rest of Phase 6).

**Phase 10 — Matching quality.**
- A golden set labelled by someone other than the author, to get an honest precision figure.
- pgvector semantic matching and a rerank step for listings the rules can't decide.

**Phase 11 — Social commerce** (Phase 5 as planned). It comes last because it depends on the matching confidence from Phase 10.

---

## 9. Verification

- **Per stage:** fixture-based unit tests. Saved HTML fixtures per adapter so parser tests run offline and **selector drift fails a test rather than silently returning zero results** — the classic scraper failure mode.
- **Matching:** the labelled golden set is the quality gate — target **≥90% precision on Exact+Likely**. A wrong match costs far more trust than a missed one. Runs on every change to `match/`.
- **End to end:** upload four real fixtures — (a) a phone photo, (b) a PDF quotation with a text layer, (c) a blurry shelf photo with a barcode, (d) a screenshot of a Facebook shop post — and confirm each produces a correctly-bucketed table with social results properly segregated.
- **Social-specific:** assert a *"price inbox"* post renders **"Price on request"** and never a fabricated number. This is the correctness test that matters most for the social channel.
- **Live:** `curl` the SearXNG JSON endpoint directly to confirm search works independently of the app; call each adapter's `search()` from a REPL.
- **Quota:** confirm a duplicate upload returns the cached scan without consuming an OpenRouter request.

---

## 10. Risks & mitigations

| Risk | Mitigation |
|---|---|
| **Model spend grows with users** (paid providers since Phase 7) | pHash/sha256 cache, at most two model calls per scan, per-user daily request limit, per-call cost recorded in `model_calls` and shown on the Usage page |
| A provider or prompt change quietly makes identification worse | Phase 7c eval suites with saved results; compare runs before switching model or prompt |
| Daraz blocks scraping (Cloudflare fingerprints TLS pre-JS) | Tiered fetcher with Playwright top tier; robots.txt respected; low rate; 24h cache. Scheduled last so it never blocks other work. Evaluate their affiliate program as a legitimate data path |
| **Meta blocks or legally objects to social collection** | Tier S1 stays logged-out and public-only; Marketplace excluded entirely; the real answer is Tier S3 merchant opt-in, which is consented and unblockable |
| Social prices stale or undisclosed → wrong advice | Freshness decay, "Price on request" detection, segregated panel, never blended into the retail table |
| Scraper selector drift | Fixture tests + `scrape_runs` health table + admin alerting on success-rate drop |
| Wrong matches destroying trust | Variant constraint check, confidence buckets, Exact+Likely only in the main table, visible match reasoning |
| Legal/ToS generally | Public pages only, robots.txt respected, rate-limited, identifying UA, no auth-walled content, always link out to the seller |

---

## 11. Open decisions (defaults chosen, cheap to revisit)

- **Semantic matching defaults to local BGE-M3** rather than the free OpenRouter embedding model — the daily request cap is the binding constraint, and local embeddings don't touch it.
- **Daraz scheduled last** in Phase 2 despite being the largest catalog, so anti-bot work never blocks the rest of the build.
- **Facebook Marketplace excluded** rather than attempted — no sanctioned access route exists at any tier.
- **Social commerce is Phase 5, not Phase 2** — it depends on the matching and confidence infrastructure from Phase 3 being in place, because social data is exactly where naive matching produces confidently wrong answers.

---

## 12. Sources

- [Top Nepali online shopping sites, 2026](https://topnepali.com/top-nepali-online-shopping-sites) — live/closed store status
- [Nepal's E-Commerce Registration Mandate, Explained](https://companysathi.com/blog/ecommerce-registration-mandate-nepal-2026) — Act 2081, 18 Aug 2026 enforcement
- [TikTok Shop & Social Commerce Nepal 2026](https://gurkhatech.com/tiktok-shop-social-commerce-nepal-2026/) — social commerce growth, TikTok Shop status
- [Facebook Marketplace API: Why There Isn't One](https://sociavault.com/blog/facebook-marketplace-api-alternative)
- [Which Instagram Scrapers Still Work in 2026](https://www.socialcrawl.dev/blog/instagram-scraping-2026) — Basic Display API shutdown, Graph API limits
- [OpenRouter Free Models & Limits](https://buldrr.com/openrouter-free-api-keys-free-models-simple-guide) — 20/min, 50/day, 1000/day tiers
- [How to Bypass Cloudflare When Web Scraping, 2026](https://scrapeops.io/web-scraping-playbook/how-to-bypass-cloudflare/) — TLS fingerprinting
- [Self-hosting SearXNG as a JSON API](https://dev.to/greatsage_sh/skip-the-search-api-bill-self-hosting-searxng-for-private-search-and-free-llmrag-web-results-p23)
