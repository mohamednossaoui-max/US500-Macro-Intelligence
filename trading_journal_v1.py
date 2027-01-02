"""Personal trading journal: record own trades and test whether the program adds an edge.

The journal only records and measures trades the user already took. It never
writes to the repository or public_data: the repository is public, so the
journal lives in a CSV the user downloads and uploads.
"""
from __future__ import annotations

import hashlib
import io
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

MIN_TRADES = 30
MAX_SNAPSHOT_AGE = timedelta(hours=72)
MAX_RECORD_DELAY = timedelta(hours=24)

SNAPSHOT_FEATURES = {
    "economic_regime": "economic_regime",
    "fed_stance": "fed_stance",
    "financial_stress": "financial_stress",
    "sentiment": "sentiment",
    "technical": "technical",
}
INPUT_COLUMNS = [
    "trade_id", "recorded_at_utc", "entry_time_utc", "direction", "entry_price",
    "stop_price", "size", "money_per_point", "setup", "program_view", "notes",
    "snapshot_status", "snapshot_published_at", "decision_state",
    *SNAPSHOT_FEATURES,
    "exit_time_utc", "exit_price", "fees",
]
RESULT_COLUMNS = ["points", "net_money", "r_multiple"]
COLUMNS = INPUT_COLUMNS + RESULT_COLUMNS
NUMERIC = ["entry_price", "stop_price", "size", "money_per_point", "exit_price", "fees"]


def empty_journal() -> pd.DataFrame:
    return pd.DataFrame(columns=COLUMNS)


def _utc(value) -> datetime | None:
    stamp = pd.to_datetime(value, errors="coerce", utc=True)
    return None if pd.isna(stamp) else stamp.to_pydatetime()


def take_snapshot(entry_time, state_vector, decision, published_at) -> dict:
    """Program reading attached to a trade, only if it was published before entry."""
    out = {"snapshot_status": "UNAVAILABLE", "snapshot_published_at": "",
           "decision_state": "", **{name: "" for name in SNAPSHOT_FEATURES}}
    published, entry = _utc(published_at), _utc(entry_time)
    if published is None or entry is None or state_vector is None or not isinstance(decision, dict):
        return out
    out["snapshot_published_at"] = published.isoformat()
    if published > entry:
        out["snapshot_status"] = "PUBLISHED_AFTER_ENTRY"
    elif entry - published > MAX_SNAPSHOT_AGE:
        out["snapshot_status"] = "TOO_OLD"
    else:
        states = dict(zip(state_vector["feature"], state_vector["state"]))
        out["snapshot_status"] = "POINT_IN_TIME"
        out["decision_state"] = decision.get("decision_state", "")
        for name, feature in SNAPSHOT_FEATURES.items():
            value = states.get(feature, "")
            out[name] = "" if pd.isna(value) else str(value)
    return out


def add_trade(journal, *, entry_time, direction, entry_price, stop_price, size,
              money_per_point, setup="", program_view="NOT_SURE", notes="",
              snapshot=None, recorded_at=None) -> pd.DataFrame:
    direction = str(direction).upper()
    if direction not in {"LONG", "SHORT"}:
        raise ValueError("Direction must be LONG or SHORT.")
    if min(entry_price, stop_price, size, money_per_point) <= 0:
        raise ValueError("Prices, size and money per point must be above zero.")
    if (direction == "LONG" and stop_price >= entry_price) or (direction == "SHORT" and stop_price <= entry_price):
        raise ValueError("The initial stop must be on the losing side of the entry.")
    entry = _utc(entry_time)
    recorded = _utc(recorded_at) if recorded_at else datetime.now(timezone.utc)
    if entry is None or entry > recorded + timedelta(minutes=5):
        raise ValueError("Entry time is missing or in the future.")
    ids = pd.to_numeric(journal.get("trade_id"), errors="coerce").dropna()
    row = {column: "" for column in COLUMNS}
    row.update(snapshot or {"snapshot_status": "UNAVAILABLE"})
    row.update(trade_id=int(ids.max()) + 1 if len(ids) else 1,
               recorded_at_utc=recorded.isoformat(), entry_time_utc=entry.isoformat(),
               direction=direction, entry_price=float(entry_price), stop_price=float(stop_price),
               size=float(size), money_per_point=float(money_per_point), setup=setup.strip(),
               program_view=program_view, notes=notes.strip(), exit_price=np.nan, fees=0.0)
    new = pd.DataFrame([row], columns=COLUMNS)
    return new if journal.empty else pd.concat([journal, new], ignore_index=True)


