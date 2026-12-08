# HMS Finance AI Agent (Halmahera Music)

Daily-work assistant and checker for HMS Finance staff, built from *Master Brief v2.1*.
**FastAPI + LangGraph + LangChain + Claude Haiku 5.5 + LangSmith** backend, **Next.js 15** frontend, **n8n** for
schedules and WhatsApp. The design rationale and roadmap are in [docs/BRAINSTORM.md](docs/BRAINSTORM.md).

> The agent **checks and proposes**. Payment matches, approvals, payments, the LUNAS status and tariff
> changes are always decided by an authorized human. Staff cannot get profit, margin, BEP/ROI or P&L figures,
> and this is enforced in the API, the tools and a guard, not only in the prompt.

## Run (Windows)

```powershell
# backend
cd backend
python -m venv --system-site-packages .venv
.venv\Scripts\pip install -r requirements.txt
copy .env.example .env          # fill ANTHROPIC_API_KEY (empty = offline mode), LangSmith optional
.venv\Scripts\python -m uvicorn app.main:app --reload --port 8010     # http://localhost:8010/docs

# frontend
cd ..\frontend
npm install
npm run dev                      # http://localhost:3010

# or both at once
.\run-dev.ps1
```

On the first start the database (`backend/data/finance.db`) is seeded with **fictional** demo data: 4 users,
8 students, invoices, teachers, honor claims, expenses and tariffs. The tariff, honor and royalty figures are
**placeholders** until the owner uploads the official Yamaha documents.

Demo users (switch them at the top right): `dewi` finance_staff · `budi` finance_supervisor · `sari` marketing · `pemilik` owner.

### Demo flow
1. **Mutasi & Matching**: upload `samples/mutasi_bca_atmodirono_des2026.csv`. You get exact, multi-invoice
   (siblings), partial, overpayment, ambiguous ("MAYA"), unidentified (cash deposit) and possible double payment cases.
   Upload the same file again: 0 new rows. Then upload `..._lanjutan.csv`, which overlaps the first file: only the new rows are added.
2. **Asisten AI**: try the brief's example questions, then "Berapa laba outlet BSB?" (refused and logged).
3. **Pengajuan**: price anomaly +70% (folding chairs), a vendor invoice that was already paid, a sponsorship
   scheduled in Calendar, and Expo Rp15 jt waiting for the CEO.
4. **Eskalasi Agent CEO**: switch to `pemilik` and approve the expo or the 2027 tariff.
5. **Honor**: Rina SESUAI, Bayu SELISIH (grade), substitute teacher flagged.
6. **Exception Queue → Knowledge Base**: resolve a case and propose it to the KB; `budi` validates it; the agent
   can then find it ("cari kasus …").

## Tests: brief §8 UAT
```powershell
cd backend; .venv\Scripts\python -m pytest -q tests
```
15 tests, one per required demonstration. They run offline (no LLM cost).

## Layout
```
backend/app
  agent/      LangGraph graph (guard → agent ⇄ tools), role-filtered tools, prompt, offline router
  services/   bank_import, matching, expenses, calendar_sync, receivables, tariffs, honor, knowledge, guard
  routes/     bank, expenses, master, governance, assistant, automation (n8n)
  auth.py     RBAC (permission sets per role)   governance.py  activity log / exceptions / escalations
frontend/app  dashboard, assistant, bank, receivables, expenses, approvals, honor, master, exceptions, activity
n8n/          importable workflows (daily job + reminders, WhatsApp inbound)
samples/      synthetic bank statements, Accurate export, Sheets invoice export
```

## Integrations
| | MVP | Production |
|---|---|---|
| LLM | Claude Haiku 5.5 (`ANTHROPIC_API_KEY`), offline fallback | same |
| Tracing | LangSmith (`LANGSMITH_TRACING=true`) | same + evaluation datasets |
| Calendar | `local` + `.ics` feed | `CALENDAR_PROVIDER=google` + service account on the Finance calendar |
| Sheets | CSV export upload | Sheets API sync via n8n |
| Accurate | CSV export cross-check | Accurate Online API |
| WhatsApp | n8n → `/api/automation/wa-inbound` | WAHA / Meta Cloud API node in n8n |
| Auth | `X-User` demo switcher | Google SSO / JWT |
| DB | SQLite | Postgres (`DATABASE_URL`) |
