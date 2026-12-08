"""§4 Case History -> Validasi Finance -> Knowledge Base.

Resolved exceptions become DRAFT knowledge entries; a supervisor validates them; only VALIDATED entries
are returned to the agent. Conversations never become SOP automatically and never retrain a model.

Search = rapidfuzz keyword scoring (zero infra). Upgrade path: pgvector/Qdrant + embeddings when the
knowledge base grows past a few hundred entries.
"""
from datetime import datetime

from rapidfuzz import fuzz
from sqlalchemy.orm import Session

from ..auth import Actor
from ..database import ActivityLog, ExceptionItem, KnowledgeEntry
from ..governance import log
from ..util import norm


def resolve_exception(db: Session, actor: Actor, exc: ExceptionItem, resolution: str, propose_kb: bool,
                      dismiss: bool = False) -> KnowledgeEntry | None:
    exc.status = "DISMISSED" if dismiss else "RESOLVED"
    exc.resolution, exc.resolved_by, exc.resolved_at = resolution, actor.username, datetime.utcnow()
    log(db, actor, "exception.resolve", "exception", exc.id, {"kind": exc.kind, "resolution": resolution})
    entry = None
    if propose_kb:
        entry = KnowledgeEntry(title=f"[{exc.kind}] {exc.message[:120]}", problem=exc.message, resolution=resolution,
                               tags=[exc.kind.lower(), exc.ref_type], source_exception_id=exc.id,
                               created_by=actor.username)
        db.add(entry)
        db.flush()
        log(db, actor, "knowledge.propose", "knowledge", entry.id)
    db.commit()
    return entry


def validate(db: Session, actor: Actor, entry: KnowledgeEntry, ok: bool, edits: dict | None = None) -> KnowledgeEntry:
    for k in ("title", "problem", "resolution", "tags"):
        if edits and edits.get(k):
            setattr(entry, k, edits[k])
    entry.status = "VALIDATED" if ok else "REJECTED"
    entry.validated_by = actor.username
    log(db, actor, "knowledge.validate", "knowledge", entry.id, {"status": entry.status})
    db.commit()
    return entry


def search(db: Session, query: str, limit: int = 5, include_drafts: bool = False) -> list[dict]:
    q = norm(query)
    statuses = ["VALIDATED", "DRAFT"] if include_drafts else ["VALIDATED"]
    scored = []
    for e in db.query(KnowledgeEntry).filter(KnowledgeEntry.status.in_(statuses)):
        text = norm(f"{e.title} {e.problem} {e.resolution} {' '.join(e.tags or [])}")
        s = fuzz.token_set_ratio(q, text) * 0.6 + fuzz.partial_ratio(q, text) * 0.4
        scored.append((s, e))
    scored.sort(key=lambda x: -x[0])
    return [{"id": e.id, "title": e.title, "problem": e.problem, "resolution": e.resolution, "status": e.status,
             "score": round(s)} for s, e in scored[:limit] if s >= 45]


def repetitive_work(db: Session, days: int = 30) -> list[dict]:
    """Management view: which actions staff repeat most (automation candidates)."""
    from collections import Counter
    from datetime import timedelta

    since = datetime.utcnow() - timedelta(days=days)
    c = Counter(a.action for a in db.query(ActivityLog).filter(ActivityLog.at >= since,
                                                               ActivityLog.channel.in_(["web", "whatsapp", "agent"])))
    return [{"action": k, "count": v} for k, v in c.most_common(15)]
