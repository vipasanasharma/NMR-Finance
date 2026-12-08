"""Workplace Tsumitate NISA, Zaikei savings and corporate DC profile routes (V2)."""
from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from .db import get_db
from .japan_models import (DC_MONTHLY_LIMIT_JPY, NISA_GROWTH_ANNUAL_JPY, NISA_LIFETIME_GROWTH_JPY,
                           NISA_LIFETIME_JPY, NISA_TSUMITATE_ANNUAL_JPY, ZAIKEI_TAX_FREE_LIMIT_JPY,
                           NisaAccount, NisaContribution, NisaHolding, PensionDcProfile, TenantDcPolicy,
                           ZaikeiAccount)
from .models import Employee
from .security import ApiError, audit, require_admin, require_client, require_provider
from .models import AuditEvent, Tenant
from fastapi import Query

router = APIRouter(prefix="/api/v2", tags=["Japan workplace services v2"])
AS_OF = date(2026, 11, 26)
ZAIKEI_LABELS = {"GENERAL": "General Zaikei (一般財形)", "HOUSING": "Housing Zaikei (財形住宅)",
                 "PENSION": "Pension Zaikei (財形年金)"}


def _audit(db, request, claims, service):
    audit(db, request, actor=claims["sub"], tenant_id=claims["tenant_id"],
          employee_id=claims["employee_id"], service=service, outcome="permitted", reason="OK")


# ---------------------------------------------------------------- calculations

def nisa_position(db: Session, employee_id: str):
    account = db.get(NisaAccount, employee_id)
    if not account:
        return None
    rows = list(db.scalars(select(NisaContribution).where(NisaContribution.employee_id == employee_id)
                           .order_by(NisaContribution.period)))
    ytd = [r for r in rows if r.period.year == AS_OF.year]
    tsumitate_ytd = sum(r.employee_jpy + r.employer_incentive_jpy for r in ytd if r.quota_type == "TSUMITATE")
    growth_ytd = sum(r.employee_jpy for r in ytd if r.quota_type == "GROWTH")
    incentive_ytd = sum(r.employer_incentive_jpy for r in ytd)
    remaining_months = 12 - AS_OF.month  # December payroll not yet settled
    monthly_total = account.monthly_payroll_jpy + account.employer_incentive_jpy
    projected_tsumitate = min(NISA_TSUMITATE_ANNUAL_JPY, tsumitate_ytd + monthly_total * remaining_months)
    lifetime_used = account.prior_years_used_jpy + tsumitate_ytd + growth_ytd
    holdings = list(db.scalars(select(NisaHolding).where(NisaHolding.employee_id == employee_id)))
    market_value = sum(int(h.units * h.nav_jpy / 10000) for h in holdings)
    cost = sum(h.cost_jpy for h in holdings)
    return {
        "account": account, "contributions": rows, "holdings": holdings,
        "quota": {
            "year": AS_OF.year,
            "tsumitate": {"annual_limit_jpy": NISA_TSUMITATE_ANNUAL_JPY, "used_ytd_jpy": tsumitate_ytd,
                          "remaining_jpy": NISA_TSUMITATE_ANNUAL_JPY - tsumitate_ytd,
                          "utilisation_percent": round(tsumitate_ytd * 100 / NISA_TSUMITATE_ANNUAL_JPY, 1),
                          "projected_year_end_jpy": projected_tsumitate,
                          "unused_at_year_end_jpy": NISA_TSUMITATE_ANNUAL_JPY - projected_tsumitate},
            "growth": {"annual_limit_jpy": NISA_GROWTH_ANNUAL_JPY, "used_ytd_jpy": growth_ytd,
                       "remaining_jpy": NISA_GROWTH_ANNUAL_JPY - growth_ytd},
            "lifetime": {"limit_jpy": NISA_LIFETIME_JPY, "growth_sub_limit_jpy": NISA_LIFETIME_GROWTH_JPY,
                         "used_jpy": lifetime_used, "remaining_jpy": NISA_LIFETIME_JPY - lifetime_used,
                         "growth_used_jpy": account.prior_years_growth_used_jpy + growth_ytd,
                         "basis": "Book value (cost) of purchases; quota used by sales is restored the following year."},
            "employer_incentive_ytd_jpy": incentive_ytd,
            "remaining_payroll_months": remaining_months,
        },
        "market_value_jpy": market_value, "cost_jpy": cost, "unrealised_gain_jpy": market_value - cost,
    }


