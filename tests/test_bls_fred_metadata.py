"""Release-aware FRED corroboration rejects lag, ambiguous dates and wrong series."""
import copy
import json
from types import SimpleNamespace
import pandas as pd
import pytest
import requests
import economic_official_sources_v1 as s
from economic_bls_fred_metadata_v1 import corroborate, SERIES, BASE
from economic_official_ingestion_v1 import compare
NOW=pd.Timestamp('2024-03-09',tz='America/New_York')


def fixture(indicator):
 sid,title,units=SERIES[indicator];code,group,_,_=s.BLS[indicator]
 records=[dict(year='2024',period='M02',value='110',footnotes=[]),dict(year='2024',period='M01',value='100',footnotes=[])]
 p={
 'series':{'seriess':[dict(id=sid,title=title,units=units,frequency='Monthly',seasonal_adjustment='Seasonally Adjusted',notes='Source code '+code,observation_end='2024-02-01',last_updated='2024-03-08 09:00:00-05:00')]},
 'series/release':{'releases':[dict(id=99,name={'empsit':'Employment Situation','cpi':'Consumer Price Index','ppi':'Producer Price Index'}[group],link='https://www.bls.gov/')]},
 'release/sources':{'sources':[dict(name='U.S. Bureau of Labor Statistics',link='https://www.bls.gov/')]},
 'release/dates':{'release_dates':[dict(release_id=99,date='2024-04-08'),dict(release_id=99,date='2024-03-08')]},
 'series/vintagedates':{'vintage_dates':['2024-03-08']},
 'series/observations':{'count':2,'observations':[dict(date='2024-02-01',value='110'),dict(date='2024-01-01',value='100')]}}
 class Client:
  def get(self,url,**kw):
   assert kw['params']['api_key']=='TEST_ONLY_KEY'
   if url==BASE+'series/observations':
    assert kw['params']['realtime_start']==kw['params']['realtime_end']=='2024-03-08'
    assert kw['params']['units']=='lin'
   return SimpleNamespace(json=lambda:copy.deepcopy(p[url[len(BASE):]]))
 return Client(),records,p


@pytest.mark.parametrize('indicator',list(SERIES))
def test_seven_mappings_and_distinct_dates(indicator,monkeypatch):
 monkeypatch.setenv('FRED_API_KEY','TEST_ONLY_KEY');c,r,_=fixture(indicator)
 period,rd,rt,url,extra=corroborate(c,indicator,r,'BLS HTTP403',now=NOW)
 assert period=='February 2024' and rd=='2024-03-08' and rt is None
 assert extra['metadata_provider']=='FRED_ALFRED' and extra['source_alternate_reason']=='BLS HTTP403'


@pytest.mark.parametrize('case,match',[
 ('nsa','semantics'),('source','not BLS'),('release','provenance'),('lag','latest vintage'),
 ('new_due','latest vintage'),('value','raw values'),('baseline','raw values'),('period','reference periods'),
 ('coverage','coverage'),('duplicate','duplicate'),('truncated','truncated'),('code','source-series'),('updated','published release')])
def test_false_current_rejected(case,match,monkeypatch):
 monkeypatch.setenv('FRED_API_KEY','TEST_ONLY_KEY');c,r,p=fixture('NFP')
 if case=='nsa':p['series']['seriess'][0]['seasonal_adjustment']='Not Seasonally Adjusted'
 if case=='source':p['release/sources']['sources'][0]['name']='Other'
 if case=='release':p['series/release']['releases'][0]['name']='Other'
 if case=='lag':p['series/vintagedates']['vintage_dates']=['2024-02-08']
 if case=='new_due':p['release/dates']['release_dates'].append(dict(release_id=99,date='2024-03-09'))
 if case=='value':p['series/observations']['observations'][0]['value']='111'
 if case=='baseline':p['series/observations']['observations'][1]['value']='101'
 if case=='period':p['series']['seriess'][0]['observation_end']='2024-01-01'
 if case=='coverage':p['release/dates']['release_dates']=[]
 if case=='duplicate':p['series/observations']['observations'][1]['date']='2024-02-01'
 if case=='truncated':p['series/observations']['count']=3
 if case=='code':p['series']['seriess'][0]['notes']='Other'
 if case=='updated':p['series']['seriess'][0]['last_updated']='2024-03-10 09:00:00-05:00'
 with pytest.raises(s.MetadataError,match=match):corroborate(c,'NFP',r,'403',now=NOW)


def test_missing_key_no_requests(monkeypatch):
 monkeypatch.delenv('FRED_API_KEY',raising=False)
 with pytest.raises(s.MetadataError,match='requires FRED_API_KEY'):corroborate(None,'NFP',[],'403')


