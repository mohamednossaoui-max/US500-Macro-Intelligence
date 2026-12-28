from pathlib import Path
import pandas as pd
from research_evidence_quality_v1 import apply_quality
import importlib
technical_adapter = importlib.import_module('evidence_adapters.technical')
breadth_adapter = importlib.import_module('evidence_adapters.breadth')

PUBLIC = Path(__file__).resolve().parents[1] / 'public_data'


def _context_date():
    d = pd.read_csv(PUBLIC / 'research_context_summary_v1.csv', low_memory=False)
    return pd.to_datetime(d.iloc[-1]['context_date']).normalize()


def _one(module, rows):
    return [r for r in apply_quality(rows) if r['module'] == module]


def test_technical_uses_research_context_for_freshness_clock():
    rows = _one('TECHNICAL', technical_adapter.build(PUBLIC))
    assert len(rows) == 3
    context_date = _context_date()
    assert {r['as_of_date'] for r in rows} == {context_date.date().isoformat()}
    expected_ages = {
        int((context_date - pd.to_datetime(r['available_at']).normalize()).days)
        for r in rows
    }
    assert {r['age_days'] for r in rows} == expected_ages
    assert {r['freshness_status'] for r in rows} == {'CURRENT'}


def test_technical_stale_data_is_not_decision_eligible(tmp_path):
    src = pd.read_csv(PUBLIC/'technical_intelligence_research_v1.csv')
    latest_available = pd.to_datetime(src['availability_date'], errors='coerce').max()
    assert pd.notna(latest_available)
    # DAILY evidence becomes STALE after 7 calendar days. Keep this scenario
    # stale even when the published Technical dataset is refreshed.
    context_date = (latest_available.normalize() + pd.Timedelta(days=8)).date().isoformat()
    pd.DataFrame([{'context_date': context_date}]).to_csv(
        tmp_path/'research_context_summary_v1.csv', index=False
    )
    src.to_csv(tmp_path/'technical_intelligence_research_v1.csv', index=False)
    rows = _one('TECHNICAL', technical_adapter.build(tmp_path))
    assert len(rows) == 3
    assert {r['age_days'] for r in rows} == {8}
    assert all(r['freshness_status'] == 'STALE' for r in rows)
    assert not any(r['decision_engine_eligible'] for r in rows)
    assert {r['exclusion_reason'] for r in rows} == {'STALE_EVIDENCE'}


def test_technical_warmup_preserves_insufficient_data():
    d = pd.read_csv(PUBLIC/'technical_intelligence_research_v1.csv')
    warm = d[d['SMA200'].isna()]
    assert not warm.empty
    assert set(warm['technical_regime']) == {'INSUFFICIENT_DATA'}


def test_breadth_freshness_is_measured_against_context_date():
    from research_evidence_quality_v1 import classify_freshness
    rows = _one('MARKET_BREADTH', breadth_adapter.build(PUBLIC))
    assert len(rows) == 1
    r = rows[0]
    context_date = _context_date()
    assert r['as_of_date'] == context_date.date().isoformat()
    # Not a frozen snapshot: Breadth was stale at 2026-08-18 and recovers when its
    # membership source updates. Whatever date is published, the age and the status
    # must be exactly what the freshness classifier derives from the context date.
    available = pd.to_datetime(r['available_at']).normalize()
    assert available <= context_date
    expected_age = int((context_date - available).days)
    assert r['age_days'] == expected_age
    status, age, _ = classify_freshness({'available_at': r['available_at'], 'as_of_date': r['as_of_date'],
                                         'expected_frequency': r['expected_frequency']})
    assert (r['freshness_status'], r['age_days']) == (status, age)


def test_breadth_remains_pit_limited_and_excluded():
    r = _one('MARKET_BREADTH', breadth_adapter.build(PUBLIC))[0]
    assert r['pit_status'] == 'PIT_LIMITED'
    # Freshness may legitimately move STALE -> AGING -> CURRENT as the source updates;
    # it must never change the PIT limitation or the exclusion from synthesis.
    assert r['freshness_status'] in {'CURRENT', 'AGING', 'STALE'}
    assert r['decision_engine_eligible'] is False
    assert r['included_in_synthesis'] is False
    assert r['exclusion_reason'] == 'PIT_LIMITED_EVIDENCE'


def test_breadth_reconstruction_is_not_promoted_to_pit_perfect():
    d = pd.read_csv(PUBLIC/'market_breadth_analysis_v1.csv')
    x = d.iloc[-1]
    assert bool(x['point_in_time_reconstructed']) is True
    assert bool(x['cross_validated']) is True
    assert bool(x['pit_perfect']) is False
    assert bool(x['price_pit_perfect']) is False
    assert x['membership_quality'] == 'RESEARCH_GRADE'
