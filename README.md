# XylusInfo AI Chatbot (`XylusInfo-ChatBot`)

A production-ready, multi-tenant RAG AI support chatbot platform built for **XylusThemes** (and extensible to any website) using **FastAPI**, **LangGraph**, **Qdrant**, **PostgreSQL**, **Sentence-Transformers**, **Groq LLM**, and a **Vanilla JavaScript embeddable widget**.

---

## Key Features

- **Multi-Tenant Isolation**: Strict `website_id` payload filtering in Qdrant, origin-validated widget sessions, and scoped JWT session tokens (`session_token`).
- **Global Plugin Keyword Intelligence**: Reconciled 28-entry XylusThemes plugin & addon catalog (`backend/rag/plugin_aliases.py`) supporting official names, acronyms (`IFE`, `IEE`, `IME`, `WPEA`, `WPBD`, `WPSI`, `FES`, `XFES`, `XTFE`, `XTFL`, `EEC`, `ED`, `ES`), short names, natural-language phrasings, typos, hyphen/underscore/compact normalization, ambiguous-term clarification, and multi-turn follow-up context.
- **Hybrid RAG & Documentation-First Retrieval**: Dense `all-MiniLM-L6-v2` embeddings (with persistent `hf_cache` Docker volume + non-blocking startup pre-warming), keyword overlap, RRF fusion, settings-page diversity, and official-docs preference over marketing pages.
- **Verified Documentation Screenshots & Click-to-Zoom Lightbox**: Deterministic, eligibility-gated `doc_images` attachment from Qdrant with URL sanitization, responsive rendering, and a full-screen accessible zoom/pan/pinch lightbox.
- **Smart Human Support Request Form**: Deterministic escalation for explicit support requests and persistent unresolved technical issues, rendering an inline `#279BD7` form with prefilled email, auto-detected plugin, collision-safe `XYL-YYYY-XXXXXX` reference IDs, and PostgreSQL persistence (`support_requests`).
- **Automatic Chat Transcript Emails**: Persistent 3-minute close/inactivity finalization with resume cancellation, atomic single-worker claims, idempotent dual-recipient queueing (`email_outbox`) for both customer and support (`XYLUS_SUPPORT_EMAIL`), safe Markdown-to-HTML + inline screenshots + clickable links + plain-text fallback, and exponential-backoff SMTP retries (Brevo SMTP compatible).
- **Premium Theme-Isolated Widget UI**: `540px × 720px` desktop window (`Inter` typography isolated under `#ai-chatbot-widget-root`), responsive mobile layout, conversation history, search, and transcript export.
- **Weekly Automated Content Sync**: Background scheduler (`WeeklySyncScheduler`) with deterministic `page_local_v2` chunking.

---

## Architecture

```
Visitor Browser (Vanilla JS Widget: /widget/widget.js + /widget/style.css)
        │  HTTPS / JSON (Origin-checked + Scoped Session JWT)
        ▼
FastAPI Backend (backend/main.py)
  ├── /api/widget/*       (Config, email-validated session init)
  ├── /api/chat/*         (LangGraph RAG workflow, history, search, session events)
  ├── /api/support/*      (Human support ticket submission + email queueing)
  ├── /api/websites/*     (Admin tenant management)
  ├── /api/ingestion/*    (Document upload & website crawling)
  └── Background Workers  (WeeklySyncScheduler + TranscriptAndEmailWorker)
        │
        ├──► PostgreSQL 17 (websites, visitors, conversations, messages,
        │                   support_requests, email_outbox, website_pages)
        ├──► Qdrant        (chatbot_documents, mandatory website_id filter)
        ├──► Groq API      (Grounded answer generation)
        └──► SMTP Server   (Brevo / standard STARTTLS SMTP delivery)
```

---

## Quick Start (Docker Compose)

### 1. Configure Environment Variables

Copy `.env.example` to `.env` and fill in your credentials (never commit `.env`):

```bash
cp .env.example .env
```

Key variables:
- `GROQ_API_KEY`, `GROQ_MODEL`, `GROQ_SECONDARY_MODEL`
- `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_PASSWORD_URLENCODED`, `POSTGRES_DB`
- `ADMIN_API_KEY`, `JWT_SECRET_KEY`
- `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_USE_TLS`, `SMTP_FROM_EMAIL`, `SMTP_FROM_NAME`
- `XYLUS_SUPPORT_EMAIL` (e.g. `support@xylusinfo.com`)
- `TRANSCRIPT_DELAY_SECONDS` (default `180`)

### 2. Start Services

```bash
docker compose up -d --build
```

### 3. Run Database Migrations

```bash
docker exec chatbot-backend alembic -c /app/backend/alembic.ini upgrade head
```

### 4. Verify Health

```bash
curl http://localhost:8001/health
```

Expected response includes PostgreSQL connectivity, Qdrant connectivity, and `embedding_model.ready: true`.

---

## Embedding the Widget (WordPress / Any Website)

Add this single `<script>` tag before `</body>` (or via WordPress `wp_footer` hook):

```html
<script
  src="https://YOUR_BACKEND_DOMAIN/widget/widget.js"
  data-website-id="YOUR_PUBLIC_WEBSITE_ID"
  data-api-base="https://YOUR_BACKEND_DOMAIN"
  defer
></script>
```

---

## Running Offline Tests (Zero LLM Calls / Zero Real Emails)

```bash
# Python backend & RAG suites
python -m unittest backend/tests/test_global_catalog_coverage.py -v
python -m unittest backend/tests/test_global_plugin_intelligence.py -v
python -m unittest backend/tests/test_doc_images_pipeline.py -v
python -m unittest backend/tests/test_support_and_transcripts.py -v

# Widget JavaScript syntax, Markdown & Lightbox suites
node --check widget/widget.js
node backend/tests/test_widget_markdown_rendering.js
node backend/tests/test_widget_lightbox.js
```

---

## Project Structure

```
├── backend/
│   ├── api/                 # FastAPI routers (chat, widget, support, websites, ingestion, customers)
│   ├── database/            # SQLAlchemy models, PostgreSQL, Qdrant, Alembic migrations
│   ├── graph/               # LangGraph state, nodes, and workflow
│   ├── ingestion/           # Crawler, embeddings (with warm-up), document parser, weekly sync
│   ├── prompts/             # Tenant assistant behavior policies
│   ├── rag/                 # Chain, hybrid retriever, 28-plugin alias catalog, resources
│   ├── security/            # Tenant origin validation, JWT auth, rate limiter, input validation
│   ├── services/            # SMTP email service, Markdown email renderer, transcript/outbox worker
│   └── tests/               # Offline unit & regression test suites
├── dashboard/               # Internal admin dashboard (Vite + React)
├── widget/                  # Embeddable Vanilla JS widget & theme-isolated CSS
├── docker-compose.yml       # PostgreSQL, Qdrant, Backend + persistent volumes (incl. hf_cache)
├── Dockerfile               # Backend container image
└── .env.example             # Environment variable template (placeholders only)
```
