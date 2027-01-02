import importlib.util
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("aaii_collector", ROOT / "aaii_historical_collector_v1.py")
collector = importlib.util.module_from_spec(spec)
spec.loader.exec_module(collector)


def frame(*dates):
    return pd.DataFrame({"observation_date": pd.to_datetime(list(dates))})


def test_lagging_source_file_is_reported_not_hidden():
    msg = collector.source_lag_diagnostic(frame("2026-11-12", "2026-11-19"), now="2026-11-28 15:00")
    assert msg.startswith("AAII SOURCE LAG") and "2026-11-26" in msg and "No data was invented" in msg


def test_current_source_file_is_ok():
    assert "freshness: OK" in collector.source_lag_diagnostic(frame("2026-11-26"), now="2026-11-28 15:00")


def test_release_day_morning_does_not_warn_before_publication():
    assert "freshness: OK" in collector.source_lag_diagnostic(frame("2026-11-19"), now="2026-11-26 09:00")


def test_new_row_in_source_flows_through_every_collector_gate():
    dates = pd.date_range(end="2026-11-26", periods=1100, freq="7D")
    base = pd.DataFrame({"Date": dates, "Bullish": 0.35, "Neutral": 0.30, "Bearish": 0.35})
    base.loc[base.index[-1], ["Bullish", "Neutral", "Bearish"]] = [0.371, 0.175, 0.454]
    records = collector.build_records(collector.normalize_source(base))
    collector.validate_schema(records); collector.validate_pit(records); collector.validate_integrity(records)
    assert records.observation_date.max() == pd.Timestamp("2026-11-26")
    assert records.bearish_pct.iloc[-1] == 45.4


# --- results-page fallback -------------------------------------------------

PAGE_ROWS = [  # (page date, bullish, neutral, bearish) exactly as AAII's public table shows them
    ("Nov 25", 37.1, 17.5, 45.4), ("Nov 18", 33.3, 24.4, 42.2), ("Nov 11", 30.8, 17.8, 51.4),
    ("Nov 4", 34.1, 17.5, 48.4), ("Oct 28", 37.8, 20.7, 41.4), ("Oct 21", 36.9, 17.3, 45.8),
    ("Oct 14", 38.7, 19.7, 41.6), ("Oct 7", 40.3, 20.8, 39.0), ("Sep 30", 34.6, 18.9, 46.5),
]
HTML = ("<html><body><h1>Sentiment Survey Historical Data</h1><table><tr><th>Reported Date</th><th>Bullish</th>"
        "<th>Neutral</th><th>Bearish</th></tr>"
        + "".join(f"<tr><td>{d}</td><td>{b}%</td><td>{n}%</td><td>{r}%</td></tr>" for d, b, n, r in PAGE_ROWS)
        + "</table></body></html>")
TODAY = "2026-11-28"


def spreadsheet_through(last_page_row_index):
    """Spreadsheet-style frame (Thursday dates, 4-decimal values) ending before PAGE_ROWS[index]."""
    parsed = collector.parse_results_page(HTML, today=TODAY).sort_values("observation_date")
    keep = parsed[parsed["observation_date"] <= parsed["observation_date"].iloc[len(parsed) - 1 - last_page_row_index]]
    old = pd.date_range(end=keep["observation_date"].min() - pd.Timedelta(days=7), periods=1100, freq="7D")
    base = pd.DataFrame({"observation_date_raw": old, "observation_date": old, "bullish": 35.0, "neutral": 30.0, "bearish": 35.0})
    recent = keep[["observation_date", "bullish", "neutral", "bearish"]].copy()
    recent[["bullish", "neutral", "bearish"]] = recent[["bullish", "neutral", "bearish"]] + 0.0222  # spreadsheet is more precise
    recent.insert(0, "observation_date_raw", recent["observation_date"])
    return pd.concat([base, recent], ignore_index=True)


