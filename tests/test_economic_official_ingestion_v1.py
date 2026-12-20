from datetime import datetime,timezone
import copy
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys

import pandas as pd
import pytest
from economic_official_ingestion_v1 import compare,merge,run,assert_current,validate_batch,EVENTS,QUALITY
from economic_official_sources_v1 import transform_bls,observation,MAPPINGS,bls_context,release_timestamp,MetadataError
from point_in_time import filter_available_as_of
ROOT=Path(__file__).resolve().parents[1]
NOW=datetime(2026,10,2,20,tzinfo=timezone.utc)


def row(indicator='NFP',value=100,period='September 2026',release='2026-10-02'):
    return observation(indicator,period,value,release,'08:30 ET',MAPPINGS[indicator]['url'],retrieved_at=NOW.isoformat())


def base():
    return pd.DataFrame([row(value=10,period='August 2026',release='2026-09-04')])


def quality():return pd.DataFrame(columns=['record_id','indicator','agency','release_date','reference_period','point_in_time_safe','quality_issues','historical_consensus_available'])


def test_new_release_and_same_release():
    b=base();r=row();assert compare(r,b)['status']=='NEW_RELEASE'
    events,q,n=merge(b,quality(),[r]);assert n==1
    assert compare(r,events)['status']=='CURRENT'
    assert_current(events,[compare(r,events)])


def test_revision_preserves_prior_vintage_and_pit():
    b=base();r=row(value=12,period='August 2026')
    assert compare(r,b)['status']=='REVISION'
    events,q,n=merge(b,quality(),[r]);assert events.actual.tolist()==[10,12]
    assert events.iloc[-1].revision==2
    assert events.iloc[-1].available_as_of=='2026-10-02'
    assert filter_available_as_of(events,'2026-09-30').actual.tolist()==[10]
    assert filter_available_as_of(events,'2026-10-02').actual.tolist()==[10,12]


def test_duplicate_run_deterministic():
    e,q,n=merge(base(),quality(),[row()]);bytes1=e.to_csv(index=False)
    e2,q2,n=merge(e,q,[row()]);assert n==0
    assert e2.to_csv(index=False)==bytes1 and q2.to_csv(index=False)==q.to_csv(index=False)


def test_metadata_missing_never_invents_release_date():
    r=row();r.update(release_date=None,vintage_date=None,verification_status='METADATA_UNVERIFIED')
    assert compare(r,base())['status']=='METADATA_UNVERIFIED'
    assert r['release_date'] is None


def test_stale_source_refuses_rollback():
    r=row(period='July 2026',release='2026-08-07')
    assert compare(r,base())['status']=='STALE'


def test_gate_rejects_old_canonical():
    r=row();report=compare(r,base())
    with pytest.raises(RuntimeError,match='canonical gate'):assert_current(base(),[report])


def test_nfp_is_difference_of_sa_thousands_and_not_level():
    d=[dict(year='2026',period='M07',value='150000'),dict(year='2026',period='M08',value='150100'),dict(year='2026',period='M09',value='150129'),dict(year='2026',period='M13',value='150110')]
    out=transform_bls(d,'difference_thousands')
    assert [v for _,v,_ in out]==[100000,29000]


def test_monthly_percent_and_gap_no_silent_nonadjacent_change():
    d=[dict(year='2026',period='M07',value='100'),dict(year='2026',period='M09',value='110')]
    with pytest.raises(ValueError):transform_bls(d,'percent')
    d.insert(1,dict(year='2026',period='M08',value='100.35'))
    assert transform_bls(d,'percent')[0][1]==0.4


def test_bls_feed_uses_archive_release_not_api_month_or_updated():
    xml='''<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Payroll employment rises in September</title><link href="https://www.bls.gov/news.release/archives/empsit_10022026.htm"/><published>2026-10-02T07:51:00-04:00</published><updated>2026-10-03T10:00:00Z</updated></entry></feed>'''
    ref,release,time,url=bls_context(xml,'empsit')
    assert ref=='September 2026' and release=='2026-10-02' and time is None
    with pytest.raises(MetadataError):bls_context(xml.replace('<published>','<other>').replace('</published>','</other>'),'empsit')


def test_embargo_date_distinct_from_reference_month():
    date,time=release_timestamp('FOR RELEASE AT 8:30 AM EDT, WEDNESDAY, SEPTEMBER 16, 2026 ADVANCE MONTHLY SALES AUGUST 2026')
    assert date=='2026-09-16'
    with pytest.raises(MetadataError):release_timestamp('September 2026 retrieved October 2, 2026')


def test_audit_source_failure_no_public_or_workspace_mutation(tmp_path):
    shutil.copytree(ROOT/'public_data',tmp_path/'public_data')
    before={p.name:p.read_bytes() for p in (tmp_path/'public_data').iterdir() if p.is_file()}
    def failing(c,i):raise OSError('endpoint unavailable')
    out=run(tmp_path,tmp_path/'stage',collector=failing,now=NOW)
    assert {r['status'] for r in out['reports']}=={'SOURCE_ERROR'}
    assert not out['passed'] and not (tmp_path/EVENTS).exists()
    with pytest.raises(RuntimeError):run(tmp_path,tmp_path/'stage',mode='merge',collector=failing,now=NOW)
    assert before=={p.name:p.read_bytes() for p in (tmp_path/'public_data').iterdir() if p.is_file()}


def verified_fixture(c,i):
    # Synthetic test observations only: this collector is never selectable by CLI.
    return [row(i,123 if i=='NFP' else 1.2,period='Q3 2026' if i=='GDP' else 'Week ending September 26, 2026' if i=='INITIAL_JOBLESS_CLAIMS' else 'September 2026')]


