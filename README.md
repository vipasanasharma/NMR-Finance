# NMR Workplace Finance · Provider Platform + MCP Server

NMR's provider-side platform for workplace finance in Japan, with an **MCP server** that corporate clients' AI agents can use, similar to how large brokers open their workplace-finance capabilities to clients. The companion chatbot is [Toyota-assistant](https://github.com/vipasanasharma/Toyota-assistant).

All data is synthetic. Nothing executes real financial transactions.

```
Corporate client agent (e.g. Toyota assistant)
        │  MCP · Streamable HTTP · signed employee or HR token
        ▼
NMR MCP server  /mcp  ── 34 read-only tools (27 employee + 7 HR aggregate)
        │  in-process proxy, same policy and audit as the REST API
        ▼
NMR API /api/v2 ── master + per-service switches · eligibility · tenant isolation · audit
        │
SQLite (records, event journal, access settings, audit)  ◀── NMR provider portal (React)
```

## Services

| Service | Japanese | What participants and HR can see |
| --- | --- | --- |
| Employee Stock Ownership | 従業員持株会 | Units, payroll contributions, employer incentive, purchases, transfers |
| Corporate DC Pension | 企業型DC | Balance, funds, contributions, matching (マッチング拠出), iDeCo, iDeCo+ eligibility |
| Equity Compensation | 株式報酬 | RSU / PSU / option grants, vesting tranches, releases, exercise eligibility |
| Trust & Custody | 信託・資産管理 | Custody positions, dividends, corporate actions, settlements |
| Financial Wellness | 金融ウェルネス | Approved education, benefit rules, seminars, savings calculator |
| **Workplace Tsumitate NISA** | 職場つみたてNISA | NISA account ID, annual ¥1.2M tsumitate / ¥2.4M growth quota, ¥18M lifetime, employer incentive, holdings |
| **Zaikei Savings** | 財形貯蓄 | General / housing / pension accounts, ¥5.5M tax-free limit |

There are three demo clients: Toyota, Sakura Mobility and Asterfield Industries. They have 256 participants in total, with records fixed as of 26 November 2026.

## Quick start

Requires Python 3.12+ and Node.js 22+. Ports 8000 and 5173 must be free.

**macOS / Linux**

```bash
cd backend
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env            # then set NMR_JWT_SECRET to a random 32+ character value
.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

```bash
cd frontend
cp .env.example .env
npm ci
npm run dev                     # http://127.0.0.1:5173  ·  nmr-admin / 123456
```

**Windows PowerShell**

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Check `http://127.0.0.1:8000/health`. On startup the app creates any missing tables and seeds missing records. It never resets access settings. API docs are at `/docs`.

## MCP server

- **Endpoint:** `http://127.0.0.1:8000/mcp` (Streamable HTTP, stateless, JSON responses).
- **Identity:** a signed JWT in the `Authorization` header, or the hidden `auth_token` argument that MCP clients inject server-side. The model never supplies an employee ID.
- **Employee tools (27):** `stock_get_*`, `pension_get_*` (including `pension_get_dc_profile`), `equity_get_*`, `custody_get_*`, `wellness_*`, `nisa_get_account|quota|holdings|contributions`, `zaikei_get_summary`.
- **HR tools (7):** `hr_plan_overview`, `hr_stock_plan_stats`, `hr_equity_plan_stats`, `hr_pension_dc_stats`, `hr_nisa_stats`, `hr_zaikei_stats`, `hr_wellness_uptake`. These are aggregate-only, and groups under 5 people are suppressed.
- **Tool metadata:** every tool has `readOnlyHint` annotations and `_meta.service` / `_meta.audience`, so client harnesses can choose tools.
- **Policy:** each call goes through the existing policy layer: tenant master switch, service switch, employee eligibility (or the corporate HR role), then audit. MCP calls get `mcp-…` request IDs.
- **Not exposed:** `/admin` routes are never available as tools.

Quick check:

```bash
cd backend
TOKEN=$(.venv/bin/python -m app.tokens --tenant toyota-demo --employee EMP-001)
curl -s -H "Authorization: Bearer $TOKEN" http://127.0.0.1:8000/api/v2/client/me/nisa/quota
```

Turning a service off in **MCP Access Management** makes that service's tools return `SERVICE_ACCESS_DISABLED`, while other services keep working.

## Provider portal

- **Workbenches:** one for each service, grouped in the sidebar as *Global plans* (stock ownership, equity, custody, wellness) and *Japan tax-advantaged plans* (Corporate DC, Workplace NISA, Zaikei). The pension workbench includes a Corporate DC matching / iDeCo panel.
- **MCP Access Management:** the master switch plus 7 per-service switches for each client, with change history.
- **MCP Live Activity:** a live feed of client-agent calls showing MCP vs API, Employee vs HR, and permitted vs denied, with request IDs.
- **Admin tools:** participants, agreements, work queue, operational reports and audit logs.
- **Labels:** navigation and page titles are shown in English and Japanese.

## HR (corporate) API

`GET /api/v2/corporate/tenants/{tenant}/plans/{overview|stock|equity|pension|nisa|zaikei|wellness}` requires a `corporate_admin` token with `plan:read`. Responses contain only aggregates, and the master and service switches apply.

## Verify

```bash
cd backend && .venv/bin/python -m pytest tests -q     # 68 tests
.venv/bin/python -m app.smoke
cd ../frontend && npm run build
```

## Layout

- `backend/app/`: API, domain workflows, models, migrations, access control, audit, seeds
  - `mcp_server.py`: MCP server and tool definitions
  - `japan_models.py`, `japan_v2.py`, `v2_japan_seed.py`: NISA, Zaikei and DC profile
  - `corporate_v2.py`: HR aggregate reporting
- `backend/tests/`: API, domain, policy, tenant-isolation and MCP tests
- `frontend/src/`: React provider portal (`JapanOperations.tsx`, `McpActivity.tsx`, `theme.css`)
- `docs/`: API contracts, OpenAPI, implementation status, verification report

## Limits

- Local shared-secret JWTs, SQLite and synthetic data are for workstation demos only. A deployment needs delegated identity (OAuth 2.1 / SSO), managed secrets, rate limits, managed migrations and monitoring.
- MCP tools are read-only. Draft actions exist in the REST API but are not yet exposed over MCP.
- Switches govern new calls; they cannot revoke responses already returned.
