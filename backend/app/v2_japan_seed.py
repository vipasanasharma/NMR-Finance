"""Deterministic, additive Japan workplace records (NISA, Zaikei, corporate DC profile).

Safe to run on every start: existing rows and access decisions are never overwritten.
"""
from datetime import date
from decimal import Decimal, ROUND_HALF_UP

from sqlalchemy import select
from sqlalchemy.orm import Session

from .japan_models import (NISA_TSUMITATE_ANNUAL_JPY, NisaAccount, NisaContribution, NisaHolding,
                           PensionDcProfile, TenantDcPolicy, ZaikeiAccount)
from .models import Employee, PensionAccount, PensionContribution, Tenant

AS_OF = date(2026, 11, 26)
PREFIX = {"toyota-demo": "TYO", "secondary-demo": "SAK", "asterfield": "AST"}
INCENTIVE = {"toyota-demo": 1000, "secondary-demo": 500, "asterfield": 0}
FUNDS = {
    "NMR-ACWI": ("NMR All-Country World Equity Index", "TSUMITATE", Decimal("24850"), Decimal("21000")),
    "NMR-TPX": ("NMR TOPIX Index Fund", "TSUMITATE", Decimal("18420"), Decimal("16200")),
    "NMR-BAL8": ("NMR Balanced 8-Asset Fund", "TSUMITATE", Decimal("13050"), Decimal("12400")),
    "NMR-JPDIV": ("NMR Japan High Dividend Equity", "GROWTH", Decimal("15900"), Decimal("14100")),
}
MIXES = (
    (("NMR-ACWI", 70), ("NMR-TPX", 30)),
    (("NMR-ACWI", 100),),
    (("NMR-TPX", 50), ("NMR-BAL8", 50)),
    (("NMR-ACWI", 40), ("NMR-TPX", 30), ("NMR-BAL8", 30)),
)

# employee_id: (monthly, growth_monthly, opened, fund mix, zaikei [(type, monthly, bonus, opened)], ideco)
NAMED = {
    "EMP-001": (30000, 20000, date(2024, 1, 4), 0,
                [("GENERAL", 10000, 30000, date(2021, 4, 1)), ("HOUSING", 20000, 50000, date(2022, 4, 1))], False),
    "EMP-002": (50000, 0, date(2024, 1, 4), 1,
                [("PENSION", 15000, 0, date(2020, 4, 1))], False),
    "EMP-003": (99000, 0, date(2025, 1, 6), 3, [], True),
    "SEC-001": (20000, 0, date(2025, 4, 1), 2, [("GENERAL", 5000, 0, date(2025, 4, 1))], False),
}
POLICIES = {
    "toyota-demo": ("Over 300 employees", True,
                    "Toyota pays an employer incentive of JPY 1,000 per month into Workplace Tsumitate NISA.",
                    "Housing and pension Zaikei receive a JPY 1,000 monthly employer subsidy."),
    "secondary-demo": ("Over 300 employees", True,
                       "Sakura Mobility pays an employer incentive of JPY 500 per month into Workplace Tsumitate NISA.",
                       "No employer Zaikei subsidy."),
    "asterfield": ("Over 300 employees", False,
                   "No employer NISA incentive; payroll deduction only.",
                   "No employer Zaikei subsidy."),
}
IDECO_PLUS_REASON = ("iDeCo+ (small-employer contribution scheme) applies only to employers with 300 or fewer "
                     "employees that do not sponsor a corporate pension plan. This client sponsors a corporate DC plan, "
                     "so employees use employer DC contributions and, where the plan allows, matching contributions or iDeCo.")


def _months_between(start: date, end: date) -> int:
    return max(0, (end.year - start.year) * 12 + end.month - start.month + (1 if end.day >= start.day else 0))


def _add_service(employee: Employee, service: str):
    services = employee.allowed_services.split(",") if employee.allowed_services else []
    if service not in services:
        employee.allowed_services = ",".join(services + [service])