def test_all_14_staging_merge_and_downstream_e2e(tmp_path):
    shutil.copytree(ROOT/'public_data',tmp_path/'public_data')
    # Fixture reference/release times must not depend on today's production vintages.
    baseline=[]
    for index,period in enumerate(pd.period_range('2025-01','2026-08',freq='M')):
        release=((period+1).to_timestamp()+pd.Timedelta(days=3)).strftime('%Y-%m-%d')
        for indicator in MAPPINGS:
            if indicator=='GDP':continue
            ref='Week ending '+period.end_time.strftime('%B %d, %Y') if indicator=='INITIAL_JOBLESS_CLAIMS' else period.strftime('%B %Y')
            baseline.append(row(indicator,10+index*index if indicator=='NFP' else 1.0+(index%5)*.1,period=ref,release=release))
    for period in pd.period_range('2024Q4','2026Q2',freq='Q'):
        baseline.append(row('GDP',1.0,period=f'Q{period.quarter} {period.year}',release=(period.end_time+pd.Timedelta(days=25)).strftime('%Y-%m-%d')))
    pd.DataFrame(baseline).to_csv(tmp_path/'public_data'/EVENTS,index=False)
    quality().to_csv(tmp_path/'public_data'/QUALITY,index=False)
    out=run(tmp_path,tmp_path/'stage',mode='merge',collector=verified_fixture,now=NOW)
    assert out['passed'] and len(out['reports'])==14
    original=pd.read_csv(tmp_path/'public_data'/EVENTS)
    assert len(pd.read_csv(tmp_path/EVENTS))>len(original)
    for script in ['economic_surprise_engine_v1.1.py','economic_regime_classifier_v1.5.py']:
        subprocess.run([sys.executable,str(ROOT/script)],cwd=tmp_path,check=True,capture_output=True)
    surprise=pd.read_csv(tmp_path/'economic_surprise_engine_v1.csv')
    for report in out['reports']:
        sub=surprise[(surprise.indicator==report['indicator'])&(surprise.release_date=='2026-10-02')]
        assert (sub.actual==report['official_value']).any()
    regime=pd.read_csv(tmp_path/'economic_regime_events_v1.csv')
    assert regime.release_date.max()=='2026-10-02'
    for name in [EVENTS,QUALITY,'economic_ingestion_status_v1.json','economic_surprise_engine_v1.csv','economic_surprise_summary_v1.csv','economic_regime_events_v1.csv','economic_regime_summary_v1.csv']:
        shutil.copy2(tmp_path/name,tmp_path/'public_data'/name)
    # Exercise the actual Context and Decision scripts in an isolated project.
    import os
    for src in ROOT.glob('*.py'):shutil.copy2(src,tmp_path/src.name)
    for folder in ['evidence_adapters','scripts']:
        shutil.copytree(ROOT/folder,tmp_path/folder,dirs_exist_ok=True)
    for src in (tmp_path/'public_data').iterdir():
        if src.suffix in {'.csv','.json'}:shutil.copy2(src,tmp_path/src.name)
    env=dict(os.environ,MACRO_CONTEXT_AS_OF_DATE=NOW.date().isoformat(),MACRO_CONTEXT_FILE=str(tmp_path/'macro_context_v1.csv'),SENTIMENT_ENGINE_FILE=str(tmp_path/'sentiment_engine_research_v1.csv'),TECHNICAL_INTELLIGENCE_FILE=str(tmp_path/'technical_intelligence_research_v1.csv'))
    for script in ['macro_context_v1.py','research-context-v1.py']:
        subprocess.run([sys.executable,str(tmp_path/script)],cwd=tmp_path,env=env,check=True,capture_output=True)
    macro=pd.read_csv(tmp_path/'macro_context_v1.csv')
    assert str(macro.iloc[-1]['economic_source_date'])[:10]=='2026-10-02'
    for name in ['macro_context_v1.csv','macro_context_v1.json','research_context_v1.csv','research_context_summary_v1.csv','research_context_extremes_v1.csv']:
        shutil.copy2(tmp_path/name,tmp_path/'public_data'/name)
    for script in ['research_evidence_contract_v1.py','research_context_quality_integration_v1.py']:
        subprocess.run([sys.executable,str(tmp_path/script)],cwd=tmp_path,env=env,check=True,capture_output=True)
    subprocess.run([sys.executable,str(ROOT/'tests/decision_engine/decision_engine_v1.py'),'--input',str(tmp_path/'public_data/research_context_summary_v1.csv'),'--output-dir',str(tmp_path/'decision_engine_output')],cwd=tmp_path,check=True,capture_output=True)
    for src in (tmp_path/'decision_engine_output').iterdir():shutil.copy2(src,tmp_path/'public_data'/src.name)
    # Decision Intelligence prerequisites are the project's existing quality,
    # state-vector and analog rebuild sequence.
    for script in ['remaining_layers_quality_v1.py','final_remaining_layers_hardening_v1.py','unified_state_vector_v1.py','historical_analog_engine_v1.py','historical_market_reaction_v1.py','decision_intelligence_v2.py']:
        subprocess.run([sys.executable,str(tmp_path/script)],cwd=tmp_path,env=env,check=True,capture_output=True)
    from scripts.rebuild_publication_manifest import rebuild
    rebuild(tmp_path/'public_data','mock-economic-e2e')
    subprocess.run([sys.executable,str(ROOT/'scripts/verify_publication_integrity.py'),'--public-data',str(tmp_path/'public_data')],check=True,capture_output=True)


def test_failed_indicator_blocks_all_14_merge(tmp_path):
    shutil.copytree(ROOT/'public_data',tmp_path/'public_data')
    def collector(c,i):
        if i=='CORE_CPI':return [dict(row(i),verification_status='METADATA_UNVERIFIED',release_date=None)]
        return verified_fixture(c,i)
    with pytest.raises(RuntimeError,match='CORE_CPI:METADATA_UNVERIFIED'):run(tmp_path,tmp_path/'stage','merge',collector,NOW)
    assert not (tmp_path/EVENTS).exists()


def _ism_canonical(tmp_path,release):
    (tmp_path/'public_data').mkdir()
    pd.DataFrame([row('ISM_MANUFACTURING_PMI',55.5,period='October 2026',release=release)]).to_csv(tmp_path/'public_data'/EVENTS,index=False)
    quality().to_csv(tmp_path/'public_data'/QUALITY,index=False)


def _ism_blocked_collector(c,i):
    import requests
    if i=='ISM_MANUFACTURING_PMI':raise requests.HTTPError('403')
    return verified_fixture(c,i)


def test_ism_source_403_does_not_block_when_no_newer_release_can_exist(tmp_path):
    # Canonical already holds November's ISM release (2026-11-02); today is 2026-11-26.
    _ism_canonical(tmp_path,'2026-11-02')
    out=run(tmp_path,tmp_path/'stage',collector=_ism_blocked_collector,now=datetime(2026,11,26,15,tzinfo=timezone.utc))
    ism=[r for r in out['reports'] if r['indicator']=='ISM_MANUFACTURING_PMI'][0]
    assert ism['status']=='CURRENT' and ism['evidence_basis']=='CANONICAL_MONTHLY_CALENDAR_INVARIANT'
    assert 'Source failure' in ism['reason'] and ism['official_value']==55.5
    assert out['passed']


