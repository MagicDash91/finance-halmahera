"""Role-based access control. Enforced at the API and tool layer, not only in the prompt (brief §5).

MVP identity = `X-User` header (demo user switcher in the frontend). Replace with SSO/JWT before go-live;
the permission checks below stay the same.
"""
from dataclasses import dataclass

from fastapi import Depends, Header, HTTPException
from sqlalchemy.orm import Session

from .config import get_settings
from .database import ActivityLog, User, get_db

STAFF = {
    "bank.view", "bank.import", "match.manage", "expense.view", "expense.create", "expense.check",
    "expense.schedule", "expense.verify", "calendar.sync", "ar.view", "ar.followup", "honor.audit",
    "tariff.view", "promo.view", "promo.review", "knowledge.view", "knowledge.propose", "exception.manage",
    "assistant.use", "activity.view_own", "escalation.create", "escalation.view",
}
SUPERVISOR = STAFF | {"expense.approve", "expense.pay", "knowledge.validate", "activity.view_all", "tariff.propose"}
MARKETING = {"expense.view", "expense.create", "promo.view", "promo.submit", "tariff.view", "assistant.use",
             "activity.view_own"}
# Owner/CFO: final human authority. Profit reports exist only for this role (not built in the staff agent).
OWNER = SUPERVISOR | MARKETING | {"tariff.approve", "promo.approve", "escalation.decide", "owner.reports",
                                  "activity.view_all"}

ROLE_PERMISSIONS: dict[str, set[str]] = {
    "finance_staff": STAFF,
    "finance_supervisor": SUPERVISOR,
    "marketing": MARKETING,
    "owner": OWNER,
}


@dataclass
class Actor:
    username: str
    name: str
    role: str
    channel: str = "web"

    @property
    def perms(self) -> set[str]:
        return ROLE_PERMISSIONS.get(self.role, set())

    def can(self, perm: str) -> bool:
        return perm in self.perms


SYSTEM = Actor("system", "System", "owner", "system")


def current_actor(x_user: str | None = Header(default=None), db: Session = Depends(get_db)) -> Actor:
    if not x_user:
        raise HTTPException(401, "Header X-User wajib (pilih pengguna di kanan atas).")
    u = db.query(User).filter(User.username == x_user, User.active.is_(True)).first()
    if not u:
        raise HTTPException(401, f"Pengguna '{x_user}' tidak dikenal atau nonaktif.")
    return Actor(u.username, u.name, u.role)


def require(perm: str):
    def dep(actor: Actor = Depends(current_actor), db: Session = Depends(get_db)) -> Actor:
        if not actor.can(perm):
            db.add(ActivityLog(username=actor.username, role=actor.role, channel=actor.channel,
                               action="access.denied", detail={"permission": perm}, outcome="denied"))
            db.commit()
            raise HTTPException(403, f"Peran '{actor.role}' tidak memiliki izin '{perm}'.")
        return actor
    return dep


def automation_key(x_api_key: str | None = Header(default=None)) -> Actor:
    """n8n / scheduler callers authenticate with a shared key and act as the 'n8n' system actor."""
    if not x_api_key or x_api_key != get_settings().automation_api_key:
        raise HTTPException(401, "X-Api-Key tidak valid")
    return Actor("n8n", "n8n automation", "finance_staff", "n8n")