def zaikei_position(db: Session, employee_id: str):
    accounts = list(db.scalars(select(ZaikeiAccount).where(ZaikeiAccount.employee_id == employee_id)
                               .order_by(ZaikeiAccount.account_type)))
    if not accounts:
        return None
    tax_free_used = sum(a.principal_jpy + a.accrued_interest_jpy for a in accounts if a.account_type in ("HOUSING", "PENSION"))
    return {
        "accounts": [{"account_id": a.id, "type": a.account_type, "label": ZAIKEI_LABELS[a.account_type],
                      "opened_on": a.opened_on, "status": a.status,
                      "monthly_deduction_jpy": a.monthly_deduction_jpy, "bonus_deduction_jpy": a.bonus_deduction_jpy,
                      "principal_jpy": a.principal_jpy, "accrued_interest_jpy": a.accrued_interest_jpy,
                      "balance_jpy": a.principal_jpy + a.accrued_interest_jpy,
                      "interest_rate_percent": a.interest_rate_percent,
                      "employer_subsidy_monthly_jpy": a.employer_subsidy_monthly_jpy,
                      "interest_tax_treatment": "Taxable (20.315%)" if a.account_type == "GENERAL"
                      else "Tax-free within the housing/pension combined limit"} for a in accounts],
        "total_balance_jpy": sum(a.principal_jpy + a.accrued_interest_jpy for a in accounts),
        "total_monthly_deduction_jpy": sum(a.monthly_deduction_jpy for a in accounts),
        "tax_free": {"limit_jpy": ZAIKEI_TAX_FREE_LIMIT_JPY, "used_jpy": tax_free_used,
                     "remaining_jpy": max(0, ZAIKEI_TAX_FREE_LIMIT_JPY - tax_free_used),
                     "applies_to": "Housing and pension Zaikei combined (principal plus interest)"},
    }


def dc_profile(db: Session, employee_id: str, tenant_id: str):
    profile = db.get(PensionDcProfile, employee_id)
    if not profile:
        return None
    policy = db.get(TenantDcPolicy, tenant_id)
    total = profile.employer_monthly_jpy + profile.matching_monthly_jpy
    return {
        "plan_name": profile.plan_name, "plan_type": profile.plan_type, "plan_type_label": "Corporate DC (企業型DC)",
        "employer_contribution_monthly_jpy": profile.employer_monthly_jpy,
        "matching_contribution_monthly_jpy": profile.matching_monthly_jpy,
        "total_dc_monthly_jpy": total, "dc_monthly_limit_jpy": DC_MONTHLY_LIMIT_JPY,
        "remaining_dc_headroom_monthly_jpy": max(0, DC_MONTHLY_LIMIT_JPY - total),
        "matching_rule": "Employee matching may not exceed the employer contribution, and the total must stay within the monthly limit.",
        "matching_allowed_by_plan": bool(policy and policy.matching_allowed),
        "ideco": {"enrolled": profile.ideco_enrolled, "monthly_jpy": profile.ideco_monthly_jpy,
                  "rule": "DC members may join iDeCo if they do not use matching contributions and combined contributions stay within the limit."},
        "ideco_plus": {"employer_eligible": bool(policy and policy.ideco_plus_eligible),
                       "reason": policy.ideco_plus_reason if policy else "No policy on record."},
        "default_fund": profile.default_fund, "rule_source_reference": profile.rule_source_reference,
    }