def test_ism_source_failure_still_blocks_when_a_new_release_may_exist(tmp_path):
    # Canonical latest ISM release is from a previous month: a newer one may exist.
    _ism_canonical(tmp_path,'2026-11-02')
    out=run(tmp_path,tmp_path/'stage',collector=_ism_blocked_collector,now=datetime(2026,12,1,16,tzinfo=timezone.utc))
    ism=[r for r in out['reports'] if r['indicator']=='ISM_MANUFACTURING_PMI'][0]
    assert ism['status']=='SOURCE_ERROR' and not out['passed']


def test_ism_non_monthly_indicators_never_get_the_exemption(tmp_path):
    from economic_official_ingestion_v1 import no_newer_release_possible
    _ism_canonical(tmp_path,'2026-11-02')
    canonical=pd.read_csv(tmp_path/'public_data'/EVENTS)
    now=datetime(2026,11,26,15,tzinfo=timezone.utc)
    assert no_newer_release_possible('GDP',canonical,now) is None
    assert no_newer_release_possible('ISM_MANUFACTURING_PMI',canonical,now) is not None
    assert no_newer_release_possible('ISM_MANUFACTURING_PMI',canonical,datetime(2026,10,20,tzinfo=timezone.utc)) is None  # release in the future


def test_ism_failure_message_keeps_primary_and_distributor_causes():
    import requests
    from economic_official_sources_v1 import collect
    class Boom:
        def get(self,url,**k):
            raise requests.ConnectionError('network down '+url.split('/')[2])
    with pytest.raises(RuntimeError,match='ISM direct source failed.*ISM distributor failed'):
        collect(Boom(),'ISM_MANUFACTURING_PMI')


def test_workflow_order_and_audit_readonly():
    text=(ROOT/'.github/workflows/economic_intelligence_full_pipeline_v2.3_refresh.yml').read_text()
    assert text.index('--mode merge')<text.index('python economic_surprise_engine_v1.1.py')<text.index('python economic_regime_classifier_v1.5.py')<text.index('--mode gate')
    assert '2026-09-04' not in text
    audit=(ROOT/'.github/workflows/official-economic-ingestion-audit.yml').read_text()
    assert '--mode audit' in audit and '--mode merge' not in audit and 'contents: read' in audit


def test_source_snapshot_revision_does_not_replace_latest_period():
    from economic_official_ingestion_v1 import latest
    e,q,n=merge(base(),quality(),[dict(row(value=12,period='August 2026'),latest_official_period='September 2026'),dict(row(),latest_official_period='September 2026')])
    assert latest(e,'NFP').reference_period=='September 2026'
    revised=e[e.reference_period=='August 2026'].iloc[-1]
    assert revised.source_snapshot_history


def test_economic_due_even_after_file_rebuild(monkeypatch):
    import autonomy_due_detector_v1 as dd
    monkeypatch.setattr(dd,'_git_last_change',lambda *a,**k: NOW)
    registry=dd.load_registry()
    # A stale registry cadence must not turn freshly rebuilt files into source proof.
    next(node for node in registry['nodes'] if node['id']=='economic')['frequency']='daily'
    out=dd.detect_due(registry,NOW,ROOT)
    assert 'economic' in out['due_roots']


class Response:
    def __init__(self,text='',payload=None):self.text=text;self.content=(json.dumps(payload).encode() if payload is not None else text.encode());self.payload=payload
    def json(self):return self.payload

class FakeClient:
    def __init__(self,fn):self.fn=fn
    def get(self,url,**kwargs):return self.fn(url,kwargs)


def test_bls_unavailable_historical_value_and_latest_metadata(monkeypatch):
    from economic_official_sources_v1 import collect_bls
    data=[dict(year='2026',period='M09',value='4.2'),dict(year='2026',period='M08',value='4.1'),dict(year='2025',period='M10',value='-')]
    xml='''<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Unemployment changes little in September</title><link href="https://www.bls.gov/news.release/archives/empsit_10022026.htm"/><published>2026-10-02T08:30:00-04:00</published></entry></feed>'''
    c=FakeClient(lambda u,k:Response(text=xml) if 'feed/' in u else Response(payload={'status':'REQUEST_SUCCEEDED','Results':{'series':[{'seriesID':'LNS14000000','data':data}]}}))
    rows=collect_bls(c,'UNEMPLOYMENT_RATE');assert rows[-1]['actual']==4.2 and rows[-1]['release_date']=='2026-10-02'
    data[0]['value']='-'
    with pytest.raises(MetadataError,match='Latest BLS'):collect_bls(c,'UNEMPLOYMENT_RATE')


def test_bls_api_value_without_metadata_is_unverified():
    from economic_official_sources_v1 import collect_bls
    c=FakeClient(lambda u,k:Response(text='<feed/>') if 'feed/' in u else Response(payload={'status':'REQUEST_SUCCEEDED','Results':{'series':[{'seriesID':'CES0000000001','data':[dict(year='2026',period='M08',value='100'),dict(year='2026',period='M09',value='101')]}]}}))
    r=collect_bls(c,'NFP')[-1]
    assert r['actual']==1000 and r['verification_status']=='METADATA_UNVERIFIED' and r['release_date'] is None


@pytest.mark.parametrize('indicator,expected',[('PCE_PRICE_INDEX',0.3),('CORE_PCE',0.2),('GDP',2.5)])
def test_bea_discovery_and_release_parsing(indicator,expected):
    from economic_official_sources_v1 import collect_bea
    index='<a href="/news/2026/pce">Personal Income and Outlays, August 2026</a><a href="/news/2026/gdp">GDP (Third Estimate), 2nd Quarter 2026</a>'
    embargo='EMBARGOED UNTIL RELEASE AT 8:30 a.m. EDT, Wednesday, September 30, 2026 '
    pce=embargo+'Personal Income and Outlays, August 2026 From the preceding month, the PCE price index for August increased 0.3 percent. Excluding food and energy, the PCE price index increased 0.2 percent.'
    gdp=embargo+'Real gross domestic product (GDP) increased at an annual rate of 2.5 percent in the second quarter of 2026.'
    c=FakeClient(lambda u,k:Response(text=index if u.endswith('current-releases') else gdp if u.endswith('gdp') else pce))
    r=collect_bea(c,indicator)[0];assert r['actual']==expected and r['release_date']=='2026-09-30'


