"""FastAPI entrypoint. Serves the chat API and the static frontend."""

import json
import logging
import re
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

import agent
import rag
import reservations


class _PiiFilter(logging.Filter):
    EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = self.EMAIL.sub("***@***", record.msg)
        if record.args:
            record.args = tuple(
                self.EMAIL.sub("***@***", a) if isinstance(a, str) else a
                for a in record.args
            )
        return True


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
for _h in logging.getLogger().handlers:
    _h.addFilter(_PiiFilter())

log = logging.getLogger(__name__)


class ChatRequest(BaseModel):
    message: str
    history: list[dict[str, Any]] = Field(default_factory=list)


class ChatResponse(BaseModel):
    reply: str
    history: list[dict[str, Any]]


@asynccontextmanager
async def lifespan(_: FastAPI):
    reservations.init_db()
    try:
        n = rag.ingest()
        log.info("RAG ready with %d chunks", n)
    except Exception:
        log.exception("RAG ingestion failed at startup; document Q&A will return empty results")
    yield


app = FastAPI(title="Hotel Reservation Assistant", lifespan=lifespan)

_FRONTEND_DIR = Path(__file__).resolve().parent / "frontend"
app.mount("/static", StaticFiles(directory=_FRONTEND_DIR), name="static")


@app.get("/")
async def index():
    return FileResponse(_FRONTEND_DIR / "index.html")


@app.get("/health")
async def health():
    return {"ok": True}


@app.post("/chat/stream")
async def chat_stream_endpoint(req: ChatRequest):
    message = (req.message or "").strip()
    if not message:
        raise HTTPException(status_code=400, detail="message is empty")
    if len(message) > 4000:
        raise HTTPException(status_code=400, detail="message too long")

    result: dict[str, Any] = {}

    async def generate():
        try:
            async for chunk in agent.chat_stream(req.history or [], message, result):
                yield f"data: {json.dumps(chunk)}\n\n"
            history = result.get("history", req.history or [])
            yield f"data: [HISTORY]{json.dumps(history)}\n\n"
        except Exception:
            log.exception("chat_stream failed")
            yield "data: [ERROR]Something went wrong. Please try again.\n\n"
        finally:
            yield "data: [DONE]\n\n"

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.post("/chat", response_model=ChatResponse)
async def chat_endpoint(req: ChatRequest):
    message = (req.message or "").strip()
    if not message:
        raise HTTPException(status_code=400, detail="message is empty")
    if len(message) > 4000:
        raise HTTPException(status_code=400, detail="message too long")

    try:
        reply, history = agent.chat(req.history or [], message)
    except Exception:
        log.exception("agent.chat failed")
        raise HTTPException(status_code=500, detail="assistant unavailable")

    return ChatResponse(reply=reply, history=history)
