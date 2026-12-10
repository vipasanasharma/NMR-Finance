"""NMR Workplace Finance MCP server (Streamable HTTP at /mcp).

Every tool is a thin proxy onto NMR's own /api/v2 routes, executed in-process with the
caller's bearer token. All existing controls therefore apply unchanged: signed identity,
tenant master switch, per-service switch, employee eligibility, aggregate-only HR rules
and operation audit. Admin routes are never exposed.

Identity: the bearer token is read from the HTTP Authorization header, or from the
hidden ``auth_token`` argument that MCP clients may inject server-side. The model never
supplies an employee ID.
"""
from __future__ import annotations

import json
import uuid
from contextlib import asynccontextmanager
from typing import Any

import httpx
import jwt
from mcp.server.fastmcp import Context, FastMCP
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.types import ToolAnnotations

from .security import AUDIENCE, ISSUER, secret

mcp = FastMCP(
    "NMR Workplace Finance",
    instructions=(
        "NMR workplace finance services for corporate clients in Japan: employee stock ownership "
        "association (持株会), corporate DC pension (企業型DC), equity compensation (RSU/PSU/options), "
        "trust & custody, financial wellness, Workplace Tsumitate NISA (職場つみたてNISA) and Zaikei "
        "savings (財形). Employee tools return the signed-in employee's own records only. hr_* tools "
        "return aggregate, privacy-protected plan statistics for the employer's HR team. All amounts are JPY."
    ),
)

_state: dict[str, Any] = {"app": None, "manager": None}
READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
MAX_LIST = 24


def bind_app(app) -> None:
    _state["app"] = app


# ---------------------------------------------------------------- transport

class McpEndpoint:
    """Raw ASGI endpoint so the route is served at exactly /mcp (no redirect)."""

    async def __call__(self, scope, receive, send):
        manager = _state["manager"]
        if manager is None:
            raise RuntimeError("MCP session manager is not running")
        await manager.handle_request(scope, receive, send)


@asynccontextmanager
async def mcp_lifespan():
    # A fresh manager per application lifespan (a manager can only run once).
    manager = StreamableHTTPSessionManager(app=mcp._mcp_server, json_response=True, stateless=True)
    _state["manager"] = manager
    async with manager.run():
        yield
    _state["manager"] = None


# ---------------------------------------------------------------- helpers

def _bearer(ctx: Context | None, auth_token: str) -> str | None:
    token = (auth_token or "").strip()
    if not token and ctx is not None:
        request = getattr(ctx.request_context, "request", None)
        if request is not None:
            token = request.headers.get("authorization", "")
    if not token:
        return None
    return token if token.lower().startswith("bearer ") else f"Bearer {token}"


def _claims(bearer: str | None) -> dict:
    if not bearer:
        return {}
    try:
        return jwt.decode(bearer.split(" ", 1)[1], secret(), algorithms=["HS256"], audience=AUDIENCE, issuer=ISSUER)
    except jwt.PyJWTError:
        return {}


def _trim(value: Any) -> Any:
    if isinstance(value, list):
        trimmed = [_trim(v) for v in value[:MAX_LIST]]
        if len(value) > MAX_LIST:
            trimmed.append({"note": f"{len(value) - MAX_LIST} more items omitted"})
        return trimmed
    if isinstance(value, dict):
        return {k: _trim(v) for k, v in value.items()}
    return value


async def _get(path: str, ctx: Context | None, auth_token: str, params: dict | None = None) -> dict:
    bearer = _bearer(ctx, auth_token)
    if not bearer:
        return {"error": {"code": "UNAUTHENTICATED", "message": "A signed bearer token is required."}}
    transport = httpx.ASGITransport(app=_state["app"])
    async with httpx.AsyncClient(transport=transport, base_url="http://nmr.internal", timeout=15) as client:
        response = await client.get(path, params=params, headers={"Authorization": bearer, "X-Request-ID": f"mcp-{uuid.uuid4().hex[:20]}"})
    try:
        body = response.json()
    except json.JSONDecodeError:
        body = {"error": {"code": "UPSTREAM_ERROR", "message": response.text[:200]}}
    if response.status_code >= 400:
        error = body.get("error", body) if isinstance(body, dict) else {"message": str(body)}
        return {"error": {"status": response.status_code, **error}}
    body = _trim(body)
    if isinstance(body, dict):
        body["_nmr_request_id"] = response.headers.get("x-request-id")
    return body


def _hr_tenant(ctx, auth_token) -> tuple[str | None, dict | None]:
    claims = _claims(_bearer(ctx, auth_token))
    tenant = claims.get("tenant_id")
    if claims.get("role") != "corporate_admin" or not tenant:
        return None, {"error": {"status": 403, "code": "INSUFFICIENT_PERMISSIONS",
                                "message": "HR plan reporting requires a corporate HR identity."}}
    return tenant, None