# ---------------------------------------------------------------- client routes

def _nisa_or_404(db, claims):
    position = nisa_position(db, claims["employee_id"])
    if not position:
        raise ApiError(404, "NISA_ACCOUNT_NOT_FOUND", "No Workplace NISA account is held for this employee.")
    return position


def account_json(account: NisaAccount):
    return {"nisa_account_id": account.nisa_account_id, "opened_on": account.opened_on, "status": account.status,
            "account_type": "Workplace Tsumitate NISA (職場つみたてNISA)",
            "monthly_payroll_jpy": account.monthly_payroll_jpy,
            "employer_incentive_monthly_jpy": account.employer_incentive_jpy,
            "growth_quota_monthly_jpy": account.growth_monthly_jpy,
            "tax_office_confirmation": account.tax_office_confirmation}


@router.get("/client/me/nisa/account")
def nisa_account(request: Request, db: Session = Depends(get_db), claims: dict = Depends(require_client("nisa"))):
    position = _nisa_or_404(db, claims)
    _audit(db, request, claims, "nisa")
    return {"as_of": AS_OF, "currency": "JPY", **account_json(position["account"]),
            "market_value_jpy": position["market_value_jpy"], "cost_jpy": position["cost_jpy"],
            "unrealised_gain_jpy": position["unrealised_gain_jpy"],
            "tsumitate_remaining_this_year_jpy": position["quota"]["tsumitate"]["remaining_jpy"],
            "lifetime_remaining_jpy": position["quota"]["lifetime"]["remaining_jpy"]}


@router.get("/client/me/nisa/quota")
def nisa_quota(request: Request, db: Session = Depends(get_db), claims: dict = Depends(require_client("nisa"))):
    position = _nisa_or_404(db, claims)
    _audit(db, request, claims, "nisa")
    return {"as_of": AS_OF, "currency": "JPY", "nisa_account_id": position["account"].nisa_account_id,
            **position["quota"]}


@router.get("/client/me/nisa/holdings")
def nisa_holdings(request: Request, db: Session = Depends(get_db), claims: dict = Depends(require_client("nisa"))):
    position = _nisa_or_404(db, claims)
    _audit(db, request, claims, "nisa")
    items = []
    for h in position["holdings"]:
        value = int(h.units * h.nav_jpy / 10000)
        items.append({"fund_code": h.fund_code, "fund_name": h.fund_name, "quota_type": h.quota_type,
                      "units": h.units, "nav_jpy_per_10000_units": h.nav_jpy, "market_value_jpy": value,
                      "cost_jpy": h.cost_jpy, "unrealised_gain_jpy": value - h.cost_jpy})
    return {"as_of": AS_OF, "currency": "JPY", "nisa_account_id": position["account"].nisa_account_id,
            "holdings": items, "market_value_jpy": position["market_value_jpy"],
            "unrealised_gain_jpy": position["unrealised_gain_jpy"],
            "tax_treatment": "Gains and distributions inside NISA are tax-free."}


@router.get("/client/me/nisa/contributions")
def nisa_contributions(request: Request, db: Session = Depends(get_db), claims: dict = Depends(require_client("nisa"))):
    position = _nisa_or_404(db, claims)
    _audit(db, request, claims, "nisa")
    return {"as_of": AS_OF, "currency": "JPY", "items": [
        {"period": r.period, "quota_type": r.quota_type, "employee_jpy": r.employee_jpy,
         "employer_incentive_jpy": r.employer_incentive_jpy, "state": r.state}
        for r in position["contributions"] if r.period.year == AS_OF.year]}


@router.get("/client/me/zaikei/summary")
def zaikei_summary(request: Request, db: Session = Depends(get_db), claims: dict = Depends(require_client("zaikei"))):
    position = zaikei_position(db, claims["employee_id"])
    if not position:
        raise ApiError(404, "ZAIKEI_ACCOUNT_NOT_FOUND", "No Zaikei savings account is held for this employee.")
    _audit(db, request, claims, "zaikei")
    return {"as_of": AS_OF, "currency": "JPY", **position}


