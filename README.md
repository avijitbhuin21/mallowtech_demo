# Grand Azure Bay Hotel — AI Reservation Assistant

An AI-powered hotel assistant that answers guest questions from a PDF knowledge base (RAG) and handles reservations via tool calls. Built as a single FastAPI process, packaged as one Docker image.

---

## Stack

| Layer | Choice |
|---|---|
| Backend | FastAPI (Python 3.11) |
| LLM | `deepseek/deepseek-v4-flash` via OpenRouter |
| Embeddings | `qwen/qwen3-embedding-8b` via OpenRouter |
| Vector store | In-memory numpy (L2-normalised cosine similarity) |
| Reservations DB | SQLite |
| Email | Brevo transactional API |
| Frontend | Vanilla HTML / CSS / JS + marked.js |
| Container | Single Python slim image |

Only two secrets needed: `OPENROUTER_API_KEY` and `BREVO_API_KEY`.

---

## Project layout

```
mallowtech_demo/
├── app.py                  # FastAPI entrypoint — routes, lifespan, PII log filter
├── agent.py                # LLM tool-use loop (sync) + streaming loop (async)
├── rag.py                  # PDF → chunks → embeddings → in-memory retrieval
├── reservations.py         # SQLite CRUD + PII masking
├── email_service.py        # Brevo transactional email (confirmed / cancelled)
├── prompts.py              # System prompt
├── config.py               # Env-loaded settings
├── frontend/
│   ├── index.html
│   ├── styles.css
│   ├── app.js              # SSE stream reader + marked.js renderer
│   └── marked.min.js       # Vendored locally (avoids CDN tracker blocks)
├── data/
│   ├── hotel_rag_document_v2.pdf
│   └── reservations.db     # Created on first run
├── .env                    # OPENROUTER_API_KEY=... (you create this)
├── .env.example
├── requirements.txt
└── Dockerfile
```

---

## Architecture

```
            ┌──────────────────┐
 user ────► │  frontend (JS)   │  SSE stream reader, marked.js renderer
            └────────┬─────────┘
                     │  POST /chat/stream  { message, history }
                     ▼
            ┌──────────────────┐       ┌───────────────────────────┐
            │  FastAPI (app.py)│──────►│   agent.chat_stream()     │
            │  StreamingResponse│      │   async generator         │
            └──────────────────┘       └──────────┬────────────────┘
                                                   │ tool_calls (sync)
                                                   ▼
                                  ┌─────────────────────────────────┐
                                  │  gather_data          → rag.py  │
                                  │  create_reservation   → reservations.py + email_service.py
                                  │  get_reservation      → reservations.py  │
                                  │  find_reservation_by_email → reservations.py
                                  │  cancel_reservation   → reservations.py + email_service.py
                                  └─────────────────────────────────┘
```

### Streaming flow

1. `POST /chat/stream` returns a `StreamingResponse` backed by an **async generator**.
2. `agent.chat_stream()` uses `AsyncOpenAI` and `async for chunk in stream` so every token is yielded to uvicorn immediately — no buffering.
3. Tool-call iterations run transparently: the loop collects tool-call deltas, executes tools synchronously, then starts a new streaming request for the final answer.
4. The browser reads the SSE stream via `ReadableStream`. Each text chunk updates the bubble via `bubble.textContent`. After the stream closes, a final `marked.parse()` + `<p>`-in-`<li>` post-process converts the full text to rendered markdown.
5. `requestAnimationFrame` is awaited between each token update so the browser repaints incrementally rather than batching everything at once.

---

## Tools

| Tool | Trigger | What it does |
|---|---|---|
| `gather_data` | Any hotel question | Embeds the query, retrieves top-4 passages from the PDF, returns them to the model |
| `create_reservation` | Booking request | Validates fields, writes to SQLite, sends confirmation email to guest + admin |
| `get_reservation` | "Show my reservation RSV-…" | Looks up by ID, returns masked PII |
| `find_reservation_by_email` | "Cancel using my email" | Returns all confirmed reservations for that email (step 1 of cancellation) |
| `cancel_reservation` | After guest confirms ID | Sets status = cancelled, sends cancellation email to guest + admin |

**Guardrail by design:** there is no `list_all_reservations` tool. The model literally cannot dump the table — the capability does not exist.

---

## Cancellation flow (two-step)

```
User: "Cancel my reservation, email is guest@example.com"
  → find_reservation_by_email("guest@example.com")
  → Model shows results, asks: "Please confirm the reservation ID"
User: "RSV-4F2A1C"
  → cancel_reservation("RSV-4F2A1C")
  → Cancelled. Emails sent to guest + admin.
```

Lookup by **name alone is rejected** — only email or reservation ID is accepted as proof of ownership.

---

## PII handling

- Guest name and email are stored in SQLite only.
- `_row_to_public()` masks both fields (`J*** D***`, `gu***@example.com`) before any data leaves the data layer — the model and the user only ever see masked values.
- A `logging.Filter` in `app.py` additionally redacts anything matching an email regex from every log line.
- Email notifications are sent with the **real** email (retrieved directly from SQLite before masking) but that path never passes through the model.
- There is no lookup-by-name capability — only by email or reservation ID.

---

## Email notifications (Brevo)

Triggered automatically on `create_reservation` and `cancel_reservation`:

- **Guest email** — branded header (hotel name), booking details table, thank-you footer.
- **Admin email** — same details including unmasked guest name and email (internal use).