def close_trade(journal, trade_id, *, exit_time, exit_price, fees=0.0) -> pd.DataFrame:
    match = journal.index[pd.to_numeric(journal["trade_id"], errors="coerce") == int(trade_id)]
    if len(match) != 1:
        raise ValueError("Trade not found.")
    exit_at = _utc(exit_time)
    if exit_at is None or exit_at < _utc(journal.at[match[0], "entry_time_utc"]):
        raise ValueError("Exit time must be at or after the entry time.")
    if exit_price <= 0 or fees < 0:
        raise ValueError("Exit price must be above zero and fees cannot be negative.")
    out = journal.copy()
    out["exit_time_utc"] = out["exit_time_utc"].astype(object)
    out.at[match[0], "exit_time_utc"] = exit_at.isoformat()
    out.at[match[0], "exit_price"] = float(exit_price)
    out.at[match[0], "fees"] = float(fees)
    return with_results(out)


def with_results(journal) -> pd.DataFrame:
    """Recompute results from prices; stored result columns are never trusted."""
    out = journal.copy()
    for column in NUMERIC:
        out[column] = pd.to_numeric(out[column], errors="coerce")
    sign = out["direction"].map({"LONG": 1.0, "SHORT": -1.0})
    unit = out["size"] * out["money_per_point"]
    out["points"] = (out["exit_price"] - out["entry_price"]) * sign
    out["net_money"] = out["points"] * unit - out["fees"].fillna(0)
    risk = (out["entry_price"] - out["stop_price"]).abs() * unit
    out["r_multiple"] = out["net_money"] / risk.where(risk > 0)
    return out


def load_journal(raw: bytes) -> pd.DataFrame:
    frame = pd.read_csv(io.BytesIO(raw), dtype=str, keep_default_na=False, encoding="utf-8-sig")
    missing = [c for c in INPUT_COLUMNS if c not in frame.columns]
    if missing:
        raise ValueError("This is not a trading journal file. Missing columns: " + ", ".join(missing))
    return with_results(frame.reindex(columns=COLUMNS))


def to_csv(journal) -> bytes:
    return journal[COLUMNS].to_csv(index=False).encode("utf-8-sig")


def summarize(r_values) -> dict:
    """Expectancy in R with a 95% bootstrap interval and a plain verdict."""
    r = pd.to_numeric(pd.Series(r_values, dtype=float), errors="coerce").dropna().to_numpy()
    n = len(r)
    out = {"trades": n, "win_rate_pct": None, "avg_r": None, "total_r": None,
           "profit_factor": None, "ci_low": None, "ci_high": None, "verdict": "NOT ENOUGH TRADES"}
    if not n:
        return out
    losses = -r[r < 0].sum()
    out.update(win_rate_pct=round(float((r > 0).mean() * 100), 1), avg_r=round(float(r.mean()), 3),
               total_r=round(float(r.sum()), 2),
               profit_factor=round(float(r[r > 0].sum() / losses), 2) if losses > 0 else None)
    if n < MIN_TRADES:
        return out
    rng = np.random.default_rng(0)
    means = r[rng.integers(0, n, size=(5000, n))].mean(axis=1)
    low, high = np.percentile(means, [2.5, 97.5])
    out.update(ci_low=round(float(low), 3), ci_high=round(float(high), 3),
               verdict="POSITIVE" if low > 0 else "NEGATIVE" if high < 0 else "NOT PROVEN")
    return out


def technical_alignment(direction, technical) -> str:
    if technical not in {"BULLISH", "BEARISH"}:
        return "NEUTRAL_OR_UNKNOWN"
    return "WITH_PROGRAM" if (direction == "LONG") == (technical == "BULLISH") else "AGAINST_PROGRAM"


def _recorded_in_time(row) -> bool:
    """A view written late, or after the exit, may be hindsight."""
    entry, recorded, exit_at = (_utc(row[c]) for c in ("entry_time_utc", "recorded_at_utc", "exit_time_utc"))
    if entry is None or recorded is None:
        return False
    return recorded - entry <= MAX_RECORD_DELAY and (exit_at is None or recorded < exit_at)