@router.get("/client/me/pension/dc-profile")
def pension_dc_profile(request: Request, db: Session = Depends(get_db), claims: dict = Depends(require_client("pension"))):
    profile = dc_profile(db, claims["employee_id"], claims["tenant_id"])
    if not profile:
        raise ApiError(404, "DC_PROFILE_NOT_FOUND", "No corporate DC profile is held for this employee.")
    _audit(db, request, claims, "pension")
    return {"as_of": AS_OF, "currency": "JPY", **profile}


# ---------------------------------------------------------------- provider routes

@router.get("/admin/tenants/{tenant_id}/nisa/operations")
def nisa_operations(tenant_id: str, db: Session = Depends(get_db), _claims: dict = Depends(require_provider("nisa"))):
    accounts = list(db.scalars(select(NisaAccount).where(NisaAccount.tenant_id == tenant_id)
                               .order_by(NisaAccount.employee_id)))
    rows = []
    for account in accounts:
        position = nisa_position(db, account.employee_id)
        employee = db.get(Employee, account.employee_id)
        rows.append({"employee_id": account.employee_id, "display_name": employee.display_name,
                     "nisa_account_id": account.nisa_account_id, "status": account.status,
                     "monthly_payroll_jpy": account.monthly_payroll_jpy,
                     "employer_incentive_jpy": account.employer_incentive_jpy,
                     "tsumitate_used_ytd_jpy": position["quota"]["tsumitate"]["used_ytd_jpy"],
                     "utilisation_percent": position["quota"]["tsumitate"]["utilisation_percent"],
                     "market_value_jpy": position["market_value_jpy"]})
    employees = db.scalars(select(Employee).where(Employee.tenant_id == tenant_id)).all()
    return {"tenant_id": tenant_id, "as_of": AS_OF, "currency": "JPY",
            "participants": len(rows), "eligible_employees": len(employees),
            "participation_percent": round(len(rows) * 100 / max(1, len(employees)), 1),
            "payroll_ytd_jpy": sum(r["tsumitate_used_ytd_jpy"] for r in rows),
            "assets_jpy": sum(r["market_value_jpy"] for r in rows),
            "at_annual_limit": sum(1 for r in rows if r["utilisation_percent"] >= 91),
            "policy": (db.get(TenantDcPolicy, tenant_id).nisa_incentive_rule
                       if db.get(TenantDcPolicy, tenant_id) else None),
            "items": rows}


@router.get("/admin/tenants/{tenant_id}/zaikei/operations")
def zaikei_operations(tenant_id: str, db: Session = Depends(get_db), _claims: dict = Depends(require_provider("zaikei"))):
    accounts = list(db.scalars(select(ZaikeiAccount).where(ZaikeiAccount.tenant_id == tenant_id)
                               .order_by(ZaikeiAccount.employee_id)))
    by_type = {}
    for a in accounts:
        bucket = by_type.setdefault(a.account_type, {"type": a.account_type, "label": ZAIKEI_LABELS[a.account_type],
                                                     "accounts": 0, "balance_jpy": 0, "monthly_deduction_jpy": 0})
        bucket["accounts"] += 1
        bucket["balance_jpy"] += a.principal_jpy + a.accrued_interest_jpy
        bucket["monthly_deduction_jpy"] += a.monthly_deduction_jpy
    items = [{"account_id": a.id, "employee_id": a.employee_id, "display_name": db.get(Employee, a.employee_id).display_name,
              "type": a.account_type, "balance_jpy": a.principal_jpy + a.accrued_interest_jpy,
              "monthly_deduction_jpy": a.monthly_deduction_jpy, "status": a.status} for a in accounts]
    return {"tenant_id": tenant_id, "as_of": AS_OF, "currency": "JPY",
            "participants": len({a.employee_id for a in accounts}), "by_type": list(by_type.values()),
            "policy": (db.get(TenantDcPolicy, tenant_id).zaikei_subsidy_rule
                       if db.get(TenantDcPolicy, tenant_id) else None),
            "items": items}


