"""Japan workplace finance records: Workplace Tsumitate NISA, Zaikei savings, corporate DC profile.

Limits follow the post-2024 NISA framework (annual tsumitate JPY 1.2M, growth JPY 2.4M,
lifetime JPY 18M of which growth at most JPY 12M) and the Zaikei housing/pension tax-free
principal limit (JPY 5.5M combined). All records are synthetic.
"""
from datetime import date
from decimal import Decimal

from sqlalchemy import Boolean, Date, ForeignKey, Integer, Numeric, String
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base

NISA_TSUMITATE_ANNUAL_JPY = 1_200_000
NISA_GROWTH_ANNUAL_JPY = 2_400_000
NISA_LIFETIME_JPY = 18_000_000
NISA_LIFETIME_GROWTH_JPY = 12_000_000
ZAIKEI_TAX_FREE_LIMIT_JPY = 5_500_000
DC_MONTHLY_LIMIT_JPY = 55_000


class NisaAccount(Base):
    __tablename__ = "nisa_accounts"
    employee_id: Mapped[str] = mapped_column(ForeignKey("employees.id"), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    nisa_account_id: Mapped[str] = mapped_column(String, unique=True)
    opened_on: Mapped[date] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String)
    monthly_payroll_jpy: Mapped[int] = mapped_column(Integer)
    employer_incentive_jpy: Mapped[int] = mapped_column(Integer)
    growth_monthly_jpy: Mapped[int] = mapped_column(Integer, default=0)
    prior_years_used_jpy: Mapped[int] = mapped_column(Integer, default=0)
    prior_years_growth_used_jpy: Mapped[int] = mapped_column(Integer, default=0)
    tax_office_confirmation: Mapped[str] = mapped_column(String)


class NisaContribution(Base):
    __tablename__ = "nisa_contributions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    employee_id: Mapped[str] = mapped_column(ForeignKey("employees.id"), index=True)
    period: Mapped[date] = mapped_column(Date)
    quota_type: Mapped[str] = mapped_column(String)  # TSUMITATE or GROWTH
    employee_jpy: Mapped[int] = mapped_column(Integer)
    employer_incentive_jpy: Mapped[int] = mapped_column(Integer)
    state: Mapped[str] = mapped_column(String)


class NisaHolding(Base):
    __tablename__ = "nisa_holdings"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    employee_id: Mapped[str] = mapped_column(ForeignKey("employees.id"), index=True)
    fund_code: Mapped[str] = mapped_column(String)
    fund_name: Mapped[str] = mapped_column(String)
    quota_type: Mapped[str] = mapped_column(String)
    units: Mapped[Decimal] = mapped_column(Numeric(18, 4))
    nav_jpy: Mapped[Decimal] = mapped_column(Numeric(18, 4))
    cost_jpy: Mapped[int] = mapped_column(Integer)


class ZaikeiAccount(Base):
    __tablename__ = "zaikei_accounts"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    employee_id: Mapped[str] = mapped_column(ForeignKey("employees.id"), index=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    account_type: Mapped[str] = mapped_column(String)  # GENERAL, HOUSING, PENSION
    opened_on: Mapped[date] = mapped_column(Date)
    monthly_deduction_jpy: Mapped[int] = mapped_column(Integer)
    bonus_deduction_jpy: Mapped[int] = mapped_column(Integer)
    principal_jpy: Mapped[int] = mapped_column(Integer)
    accrued_interest_jpy: Mapped[int] = mapped_column(Integer)
    interest_rate_percent: Mapped[Decimal] = mapped_column(Numeric(7, 4))
    employer_subsidy_monthly_jpy: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String)


class PensionDcProfile(Base):
    __tablename__ = "pension_dc_profiles"
    employee_id: Mapped[str] = mapped_column(ForeignKey("employees.id"), primary_key=True)
    plan_name: Mapped[str] = mapped_column(String)
    plan_type: Mapped[str] = mapped_column(String)
    employer_monthly_jpy: Mapped[int] = mapped_column(Integer)
    matching_monthly_jpy: Mapped[int] = mapped_column(Integer)
    ideco_enrolled: Mapped[bool] = mapped_column(Boolean, default=False)
    ideco_monthly_jpy: Mapped[int] = mapped_column(Integer, default=0)
    default_fund: Mapped[str] = mapped_column(String)
    rule_source_reference: Mapped[str] = mapped_column(String)


class TenantDcPolicy(Base):
    __tablename__ = "tenant_dc_policies"
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), primary_key=True)
    employee_headcount_band: Mapped[str] = mapped_column(String)
    matching_allowed: Mapped[bool] = mapped_column(Boolean)
    ideco_plus_eligible: Mapped[bool] = mapped_column(Boolean)
    ideco_plus_reason: Mapped[str] = mapped_column(String)
    nisa_incentive_rule: Mapped[str] = mapped_column(String)
    zaikei_subsidy_rule: Mapped[str] = mapped_column(String)
