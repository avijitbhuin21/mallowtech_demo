"""In-memory RAG: PDF -> word chunks -> Qwen3 embeddings -> cosine search."""

import logging
from pathlib import Path

import numpy as np
from openai import OpenAI
from pypdf import PdfReader

import config

log = logging.getLogger(__name__)

_chunks: list[str] = []
_embeddings: np.ndarray | None = None

_client = OpenAI(api_key=config.OPENROUTER_API_KEY, base_url=config.OPENROUTER_BASE_URL)


def _extract_text(pdf_path: str) -> str:
    reader = PdfReader(pdf_path)
    parts = []
    for page in reader.pages:
        text = page.extract_text() or ""
        if text.strip():
            parts.append(text)
    return "\n\n".join(parts)


def _chunk(text: str, chunk_size: int = 500, overlap: int = 80) -> list[str]:
    words = text.split()
    if not words:
        return []
    step = max(1, chunk_size - overlap)
    out: list[str] = []
    for i in range(0, len(words), step):
        piece = " ".join(words[i : i + chunk_size]).strip()
        if piece:
            out.append(piece)
        if i + chunk_size >= len(words):
            break
    return out


def _embed(texts: list[str]) -> np.ndarray:
    resp = _client.embeddings.create(model=config.EMBEDDING_MODEL, input=texts)
    vecs = np.array([d.embedding for d in resp.data], dtype=np.float32)
    norms = np.linalg.norm(vecs, axis=1, keepdims=True)
    return vecs / np.clip(norms, 1e-9, None)


def ingest(pdf_path: str | None = None, batch_size: int = 32) -> int:
    global _chunks, _embeddings
    pdf_path = pdf_path or config.PDF_PATH
    if not Path(pdf_path).exists():
        raise FileNotFoundError(f"PDF not found at {pdf_path}")

    text = _extract_text(pdf_path)
    _chunks = _chunk(text)
    if not _chunks:
        raise RuntimeError("No text could be extracted from the PDF.")

    log.info("Embedding %d chunks from %s", len(_chunks), pdf_path)
    batches = []
    for i in range(0, len(_chunks), batch_size):
        batches.append(_embed(_chunks[i : i + batch_size]))
    _embeddings = np.vstack(batches)
    log.info("RAG ready: %d chunks, dim=%d", len(_chunks), _embeddings.shape[1])
    return len(_chunks)


def retrieve(query: str, k: int = 4) -> list[str]:
    if _embeddings is None or not _chunks:
        return []
    qvec = _embed([query])[0]
    scores = _embeddings @ qvec
    top_idx = np.argsort(-scores)[: max(1, k)]
    return [_chunks[i] for i in top_idx]