def employee_tool(name: str, service: str, path: str, description: str, title: str):
    async def handler(auth_token: str = "", ctx: Context = None) -> dict:
        return await _get(path, ctx, auth_token)

    handler.__name__ = name
    mcp.tool(name=name, title=title, description=description, annotations=READ_ONLY,
             meta={"service": service, "audience": "employee"}, structured_output=False)(handler)


def hr_tool(name: str, service: str, description: str, title: str):
    async def handler(auth_token: str = "", ctx: Context = None) -> dict:
        tenant, error = _hr_tenant(ctx, auth_token)
        if error:
            return error
        return await _get(f"/api/v2/corporate/tenants/{tenant}/plans/{service}", ctx, auth_token)

    handler.__name__ = name
    mcp.tool(name=name, title=title, description=description, annotations=READ_ONLY,
             meta={"service": service, "audience": "hr"}, structured_output=False)(handler)


# ---------------------------------------------------------------- employee tools

EMPLOYEE_TOOLS = [
    # name, service, path, title, description
    ("stock_get_summary", "stock", "/api/v2/client/me/shareholding/summary", "Shareholding plan summary",
     "Employee stock ownership association (持株会) summary: units held, posted employee cash, employer incentive, uninvested cash, plan rules."),
    ("stock_get_contributions", "stock", "/api/v2/client/me/shareholding/contributions", "Shareholding payroll contributions",
     "Monthly payroll contributions and employer incentive postings to the shareholding association."),
    ("stock_get_purchases", "stock", "/api/v2/client/me/shareholding/purchases", "Shareholding purchases",
     "Settled share purchase allocations: dates, prices, units bought."),
    ("stock_get_dividends", "stock", "/api/v2/client/me/shareholding/dividends", "Shareholding dividends",
     "Dividends credited inside the shareholding association."),
    ("pension_get_account", "pension", "/api/v2/client/me/pension/account", "Pension account",
     "Corporate DC pension (企業型DC) account balance and fund unit summary."),
    ("pension_get_positions", "pension", "/api/v2/client/me/pension/positions", "Pension fund positions",
     "Pension fund positions with units, NAV and value."),
    ("pension_get_contributions", "pension", "/api/v2/client/me/pension/contributions", "Pension contributions",
     "Employer and employee pension contribution history."),
    ("pension_get_allocation", "pension", "/api/v2/client/me/pension/allocation", "Pension future allocation",
     "Current future-contribution allocation instruction across funds."),
    ("pension_get_projections", "pension", "/api/v2/client/me/pension/projections", "Pension projections",
     "Illustrative retirement projections of the pension balance."),
    ("pension_get_dc_profile", "pension", "/api/v2/client/me/pension/dc-profile", "Corporate DC profile",
     "Corporate DC profile: employer contribution, matching contribution (マッチング拠出), monthly limit headroom, iDeCo enrolment and iDeCo+ eligibility."),
    ("equity_get_grants", "equity", "/api/v2/client/me/equity/grants", "Equity grants",
     "RSU, PSU and stock option grants: units granted, vested, released, exercise price, expiry."),
    ("equity_get_vesting", "equity", "/api/v2/client/me/equity/vesting", "Vesting schedule",
     "Vesting tranches with dates and units, including upcoming vests."),
    ("equity_get_options", "equity", "/api/v2/client/me/equity/options", "Stock options",
     "Stock option exercise eligibility, exercisable units and strike prices."),
    ("equity_get_releases", "equity", "/api/v2/client/me/equity/releases", "Equity releases",
     "RSU/PSU release history including withholding units."),
    ("custody_get_positions", "custody", "/api/v2/client/me/custody/positions", "Custody positions",
     "Trust & custody account positions (separate from shareholding plan cash)."),
    ("custody_get_dividends", "custody", "/api/v2/client/me/custody/dividends", "Custody dividends",
     "Paid and scheduled dividends on custody holdings."),
    ("custody_get_actions", "custody", "/api/v2/client/me/custody/actions", "Corporate actions",
     "Corporate actions (splits, entitlements) affecting custody holdings."),
    ("custody_get_transfers", "custody", "/api/v2/client/me/custody/transfers", "Custody transfers",
     "Share transfers into custody and their settlement status."),
    ("wellness_get_benefit_comparison", "wellness", "/api/v2/client/wellness/benefit-comparison", "Benefit comparison",
     "Side-by-side comparison of the employer's workplace benefits with source-backed rules."),
    ("wellness_get_seminars", "wellness", "/api/v2/client/wellness/seminars", "Financial seminars",
     "Upcoming financial wellness seminars and capacity."),
    ("wellness_get_education", "wellness", "/api/v2/client/wellness/education", "Financial education",
     "Approved financial education articles for the employer."),
    ("nisa_get_account", "nisa", "/api/v2/client/me/nisa/account", "Workplace NISA account",
     "Workplace Tsumitate NISA (職場つみたてNISA) account: NISA account ID, monthly payroll amount, employer incentive, market value and gain."),
    ("nisa_get_quota", "nisa", "/api/v2/client/me/nisa/quota", "NISA quota usage",
     "NISA quota usage: annual tsumitate (¥1.2M) and growth (¥2.4M) quota used and remaining, lifetime ¥18M limit, projected unused quota at year end."),
    ("nisa_get_holdings", "nisa", "/api/v2/client/me/nisa/holdings", "NISA fund holdings",
     "Funds held in the NISA account with units, value and unrealised tax-free gain."),
    ("nisa_get_contributions", "nisa", "/api/v2/client/me/nisa/contributions", "NISA contributions",
     "This year's monthly NISA payroll contributions and employer incentive."),
    ("zaikei_get_summary", "zaikei", "/api/v2/client/me/zaikei/summary", "Zaikei savings",
     "Zaikei asset-formation savings (財形): general, housing and pension accounts, balances, deductions and tax-free limit remaining."),
]

