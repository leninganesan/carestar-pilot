"""Deterministic care-cost scenarios (Appendix A.3: deterministic financial calculations).
The LLM never computes money; it points caregivers here. Every output lists its assumptions.
Default rates are illustrative placeholders, editable by the user, and must be replaced with
sourced regional figures before production."""
from __future__ import annotations

from pydantic import BaseModel, Field

ASSUMPTIONS_VERSION = "cost_v1-demo"


class CostInputs(BaseModel):
    months: int = Field(12, ge=1, le=120)
    home_care_hours_per_week: float = Field(20, ge=0, le=168)
    home_care_hourly_rate: float = Field(34.0, ge=0)
    adult_day_days_per_week: float = Field(0, ge=0, le=7)
    adult_day_daily_rate: float = Field(95.0, ge=0)
    assisted_living_monthly: float = Field(5900.0, ge=0)
    nursing_home_monthly: float = Field(9800.0, ge=0)
    monthly_benefit_offset: float = Field(0.0, ge=0, description="e.g. LTC insurance or program benefit")
    annual_inflation_pct: float = Field(3.0, ge=0, le=20)


WEEKS_PER_MONTH = 52 / 12


def _grow(monthly: float, months: int, infl: float) -> float:
    total, m = 0.0, monthly
    for i in range(months):
        if i and i % 12 == 0:
            m *= 1 + infl / 100
        total += m
    return round(total, 2)


def scenarios(inp: CostInputs) -> dict:
    home = (inp.home_care_hours_per_week * inp.home_care_hourly_rate
            + inp.adult_day_days_per_week * inp.adult_day_daily_rate) * WEEKS_PER_MONTH
    rows = {
        "in_home_care": home,
        "assisted_living": inp.assisted_living_monthly,
        "nursing_home": inp.nursing_home_monthly,
    }
    out = []
    for k, monthly in rows.items():
        net = max(monthly - inp.monthly_benefit_offset, 0)
        out.append({
            "scenario": k,
            "monthly_cost": round(monthly, 2),
            "monthly_out_of_pocket": round(net, 2),
            "total_out_of_pocket": _grow(net, inp.months, inp.annual_inflation_pct),
        })
    out.sort(key=lambda r: r["total_out_of_pocket"])
    return {
        "assumptions_version": ASSUMPTIONS_VERSION,
        "assumptions": inp.model_dump() | {"weeks_per_month": round(WEEKS_PER_MONTH, 4),
                                            "inflation_applied": "annually, compounding from month 13"},
        "scenarios": out,
        "disclaimer": "Illustrative estimate only. Default rates are placeholders; replace with local quotes.",
    }
