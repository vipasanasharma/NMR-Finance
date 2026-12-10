"""Aggregate-only plan reporting for corporate HR (employer) users.

Corporate HR receives counts, totals and distributions, never an individual's account.
Groups smaller than MIN_GROUP are suppressed. External calls also honour the tenant's
master MCP switch and the relevant service switch, exactly like employee calls.
"""
from collections import Counter, defaultdict
from datetime import date, timedelta

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from .catalog import SERVICES
from .db import get_db
from .japan_models import (NISA_TSUMITATE_ANNUAL_JPY, NisaAccount, NisaHolding, PensionDcProfile,
                           TenantDcPolicy, ZaikeiAccount)
from .japan_v2 import ZAIKEI_LABELS, nisa_position
from .models import (EquityGrant, EquityGrantDetail, Employee, McpSetting, PayrollContribution,
                     PensionContribution, PensionValuation, StockAccount, StockIncentive, StockPlanDetail,
                     Tenant, TenantServiceSetting, VestingEvent, WellnessProgress)
from .security import ApiError, audit, require_corporate
from .v2_models import ParticipantOperationalProfile, WellnessSeminar

router = APIRouter(prefix="/api/v2/corporate", tags=["Corporate HR plan reporting"])
AS_OF = date(2026, 11, 26)
MIN_GROUP = 5
PRIVACY = f"Aggregate figures only; groups under {MIN_GROUP} participants are suppressed. No individual account data."


def _gate(db: Session, request: Request, claims: dict, tenant_id: str, service: str | None):
    """Apply master and service switches to HR calls and audit the outcome."""
    actor = claims.get("sub", "unknown")
    audit_service = f"hr:{service or 'overview'}"

    def deny(code, message):
        audit(db, request, actor=actor, tenant_id=tenant_id, employee_id=None,
              service=audit_service, outcome="denied", reason=code)
        raise ApiError(403, code, message)

    if not db.get(Tenant, tenant_id):
        deny("RESOURCE_NOT_ACCESSIBLE", "Tenant is not available.")
    setting = db.get(McpSetting, tenant_id)
    if not setting or not setting.enabled:
        deny("MCP_ACCESS_DISABLED", "External access is disabled for this client.")
    if service:
        row = db.scalar(select(TenantServiceSetting).where(TenantServiceSetting.tenant_id == tenant_id,
                                                           TenantServiceSetting.service == service))
        if not row or not row.enabled:
            deny("SERVICE_ACCESS_DISABLED", f"External access to {SERVICES[service]['title']} is disabled for this client.")
    return lambda: audit(db, request, actor=actor, tenant_id=tenant_id, employee_id=None,
                         service=audit_service, outcome="permitted", reason="OK")


def _employees(db, tenant_id):
    return list(db.scalars(select(Employee).where(Employee.tenant_id == tenant_id)))


def _eligible(employees, service):
    return [e for e in employees if service in e.allowed_services.split(",")]


def _pct(part, whole):
    return round(part * 100 / whole, 1) if whole else 0.0


def _suppress(count, value):
    return value if count >= MIN_GROUP else "suppressed"


def _departments(db, employee_ids, all_ids):
    depts = {p.employee_id: p.department for p in db.scalars(select(ParticipantOperationalProfile))}
    total = Counter(depts.get(e, "Unassigned") for e in all_ids)
    part = Counter(depts.get(e, "Unassigned") for e in employee_ids)
    return [{"department": d, "employees": n, "participants": _suppress(n, part.get(d, 0)),
             "participation_percent": _suppress(n, _pct(part.get(d, 0), n))}
            for d, n in sorted(total.items())]


def _header(tenant_id, service=None):
    return {"tenant_id": tenant_id, "as_of": AS_OF, "currency": "JPY",
            **({"service": service, "service_title": SERVICES[service]["title"]} if service else {}),
            "privacy_rule": PRIVACY}


# ---------------------------------------------------------------- builders