for _name, _service, _path, _title, _description in EMPLOYEE_TOOLS:
    employee_tool(_name, _service, _path, _description, _title)


@mcp.tool(name="wellness_savings_calculator", title="Monthly savings calculator", annotations=READ_ONLY,
          meta={"service": "wellness", "audience": "employee"}, structured_output=False,
          description="Reproducible savings projection: monthly amount in JPY, number of months, assumed annual rate in percent.")
async def wellness_savings_calculator(monthly_jpy: int, months: int = 12, annual_rate_percent: float = 0.0,
                                      auth_token: str = "", ctx: Context = None) -> dict:
    return await _get("/api/v2/client/wellness/calculators/monthly-savings", ctx, auth_token,
                      {"monthly_jpy": monthly_jpy, "months": months, "annual_rate_percent": annual_rate_percent})


# ---------------------------------------------------------------- HR tools

@mcp.tool(name="hr_plan_overview", title="HR plan overview", annotations=READ_ONLY,
          meta={"service": "overview", "audience": "hr"}, structured_output=False,
          description="HR: headcount, per-service eligibility, external-access status and headline participation (stock association, NISA). Aggregate only.")
async def hr_plan_overview(auth_token: str = "", ctx: Context = None) -> dict:
    tenant, error = _hr_tenant(ctx, auth_token)
    if error:
        return error
    return await _get(f"/api/v2/corporate/tenants/{tenant}/plans/overview", ctx, auth_token)


@mcp.tool(name="hr_equity_plan_stats", title="HR equity plan statistics", annotations=READ_ONLY,
          meta={"service": "equity", "audience": "hr"}, structured_output=False,
          description="HR: RSU/PSU/stock option plan statistics: holders, granted/vested/unvested units by award type, upcoming vesting by month within a window, options in the money. Aggregate only.")
async def hr_equity_plan_stats(window_days: int = 180, auth_token: str = "", ctx: Context = None) -> dict:
    tenant, error = _hr_tenant(ctx, auth_token)
    if error:
        return error
    return await _get(f"/api/v2/corporate/tenants/{tenant}/plans/equity", ctx, auth_token, {"window_days": window_days})


for _name, _service, _title, _description in [
    ("hr_stock_plan_stats", "stock", "HR shareholding association statistics",
     "HR: employee stock ownership association participation, average monthly contribution, payroll and incentive totals YTD, contribution bands, participation by department."),
    ("hr_pension_dc_stats", "pension", "HR corporate DC statistics",
     "HR: corporate DC participants, total assets, employer/employee contributions YTD, matching contribution and iDeCo uptake, iDeCo+ eligibility."),
    ("hr_nisa_stats", "nisa", "HR Workplace NISA statistics",
     "HR: Workplace Tsumitate NISA participation, payroll and employer incentive YTD, assets, annual quota utilisation bands, projected unused quota, fund popularity, by department."),
    ("hr_zaikei_stats", "zaikei", "HR Zaikei statistics",
     "HR: Zaikei savings participation and balances by account type (general, housing, pension) and subsidy policy."),
    ("hr_wellness_uptake", "wellness", "HR financial wellness uptake",
     "HR: financial education completion and seminar registrations versus capacity."),
]:
    hr_tool(_name, _service, _description, _title)
