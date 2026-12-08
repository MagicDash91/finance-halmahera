# HMS Finance AI Agent — Brainstorm & Implementation Plan

Basis: *Master Brief HMS Finance AI Agent v2.1 (Desember 2026)*. This doc explains **how** the brief is
implemented in this repo, which design choices were made, and the ideas still open.

---

## 1. Core design principle: "deterministic checks, LLM for language"

The brief demands auditability ("dapat diaudit", "agent tidak boleh otomatis menyatakan LUNAS",
"keputusan final oleh manusia"). So the split is:

| Layer | Does | Why |
|---|---|---|
| **Deterministic services** (`app/services/*`) | matching, duplicate detection, price anomaly, honor/royalty formulas, tariff versioning, state machine | Same input → same output; testable (15 UAT tests); explainable to auditors |
| **LangGraph agent** (`app/agent/*`) | understand staff instructions (web / WhatsApp), pick tools, explain results in Bahasa Indonesia | Language is where an LLM adds value |
| **Humans** (RBAC) | confirm matches, approve, pay, change tariffs, validate knowledge | Brief §5: the agent is an assistant and checker, not a decision maker |

The LLM never decides a match, never computes an amount that gets stored, never approves.

## 2. Architecture

```
 Staff (web / WhatsApp)                       Owner / Supervisor
        │                                             │
   Next.js :3010 ──── X-User (→ SSO later) ────┐      │ approve / decide
   n8n  ──── X-Api-Key ──────────────────┐     │      │
                                          ▼     ▼      ▼
                          FastAPI :8010  (RBAC on every route + every tool)
     ┌─────────────────────┬──────────────────────┬──────────────────────────┐
     │ LangGraph agent     │ Services (pure py)   │ Governance               │
     │ guard → agent ⇄ tools│ bank_import,matching │ activity_log (append)    │
     │ MemorySaver (thread) │ expenses, calendar   │ exceptions (queue)       │
     │ Claude Haiku 5.5     │ tariffs, honor, AR   │ escalations (Agent CEO)  │
     │ LangSmith tracing    │ knowledge, guard     │ knowledge (validated)    │
     └─────────────────────┴──────────────────────┴──────────────────────────┘
                          │ SQLAlchemy (SQLite MVP → Postgres)
              outbox_jobs ─┼─► Google Calendar  (retry, idempotent)
                           └─► n8n notify (promo approved, reminders)
```

### LangGraph graph
`START → guard ─(profit question)→ refuse → END`
`guard → agent ⇄ tools (ToolNode) → END`

* **guard** — regex classifier for direct *and indirect* profit questions ("uang kursus dikurangi honor",
  "pendapatan minus pengeluaran", "outlet mana paling untung"), runs before any LLM call, logged.
* **tools** — built per user: a marketing user literally has no `cek_mutasi_belum_cocok` tool.
* **checkpointer** — per-thread memory (`MemorySaver` now, `langgraph-checkpoint-postgres` later).
* **LangSmith** — every run is tagged `role:*`, `channel:*`, `user`, so you can filter traces per staff/channel
  and build eval datasets from real (validated) questions.
* **Offline fallback** — with no API key (or on LLM outage), a keyword router calls the *same* tools with the
  *same* guard and permissions. UAT can run with zero LLM cost; staff are never blocked by an API outage.

## 3. Module → implementation map

| Brief module | Where | Key mechanics |
|---|---|---|
| A Payment Matching | `services/matching.py`, `bank_import.py` | CSV/XLSX/PDF parsers with Indonesian header aliases; SHA-256 fingerprint `#n` (UNIQUE) → re-upload/overlap never doubles; rapidfuzz on student/parent name + student code/invoice no; subset-sum for one transfer→many invoices (siblings via `family_code`); FIFO for instalments; overpayment/ambiguous/unidentified → Exception Queue; **PROPOSED → human CONFIRMED**; re-check at confirm time; manual correction recorded as `MANUAL`; Accurate CSV cross-check |
| B Accounts Payable | `services/expenses.py` | State machine `DIAJUKAN→…→TERVERIFIKASI` with a permission per transition; approval date ≠ payment date; pre-payment re-check; verification = link to a DB bank mutation (cannot reuse one mutation twice) |
| C Expense Control | `services/expenses.check_expense` | Price vs last/median history + cheapest vendor; budget per category/period; duplicate (invoice no normalized, vendor+amount±14d, same sponsorship title); output text follows the brief's example ("PRICE ANOMALY — Harga meningkat 70%…") — warning, never an accusation |
| D Sponsorship | same, category `sponsorship/event`, prefix `SPN-` | One `ref_id` links proposal → approval → calendar → payment → bank mutation; ≥ Rp10 jt or material anomaly → `MENUNGGU_CEO` |
| E Google Calendar | `services/calendar_sync.py` | Outbox + deterministic Google event id → no duplicate events; H-7/H-3/H-1; reschedule updates; paid → `[LUNAS]`, reminders removed; no bank account numbers in events; `local` provider + `.ics` feed works without Google |
| F Receivables | `services/receivables.py` | Aging buckets per outlet; `do_not_chase` when a transfer is waiting for confirmation; WA follow-up draft (never auto-sent); follow-up + promise date log |
| G Teacher Honor | `services/honor.py` | rate[program][grade][class_type] × units × seniority; period picks tariff version; substitute teacher + double-claim detection; UNIQUE(teacher, period, class); parent payment status is *not* an input |
| H Royalty/LMS/Fasilitas | `honor.check_fee` | per-unit × basis vs billed, versioned per period |
| I Master Tarif & Promo | `services/tariffs.py` | Versioned, effective-dated, DRAFT until owner approves; promo flow Marketing→Finance→Agent CEO→Owner→notify 4 teams; unapproved promo ignored by every check |
| J AI Assistant | `agent/*`, `routes/assistant.py` | Web chat + WhatsApp (n8n) with the same agent and permissions |
| §4 Activity/KB | `governance.py`, `services/knowledge.py` | Every API mutation, tool call, chat turn, and denial logged; resolved exception → DRAFT KB → supervisor validates → agent searches only VALIDATED |
| §5 Security | `auth.py`, `guard.py`, tool registry | 4 layers: API permission, tool availability, deterministic guard, prompt |