def closed_trades(journal) -> pd.DataFrame:
    closed = with_results(journal).dropna(subset=["r_multiple"]).copy()
    snapshot_ok = closed["snapshot_status"] == "POINT_IN_TIME"
    closed["technical_alignment"] = [
        technical_alignment(d, t) if ok else "NO_SNAPSHOT"
        for d, t, ok in zip(closed["direction"], closed["technical"], snapshot_ok)]
    closed["your_reading"] = [
        row["program_view"] if _recorded_in_time(row) else "RECORDED_LATE"
        for _, row in closed.iterrows()]
    for column in ["decision_state", "economic_regime", "fed_stance"]:
        closed[column] = closed[column].where(snapshot_ok, "NO_SNAPSHOT")
    return closed


def by_group(closed, column) -> pd.DataFrame:
    rows = [{column: name, **summarize(group["r_multiple"])} for name, group in closed.groupby(column)]
    return pd.DataFrame(rows)


def edge_difference(closed, column, with_value, against_value) -> dict:
    """Average R of trades the program backed minus trades it opposed."""
    a = closed.loc[closed[column] == with_value, "r_multiple"].to_numpy(dtype=float)
    b = closed.loc[closed[column] == against_value, "r_multiple"].to_numpy(dtype=float)
    out = {"with": len(a), "against": len(b), "difference_r": None, "ci_low": None,
           "ci_high": None, "verdict": "NOT ENOUGH TRADES"}
    if min(len(a), len(b)) < MIN_TRADES:
        return out
    rng = np.random.default_rng(0)
    diff = (a[rng.integers(0, len(a), size=(5000, len(a)))].mean(axis=1)
            - b[rng.integers(0, len(b), size=(5000, len(b)))].mean(axis=1))
    low, high = np.percentile(diff, [2.5, 97.5])
    out.update(difference_r=round(float(a.mean() - b.mean()), 3), ci_low=round(float(low), 3),
               ci_high=round(float(high), 3),
               verdict="EVIDENCE OF EDGE" if low > 0 else "PROGRAM HURT" if high < 0 else "NOT PROVEN")
    return out


# ---------------------------------------------------------------------
# Streamlit page
# ---------------------------------------------------------------------

def _when(st, prefix, zone):
    # Set defaults once: a default that changes every minute would reset the user's input.
    now = datetime.now(ZoneInfo(zone))
    st.session_state.setdefault(f"tj_{prefix}_date", now.date())
    st.session_state.setdefault(f"tj_{prefix}_time", now.time().replace(second=0, microsecond=0))
    left, right = st.columns(2)
    day = left.date_input(f"{prefix} date", key=f"tj_{prefix}_date")
    clock = right.time_input(f"{prefix} time", step=60, key=f"tj_{prefix}_time")
    return datetime.combine(day, clock, tzinfo=ZoneInfo(zone))