@router.get("/admin/tenants/{tenant_id}/pension/dc-profiles")
def dc_profiles(tenant_id: str, db: Session = Depends(get_db), _claims: dict = Depends(require_provider("pension"))):
    employees = {e.id: e for e in db.scalars(select(Employee).where(Employee.tenant_id == tenant_id))}
    profiles = [p for p in db.scalars(select(PensionDcProfile).order_by(PensionDcProfile.employee_id)) if p.employee_id in employees]
    policy = db.get(TenantDcPolicy, tenant_id)
    return {"tenant_id": tenant_id, "as_of": AS_OF, "currency": "JPY", "plan_type_label": "Corporate DC (企業型DC)",
            "dc_monthly_limit_jpy": DC_MONTHLY_LIMIT_JPY,
            "policy": {"headcount_band": policy.employee_headcount_band, "matching_allowed": policy.matching_allowed,
                       "ideco_plus_eligible": policy.ideco_plus_eligible, "ideco_plus_reason": policy.ideco_plus_reason}
            if policy else None,
            "participants": len(profiles),
            "matching_members": sum(1 for p in profiles if p.matching_monthly_jpy > 0),
            "ideco_members": sum(1 for p in profiles if p.ideco_enrolled),
            "employer_monthly_total_jpy": sum(p.employer_monthly_jpy for p in profiles),
            "matching_monthly_total_jpy": sum(p.matching_monthly_jpy for p in profiles),
            "items": [{"employee_id": p.employee_id, "display_name": employees[p.employee_id].display_name,
                       "employer_monthly_jpy": p.employer_monthly_jpy, "matching_monthly_jpy": p.matching_monthly_jpy,
                       "ideco_enrolled": p.ideco_enrolled, "ideco_monthly_jpy": p.ideco_monthly_jpy,
                       "headroom_monthly_jpy": max(0, DC_MONTHLY_LIMIT_JPY - p.employer_monthly_jpy - p.matching_monthly_jpy)}
                      for p in profiles]}


@router.get("/admin/mcp-activity")
def mcp_activity(tenantId: str | None = None, after_id: int = Query(0, ge=0), limit: int = Query(60, ge=1, le=200),
                 db: Session = Depends(get_db), _claims: dict = Depends(require_admin())):
    """Live feed of external (client, HR and MCP) calls for the provider console."""
    external = (AuditEvent.actor.like("employee:%") | AuditEvent.actor.like("corporate:%")
                | (AuditEvent.outcome == "changed") | (AuditEvent.actor == "anonymous"))
    query = select(AuditEvent).where(AuditEvent.id > after_id, external).order_by(AuditEvent.id.desc()).limit(limit)
    if tenantId:
        query = query.where(AuditEvent.tenant_id == tenantId)
    rows = list(db.scalars(query))
    items = []
    for e in rows:
        if e.service in ("mcp-access",) or e.outcome == "changed":
            kind = "policy"
        elif e.actor.startswith("corporate:"):
            kind = "hr"
        elif e.actor.startswith("employee:"):
            kind = "employee"
        else:
            kind = "other"
        items.append({"id": e.id, "created_at": e.created_at, "actor": e.actor, "employee_id": e.employee_id,
                      "tenant_id": e.tenant_id, "service": e.service, "outcome": e.outcome, "reason": e.reason,
                      "request_id": e.request_id, "channel": "MCP" if (e.request_id or "").startswith("mcp-") else "API",
                      "principal": kind})
    return {"items": items, "last_id": rows[0].id if rows else after_id}