@pytest.mark.parametrize('sentence,value,period',[
    ('Real gross domestic product (GDP) increased at an annual rate of 2.5 percent in the second quarter of 2026.',2.5,'Q2 2026'),
    ('Real gross domestic product (GDP) increased at an annual rate of 3.0 percent in the third quarter of 2026 (table 1), according to the "second" estimate released by the Bureau of Economic Analysis.',3.0,'Q3 2026'),
    ('Real gross domestic product (GDP) decreased at an annual rate of 0.5 percent in the first quarter of 2026 (table 1).',-0.5,'Q1 2026'),
    ('Real GDP increased at an annual rate of 1.8% in the 3rd quarter 2026.',1.8,'Q3 2026'),
    ('Real gross domestic product (GDP) increased 4.3 percent at an annual rate in the fourth quarter of 2025.',4.3,'Q4 2025'),
])
def test_bea_gdp_headline_wording_variants(sentence,value,period):
    from economic_official_sources_v1 import parse_gdp_headline
    assert parse_gdp_headline('EMBARGOED '+sentence+' In the prior quarter real GDP increased 9.9 percent.')==(value,period)


@pytest.mark.parametrize('html',[
    # link/bold split the phrase into separate text nodes
    '<p><strong>Real gross domestic product</strong> (<a href="/g">GDP</a>) <a href="https://apps.bea.gov/iTable/?x">increased at an annual rate of 4.3 percent</a> in the third quarter of 2026 (July, August, and September), according to the second estimate released today.</p>',
    # non-breaking spaces and a parenthetical quarterly rate with a footnote marker
    '<p>Real&nbsp;GDP increased at an annual rate of 4.3&nbsp;percent (1.1 percent at a quarterly rate<sup>1</sup>) in the third&nbsp;quarter of 2026, reflecting investment.</p>',
    '<div><b>Real gross domestic product</b><b>(GDP)</b> increased at an annual rate of 4.3 percent<sup>1</sup> in the third quarter of 2026.</div>',
    '<p>Real gross domestic product (GDP) increased at an annual rate of <span>4.3</span> <span>percent</span> in the third quarter of 2026 (July, August, and September).</p>',
])
def test_bea_gdp_headline_survives_html_extraction_artefacts(html):
    from economic_official_sources_v1 import collect_bea
    page='<p>EMBARGOED UNTIL RELEASE AT 8:30 a.m. EST, Wednesday, November 25, 2026</p><h1>GDP (Second Estimate) and Corporate Profits, 3rd Quarter 2026</h1>'+html+'<p>In the second quarter, real GDP increased 2.2 percent.</p>'
    index='<a href="/news/2026/gdp-second">GDP (Second Estimate) and Corporate Profits, 3rd Quarter 2026</a>'
    c=FakeClient(lambda u,k:Response(text=index if u.endswith('current-releases') else page))
    r=collect_bea(c,'GDP')[0]
    assert (r['actual'],r['reference_period'],r['release_date'])==(4.3,'Q3 2026','2026-11-25')


def test_bea_gdp_parse_failure_reports_page_excerpt():
    from economic_official_sources_v1 import collect_bea, MetadataError
    page='EMBARGOED UNTIL RELEASE AT 8:30 a.m. EST, Wednesday, November 25, 2026 Real GDP was revised, details to follow.'
    index='<a href="/news/2026/gdp-second">GDP (Second Estimate) and Corporate Profits, 3rd Quarter 2026</a>'
    c=FakeClient(lambda u,k:Response(text=index if u.endswith('current-releases') else page))
    with pytest.raises(MetadataError,match='excerpt: Real GDP was revised'):collect_bea(c,'GDP')


def test_bea_gdp_headline_never_guesses():
    from economic_official_sources_v1 import parse_gdp_headline
    assert parse_gdp_headline('Corporate profits increased 2.0 percent in the third quarter of 2026.') is None


def test_bea_discovery_tolerates_headline_rewording_but_not_subnational():
    from economic_official_sources_v1 import collect_bea
    index=('<a href="/news/2026/state">GDP by State, 2nd Quarter 2026</a>'
           '<a href="/news/2026/gdp">GDP, 3rd Quarter 2026 (Second Estimate)</a>')
    embargo='EMBARGOED UNTIL RELEASE AT 8:30 a.m. EST, Wednesday, November 25, 2026 '
    gdp=embargo+'Real gross domestic product (GDP) increased at an annual rate of 3.0 percent in the third quarter of 2026 (table 1), according to the "second" estimate.'
    c=FakeClient(lambda u,k:Response(text=index if u.endswith('current-releases') else gdp if u.endswith('gdp') else 'WRONG PAGE'))
    r=collect_bea(c,'GDP')[0]
    assert r['actual']==3.0 and r['reference_period']=='Q3 2026' and r['release_date']=='2026-11-25'


def test_bea_gdp_found_in_archive_when_dropped_from_current_releases():
    # Real 2026-11-25 shape: current-releases lists Personal Income and Outlays and
    # other products but no national GDP headline any more.
    from economic_official_sources_v1 import collect_bea
    current=('<a href="/news/2026/personal-income-and-outlays-october-2026">Personal Income and Outlays, October 2026</a>'
             '<a href="/news/2026/gross-domestic-product-county-and-personal-income-county-2024">Gross Domestic Product by County and Personal Income by County, 2024</a>')
    archive=('<a href="/news/2026/gross-domestic-product-county-and-personal-income-county-2024">Gross Domestic Product by County and Personal Income by County, 2024</a>'
             '<a href="/news/2026/gdp-advance-estimate-3rd-quarter-2026">GDP (Advance Estimate), 3rd Quarter 2026</a>')
    gdp=('EMBARGOED UNTIL RELEASE AT 8:30 a.m. EDT, Thursday, October 29, 2026 '
         'Real gross domestic product (GDP) increased at an annual rate of 3.4 percent in the third quarter of 2026 (table 1), according to the "advance" estimate.')
    seen=[]
    def route(u,k):
        seen.append(u)
        if u.endswith('current-releases'):return Response(text=current)
        if '/news/archive' in u:return Response(text=archive)
        if u.endswith('gdp-advance-estimate-3rd-quarter-2026'):return Response(text=gdp)
        return Response(text='WRONG PAGE')
    r=collect_bea(FakeClient(route),'GDP')[0]
    assert (r['actual'],r['reference_period'],r['release_date'])==(3.4,'Q3 2026','2026-10-29')
    assert any('/news/archive' in u for u in seen)