def stock_stats(db, tenant_id):
    employees = _employees(db, tenant_id)
    ids = {e.id for e in employees}
    accounts = [a for a in db.scalars(select(StockAccount)) if a.employee_id in ids]
    details = {d.employee_id: d for d in db.scalars(select(StockPlanDetail)) if d.employee_id in ids}
    active = [a for a in accounts if details.get(a.employee_id) and details[a.employee_id].participation_status == "active"]
    payroll = [p for p in db.scalars(select(PayrollContribution)) if p.employee_id in ids and p.month.year == 2026]
    incentive = [p for p in db.scalars(select(StockIncentive)) if p.employee_id in ids and p.month.year == 2026]
    monthly = [a.monthly_contribution_jpy for a in active]
    bands = Counter("< ¥10,000" if m < 10000 else "¥10,000–¥29,999" if m < 30000 else "¥30,000+" for m in monthly)
    plan = next(iter(details.values())).plan_name if details else None
    return {**_header(tenant_id, "stock"), "plan_name": plan,
            "employees": len(employees), "members": len(accounts), "active_members": len(active),
            "participation_percent": _pct(len(active), len([e for e in employees if e.active])),
            "average_monthly_contribution_jpy": round(sum(monthly) / len(monthly)) if monthly else 0,
            "payroll_contributions_ytd_jpy": sum(p.amount_jpy for p in payroll),
            "employer_incentive_ytd_jpy": sum(p.amount_jpy for p in incentive),
            "contribution_bands": [{"band": b, "members": _suppress(n, n)} for b, n in sorted(bands.items())],
            "participation_by_department": _departments(db, {a.employee_id for a in active}, ids)}


def equity_stats(db, tenant_id, window_days=180):
    employees = _employees(db, tenant_id)
    ids = {e.id for e in employees}
    grants = [g for g in db.scalars(select(EquityGrant)) if g.employee_id in ids]
    grant_ids = {g.id for g in grants}
    details = {d.grant_id: d for d in db.scalars(select(EquityGrantDetail)) if d.grant_id in grant_ids}
    events = [v for v in db.scalars(select(VestingEvent)) if v.grant_id in grant_ids]
    horizon = AS_OF + timedelta(days=window_days)
    by_type = defaultdict(lambda: {"holders": set(), "granted_units": 0, "vested_units": 0,
                                   "scheduled_units": 0, "forfeited_units": 0})
    type_of = {g.id: g.award_type for g in grants}
    for g in grants:
        bucket = by_type[g.award_type]
        bucket["holders"].add(g.employee_id)
        bucket["granted_units"] += g.granted_units
        bucket["forfeited_units"] += details[g.id].forfeited_units if g.id in details else 0
    upcoming = defaultdict(lambda: {"units": 0, "holders": set()})
    for v in events:
        bucket = by_type[type_of[v.grant_id]]
        if v.status == "vested":
            bucket["vested_units"] += v.units
        else:
            bucket["scheduled_units"] += v.units
            if AS_OF < v.vest_date <= horizon:
                key = v.vest_date.strftime("%Y-%m")
                upcoming[key]["units"] += v.units
                upcoming[key]["holders"].add(next(g.employee_id for g in grants if g.id == v.grant_id))
    options = [g for g in grants if g.award_type == "Option"]
    itm = [g for g in options if g.id in details and details[g.id].exercise_price_jpy is not None
           and details[g.id].illustrative_share_price_jpy > details[g.id].exercise_price_jpy]
    return {**_header(tenant_id, "equity"),
            "grant_holders": len({g.employee_id for g in grants}),
            "awards_by_type": [{"award_type": t, "holders": _suppress(len(b["holders"]), len(b["holders"])),
                                "granted_units": b["granted_units"], "vested_units": b["vested_units"],
                                "unvested_scheduled_units": b["scheduled_units"],
                                "forfeited_units": b["forfeited_units"]} for t, b in sorted(by_type.items())],
            "vesting_window_days": window_days,
            "upcoming_vesting": [{"month": m, "units": u["units"],
                                  "holders": _suppress(len(u["holders"]), len(u["holders"]))}
                                 for m, u in sorted(upcoming.items())],
            "next_vest_date_after_window": min((v.vest_date for v in events
                                                if v.status != "vested" and v.vest_date > horizon), default=None),
            "stock_options": {"holders": _suppress(len(options), len(options)),
                              "in_the_money_holders": _suppress(len(options), len(itm)),
                              "basis": "Illustrative share price against exercise price."}}


