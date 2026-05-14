"""Centralized config. Reads from `.env` if present, else from process env."""

import os

from dotenv import load_dotenv

load_dotenv()

OPENROUTER_API_KEY = os.environ.get("OPENROUTER_API_KEY", "")
OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"

LLM_MODEL = os.environ.get("LLM_MODEL", "deepseek/deepseek-v4-flash")
EMBEDDING_MODEL = os.environ.get("EMBEDDING_MODEL", "qwen/qwen3-embedding-8b")

PDF_PATH = os.environ.get("PDF_PATH", "data/hotel_rag_document_v2.pdf")
DB_PATH = os.environ.get("DB_PATH", "data/reservations.db")

BREVO_API_KEY = os.environ.get("BREVO_API_KEY", "")
BREVO_SENDER_EMAIL = os.environ.get("BREVO_SENDER_EMAIL", "")
HOTEL_NAME = os.environ.get("HOTEL_NAME", "Grand Azure Bay Hotel")
ADMIN_EMAIL = os.environ.get("ADMIN_EMAIL", os.environ.get("BREVO_SENDER_EMAIL", ""))