SECOND_URL='/news/2026/gdp-second-estimate-and-corporate-profits-3rd-quarter-2026'
SECOND_PAGE=('EMBARGOED UNTIL RELEASE AT 8:30 a.m. EST, Wednesday, November 25, 2026 BEA 26–50 '
             'GDP (Second Estimate) and Corporate Profits, 3rd Quarter 2026 '
             'Real gross domestic product (GDP) increased at an annual rate of 4.3 percent in the third quarter of 2026 (July, August, and September), '
             'according to the second estimate released today by the U.S. Bureau of Economic Analysis (BEA). In the second quarter, real GDP increased 2.2 percent.')
STALE_CURRENT=('<a href="/news/2026/personal-income-and-outlays-october-2026">Personal Income and Outlays, October 2026</a>'
               '<a href="https://apps.bea.gov/rss/rss.xml">News Release Feed (RSS)</a>')


def test_bea_gdp_second_estimate_found_via_rss_when_listing_is_stale():
    from economic_official_sources_v1 import collect_bea
    rss=('<rss><channel><item><title>Personal Income and Outlays, October 2026</title><link>https://www.bea.gov/news/2026/personal-income-and-outlays-october-2026</link></item>'
         '<item><title>GDP (Second Estimate) and Corporate Profits, 3rd Quarter 2026</title><link>https://www.bea.gov'+SECOND_URL+'</link></item></channel></rss>')
    def route(u,k):
        if u.endswith('current-releases'):return Response(text=STALE_CURRENT)
        if u.endswith('rss.xml'):return Response(text=rss)
        if u.endswith(SECOND_URL):return Response(text=SECOND_PAGE)
        return Response(text='WRONG PAGE')
    r=collect_bea(FakeClient(route),'GDP')[0]
    assert (r['actual'],r['reference_period'],r['release_date'])==(4.3,'Q3 2026','2026-11-25')


def test_bea_gdp_second_estimate_found_by_release_url_when_feed_and_archive_fail():
    import requests
    from economic_official_sources_v1 import discover_bea
    def route(u,k):
        if u.endswith('current-releases'):return Response(text=STALE_CURRENT)
        if u.endswith(SECOND_URL):return Response(text=SECOND_PAGE)
        raise requests.HTTPError('404')
    assert discover_bea(FakeClient(route),'gdp',now='2026-11-26').endswith(SECOND_URL)


def test_bea_gdp_slug_candidates_prefer_newest_estimate():
    from economic_official_sources_v1 import gdp_slug_candidates
    c=gdp_slug_candidates('2026-11-26')
    assert c[0].endswith('gdp-second-estimate-and-corporate-profits-3rd-quarter-2026')
    assert c[1].endswith('gdp-advance-estimate-3rd-quarter-2026') and 'gdp-second-estimate-and-corporate-profits-2nd-quarter-2026' in c[2]
    assert gdp_slug_candidates('2027-01-15')[0].endswith('4th-quarter-2026')


def test_bea_gdp_missing_everywhere_stays_unverified():
    from economic_official_sources_v1 import collect_bea, MetadataError
    page='<a href="/news/2026/personal-income-and-outlays-october-2026">Personal Income and Outlays, October 2026</a>'
    import requests
    def route(u,k):
        if u.endswith('current-releases'):return Response(text=page)
        raise requests.HTTPError('404')
    with pytest.raises(MetadataError,match='not found'):
        collect_bea(FakeClient(route),'GDP')


def test_blocked_validation_names_the_cause():
    from economic_official_ingestion_v1 import validate_batch, MAPPINGS
    reports=[dict(indicator=i,status='CURRENT',reason='') for i in MAPPINGS]
    for r in reports:
        if r['indicator']=='GDP':r.update(status='METADATA_UNVERIFIED',reason='Real GDP SA annual rate/reference quarter not identified')
    with pytest.raises(RuntimeError,match='GDP:METADATA_UNVERIFIED.*not identified'):
        validate_batch([],reports)


def test_claims_seasonally_adjusted_and_revision(monkeypatch):
    import economic_official_sources_v1 as sources
    from types import SimpleNamespace
    text="EMBARGOED UNTIL 8:30 A.M. (Eastern) Thursday, October 1, 2026 In the week ending September 26, the advance figure for seasonally adjusted initial claims was 197,000. The previous week's level was revised up by 1,000 from 197,000 to 198,000."
    monkeypatch.setattr(sources,'PdfReader',lambda _:SimpleNamespace(pages=[SimpleNamespace(extract_text=lambda:text)]))
    r=sources.collect_claims(FakeClient(lambda u,k:Response()))
    assert r[-1]['actual']==197000 and r[-1]['previous']==198000
    assert r[0]['reference_period']=='Week ending September 19, 2026' and r[0]['actual']==198000


def test_census_revision_uses_new_vintage_and_api_sa_selector(monkeypatch):
    import economic_official_sources_v1 as sources
    from types import SimpleNamespace
    monkeypatch.setenv('CENSUS_API_KEY','TEST_ONLY_NOT_A_SECRET')
    text='FOR RELEASE AT 8:30 AM EDT, WEDNESDAY, SEPTEMBER 16, 2026 ADVANCE MONTHLY SALES FOR RETAIL AND FOOD SERVICES, AUGUST 2026 Revised not adjusted estimates and corresponding adjusted estimates were released on September 28, 2026 at 10:00 a.m. EDT.'
    monkeypatch.setattr(sources,'PdfReader',lambda _:SimpleNamespace(pages=[SimpleNamespace(extract_text=lambda:text)]))
    def response(u,k):
        if u.endswith('.pdf'):return Response()
        if u.endswith('/marts.json'):return Response(payload={'dataset':[{'c_dataset':['timeseries','eits','marts'],'title':'Advance Monthly Sales for Retail and Food Services'}]})
        assert k['params']['category_code']=='44X72' and k['params']['seasonally_adj']=='yes'
        return Response(payload=[['cell_value','time','category_code','data_type_code','seasonally_adj'],['100','2026-07','44X72','SM','yes'],['102','2026-08','44X72','SM','yes']])
    r=sources.collect_retail(FakeClient(response))[0]
    assert r['actual']==2 and r['release_date']=='2026-09-28' and r['publication_status']=='REVISED'