## 4. UAT (§8) coverage — `backend/tests/test_uat.py`

All 14 required demonstrations are automated tests (plus n8n endpoints): normal & ambiguous match,
multi-invoice + partial, bank duplicate prevention, already-paid invoice, price anomaly, sponsorship
scheduled, calendar without duplicates, honor per grade/tariff/period, tariff change keeps history,
unapproved promo unusable, profit questions refused, escalation, history/corrections, integration failure safe.

## 5. Ideas & next steps (not built yet — by brief phase)

### Tahap 1 hardening (before go-live)
1. **Real login** — replace `X-User` with Google Workspace SSO (NextAuth) + JWT; keep the same permission sets.
2. **Postgres** + Alembic migrations; row-level security for owner-only tables; nightly backup.
3. **Real tariff documents** — owner uploads the Yamaha tables (Aug 2024 kursus/honor, Aug 2022 royalty, LMS,
   facility); an LLM extraction step turns the PDF into the JSON payload, **a human checks it**, owner approves.
4. **Google Sheets live sync** (instead of CSV export): Sheets API read-only service account, import every 30 min
   via n8n, upsert by invoice_no (logic already in `/api/invoices/import`).
5. **Bank-specific parsers** for each HMS account (BCA, Mandiri…) with sample files from Finance; PDF statements
   with no text layer → OCR (e.g. local qwen VLM / Tesseract) + human review flag.

### Tahap 2
6. **Accurate Online API** (OAuth) instead of CSV cross-check: pull receipts/payments daily, flag both
   directions of mismatch (already modelled as `NOT_IN_ACCURATE` / `only_in_accurate`).
7. **Document intake via WhatsApp**: staff forwards an invoice photo → Claude vision extracts vendor,
   invoice no, amount, due date → pre-filled `DIAJUKAN` expense → same checks. Human confirms fields.
8. **Vendor master hardening**: bank account change → always escalated (built) + call-back verification
   checklist (anti-BEC fraud).
9. **Absensi/kelas integration** with HRGA attendance and the class schedule, so honor audit reads sessions
   actually taught instead of claimed sessions.

### Tahap 3
10. **Knowledge Base with embeddings** (pgvector) once > few hundred validated cases; LangSmith dataset of
    validated Q&A → regression evals before every prompt/model change.
11. **Anomaly scoring from history**: vendor price drift, unusual split invoices just under approval limits,
    weekend/after-hours submissions, same bank account across different vendors.
12. **Cross-agent workflow**: Agent HRGA (attendance → honor), Agent Marketing (promo calendar), Agent CEO as
    a real LangGraph sub-graph with `interrupt()` for human-in-the-loop decisions.
13. **SOP suggestions**: monthly job reads `insights/repetitive` + resolved exceptions and drafts SOP
    improvements for the supervisor (never auto-applied).

## 6. Open questions for the owner / mentor
* Approval limits per role (supervisor vs owner) — MVP uses one threshold `ESCALATION_AMOUNT=10.000.000`.
* Overpayment policy: deposit to next month vs refund — who decides, and up to what amount?
* Is honor paid per session or per student per month for group classes? (formula is a placeholder)
* Which bank accounts are "penerimaan" vs "operasional", and which formats each bank exports.
* Which Calendar fields may show amounts (brief says "dibatasi"): currently name, amount, due date, PIC,
  status, ID — no account numbers. Should amounts be hidden for non-Finance calendar viewers?
* Data retention period for chat/activity logs (UU PDP) and who may export them.