def collector_fixture(monkeypatch):
 monkeypatch.setenv('FRED_API_KEY','TEST_ONLY_KEY');c,r,p=fixture('NFP')
 c.bls_payload=lambda code:{'status':'REQUEST_SUCCEEDED','Results':{'series':[dict(seriesID=code,data=r)]}}
 def blocked(*a):raise s.MetadataError('BLS metadata unavailable')
 monkeypatch.setattr(s,'bls_release_context',blocked)
 import economic_bls_fred_metadata_v1 as alternate
 orig=alternate.corroborate
 monkeypatch.setattr(alternate,'corroborate',lambda *a:orig(*a,now=NOW))
 return c,p


def test_collector_value_stays_bls_and_metadata_exposed(monkeypatch):
 c,_=collector_fixture(monkeypatch);row=s.collect_bls(c,'NFP')[-1]
 assert row['actual']==10000 and row['release_date']=='2024-03-08'
 assert row['source_series']=='CES0000000001' and row['metadata_series']=='PAYEMS'
 assert row['release_time'] is None and row['release_time_verification']=='METADATA_UNVERIFIED'
 row['retrieved_at']='2024-03-09T12:00:00+00:00'
 report=compare(row,pd.DataFrame(columns=['indicator','reference_period','release_date','actual']))
 assert report['status']=='NEW_RELEASE' and report['metadata_provider']=='FRED_ALFRED'


def test_http_failure_preserves_value_no_date_no_key(monkeypatch):
 c,_=collector_fixture(monkeypatch)
 response=requests.Response();response.status_code=403;response.url=BASE+'series?api_key=TEST_ONLY_KEY'
 response.request=requests.Request('GET',response.url).prepare()
 def failed(*a,**kw):raise requests.HTTPError(response=response)
 c.get=failed;row=s.collect_bls(c,'NFP')[0]
 assert row['actual']==10000 and row['release_date'] is None and row['verification_status']=='METADATA_UNVERIFIED'
 assert 'TEST_ONLY_KEY' not in row['reason']


def test_evidence_cache_excludes_fred_secret(tmp_path):
 c=s.Client(tmp_path);response=SimpleNamespace(url=BASE+'series',content=b'{}',status_code=200,headers={},raise_for_status=lambda:None)
 c.session.get=lambda *a,**kw:response
 c.get(BASE+'series',params={'api_key':'KEY_A','series_id':'PAYEMS'});files=list(tmp_path.iterdir())
 c.get(BASE+'series',params={'api_key':'KEY_B','series_id':'PAYEMS'})
 assert list(tmp_path.iterdir())==files and len(c.cache)==1


def intraday_fixture(indicator):
 """Synthetic values, reproducing the release/vintage dates in the failure."""
 c,r,p=fixture(indicator)
 p['release/dates']['release_dates']=[dict(release_id=99,date=d) for d in ['2026-11-10','2026-10-14','2026-09-11']]
 p['series/vintagedates']['vintage_dates']=['2026-09-11']
 p['series']['seriess'][0]['last_updated']='2026-09-11 09:00:00-04:00'
 p['series']['seriess'][0]['observation_end']='2026-08-01'
 r[0].update(year='2026',period='M08');r[1].update(year='2026',period='M07')
 p['series/observations']['observations'][0]['date']='2026-08-01'
 p['series/observations']['observations'][1]['date']='2026-07-01'
 calendar='BEGIN:VCALENDAR\r\nBEGIN:VEVENT\r\nSUMMARY:Consumer Price Index\r\nDTSTART;TZID=US-Eastern:20261014T083000\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n'
 get=c.get
 def with_calendar(url,**kw):
  if url.endswith('bls.ics'):return SimpleNamespace(content=calendar.encode())
  if url==BASE+'series/observations':
   assert kw['params']['realtime_start']==kw['params']['realtime_end']=='2026-09-11'
   return SimpleNamespace(json=lambda:copy.deepcopy(p['series/observations']))
  return get(url,**kw)
 c.get=with_calendar
 return c,r,p


@pytest.mark.parametrize('indicator',['CPI','CORE_CPI'])
def test_before_today_release_requires_official_clock_and_full_parity(indicator,monkeypatch):
 monkeypatch.setenv('FRED_API_KEY','TEST_ONLY_KEY');c,r,p=intraday_fixture(indicator)
 out=corroborate(c,indicator,r,'BLS HTTP403',now=pd.Timestamp('2026-10-14T08:52:11Z'))
 assert out[0]=='August 2026' and out[1]=='2026-09-11' and out[2] is None
 assert out[4]['metadata_scheduled_release_at']=='2026-10-14T08:30:00-04:00'
 assert out[4]['fred_vintage_date']=='2026-09-11'
 p['series/observations']['observations'][1]['value']='101'
 with pytest.raises(s.MetadataError,match='raw values'):corroborate(c,indicator,r,'403',now=pd.Timestamp('2026-10-14T08:52:11Z'))