def _seed_nisa(db: Session, employee: Employee, number: int, monthly: int, growth: int, opened: date, mix: int):
    incentive = INCENTIVE.get(employee.tenant_id, 0)
    if monthly + incentive > NISA_TSUMITATE_ANNUAL_JPY // 12:
        monthly = NISA_TSUMITATE_ANNUAL_JPY // 12 - incentive
    prefix = PREFIX.get(employee.tenant_id, "NMR")
    year_start = date(2026, 1, 1)
    prior_months = _months_between(opened, date(2025, 12, 31)) if opened < year_start else 0
    db.add(NisaAccount(employee_id=employee.id, tenant_id=employee.tenant_id,
                       nisa_account_id=f"NISA-{prefix}-{number:04d}-{(number * 7919) % 10000:04d}",
                       opened_on=opened, status="ACTIVE" if employee.active else "SUSPENDED",
                       monthly_payroll_jpy=monthly, employer_incentive_jpy=incentive,
                       growth_monthly_jpy=growth,
                       prior_years_used_jpy=prior_months * (monthly + incentive + growth),
                       prior_years_growth_used_jpy=prior_months * growth,
                       tax_office_confirmation="CONFIRMED"))
    first = max(opened, year_start)
    last_month = 11 if employee.active else 10
    ytd_cost = 0
    for month in range(first.month if first.year == 2026 else 1, last_month + 1):
        period = date(2026, month, 25)
        db.add(NisaContribution(employee_id=employee.id, period=period, quota_type="TSUMITATE",
                                employee_jpy=monthly, employer_incentive_jpy=incentive, state="SETTLED"))
        ytd_cost += monthly + incentive
        if growth:
            db.add(NisaContribution(employee_id=employee.id, period=period, quota_type="GROWTH",
                                    employee_jpy=growth, employer_incentive_jpy=0, state="SETTLED"))
    tsumitate_cost = ytd_cost + prior_months * (monthly + incentive)
    for code, pct in MIXES[mix % len(MIXES)]:
        name, quota, nav, avg_cost = FUNDS[code]
        cost = tsumitate_cost * pct // 100
        units = (Decimal(cost) / avg_cost * 10000).quantize(Decimal("0.0001"), ROUND_HALF_UP)
        db.add(NisaHolding(employee_id=employee.id, fund_code=code, fund_name=name, quota_type=quota,
                           units=units, nav_jpy=nav, cost_jpy=cost))
    if growth:
        growth_cost = growth * (prior_months + (last_month - (first.month if first.year == 2026 else 1) + 1))
        name, quota, nav, avg_cost = FUNDS["NMR-JPDIV"]
        db.add(NisaHolding(employee_id=employee.id, fund_code="NMR-JPDIV", fund_name=name, quota_type=quota,
                           units=(Decimal(growth_cost) / avg_cost * 10000).quantize(Decimal("0.0001")),
                           nav_jpy=nav, cost_jpy=growth_cost))
    _add_service(employee, "nisa")