def test_ism_dynamic_link_and_explicit_calendar(monkeypatch):
    import economic_official_sources_v1 as sources
    today=pd.Timestamp.now(tz='America/New_York');released=(today.tz_localize(None).normalize()-pd.Timedelta(days=1))
    reference=(pd.Period(released,freq='M')-1).strftime('%B %Y')
    index='<a href="/supply-management-news-and-reports/reports/ism-pmi-reports/services/current/">View Report</a>'
    report=reference+' ISM® Services PMI® Report The Services PMI® registered 55.4 percent'
    cal=f'<table><tr><td>{released.strftime("%B %Y")}</td><td>{released.day}</td><td>{released.day}</td></tr></table>'
    c=FakeClient(lambda u,k:Response(text=cal if 'rob-report-calendar' in u else report if '/services/current/' in u else index))
    r=sources.collect_ism(c,'ISM_SERVICES_PMI')[0]
    assert r['actual']==55.4 and r['release_date']==released.strftime('%Y-%m-%d')


def test_secret_not_in_error_audit(tmp_path):
    import requests
    shutil.copytree(ROOT/'public_data',tmp_path/'public_data')
    def bad(c,i):raise requests.HTTPError('bad URL ?key=PRIVATE_TEST_VALUE')
    run(tmp_path,tmp_path/'stage',collector=bad,now=NOW)
    assert 'PRIVATE_TEST_VALUE' not in (tmp_path/'stage/audit.json').read_text()


def test_revision_reversion_is_recorded_and_duplicate_safe():
    b=base();first=row(value=12,period='August 2026')
    e,q,n=merge(b,quality(),[first])
    restored=row(value=10,period='August 2026')
    e,q,n=merge(e,q,[restored]);assert n==1 and e.actual.tolist()==[10,12,10]
    e2,q2,n=merge(e,q,[restored]);assert n==0 and e2.to_csv(index=False)==e.to_csv(index=False)


def test_prior_period_revisions_are_not_independent_zscore_samples():
    import importlib.util
    spec=importlib.util.spec_from_file_location('official_surprise_test',ROOT/'economic_surprise_engine_v1.1.py')
    mod=importlib.util.module_from_spec(spec);sys.modules[spec.name]=mod;spec.loader.exec_module(mod)
    base=pd.DataFrame({'indicator':['CPI']*5,'release_date':pd.date_range('2026-01-01',periods=5,freq='MS'),'directional_release_shock':[1,2,3,4,5]})
    z,_=mod.calculate_prior_zscore(base)
    revision=pd.DataFrame({'indicator':['CPI'],'release_date':[pd.Timestamp('2026-04-20')],'directional_release_shock':[9999],'source_snapshot_history':[True]})
    combined=pd.concat([base,revision],ignore_index=True).sort_values('release_date')
    z2,_=mod.calculate_prior_zscore(combined)
    assert z2.loc[4]==z.loc[4] and pd.isna(z2.loc[5])


def test_delayed_revision_cannot_enter_earlier_zscore_baseline():
    spec=importlib.util.spec_from_file_location('official_surprise_availability_test',ROOT/'economic_surprise_engine_v1.1.py')
    mod=importlib.util.module_from_spec(spec);sys.modules[spec.name]=mod;spec.loader.exec_module(mod)
    base=pd.DataFrame({'indicator':['CPI']*5,'release_date':pd.date_range('2026-01-01',periods=5,freq='MS'),'directional_release_shock':[1,2,3,4,5]})
    z,_=mod.calculate_prior_zscore(base)
    delayed=pd.DataFrame({'indicator':['CPI'],'release_date':['2026-02-15'],'available_as_of':['2026-06-01'],'directional_release_shock':[9999]})
    combined=pd.concat([base,delayed],ignore_index=True)
    z2,_=mod.calculate_prior_zscore(combined)
    assert z2.loc[4]==z.loc[4]


CLAIMS_TEXT="EMBARGOED UNTIL 8:30 A.M. (Eastern) Thursday, December 17, 2026 In the week ending December 12, the advance figure for seasonally adjusted initial claims was 206,000. The previous week's level was revised up by 1,000 from 192,000 to 193,000."


@pytest.mark.parametrize('now,expected',[
    ('2026-12-20T10:47:00Z','2026-12-17'),      # Sunday after the Dec 17 release
    ('2026-12-17T12:20:00Z','2026-12-10'),      # Thursday 07:20 ET, not yet released
    ('2026-12-17T13:31:00Z','2026-12-17'),
    ('2026-11-25T14:00:00Z','2026-11-25'),      # Thanksgiving week: shifted to Wednesday
    ('2026-11-26T15:00:00Z','2026-11-25'),
    ('2026-12-03T06:00:00-05:00','2026-11-25'),
    ('2025-12-25T15:00:00Z','2025-12-24'),      # Christmas Thursday: shifted to Wednesday
    ('2026-12-24T14:00:00Z','2026-12-24'),      # Dec 25, 2026 is a Friday: Thursday stays
])
def test_claims_expected_release_is_holiday_adjusted(now,expected):
    from economic_official_sources_v1 import claims_expected_release
    assert claims_expected_release(pd.Timestamp(now)).strftime('%Y-%m-%d')==expected


def _blocked_claims_client(expected_pdf_status='ok'):
    import requests
    def route(url,kw):
        if url=='https://oui.doleta.gov/press/2026/121726.pdf':
            if expected_pdf_status!='ok':raise requests.HTTPError('403')
            return Response()
        raise requests.HTTPError('403')   # data.pdf, claims_arch.asp, archive.asp all blocked
    return FakeClient(route)


def test_claims_falls_back_to_the_expected_official_pdf_when_dol_pages_return_403(monkeypatch):
    import economic_official_sources_v1 as sources
    from types import SimpleNamespace
    monkeypatch.setattr(sources,'PdfReader',lambda _:SimpleNamespace(pages=[SimpleNamespace(extract_text=lambda:CLAIMS_TEXT)]))
    monkeypatch.setattr(sources,'claims_expected_release',lambda now:pd.Timestamp('2026-12-17',tz='America/New_York'))
    rows=sources.collect_claims(_blocked_claims_client())
    assert rows[-1]['actual']==206000 and rows[-1]['release_date']=='2026-12-17'
    assert rows[-1]['reference_period']=='Week ending December 12, 2026' and rows[-1]['source_url'].endswith('/press/2026/121726.pdf')
    assert rows[0]['actual']==193000 and 'schedule index unavailable' in rows[-1]['source_alternate_reason']