def pension_stats(db, tenant_id):
    employees = _employees(db, tenant_id)
    ids = {e.id for e in employees}
    profiles = [p for p in db.scalars(select(PensionDcProfile)) if p.employee_id in ids]
    latest = {}
    for v in db.scalars(select(PensionValuation)):
        if v.employee_id in ids and (v.employee_id not in latest or v.valuation_date > latest[v.employee_id].valuation_date):
            latest[v.employee_id] = v
    contribs = [c for c in db.scalars(select(PensionContribution)) if c.employee_id in ids and c.contribution_date.year == 2026]
    assets = sum(v.balance_jpy for v in latest.values())
    matching = [p for p in profiles if p.matching_monthly_jpy > 0]
    ideco = [p for p in profiles if p.ideco_enrolled]
    policy = db.get(TenantDcPolicy, tenant_id)
    return {**_header(tenant_id, "pension"), "plan_type": "Corporate DC (企業型DC)",
            "participants": len(profiles) or len(latest),
            "total_assets_jpy": assets,
            "average_balance_jpy": round(assets / len(latest)) if latest else 0,
            "employer_contributions_ytd_jpy": sum(c.employer_amount_jpy for c in contribs),
            "employee_contributions_ytd_jpy": sum(c.employee_amount_jpy for c in contribs),
            "matching_contribution_members": _suppress(len(matching), len(matching)),
            "matching_participation_percent": _pct(len(matching), len(profiles)),
            "ideco_enrolled_members": _suppress(len(ideco), len(ideco)),
            "ideco_plus": {"employer_eligible": bool(policy and policy.ideco_plus_eligible),
                           "reason": policy.ideco_plus_reason if policy else None},
            "default_fund": "NMR Balanced 8-Asset Fund"}


def nisa_stats(db, tenant_id):
    employees = _employees(db, tenant_id)
    ids = {e.id for e in employees}
    accounts = [a for a in db.scalars(select(NisaAccount).where(NisaAccount.tenant_id == tenant_id))]
    positions = [nisa_position(db, a.employee_id) for a in accounts]
    util = [p["quota"]["tsumitate"]["utilisation_percent"] for p in positions]
    buckets = Counter("0–25%" if u < 25 else "25–50%" if u < 50 else "50–75%" if u < 75 else "75–100%" for u in util)
    funds = Counter()
    for h in db.scalars(select(NisaHolding)):
        if h.employee_id in {a.employee_id for a in accounts}:
            funds[h.fund_name] += 1
    projected_unused = sum(p["quota"]["tsumitate"]["unused_at_year_end_jpy"] for p in positions)
    policy = db.get(TenantDcPolicy, tenant_id)
    return {**_header(tenant_id, "nisa"), "account_type": "Workplace Tsumitate NISA (職場つみたてNISA)",
            "employees": len(employees), "participants": len(accounts),
            "participation_percent": _pct(len(accounts), len(employees)),
            "payroll_contributions_ytd_jpy": sum(p["quota"]["tsumitate"]["used_ytd_jpy"] for p in positions),
            "employer_incentive_ytd_jpy": sum(p["quota"]["employer_incentive_ytd_jpy"] for p in positions),
            "average_monthly_contribution_jpy": round(sum(a.monthly_payroll_jpy for a in accounts) / len(accounts)) if accounts else 0,
            "assets_under_management_jpy": sum(p["market_value_jpy"] for p in positions),
            "annual_quota_utilisation": [{"band": b, "participants": _suppress(n, n)} for b, n in sorted(buckets.items())],
            "projected_unused_tsumitate_quota_jpy": projected_unused,
            "fund_popularity": [{"fund": f, "holders": _suppress(n, n)} for f, n in funds.most_common()],
            "incentive_policy": policy.nisa_incentive_rule if policy else None,
            "participation_by_department": _departments(db, {a.employee_id for a in accounts}, ids)}