def render_trading_journal(load_csv, load_json) -> None:
    import streamlit as st

    st.header("Trading Journal")
    st.caption("Records trades you already took and measures them. It sends no orders and gives no signals.")
    st.warning("The journal is not saved on the server. Download the CSV after every change and "
               "upload it next time. Do not upload it to the public GitHub repository.")

    if "tj_journal" not in st.session_state:
        st.session_state.tj_journal = empty_journal()
    upload = st.file_uploader("Open your journal (CSV). Skip this on first use.", type="csv")
    if upload is not None:
        raw = upload.getvalue()
        digest = hashlib.sha256(raw).hexdigest()
        if digest != st.session_state.get("tj_digest"):
            try:
                st.session_state.tj_journal = load_journal(raw)
                st.session_state.tj_digest = digest
            except (ValueError, pd.errors.ParserError) as exc:
                st.error(str(exc))
    journal = st.session_state.tj_journal

    zone = st.selectbox("Your time zone", ["Africa/Casablanca", "UTC", "America/New_York", "Europe/London"])
    new_tab, close_tab, edge_tab = st.tabs(["New trade", "Close trade", "Edge"])

    with new_tab:
        with st.form("tj_new"):
            entry_time = _when(st, "Entry", zone)
            direction = st.radio("Direction", ["LONG", "SHORT"], horizontal=True)
            entry_price = st.number_input("Entry price", min_value=0.0, format="%.2f")
            stop_price = st.number_input("Initial stop price", min_value=0.0, format="%.2f")
            size = st.number_input("Size (contracts / lots)", min_value=0.0, value=1.0, format="%.2f")
            money_per_point = st.number_input("Money per 1 point for size 1", min_value=0.0, value=1.0, format="%.2f")
            setup = st.text_input("Setup name")
            program_view = st.radio("Before the result: how do you read the program for this trade?",
                                    ["NOT_SURE", "SUPPORTS", "OPPOSES"], horizontal=True)
            notes = st.text_area("Notes")
            if st.form_submit_button("Add trade"):
                vector, _ = load_csv("unified_state_vector_v1.csv")
                decision, _ = load_json("decision_intelligence_v2.json")
                health, _ = load_json("system_health_summary_v1.json")
                snapshot = take_snapshot(entry_time, vector, decision, (health or {}).get("as_of"))
                try:
                    journal = add_trade(journal, entry_time=entry_time, direction=direction,
                                        entry_price=entry_price, stop_price=stop_price, size=size,
                                        money_per_point=money_per_point, setup=setup,
                                        program_view=program_view, notes=notes, snapshot=snapshot)
                    st.session_state.tj_journal = journal
                    st.success(f"Trade added. Program snapshot: {snapshot['snapshot_status']}. Download the CSV.")
                except ValueError as exc:
                    st.error(str(exc))

    with close_tab:
        open_trades = journal[pd.to_numeric(journal["exit_price"], errors="coerce").isna()]
        if open_trades.empty:
            st.info("No open trades.")
        else:
            labels = {f"#{r.trade_id} {r.direction} @ {float(r.entry_price):.2f}": r.trade_id
                      for r in open_trades.itertuples()}
            with st.form("tj_close"):
                picked = st.selectbox("Open trade", list(labels))
                exit_time = _when(st, "Exit", zone)
                exit_price = st.number_input("Exit price", min_value=0.0, format="%.2f")
                fees = st.number_input("Total fees (money)", min_value=0.0, format="%.2f")
                if st.form_submit_button("Close trade"):
                    try:
                        journal = close_trade(journal, labels[picked], exit_time=exit_time,
                                              exit_price=exit_price, fees=fees)
                        st.session_state.tj_journal = journal
                        st.success("Trade closed. Download the CSV.")
                    except ValueError as exc:
                        st.error(str(exc))

    with edge_tab:
        closed = closed_trades(journal)
        if closed.empty:
            st.info("Close a trade to see results.")
        else:
            overall = summarize(closed["r_multiple"])
            a, b, c, d = st.columns(4)
            a.metric("Closed trades", overall["trades"])
            b.metric("Average R", overall["avg_r"])
            c.metric("Total points", round(float(closed["points"].sum()), 2))
            d.metric("Net money", round(float(closed["net_money"].sum()), 2))
            st.write(f"Your results: **{overall['verdict']}** · win rate {overall['win_rate_pct']}% · "
                     f"total {overall['total_r']} R · profit factor {overall['profit_factor'] or '—'}")
            st.subheader("Does the program add an edge?")
            for title, column, yes, no in [
                ("Your reading", "your_reading", "SUPPORTS", "OPPOSES"),
                ("Technical regime", "technical_alignment", "WITH_PROGRAM", "AGAINST_PROGRAM"),
            ]:
                result = edge_difference(closed, column, yes, no)
                detail = ("" if result["difference_r"] is None else
                          f" · difference {result['difference_r']} R (95%: {result['ci_low']} to {result['ci_high']})")
                st.write(f"{title}: **{result['verdict']}** · with {result['with']}, against {result['against']}{detail}")
            st.caption(f"A verdict needs at least {MIN_TRADES} closed trades on each side. "
                       "Testing several breakdowns raises the chance of a lucky result.")
            for column in ["your_reading", "technical_alignment", "decision_state",
                           "economic_regime", "fed_stance", "setup"]:
                with st.expander("By " + column.replace("_", " ")):
                    st.dataframe(by_group(closed, column), hide_index=True)

    if not journal.empty:
        st.subheader("Journal")
        st.dataframe(journal.iloc[::-1], hide_index=True)
        st.download_button("Download journal CSV", to_csv(journal), "trading_journal.csv", "text/csv")
