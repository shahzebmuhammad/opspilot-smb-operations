# 🛩️ OpsPilot — SMB Operations Platform

**One system that fixes the five operational problems that quietly drain small businesses:**
late payments, spreadsheet chaos, lost leads, inventory errors, and disconnected tools.

Built by **Muhammad Shahzeb Malik** (Dubai, UAE) — Claris FileMaker, ERP, CRM and
AI workflow automation developer with 5+ years building business systems for clients
in the UAE and Europe.


🌐 **Live 3D demo website:** https://muse.ai/s/opspilot-website-xxg75xa0qxv3xs1/40rCeM5si6xBD5iO3ueHgGAT3lRwvd3_arB7J6F97Uw
🛒 **Starter Pack ($49) / Done-For-You Setup:** https://mshahzebmalik.gumroad.com/l/opspilot-starter-pack

![Architecture](architecture.svg)

---

## The research: top 5 problems small businesses face

Researched December 2026 from SMB surveys and operations literature. The same five
problems come up again and again:

| # | Problem | What it costs |
|---|---------|---------------|
| 1 | **Late customer payments & poor cash-flow visibility** — slow payments are consistently the #1 cash-flow issue; chasing invoices is manual and inconsistent | Businesses that are profitable on paper run out of cash |
| 2 | **Manual admin & spreadsheet chaos** — data silos, copy-paste errors, version conflicts, no single source of truth | Hours lost weekly; decisions made on stale, wrong numbers |
| 3 | **Lost leads & no follow-up** — the inbox/WhatsApp chat *is* the CRM; most leads are never followed up after first contact | Marketing spend wasted; competitors win the deal by replying |
| 4 | **Inventory errors & stockouts** — manual counts, no reorder points, reordering from memory | Lost sales from stockouts, cash trapped in overstock |
| 5 | **Disconnected tools & no real-time reporting** — accounting, sales, stock and chat don't talk to each other | Owner has no live view of the business; problems surface weeks late |

## How OpsPilot solves each one

| Problem | OpsPilot module |
|---------|-----------------|
| 1. Late payments | **Invoicing & receivables** — invoices with line items and payment terms, AR aging buckets (current / 1–30 / 31–60 / 61–90 / 90+), overdue flags, payment recording, an automated reminder queue that generates ready-to-send chase messages, and a cash-flow outlook (expected in next 7/30 days vs. overdue total) |
| 2. Spreadsheet chaos | **CSV import with validation** — migrate customers, products and leads from Excel/Google Sheets; every row is validated with a per-row error report, good rows import into one SQLite source of truth; CSV export any time |
| 3. Lost leads | **CRM pipeline** — new → contacted → qualified → quoted → won/lost, follow-up dates with overdue alerts, activity log, pipeline value and conversion-rate stats |
| 4. Inventory errors | **Inventory & purchasing** — SKUs, live stock levels, reorder points with low-stock alerts, a full stock-movements ledger, purchase orders to suppliers, and one-click receiving |
| 5. Disconnected tools | **Dashboard + automation rules engine + REST API** — live KPIs (revenue, receivables, pipeline, low stock, overdue follow-ups); rules that queue invoice reminders, draft reorder POs, and create lead follow-up tasks automatically; a documented JSON API so other tools can integrate |

Plus: **role-based login** (admin/staff) with PBKDF2-hashed passwords and session cookies.

## Quick start

No dependencies beyond **Python 3.10+** (standard library only — `http.server` + `sqlite3`):

```bash
git clone <this-repo>
cd opspilot-smb-operations
python3 app.py
# open http://localhost:8000
```

Demo data (a fictional Dubai trading company) is seeded automatically on first run.

| Username | Password | Role |
|----------|----------|------|
| `admin` | `admin123` | Admin (can run automations) |
| `staff` | `staff123` | Staff |

Or with Docker:

```bash
docker compose up --build
# open http://localhost:8000
```

### Configuration

| Variable | Default | Purpose |
|----------|---------|---------|
| `PORT` | `8000` | Port to listen on |
| `HOST` | `127.0.0.1` | Interface to bind (`0.0.0.0` in Docker) |
| `OPSPILOT_DB` | `./opspilot.db` | SQLite file location |
| `OPSPILOT_ADMIN_PASSWORD` / `OPSPILOT_STAFF_PASSWORD` | `admin123` / `staff123` | Seeded passwords — **set these before the first run on any real deployment** |
| `OPSPILOT_SESSION_HOURS` | `12` | Session lifetime |
| `OPSPILOT_SECURE_COOKIE` | off | Set to `1` when served over HTTPS |

