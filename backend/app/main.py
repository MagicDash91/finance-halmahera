"""HMS Finance AI Agent - FastAPI service.

    uvicorn app.main:app --reload --port 8010
"""
import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .config import get_settings
from .database import SessionLocal, init_db
from .routes import assistant, automation, bank, expenses, governance, master
from .seed import seed

logging.basicConfig(level=logging.INFO)
settings = get_settings()

# LangSmith reads these env vars directly; mirror them from .env so tracing works.
if settings.langsmith_tracing and settings.langsmith_api_key:
    os.environ.setdefault("LANGSMITH_TRACING", "true")
    os.environ.setdefault("LANGSMITH_API_KEY", settings.langsmith_api_key)
    os.environ.setdefault("LANGSMITH_PROJECT", settings.langsmith_project)


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    with SessionLocal() as db:
        seed(db)
    yield


app = FastAPI(title="HMS Finance AI Agent", version="0.1.0", lifespan=lifespan,
              description="Asisten kerja & checker untuk staf Finance Halmahera Music (brief v2.1).")
app.add_middleware(CORSMiddleware, allow_origins=[o.strip() for o in settings.cors_origins.split(",")],
                   allow_methods=["*"], allow_headers=["*"])
for r in (bank.router, expenses.router, master.router, governance.router, assistant.router, automation.router):
    app.include_router(r)


@app.get("/api/health")
def health():
    return {"ok": True, "service": "finance", "llm_model": settings.llm_model,
            "llm": "configured" if settings.anthropic_api_key else "offline-mode",
            "langsmith": settings.langsmith_tracing, "calendar": settings.calendar_provider}
