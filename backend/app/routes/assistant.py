"""J. Finance AI Assistant (web chat + WhatsApp simulator). Every turn is written to the activity log."""
import logging
import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..agent import offline
from ..agent.llm import llm_available
from ..agent.tools import tool_names_for
from ..auth import Actor, require
from ..database import User, get_db
from ..governance import log

router = APIRouter(prefix="/api", tags=["assistant"])
logger = logging.getLogger(__name__)


def answer(db: Session, actor: Actor, text: str, thread_id: str) -> dict:
    if llm_available():
        try:
            from ..agent import graph
            res = graph.run(actor, thread_id, text)
        except Exception as e:  # noqa: BLE001 - LLM outage must not stop the staff: fall back
            logger.exception("LLM agent failed, falling back to offline router")
            res = offline.run(actor, text)
            res["answer"] = f"(LLM tidak tersedia: {type(e).__name__}; jawaban mode offline)\n\n{res['answer']}"
    else:
        res = offline.run(actor, text)
    log(db, actor, "assistant.ask", "thread", thread_id,
        {"question": text, "answer": res["answer"][:2000], "tools": res["tools_used"], "mode": res["mode"]},
        outcome="denied" if res["blocked"] else "ok", thread_id=thread_id)
    db.commit()
    return {**res, "thread_id": thread_id}


class ChatIn(BaseModel):
    message: str
    thread_id: str | None = None


@router.post("/assistant/chat")
def chat(body: ChatIn, db: Session = Depends(get_db), actor: Actor = Depends(require("assistant.use"))):
    if not body.message.strip():
        raise HTTPException(400, "Pesan kosong")
    return answer(db, actor, body.message.strip(), body.thread_id or uuid.uuid4().hex[:12])


@router.get("/assistant/info")
def info(actor: Actor = Depends(require("assistant.use"))):
    return {"mode": "llm" if llm_available() else "offline", "tools": tool_names_for(actor), "role": actor.role}


class WaIn(BaseModel):
    phone: str
    text: str


def wa_reply(db: Session, phone: str, text: str) -> dict:
    """WhatsApp entry point: phone -> registered staff user -> same agent, same permissions."""
    u = db.query(User).filter_by(phone=phone, active=True).first()
    if not u:
        return {"reply": "Nomor ini belum terdaftar sebagai staf Finance HMS.", "authorized": False}
    actor = Actor(u.username, u.name, u.role, channel="whatsapp")
    if not actor.can("assistant.use"):
        return {"reply": "Akses asisten tidak diizinkan untuk peran Anda.", "authorized": False}
    res = answer(db, actor, text, f"wa-{phone}")
    return {"reply": res["answer"], "authorized": True, "tools_used": res["tools_used"]}


@router.post("/wa/simulate")
def wa_simulate(body: WaIn, db: Session = Depends(get_db), _: Actor = Depends(require("assistant.use"))):
    return wa_reply(db, body.phone, body.text)