@pytest.mark.parametrize('stamp',['2026-10-14T12:30:00Z','2026-10-14T13:30:00Z','2026-10-15T08:00:00Z'])
def test_at_and_after_release_old_vintage_still_blocked(stamp,monkeypatch):
 monkeypatch.setenv('FRED_API_KEY','TEST_ONLY_KEY');c,r,_=intraday_fixture('CPI')
 with pytest.raises(s.MetadataError,match='latest vintage'):corroborate(c,'CPI',r,'403',now=pd.Timestamp(stamp))


@pytest.mark.parametrize('case',['blocked','empty','duplicate','wrong_group','wrong_day','older_vintage','newer_bls_period'])
def test_intraday_ambiguity_never_passes(case,monkeypatch):
 monkeypatch.setenv('FRED_API_KEY','TEST_ONLY_KEY');c,r,p=intraday_fixture('CPI');get=c.get
 def altered(url,**kw):
  if url.endswith('bls.ics'):
   if case=='blocked':raise requests.HTTPError('fixture')
   content=get(url,**kw).content
   if case=='empty':content=b'BEGIN:VCALENDAR\nEND:VCALENDAR'
   if case=='duplicate':content+=content
   if case=='wrong_group':content=content.replace(b'Consumer Price Index',b'Producer Price Index')
   if case=='wrong_day':content=content.replace(b'20261014',b'20261015')
   return SimpleNamespace(content=content)
  return get(url,**kw)
 c.get=altered
 if case=='older_vintage':p['series/vintagedates']['vintage_dates']=['2026-08-12']
 if case=='newer_bls_period':r[0]['period']='M09'
 with pytest.raises(s.MetadataError):corroborate(c,'CPI',r,'403',now=pd.Timestamp('2026-10-14T08:52:11Z'))


def test_latest_release_today_does_not_require_a_future_calendar_row(monkeypatch):
    """A published release plus matching ALFRED vintage is sufficient on the final scheduled date."""
    monkeypatch.setenv('FRED_API_KEY','TEST_ONLY_KEY')
    c,r,p=fixture('NFP')
    p['release/dates']['release_dates']=[dict(release_id=99,date='2024-03-08')]
    p['series/vintagedates']['vintage_dates']=['2024-03-08']
    p['series']['seriess'][0]['last_updated']='2024-03-08 09:00:00-05:00'
    out=corroborate(c,'NFP',r,'BLS HTTP403',now=pd.Timestamp('2024-03-08T12:00:00',tz='America/New_York'))
    assert out[1]=='2024-03-08'
    assert out[4]['fred_vintage_date']=='2024-03-08'


def test_nfp_bls_api_and_fred_payems_share_thousands_units(monkeypatch):
    """BLS CES0000000001 and FRED PAYEMS are both in thousands (real 2026-12-04 vintage)."""
    monkeypatch.setenv('FRED_API_KEY','TEST_ONLY_KEY')
    c,r,p=fixture('NFP')
    r[:]=[dict(year='2026',period='M11',value='159209',footnotes=[]),dict(year='2026',period='M10',value='159215',footnotes=[])]
    p['series']['seriess'][0]['observation_end']='2026-11-01'
    p['series/observations']['observations']=[dict(date='2026-11-01',value='159209'),dict(date='2026-10-01',value='159215')]
    p['series']['seriess'][0]['last_updated']='2026-12-04 07:50:38-06:00'
    p['release/dates']['release_dates']=[dict(release_id=99,date='2026-12-04')]
    p['series/vintagedates']['vintage_dates']=['2026-12-04']
    def get(url,**kw):
        if url==s.BASE+'series/observations' if hasattr(s,'BASE') else False:pass
        key=url[len(BASE):]
        if key=='series/observations':assert kw['params']['realtime_start']=='2026-12-04'
        return SimpleNamespace(json=lambda:copy.deepcopy(p[key]))
    c.get=get
    out=corroborate(c,'NFP',r,'BLS HTTP403',now=pd.Timestamp('2026-12-07T12:00:00',tz='America/New_York'))
    assert out[0]=='November 2026' and out[1]=='2026-12-04'
    # A FRED series expressed in persons (x1000) must still be rejected as a unit mismatch.
    p['series/observations']['observations']=[dict(date='2026-11-01',value='159209000'),dict(date='2026-10-01',value='159215000')]
    with pytest.raises(s.MetadataError,match='raw values'):
        corroborate(c,'NFP',r,'BLS HTTP403',now=pd.Timestamp('2026-12-07T12:00:00',tz='America/New_York'))