Security: PBKDF2-SHA256 (600k iterations, legacy hashes upgrade on login), expiring
`HttpOnly; SameSite=Lax` sessions, login rate limiting, a strict Content-Security-Policy,
and HTML-escaped rendering throughout the UI.

## Try the automation

1. Sign in as `admin`.
2. On the **Dashboard**, click **▶ Run automations**.
3. OpsPilot queues payment reminders for overdue invoices, drafts purchase orders
   for low-stock SKUs, and creates follow-up tasks for idle leads — all logged
   under **Automation & Tasks**. Running it again creates no duplicates (idempotent).

## REST API

All endpoints return JSON. Authenticate with `POST /api/login`
(`{"username": "...", "password": "..."}`) — use the session cookie or the
returned token as `Authorization: Bearer <token>`.

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/api/health` | Health check (no auth) |
| POST | `/api/login` · `/api/logout` | Session auth |
| GET | `/api/dashboard` | KPIs, AR aging, cash-flow outlook, pipeline |
| GET/POST | `/api/customers` | List / create customers |
| GET/POST | `/api/invoices` | List (with totals, balances, aging) / create with line items |
| POST | `/api/invoices/:id/pay` | Record a payment |
| POST | `/api/invoices/:id/remind` | Queue a payment-reminder message |
| GET | `/api/reminders` | Reminder queue |
| GET/POST | `/api/leads` | Pipeline with overdue follow-up flags / create lead |
| GET | `/api/leads/stats` | Stage counts, pipeline value, conversion rate |
| POST | `/api/leads/:id/stage` | Move lead through the pipeline |
| GET/POST | `/api/products` | Inventory with low-stock flags / create product |
| POST | `/api/products/:id/adjust` | Stock adjustment (ledger entry) |
| GET/POST | `/api/purchase-orders` | List / create purchase orders |
| POST | `/api/purchase-orders/:id/receive` | Receive stock into inventory |
| GET | `/api/stock-movements` · `/api/tasks` · `/api/automation-log` · `/api/activities` | Ledgers and logs |
| POST | `/api/tasks/:id/done` | Complete a task |
| POST | `/api/automations/run` | Run the rules engine (admin) |
| POST | `/api/import/:kind` | CSV import (`customers`/`products`/`leads`), raw CSV body |
| GET | `/api/export/:kind.csv` | CSV export |

## Architecture

```
app.py        HTTP server, routing, session auth (http.server)
services.py   Business logic: invoicing/aging, CSV import, CRM,
              inventory, dashboard, automation rules engine
db.py         SQLite schema, password hashing, demo seed data
static/       Vanilla HTML/CSS/JS frontend (no build step)
tests/        unittest suite (30 tests: services + real HTTP server)
```

Deliberately dependency-free: it runs anywhere Python runs, deploys as a single
folder, and the SQLite file is the entire database — easy to back up, easy to audit.

## Tests

```bash
python3 -m unittest discover -s tests -v
```

Covers invoice aging and lifecycle, cash-flow outlook, reminder generation,
CSV import validation, lead pipeline/conversion, stock movements and guards,
purchase-order receiving, automation rules and idempotency, dashboard shape,
and authentication/password hashing.

## Roadmap

- [ ] Email/WhatsApp delivery of queued reminders (SMTP + WhatsApp Business API)
- [ ] Scheduled automation runs (cron / background worker)
- [ ] PDF invoice generation and customer portal
- [ ] Multi-currency and VAT reporting
- [ ] FileMaker / QuickBooks / Magento connectors (Data API & REST)
- [ ] AI assistant: natural-language questions over business data

## About the author

**Muhammad Shahzeb Malik** — Dubai, UAE. Claris FileMaker Pro Specialist & Associate
certified developer, 5+ years building custom ERP, CRM, inventory and invoicing
systems for manufacturing, retail, hospitality and trading companies in the UAE and
Europe (80% manual-process reduction, 99% inventory accuracy, 10,000+ SKU systems).
Services: AI workflow automation · custom CRM & ERP · FileMaker/API integration ·
Excel/Google Sheets → automated business systems.

## License

[MIT](LICENSE)
