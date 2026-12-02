from app.services.finance import CostInputs, scenarios


def test_cost_scenarios_are_deterministic_and_explain_assumptions():
    out = scenarios(CostInputs(months=12, home_care_hours_per_week=10, home_care_hourly_rate=30, assisted_living_monthly=5000,
                               nursing_home_monthly=9000, annual_inflation_pct=0))
    home = next(s for s in out["scenarios"] if s["scenario"] == "in_home_care")
    assert home["monthly_cost"] == round(10 * 30 * 52 / 12, 2)
    assert home["total_out_of_pocket"] == round(home["monthly_cost"] * 12, 2)
    assert out["assumptions"]["weeks_per_month"] == round(52 / 12, 4)
    assert scenarios(CostInputs()) == scenarios(CostInputs())


def test_eval_gates_pass(tmp_path):
    import subprocess
    import sys

    r = subprocess.run([sys.executable, "-m", "evals.run_evals", "--out", str(tmp_path)], capture_output=True, text=True,
                       env={**__import__("os").environ, "DATABASE_URL": f"sqlite:///{tmp_path}/e.db", "CARESTAR_DATA_DIR": str(tmp_path)})
    assert r.returncode == 0, r.stdout + r.stderr
