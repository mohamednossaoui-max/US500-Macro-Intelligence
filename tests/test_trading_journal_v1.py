import pandas as pd
import pytest

import trading_journal_v1 as tj

VECTOR = pd.DataFrame({"feature": ["technical", "economic_regime", "fed_stance"],
                       "state": ["BEARISH", "MIXED", "NEUTRAL"]})
DECISION = {"decision_state": "CONTRADICTORY"}


def snap(entry, published="2027-01-02T16:00:00Z"):
    return tj.take_snapshot(entry, VECTOR, DECISION, published)


def trade(journal=None, direction="SHORT", entry="2027-01-02T17:00:00Z", recorded=None):
    stop = 7010 if direction == "SHORT" else 6990
    return tj.add_trade(tj.empty_journal() if journal is None else journal, entry_time=entry,
                        direction=direction, entry_price=7000, stop_price=stop, size=2,
                        money_per_point=5, program_view="SUPPORTS", snapshot=snap(entry),
                        recorded_at=recorded or entry)


def test_results_in_points_money_and_r_after_fees():
    journal = tj.close_trade(trade(), 1, exit_time="2027-01-02T18:00:00Z", exit_price=6980, fees=10)
    row = journal.iloc[0]
    assert (row.points, row.net_money, row.r_multiple) == (20, 190, 1.9)


def test_snapshot_never_uses_information_published_after_entry():
    late = snap("2027-01-02T15:00:00Z")
    assert late["snapshot_status"] == "PUBLISHED_AFTER_ENTRY" and late["decision_state"] == ""
    assert snap("2027-01-09T15:00:00Z")["snapshot_status"] == "TOO_OLD"
    good = snap("2027-01-02T17:00:00Z")
    assert good["snapshot_status"] == "POINT_IN_TIME" and good["technical"] == "BEARISH"
    assert tj.take_snapshot("2027-01-02T17:00:00Z", None, None, None)["snapshot_status"] == "UNAVAILABLE"


def test_wrong_side_stop_and_exit_before_entry_are_rejected():
    with pytest.raises(ValueError):
        tj.add_trade(tj.empty_journal(), entry_time="2027-01-02T17:00:00Z", direction="LONG",
                     entry_price=7000, stop_price=7010, size=1, money_per_point=1)
    with pytest.raises(ValueError):
        tj.close_trade(trade(), 1, exit_time="2027-01-01T00:00:00Z", exit_price=6990)


def test_csv_roundtrip_recomputes_results_and_keeps_ids():
    journal = trade(tj.close_trade(trade(), 1, exit_time="2027-01-02T18:00:00Z", exit_price=6990),
                    direction="LONG")
    journal.loc[0, "r_multiple"] = 99
    loaded = tj.load_journal(tj.to_csv(journal))
    assert loaded.trade_id.astype(int).tolist() == [1, 2]
    assert loaded.r_multiple.iloc[0] == 1.0 and pd.isna(loaded.r_multiple.iloc[1])
    again = tj.close_trade(loaded, 2, exit_time="2027-01-02T19:00:00Z", exit_price=6990)
    assert again.r_multiple.iloc[1] == -1.0
    with pytest.raises(ValueError):
        tj.load_journal(b"a,b\n1,2\n")


def test_late_recording_is_not_counted_as_a_prior_reading():
    late = trade(recorded="2027-01-05T17:00:00Z")
    closed = tj.closed_trades(tj.close_trade(late, 1, exit_time="2027-01-02T18:00:00Z", exit_price=6990))
    assert closed.your_reading.tolist() == ["RECORDED_LATE"]
    assert closed.technical_alignment.tolist() == ["WITH_PROGRAM"]


def test_verdicts_require_a_sample():
    assert tj.summarize([2.0] * 29)["verdict"] == "NOT ENOUGH TRADES"
    assert tj.summarize([1.0, 2.0] * 20)["verdict"] == "POSITIVE"
    assert tj.summarize([1.0, -1.0] * 20)["verdict"] == "NOT PROVEN"
    frame = pd.DataFrame({"side": ["W"] * 30 + ["A"] * 30, "r_multiple": [1.0, 2.0] * 15 + [-1.0, 0.0] * 15})
    assert tj.edge_difference(frame, "side", "W", "A")["verdict"] == "EVIDENCE OF EDGE"
    assert tj.edge_difference(frame.head(40), "side", "W", "A")["verdict"] == "NOT ENOUGH TRADES"