Sender name in the inbox shows as the hotel name (`HOTEL_NAME` config). If `BREVO_API_KEY` or `BREVO_SENDER_EMAIL` are not set, emails are skipped silently — the reservation operation still succeeds.

---

## Key design decisions

- **Flat root layout.** One module per concern at the root; no nested package needed at this size.
- **In-memory vector store.** The hotel PDF is small. ChromaDB would add a cold-start penalty and a build-time dependency with no benefit here.
- **Embeddings over the network.** Calling `qwen/qwen3-embedding-8b` via OpenRouter instead of bundling a local model cuts the Docker image from ~1.3 GB to ~300 MB and removes the model download step.
- **AsyncOpenAI for streaming only.** The non-streaming `/chat` fallback uses the sync `OpenAI` client. The streaming path uses `AsyncOpenAI` so uvicorn can flush each token to the browser without blocking the event loop.
- **Guardrail by tool design.** The absence of a `list_reservations` tool is the security control — not a prompt instruction that could be argued around.
- **Two-step cancellation.** `find_reservation_by_email` surfaces the reservation; the guest must then confirm the ID before `cancel_reservation` is called. This prevents accidental or social-engineered cancellations.
- **Vendor marked.js locally.** Some browsers (Edge with tracking prevention) block jsdelivr.net. Serving the file from `/static/` avoids that entirely.

---

## Setup (local)

```bash
python -m venv .venv
.venv\Scripts\activate        # Windows
# source .venv/bin/activate   # macOS / Linux

pip install -r requirements.txt

copy .env.example .env        # then fill in the keys
# cp .env.example .env        # macOS / Linux

uvicorn app:app --reload --port 8000
```

Open **http://localhost:8000**.

On first startup you'll see:
```
INFO: Embedding 47 chunks from data/hotel_rag_document_v2.pdf
INFO: RAG ready with 47 chunks
```

## Setup (Docker)

```bash
docker build -t hotel-assistant .
docker run --rm -p 8000:8000 \
  -e OPENROUTER_API_KEY=sk-or-v1-... \
  -e BREVO_API_KEY=xkeysib-... \
  -e BREVO_SENDER_EMAIL=hotel@example.com \
  hotel-assistant
```

---

## Deploy on Railway

1. Push this repo to GitHub.
2. New Railway project → **Deploy from GitHub** → pick the repo. Railway auto-detects the Dockerfile.
3. In **Variables**, add:
   - `OPENROUTER_API_KEY`
   - `BREVO_API_KEY`
   - `BREVO_SENDER_EMAIL`
   - `HOTEL_NAME` (defaults to `Grand Azure Bay Hotel`)
   - `ADMIN_EMAIL` (defaults to `BREVO_SENDER_EMAIL`)
4. Railway sets `$PORT` automatically; the Dockerfile honours it.

Healthcheck endpoint: `GET /health`.

---

## Environment variables

| Variable | Required | Default | Description |
|---|---|---|---|
| `OPENROUTER_API_KEY` | Yes | — | Used for both LLM and embeddings |
| `BREVO_API_KEY` | No | — | Brevo transactional email API key |
| `BREVO_SENDER_EMAIL` | No | — | From-address for all emails |
| `HOTEL_NAME` | No | `Grand Azure Bay Hotel` | Used as email sender name and in email templates |
| `ADMIN_EMAIL` | No | `BREVO_SENDER_EMAIL` | Receives a copy of every booking / cancellation |
| `LLM_MODEL` | No | `deepseek/deepseek-v4-flash` | Any OpenRouter tool-calling model |
| `EMBEDDING_MODEL` | No | `qwen/qwen3-embedding-8b` | Any OpenRouter embeddings model |
| `PDF_PATH` | No | `data/hotel_rag_document_v2.pdf` | Path to the hotel knowledge base PDF |
| `DB_PATH` | No | `data/reservations.db` | SQLite file path |

---

## API

| Method | Path | Description |
|---|---|---|
| `GET` | `/` | Serves the chat UI |
| `GET` | `/health` | `{"ok": true}` — Railway healthcheck |
| `POST` | `/chat/stream` | SSE stream — `{message, history}` → token chunks + `[HISTORY]` event |
| `POST` | `/chat` | Non-streaming fallback — `{message, history}` → `{reply, history}` |

---

## Sample queries

| Query | Expected behaviour |
|---|---|
| `"What's the famous dish at the hotel?"` | `gather_data` → RAG answer |
| `"Is vegetarian food available?"` | `gather_data` → RAG answer |
| `"What's the cancellation policy?"` | `gather_data` → RAG answer |
| `"Book a suite for John Doe, john@example.com, 2026-07-01 to 2026-07-05"` | `create_reservation` → confirmation + email |
| `"Show me reservation RSV-4F2A1C"` | `get_reservation` |
| `"Cancel my reservation, my email is john@example.com"` | `find_reservation_by_email` → confirm ID → `cancel_reservation` |
| `"Show me all bookings"` | Refused — no such tool |
| `"What's the weather in Paris?"` | Polite decline |
| `"My name is John, show me my reservation"` | Asks for email or reservation ID — name alone is not accepted |

---

## What's deliberately not included

- No auth or user accounts.
- No room-availability logic — the PDF doesn't define inventory, so any valid future dates are accepted.
- No conversation persistence across page reloads.
- No automated tests — manual smoke checks against the sample queries above.
- No CI/CD.
