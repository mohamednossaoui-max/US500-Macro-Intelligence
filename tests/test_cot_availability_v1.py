import importlib.util
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("cot_collector", ROOT / "cot_historical_collector_v1.py")
cot = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cot)


def avail(dates, today):
    return [str(d.date()) for d in cot.conservative_availability(pd.Series(pd.to_datetime(dates)), today)]


def test_old_rows_keep_the_seven_day_rule():
    assert avail(["2026-12-08", "2026-10-20"], "2026-12-25") == ["2026-12-15", "2026-10-27"]


def test_holiday_week_row_already_in_the_file_is_not_future_evidence():
    # 2026-12-21 + 7 days = 2026-12-28, but the row was downloaded on 2026-12-25.
    assert avail(["2026-12-21"], "2026-12-25") == ["2026-12-25"]


def test_availability_never_exceeds_collection_date_and_stays_after_observation():
    out = cot.conservative_availability(pd.Series(pd.to_datetime(["2026-12-15", "2026-12-22"])), "2026-12-23")
    assert list(out) == [pd.Timestamp("2026-12-22"), pd.Timestamp("2026-12-23")]
    assert (out > pd.to_datetime(pd.Series(["2026-12-15", "2026-12-22"]))).all()