def test_claims_fallback_rejects_a_pdf_whose_own_release_date_differs(monkeypatch):
    import economic_official_sources_v1 as sources
    from types import SimpleNamespace
    older=CLAIMS_TEXT.replace('December 17','December 10')
    monkeypatch.setattr(sources,'PdfReader',lambda _:SimpleNamespace(pages=[SimpleNamespace(extract_text=lambda:older)]))
    monkeypatch.setattr(sources,'claims_expected_release',lambda now:pd.Timestamp('2026-12-17',tz='America/New_York'))
    with pytest.raises(sources.MetadataError,match='release dates disagree'):
        sources.collect_claims(_blocked_claims_client())


def test_claims_all_sources_blocked_reports_every_cause(monkeypatch):
    import economic_official_sources_v1 as sources
    monkeypatch.setattr(sources,'claims_expected_release',lambda now:pd.Timestamp('2026-12-17',tz='America/New_York'))
    with pytest.raises(RuntimeError,match='primary.*schedule index.*expected release PDF .*121726.pdf'):
        sources.collect_claims(_blocked_claims_client('blocked'))


def test_claims_source_failure_does_not_block_when_canonical_has_the_latest_release(tmp_path):
    from economic_official_ingestion_v1 import no_newer_release_possible
    canonical=pd.DataFrame([row('INITIAL_JOBLESS_CLAIMS',206000,period='Week ending December 12, 2026',release='2026-12-17')])
    now=datetime(2026,12,20,10,47,tzinfo=timezone.utc)
    ok=no_newer_release_possible('INITIAL_JOBLESS_CLAIMS',canonical,now)
    assert ok['status']=='CURRENT' and ok['evidence_basis']=='CANONICAL_WEEKLY_CALENDAR_INVARIANT' and ok['official_value']==206000
    # canonical is one week behind (Dec 10 only): a newer release exists, so the failure must still block
    behind=pd.DataFrame([row('INITIAL_JOBLESS_CLAIMS',193000,period='Week ending December 05, 2026',release='2026-12-10')])
    assert no_newer_release_possible('INITIAL_JOBLESS_CLAIMS',behind,now) is None
    # before Thursday 08:30 ET the Dec 17 release is the latest that can exist
    assert no_newer_release_possible('INITIAL_JOBLESS_CLAIMS',behind,datetime(2026,12,17,12,0,tzinfo=timezone.utc)) is not None


def test_claims_schedule_recognizes_previous_week_thanksgiving_shift_before_current_release():
    from economic_official_sources_v1 import claims_scheduled_release
    # Dec 3, 2026 at 02:29 ET: this week's Thursday release is not due yet;
    # the latest scheduled release was shifted from Thu Nov 26 to Wed Nov 25.
    now = pd.Timestamp('2026-12-03T02:29:00-05:00')
    scheduled = claims_scheduled_release(now, ['November 25, 2026'])
    assert scheduled.strftime('%Y-%m-%d') == '2026-11-25'


def test_claims_schedule_keeps_regular_thursday_when_no_matching_exception():
    from economic_official_sources_v1 import claims_scheduled_release
    now = pd.Timestamp('2026-12-03T10:00:00-05:00')
    scheduled = claims_scheduled_release(now, ['November 25, 2026'])
    assert scheduled.strftime('%Y-%m-%d') == '2026-12-03'


def test_fred_alternate_accepts_verified_past_release_without_future_calendar_for_nfp():
    """A future schedule entry is not required when ALFRED and BLS agree."""
    from economic_bls_fred_metadata_v1 import corroborate

    release_date = '2026-12-04'
    today = '2026-12-07'
    bls_records = [
        {'year': '2026', 'period': 'M11', 'value': '159209'},
        {'year': '2026', 'period': 'M10', 'value': '159215'},
    ]

    def route(url, kwargs):
        if url.endswith('/series'):
            return Response(payload={'seriess': [{
                'id': 'PAYEMS', 'title': 'All Employees, Total Nonfarm',
                'units': 'Thousands of Persons', 'frequency': 'Monthly',
                'seasonal_adjustment': 'Seasonally Adjusted',
                'notes': 'BLS series CES0000000001',
                'last_updated': '2026-12-04T08:31:00-05:00',
                'observation_end': '2026-11-01',
            }]})
        if url.endswith('/series/release'):
            return Response(payload={'releases': [{
                'id': 10, 'name': 'Employment Situation',
                'link': 'https://www.bls.gov/news.release/empsit.htm',
            }]})
        if url.endswith('/release/sources'):
            return Response(payload={'sources': [{
                'name': 'U.S. Bureau of Labor Statistics',
                'link': 'https://www.bls.gov/',
            }]})
        if url.endswith('/release/dates'):
            # Deliberately no future date: the schedule horizon is incomplete.
            return Response(payload={'release_dates': [
                {'release_id': 10, 'date': release_date},
                {'release_id': 10, 'date': '2026-11-06'},
            ]})
        if url.endswith('/series/vintagedates'):
            return Response(payload={'vintage_dates': [release_date]})
        if url.endswith('/series/observations'):
            return Response(payload={'count': 2, 'observations': [
                {'date': '2026-11-01', 'value': '159209'},
                {'date': '2026-10-01', 'value': '159215'},
            ]})
        raise AssertionError(f'Unexpected FRED endpoint: {url}')

    class FREDClient:
        def get(self, url, **kwargs):
            return route(url, kwargs)

    import os
    old = os.environ.get('FRED_API_KEY')
    os.environ['FRED_API_KEY'] = 'test-key'
    try:
        period, rd, rt, url, extra = corroborate(
            FREDClient(), 'NFP', bls_records, 'BLS metadata endpoints returned 403',
            now=pd.Timestamp(today + 'T17:00:00Z'),
        )
    finally:
        if old is None:
            os.environ.pop('FRED_API_KEY', None)
        else:
            os.environ['FRED_API_KEY'] = old

    assert period == 'November 2026'
    assert rd == release_date
    assert extra['metadata_provider'] == 'FRED_ALFRED'
    assert extra['fred_vintage_date'] == release_date