def _seed_zaikei(db: Session, employee: Employee, accounts):
    subsidy_tenant = employee.tenant_id == "toyota-demo"
    for account_type, monthly, bonus, opened in accounts:
        months = _months_between(opened, AS_OF)
        principal = monthly * months + bonus * 2 * (months // 12)
        rate = {"GENERAL": Decimal("0.1500"), "HOUSING": Decimal("0.2500"), "PENSION": Decimal("0.2500")}[account_type]
        interest = int(Decimal(principal) * rate / 100 * Decimal(months) / 24)
        db.add(ZaikeiAccount(id=f"ZK-{employee.id}-{account_type[:3]}", employee_id=employee.id,
                             tenant_id=employee.tenant_id, account_type=account_type, opened_on=opened,
                             monthly_deduction_jpy=monthly, bonus_deduction_jpy=bonus,
                             principal_jpy=principal, accrued_interest_jpy=interest, interest_rate_percent=rate,
                             employer_subsidy_monthly_jpy=1000 if subsidy_tenant and account_type != "GENERAL" else 0,
                             status="ACTIVE" if employee.active else "SUSPENDED"))
    _add_service(employee, "zaikei")


def _seed_dc(db: Session, employee: Employee, number: int, ideco: bool):
    if not db.get(PensionAccount, employee.id):
        return
    latest = db.scalars(select(PensionContribution).where(PensionContribution.employee_id == employee.id)
                        .order_by(PensionContribution.contribution_date.desc())).first()
    employer = latest.employer_amount_jpy if latest else 12000
    employee_part = latest.employee_amount_jpy if latest else 0
    matching = 0 if ideco else min(employee_part, employer)
    tenant = db.get(Tenant, employee.tenant_id)
    db.add(PensionDcProfile(employee_id=employee.id, plan_name=f"{tenant.name} Corporate DC Plan (企業型DC)",
                            plan_type="CORPORATE_DC", employer_monthly_jpy=employer,
                            matching_monthly_jpy=matching, ideco_enrolled=ideco,
                            ideco_monthly_jpy=20000 if ideco else 0,
                            default_fund="NMR Balanced 8-Asset Fund",
                            rule_source_reference=f"{PREFIX.get(employee.tenant_id, 'NMR')}-DC-RULES-2026/04"))


def seed_japan(db: Session):
    for tenant_id, (band, matching, nisa_rule, zaikei_rule) in POLICIES.items():
        if db.get(Tenant, tenant_id) and not db.get(TenantDcPolicy, tenant_id):
            db.add(TenantDcPolicy(tenant_id=tenant_id, employee_headcount_band=band, matching_allowed=matching,
                                  ideco_plus_eligible=False, ideco_plus_reason=IDECO_PLUS_REASON,
                                  nisa_incentive_rule=nisa_rule, zaikei_subsidy_rule=zaikei_rule))
    for employee in db.scalars(select(Employee).order_by(Employee.id)):
        if employee.id in NAMED:
            monthly, growth, opened, mix, zaikei, ideco = NAMED[employee.id]
            number = int(employee.id.split("-")[1])
            if not db.get(NisaAccount, employee.id):
                _seed_nisa(db, employee, number + 9000, monthly, growth, opened, mix)
            if zaikei and not db.scalar(select(ZaikeiAccount.id).where(ZaikeiAccount.employee_id == employee.id)):
                _seed_zaikei(db, employee, zaikei)
            if not db.get(PensionDcProfile, employee.id):
                _seed_dc(db, employee, number, ideco)
            continue
        try:
            number = int(employee.id.split("-")[1])
        except (IndexError, ValueError):
            continue
        if number % 10 not in (0, 3, 7) and not db.get(NisaAccount, employee.id):
            monthly = (10000, 20000, 30000, 50000, 100000)[number % 5]
            opened = date(2026, 9, 1) if number % 11 == 0 else date(2024 + number % 2, 1, 6)
            _seed_nisa(db, employee, number, monthly, 10000 if number % 9 == 0 else 0, opened, number)
        if not db.scalar(select(ZaikeiAccount.id).where(ZaikeiAccount.employee_id == employee.id)):
            accounts = []
            if number % 2 == 0:
                accounts.append(("GENERAL", 5000 + (number % 4) * 5000, 0, date(2022 + number % 3, 4, 1)))
            if number % 6 == 0:
                accounts.append(("HOUSING", 20000, 50000, date(2021, 4, 1)))
            if number % 8 == 0:
                accounts.append(("PENSION", 15000, 0, date(2019 + number % 4, 4, 1)))
            if accounts:
                _seed_zaikei(db, employee, accounts)
        if not db.get(PensionDcProfile, employee.id):
            _seed_dc(db, employee, number, number % 7 == 0)
    db.commit()