def test_results_page_dates_follow_spreadsheet_convention():
    page = collector.parse_results_page(HTML, today=TODAY).sort_values("observation_date")
    assert page["observation_date"].iloc[-1] == pd.Timestamp("2026-11-26")  # page "Nov 25" + 1 day
    assert page["observation_date"].iloc[-2] == pd.Timestamp("2026-11-19")  # matches the stored 2026-11-19 row
    assert page.iloc[-1][["bullish", "neutral", "bearish"]].tolist() == [37.1, 17.5, 45.4]


def test_fallback_adds_only_the_missing_newer_row_and_flows_through_all_gates():
    data = spreadsheet_through(1)  # spreadsheet still ends 2026-11-19
    out = collector.apply_results_page_fallback(data, HTML, today=TODAY)
    assert out["observation_date"].max() == pd.Timestamp("2026-11-26") and len(out) == len(data) + 1
    records = collector.build_records(out)
    collector.validate_schema(records); collector.validate_pit(records); collector.validate_integrity(records)
    last = records.iloc[-1]
    assert (last.bullish_pct, last.neutral_pct, last.bearish_pct) == (37.1, 17.5, 45.4)
    assert last.source_url == collector.SOURCE_PAGE_URL and last.availability_date == pd.Timestamp("2026-11-27")
    assert (records.iloc[:-1]["source_url"] == collector.SOURCE_URL).all()


def test_fallback_does_nothing_when_spreadsheet_is_current():
    data = spreadsheet_through(0)
    assert len(collector.apply_results_page_fallback(data, HTML, today=TODAY)) == len(data)


def test_fallback_refuses_when_page_disagrees_with_spreadsheet():
    data = spreadsheet_through(1)
    data.loc[data["observation_date"] == pd.Timestamp("2026-11-12"), "bullish"] = 40.0
    assert len(collector.apply_results_page_fallback(data, HTML, today=TODAY)) == len(data)


def test_fallback_refuses_without_enough_overlap_and_on_bad_sums():
    data = spreadsheet_through(1)
    few = "<table><tr><td>Nov 25</td><td>37.1%</td><td>17.5%</td><td>45.4%</td></tr></table>"
    assert len(collector.apply_results_page_fallback(data, few, today=TODAY)) == len(data)
    bad = HTML.replace("<td>37.1%</td><td>17.5%</td><td>45.4%</td>", "<td>37.1%</td><td>17.5%</td><td>60.0%</td>")
    assert len(collector.apply_results_page_fallback(data, bad, today=TODAY)) == len(data)


def test_year_inference_across_new_year():
    html = "<table><tr><td>Jan 7</td><td>40.0%</td><td>20.0%</td><td>40.0%</td></tr><tr><td>Dec 31</td><td>30.0%</td><td>30.0%</td><td>40.0%</td></tr></table>"
    page = collector.parse_results_page(html, today="2027-01-09").sort_values("observation_date")
    assert page["page_date"].tolist() == [pd.Timestamp("2026-12-31"), pd.Timestamp("2027-01-07")]


def test_older_download_cannot_erase_collected_history(tmp_path):
    data = spreadsheet_through(3)  # download ends 2026-11-05
    published = tmp_path / "published.csv"
    pd.DataFrame({"observation_date": ["2026-11-12", "2026-11-19"], "bullish_pct": [30.8, 33.3],
                  "neutral_pct": [17.8, 24.4], "bearish_pct": [51.4, 42.2],
                  "source_url": [collector.SOURCE_URL, collector.SOURCE_PAGE_URL]}).to_csv(published, index=False)
    kept = collector.preserve_collected_history(data, [published])
    out = collector.apply_results_page_fallback(kept, HTML, today=TODAY)
    records = collector.build_records(out)
    collector.validate_integrity(records)
    assert len(records) == len(data) + 3
    assert records.observation_date.max() == pd.Timestamp("2026-11-26")
    assert records.source_url.iloc[-2] == collector.SOURCE_PAGE_URL
    assert records.source_url.iloc[-3] == collector.SOURCE_URL


def test_fallback_fills_more_than_three_missing_weeks():
    data = spreadsheet_through(5)
    out = collector.apply_results_page_fallback(data, HTML, today=TODAY)
    assert len(out) == len(data) + 5 and out.observation_date.max() == pd.Timestamp("2026-11-26")