def zaikei_stats(db, tenant_id):
    employees = _employees(db, tenant_id)
    accounts = list(db.scalars(select(ZaikeiAccount).where(ZaikeiAccount.tenant_id == tenant_id)))
    by_type = defaultdict(lambda: {"accounts": 0, "balance_jpy": 0, "monthly_deduction_jpy": 0})
    for a in accounts:
        b = by_type[a.account_type]
        b["accounts"] += 1
        b["balance_jpy"] += a.principal_jpy + a.accrued_interest_jpy
        b["monthly_deduction_jpy"] += a.monthly_deduction_jpy
    savers = {a.employee_id for a in accounts}
    policy = db.get(TenantDcPolicy, tenant_id)
    return {**_header(tenant_id, "zaikei"), "employees": len(employees), "savers": len(savers),
            "participation_percent": _pct(len(savers), len(employees)),
            "total_balance_jpy": sum(b["balance_jpy"] for b in by_type.values()),
            "by_type": [{"type": t, "label": ZAIKEI_LABELS[t], "accounts": _suppress(b["accounts"], b["accounts"]),
                         "balance_jpy": b["balance_jpy"], "monthly_deduction_jpy": b["monthly_deduction_jpy"]}
                        for t, b in sorted(by_type.items())],
            "subsidy_policy": policy.zaikei_subsidy_rule if policy else None}


def wellness_stats(db, tenant_id):
    employees = _employees(db, tenant_id)
    ids = {e.id for e in employees}
    progress = [p for p in db.scalars(select(WellnessProgress)) if p.employee_id in ids]
    status = Counter(p.status for p in progress)
    seminars = list(db.scalars(select(WellnessSeminar).where(WellnessSeminar.tenant_id == tenant_id)))
    return {**_header(tenant_id, "wellness"),
            "learning_records": len(progress),
            "completion": [{"status": s, "records": _suppress(n, n)} for s, n in sorted(status.items())],
            "seminars": [{"title": s.title, "starts_at": s.starts_at, "capacity": s.capacity,
                          "registrations": s.registrations, "fill_percent": _pct(s.registrations, s.capacity),
                          "status": s.status} for s in seminars]}


BUILDERS = {"stock": stock_stats, "equity": equity_stats, "pension": pension_stats,
            "nisa": nisa_stats, "zaikei": zaikei_stats, "wellness": wellness_stats}


# ---------------------------------------------------------------- routes

@router.get("/tenants/{tenant_id}/plans/overview")
def plans_overview(tenant_id: str, request: Request, db: Session = Depends(get_db),
                   claims: dict = Depends(require_corporate())):
    ok = _gate(db, request, claims, tenant_id, None)
    employees = _employees(db, tenant_id)
    active = [e for e in employees if e.active]
    services = []
    for key, meta in SERVICES.items():
        if key == "custody":
            continue
        setting = db.scalar(select(TenantServiceSetting).where(TenantServiceSetting.tenant_id == tenant_id,
                                                               TenantServiceSetting.service == key))
        eligible = _eligible(employees, key)
        services.append({"service": key, "title": meta["title"], "eligible_employees": len(eligible),
                         "eligibility_percent": _pct(len(eligible), len(employees)),
                         "external_access": bool(setting and setting.enabled)})
    nisa = nisa_stats(db, tenant_id)
    stock = stock_stats(db, tenant_id)
    result = {**_header(tenant_id), "employees": len(employees), "active_employees": len(active),
              "services": services,
              "headline": {"stock_association_participation_percent": stock["participation_percent"],
                           "nisa_participation_percent": nisa["participation_percent"],
                           "nisa_assets_jpy": nisa["assets_under_management_jpy"],
                           "stock_payroll_ytd_jpy": stock["payroll_contributions_ytd_jpy"]}}
    ok()
    return result


@router.get("/tenants/{tenant_id}/plans/{service}")
def plan_stats(tenant_id: str, service: str, request: Request,
               window_days: int = Query(180, ge=30, le=730),
               db: Session = Depends(get_db), claims: dict = Depends(require_corporate())):
    if service not in BUILDERS:
        raise ApiError(404, "PLAN_NOT_FOUND", "No aggregate report exists for this plan.")
    ok = _gate(db, request, claims, tenant_id, service)
    result = equity_stats(db, tenant_id, window_days) if service == "equity" else BUILDERS[service](db, tenant_id)
    ok()
    return result