def test_fred_alternate_still_rejects_release_date_without_matching_alfred_vintage(monkeypatch):
    from economic_bls_fred_metadata_v1 import corroborate
    import economic_bls_fred_metadata_v1 as fred_meta

    # Keep this regression focused on the new invariant: ALFRED must independently
    # match the latest past release date even when no future schedule is available.
    class MismatchClient:
        def get(self, url, **kwargs):
            if url.endswith('/series'):
                return Response(payload={'seriess': [{'id': 'UNRATE', 'title': 'Unemployment Rate',
                    'units': 'Percent', 'frequency': 'Monthly', 'seasonal_adjustment': 'Seasonally Adjusted',
                    'last_updated': '2026-12-04T08:31:00-05:00', 'observation_end': '2026-11-01',
                    'notes': 'BLS series LNS14000000'}]})
            if url.endswith('/series/release'):
                return Response(payload={'releases': [{'id': 11, 'name': 'Employment Situation',
                    'link': 'https://www.bls.gov/news.release/empsit.htm'}]})
            if url.endswith('/release/sources'):
                return Response(payload={'sources': [{'name': 'U.S. Bureau of Labor Statistics', 'link': 'https://www.bls.gov/'}]})
            if url.endswith('/release/dates'):
                return Response(payload={'release_dates': [{'release_id': 11, 'date': '2026-12-04'}]})
            if url.endswith('/series/vintagedates'):
                return Response(payload={'vintage_dates': ['2026-11-06']})
            raise AssertionError(url)

    import os
    old = os.environ.get('FRED_API_KEY')
    os.environ['FRED_API_KEY'] = 'test-key'
    try:
        with pytest.raises(MetadataError, match='latest vintage differs'):
            corroborate(MismatchClient(), 'UNEMPLOYMENT_RATE',
                [{'year': '2026', 'period': 'M11', 'value': '4.0'}], 'BLS 403',
                now=pd.Timestamp('2026-12-07T17:00:00Z'))
    finally:
        if old is None:
            os.environ.pop('FRED_API_KEY', None)
        else:
            os.environ['FRED_API_KEY'] = old


def test_claims_fred_alfred_alternate_verifies_eta_release_when_all_dol_endpoints_are_blocked(monkeypatch):
    import economic_official_sources_v1 as sources
    import requests
    today=pd.Timestamp.now(tz='America/New_York').normalize()
    thursday=today-pd.Timedelta(days=(today.weekday()-3)%7)
    release=thursday.strftime('%Y-%m-%d')
    week=(thursday-pd.Timedelta(days=5)).strftime('%Y-%m-%d')
    updated=pd.Timestamp.now(tz='America/New_York').isoformat()
    monkeypatch.setenv('FRED_API_KEY','test-key')
    monkeypatch.setattr(sources,'claims_expected_release',lambda now:thursday)
    def route(url,kwargs):
        if url.endswith('/fred/series'):
            return Response(payload={'seriess':[{'id':'ICSA','title':'Initial Claims','frequency':'Weekly',
                'seasonal_adjustment':'Seasonally Adjusted','units':'Number',
                'notes':'Source: U.S. Employment and Training Administration','last_updated':updated}]})
        if url.endswith('/fred/series/release'):
            return Response(payload={'releases':[{'id':999,'name':'Unemployment Insurance Weekly Claims',
                'link':'https://oui.doleta.gov/unemploy/claims.asp'}]})
        if url.endswith('/fred/release/sources'):
            return Response(payload={'sources':[{'name':'U.S. Employment and Training Administration',
                'link':'https://oui.doleta.gov/'}]})
        if url.endswith('/fred/release/dates'):
            return Response(payload={'release_dates':[{'release_id':999,'date':release}]})
        if url.endswith('/fred/series/vintagedates'):
            return Response(payload={'vintage_dates':[release]})
        if url.endswith('/fred/series/observations'):
            return Response(payload={'count':1,'observations':[{'date':week,'value':'206000'}]})
        raise requests.HTTPError('403')
    class AllBlockedThenFRED(FakeClient):
        def get(self,url,**kwargs):
            if 'api.stlouisfed.org' in url:
                return route(url,kwargs)
            raise requests.HTTPError('403')
    rows=sources.collect_claims(AllBlockedThenFRED(lambda u,k:None))
    assert len(rows)==1
    assert rows[0]['actual']==206000
    assert rows[0]['release_date']==release
    assert rows[0]['reference_period']=='Week ending '+pd.Timestamp(week).strftime('%B %d, %Y')
    assert rows[0]['verification_status']=='VERIFIED'
    assert rows[0]['metadata_provider']=='FRED_ALFRED'
    assert rows[0]['metadata_verification']=='ETA_SOURCE_RELEASE_VINTAGE_PARITY'


def test_claims_fred_alternate_fails_closed_when_alfred_vintage_differs(monkeypatch):
    import economic_official_sources_v1 as sources
    today=pd.Timestamp.now(tz='America/New_York').normalize()
    thursday=today-pd.Timedelta(days=(today.weekday()-3)%7)
    release=thursday.strftime('%Y-%m-%d')
    monkeypatch.setenv('FRED_API_KEY','test-key')
    def route(url,kwargs):
        if url.endswith('/fred/series'):
            return Response(payload={'seriess':[{'id':'ICSA','title':'Initial Claims','frequency':'Weekly',
                'seasonal_adjustment':'Seasonally Adjusted','units':'Number',
                'notes':'Source: U.S. Employment and Training Administration',
                'last_updated':today.isoformat()}]})
        if url.endswith('/fred/series/release'):return Response(payload={'releases':[{'id':999,'name':'Unemployment Insurance Weekly Claims','link':'https://oui.doleta.gov/claims'}]})
        if url.endswith('/fred/release/sources'):return Response(payload={'sources':[{'name':'U.S. Employment and Training Administration','link':'https://oui.doleta.gov/'}]})
        if url.endswith('/fred/release/dates'):return Response(payload={'release_dates':[{'release_id':999,'date':release}]})
        if url.endswith('/fred/series/vintagedates'):return Response(payload={'vintage_dates':['2000-01-01']})
        raise AssertionError(url)
    with pytest.raises(sources.MetadataError,match='latest vintage differs'):
        sources.claims_fred_alternate(FakeClient(route),'DOL 403')
