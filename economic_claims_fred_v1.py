"""Last-resort DOL initial-claims path through the St. Louis Fed (FRED/ALFRED).

DOL's own endpoints (dol.gov/ui/data.pdf, oui.doleta.gov schedule/archive and the
release PDFs) can all answer HTTP 403 to datacenter runners. FRED republishes the
same Employment and Training Administration series (ICSA) with archived vintages.
This path is only used after every direct DOL route failed, never replaces a
successful DOL read, and fails closed unless ALL of the following hold:

* the FRED series/release/source identity is exactly the DOL weekly claims report;
* ALFRED's latest vintage date equals the holiday-adjusted scheduled release date;
* the series was updated on that release day and not in the future;
* the as-of-release snapshot's newest week is the Saturday five days before the release
  and the previous week is present.

Rows carry the FRED provenance explicitly (source / metadata_provider / reason).
"""
import os
from decimal import Decimal
from urllib.parse import urlparse

import pandas as pd

BASE = 'https://api.stlouisfed.org/fred/'
SERIES_ID = 'ICSA'
RELEASE_NAME = 'Unemployment Insurance Weekly Claims Report'
SERIES_URL = 'https://fred.stlouisfed.org/series/ICSA'


def collect_claims_via_fred(client, failure, expected, now=None):
    """Return (rows-spec dict) or raise MetadataError. `expected` = scheduled release (tz-aware ET)."""
    from economic_official_sources_v1 import MetadataError

    key = os.environ.get('FRED_API_KEY', '').strip()
    if not key:
        raise MetadataError('FRED claims alternate requires FRED_API_KEY')
    now = pd.Timestamp(now or pd.Timestamp.now(tz='America/New_York'))
    release_day = expected.strftime('%Y-%m-%d')

    def fetch(endpoint, **params):
        payload = client.get(BASE + endpoint, params=dict(api_key=key, file_type='json', **params)).json()
        if not isinstance(payload, dict) or 'error_code' in payload:
            raise MetadataError('FRED claims response invalid')
        return payload

    meta = fetch('series', series_id=SERIES_ID).get('seriess', [])
    if (len(meta) != 1 or meta[0].get('id') != SERIES_ID or meta[0].get('title') != 'Initial Claims'
            or meta[0].get('units') != 'Number' or meta[0].get('frequency') != 'Weekly, Ending Saturday'
            or meta[0].get('seasonal_adjustment') != 'Seasonally Adjusted'):
        raise MetadataError('FRED claims series semantics mismatch')
    releases = fetch('series/release', series_id=SERIES_ID).get('releases', [])
    if len(releases) != 1 or releases[0].get('name') != RELEASE_NAME:
        raise MetadataError('FRED claims release provenance mismatch')
    rid = releases[0]['id']
    sources = fetch('release/sources', release_id=rid).get('sources', [])
    if len(sources) != 1 or 'Employment and Training Administration' not in sources[0].get('name', ''):
        raise MetadataError('FRED claims release source is not DOL ETA')
    vintages = fetch('series/vintagedates', series_id=SERIES_ID, sort_order='desc', limit=1,
                     realtime_end=now.tz_convert('America/New_York').strftime('%Y-%m-%d')).get('vintage_dates', [])
    if len(vintages) != 1 or vintages[0] != release_day:
        raise MetadataError('FRED claims latest vintage ' + (vintages[0] if vintages else 'none')
                            + ' differs from scheduled release ' + release_day + '; refuse lag ambiguity')
    updated = pd.Timestamp(meta[0]['last_updated'])
    if updated.tzinfo is None or updated.tz_convert('America/New_York').strftime('%Y-%m-%d') < release_day or updated > now:
        raise MetadataError('FRED claims series update cannot confirm the scheduled release')
    week_end = (expected.tz_localize(None).normalize() if expected.tzinfo else expected.normalize()) - pd.Timedelta(days=5)
    obs = fetch('series/observations', series_id=SERIES_ID, realtime_start=release_day, realtime_end=release_day,
                observation_start=(week_end - pd.Timedelta(days=14)).strftime('%Y-%m-%d'), sort_order='desc', limit=100)
    rows = obs.get('observations', [])
    if int(obs.get('count', len(rows))) != len(rows):
        raise MetadataError('FRED claims observation window truncated')
    seen = {}
    for row in rows:
        day = pd.Timestamp(row['date']).strftime('%Y-%m-%d')
        if day in seen:
            raise MetadataError('FRED claims duplicate week')
        seen[day] = row['value']
    latest, previous = week_end.strftime('%Y-%m-%d'), (week_end - pd.Timedelta(days=7)).strftime('%Y-%m-%d')
    if not seen or max(seen) != latest or previous not in seen:
        raise MetadataError('FRED claims newest week differs from the scheduled release week')
    values = {}
    for day in (latest, previous):
        raw = str(seen[day]).replace(',', '')
        if not raw.replace('.', '', 1).isdigit() or not (50_000 <= Decimal(raw) <= 10_000_000):
            raise MetadataError('FRED claims value invalid')
        values[day] = float(Decimal(raw))
    return dict(
        release_date=release_day, release_time='8:30 AM ET', week_end=week_end, advance=values[latest],
        previous=values[previous], url=SERIES_URL,
        extra=dict(metadata_provider='FRED_ALFRED', metadata_verification='DOL_ETA_FRED_RELEASE_VINTAGE_MATCH',
                   metadata_source_url=BASE + 'series/vintagedates', metadata_series=SERIES_ID, metadata_release_id=rid,
                   source_alternate_reason=failure, fred_vintage_date=vintages[0], fred_last_updated=meta[0]['last_updated'],
                   value_source_url=SERIES_URL,
                   source='DOL/ETA initial claims republished by St. Louis Fed FRED/ALFRED (direct DOL endpoints returned HTTP 403)'),
    )
