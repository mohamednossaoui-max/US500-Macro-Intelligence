"""
AAII Historical Sentiment Collector v1

Research-only historical collector.

Source:
    AAII Investor Sentiment Survey

Official historical dataset:
    https://www.aaii.com/files/surveys/sentiment.xls

Design:
    - Historical AAII Bullish / Neutral / Bearish
    - Point-in-time safe research dataset
    - Conservative availability-date proxy
    - No sentiment score
    - No trading signal
    - No forecast
    - No Decision Engine integration

Outputs:
    aaii_historical_records_input_v1.csv
    aaii_historical_collection_summary_v1.csv
"""

from __future__ import annotations

import io
import re
import sys

from pathlib import Path
from datetime import timedelta

import numpy as np
import pandas as pd
import requests


# ============================================================
# Configuration
# ============================================================

SOURCE_URL = (
    "https://www.aaii.com/files/surveys/sentiment.xls"
)

SOURCE_PAGE_URL = (
    "https://www.aaii.com/sentimentsurvey/sent_results"
)

OUTPUT_RECORDS = (
    "aaii_historical_records_input_v1.csv"
)

OUTPUT_SUMMARY = (
    "aaii_historical_collection_summary_v1.csv"
)

MIN_EXPECTED_RECORDS = 1000

# History already collected. A source that falls behind must never erase it.
HISTORY_FILES = (
    "public_data/aaii_historical_records_input_v1.csv",  # last publication
    "aaii_recovery_records_v1.csv",  # rows lost in the 2026-12-28 publication
)

RESEARCH_ONLY = True

DECISION_ENGINE_READY = False

SENTIMENT_SCORE_GENERATED = False

POINT_IN_TIME_SAFE = True

AVAILABILITY_SEMANTICS = (
    "conservative_proxy_publication_thursday_"
    "after_survey_week"
)


# ============================================================
# Error helper
# ============================================================

def fail(message: str) -> None:

    print()
    print("=" * 72)
    print("AAII HISTORICAL COLLECTOR V1: FAIL")
    print("=" * 72)
    print(message)
    print("=" * 72)

    sys.exit(1)


# ============================================================
# Column-name normalization
# ============================================================

def clean_column_name(value) -> str:

    value = str(value).strip().lower()

    value = value.replace("\n", " ")
    value = value.replace("\r", " ")

    value = re.sub(
        r"\s+",
        "_",
        value,
    )

    value = re.sub(
        r"[^a-z0-9_]+",
        "",
        value,
    )

    return value


# ============================================================
# Percentage parser
# ============================================================

def parse_percent_series(
    series: pd.Series,
) -> pd.Series:
    """
    Convert values such as:

        35.4%
        35.4
        0.354

    into percentage points:

        35.4
    """

    cleaned = (
        series
        .astype(str)
        .str.strip()
        .str.replace(
            "%",
            "",
            regex=False,
        )
        .str.replace(
            ",",
            "",
            regex=False,
        )
    )

    numeric = pd.to_numeric(
        cleaned,
        errors="coerce",
    )

    # Convert fractions to percentage points.
    fraction_mask = (
        numeric.notna()
        & (numeric >= 0)
        & (numeric <= 1)
    )

    numeric.loc[fraction_mask] = (
        numeric.loc[fraction_mask] * 100.0
    )

    return numeric


# ============================================================
# Header detection
# ============================================================

def detect_header_row(
    raw: pd.DataFrame,
) -> int:
    """
    Detect the AAII spreadsheet header row.

    The spreadsheet may contain mixed cell types
    including strings, floats and NaN values.

    Therefore every cell is safely converted to
    string before searching.
    """

    for i in range(
        min(len(raw), 50)
    ):

        row = raw.iloc[i]

        values = [
            str(value).strip().lower()
            for value in row.tolist()
            if pd.notna(value)
        ]

        joined = " ".join(values)

        has_bullish = (
            "bullish" in joined
        )

        has_neutral = (
            "neutral" in joined
        )

        has_bearish = (
            "bearish" in joined
        )

        if (
            has_bullish
            and has_neutral
            and has_bearish
        ):
            return i

    fail(
        "Could not detect the AAII spreadsheet "
        "header row."
    )

    return -1


# ============================================================
# Flexible column finder
# ============================================================

def find_column(
    columns,
    candidates,
    required=True,
):

    normalized = {
        clean_column_name(column): column
        for column in columns
    }

    # Exact normalized match
    for candidate in candidates:

        key = clean_column_name(
            candidate
        )

        if key in normalized:

            return normalized[key]

    # Flexible partial match
    for column in columns:

        normalized_column = (
            clean_column_name(column)
        )

        for candidate in candidates:

            candidate_key = (
                clean_column_name(candidate)
            )

            if (
                candidate_key
                in normalized_column
            ):

                return column

            if (
                normalized_column
                in candidate_key
            ):

                return column

    if required:

        fail(
            "Required column not found.\n"
            f"Candidates: {candidates}\n"
            f"Available columns: {list(columns)}"
        )

    return None


# ============================================================
# Download official AAII file
# ============================================================

def download_source() -> bytes:

    print("=" * 72)
    print("AAII HISTORICAL COLLECTOR V1")
    print("=" * 72)

    print()
    print("Source:")
    print(SOURCE_URL)

    headers = {
        "User-Agent": (
            "Mozilla/5.0 "
            "(compatible; "
            "US500-Macro-Intelligence/1.0)"
        )
    }

    try:

        response = requests.get(
            SOURCE_URL,
            headers=headers,
            timeout=60,
        )

        response.raise_for_status()

    except requests.RequestException as exc:

        fail(
            "Unable to download official AAII "
            f"historical dataset: {exc}"
        )

    content_type = (
        response.headers
        .get(
            "Content-Type",
            "",
        )
        .lower()
    )

    print()
    print(
        "HTTP status:",
        response.status_code,
    )

    print(
        "Content-Type:",
        content_type,
    )

    print(
        "Downloaded bytes:",
        len(response.content),
    )

    if len(response.content) < 1000:

        fail(
            "Downloaded AAII file is "
            "unexpectedly small."
        )

    # --------------------------------------------------------
    # Verify XLS signature
    # --------------------------------------------------------

    # Traditional XLS files normally begin with
    # OLE Compound File signature:
    #
    # D0 CF 11 E0 A1 B1 1A E1
    #
    # We don't hard-fail solely on the signature because
    # servers may return a valid spreadsheet through
    # different packaging.

    if response.content[:8] == (
        b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
    ):

        print(
            "XLS file signature: detected"
        )

    else:

        print(
            "WARNING: Traditional XLS signature "
            "not detected."
        )

    return response.content


# ============================================================
# Read XLS
# ============================================================

def read_source(
    content: bytes,
) -> pd.DataFrame:

    print()
    print("Reading AAII spreadsheet...")

    try:

        raw = pd.read_excel(
            io.BytesIO(content),
            header=None,
            engine="xlrd",
        )

    except Exception as exc:

        fail(
            "Unable to read AAII XLS file.\n"
            "Required dependency: xlrd\n"
            f"Error: {exc}"
        )

    if raw.empty:

        fail(
            "AAII spreadsheet is empty."
        )

    print(
        "Spreadsheet rows:",
        len(raw),
    )

    print(
        "Spreadsheet columns:",
        len(raw.columns),
    )

    # --------------------------------------------------------
    # Detect header
    # --------------------------------------------------------

    header_row = detect_header_row(
        raw
    )

    print(
        "Detected header row:",
        header_row,
    )

    try:

        df = pd.read_excel(
            io.BytesIO(content),
            header=header_row,
            engine="xlrd",
        )

    except Exception as exc:

        fail(
            "Unable to reload AAII spreadsheet "
            f"using detected header row: {exc}"
        )

    if df.empty:

        fail(
            "AAII dataset after header parsing "
            "is empty."
        )

    return df


# ============================================================
# Normalize AAII data
# ============================================================

def normalize_source(
    df: pd.DataFrame,
) -> pd.DataFrame:

    print()
    print("Normalizing AAII data...")

    # --------------------------------------------------------
    # Normalize column names
    # --------------------------------------------------------

    original_columns = list(
        df.columns
    )

    normalized_map = {
        column: clean_column_name(
            column
        )
        for column in original_columns
    }

    df = df.rename(
        columns=normalized_map
    )

    print(
        "Normalized columns:"
    )

    print(
        list(df.columns)
    )

    # --------------------------------------------------------
    # Find date column
    # --------------------------------------------------------

    date_column = find_column(
        df.columns,
        [
            "reported_date",
            "report_date",
            "date",
            "week_ending",
            "week_end",
            "survey_date",
            "reported",
        ],
    )

    # --------------------------------------------------------
    # Find sentiment columns
    # --------------------------------------------------------

    bullish_column = find_column(
        df.columns,
        [
            "bullish",
            "bull",
        ],
    )

    neutral_column = find_column(
        df.columns,
        [
            "neutral",
        ],
    )

    bearish_column = find_column(
        df.columns,
        [
            "bearish",
            "bear",
        ],
    )

    print()
    print(
        "Date column:",
        date_column,
    )

    print(
        "Bullish column:",
        bullish_column,
    )

    print(
        "Neutral column:",
        neutral_column,
    )

    print(
        "Bearish column:",
        bearish_column,
    )

    # --------------------------------------------------------
    # Select relevant columns
    # --------------------------------------------------------

    data = df[
        [
            date_column,
            bullish_column,
            neutral_column,
            bearish_column,
        ]
    ].copy()

    data.columns = [
        "observation_date_raw",
        "bullish",
        "neutral",
        "bearish",
    ]

    # --------------------------------------------------------
    # Parse dates
    # --------------------------------------------------------

    data[
        "observation_date"
    ] = pd.to_datetime(
        data[
            "observation_date_raw"
        ],
        errors="coerce",
    )

    # --------------------------------------------------------
    # Parse percentages
    # --------------------------------------------------------

    data["bullish"] = (
        parse_percent_series(
            data["bullish"]
        )
    )

    data["neutral"] = (
        parse_percent_series(
            data["neutral"]
        )
    )

    data["bearish"] = (
        parse_percent_series(
            data["bearish"]
        )
    )

    # --------------------------------------------------------
    # Remove rows without valid date
    # --------------------------------------------------------

    data = data[
        data[
            "observation_date"
        ].notna()
    ].copy()

    # --------------------------------------------------------
    # Remove rows without sentiment data
    # --------------------------------------------------------

    data = data[
        data["bullish"].notna()
        & data["neutral"].notna()
        & data["bearish"].notna()
    ].copy()

    # --------------------------------------------------------
    # Percentage bounds
    # --------------------------------------------------------

    data = data[
        (data["bullish"] >= 0)
        & (data["bullish"] <= 100)
        & (data["neutral"] >= 0)
        & (data["neutral"] <= 100)
        & (data["bearish"] >= 0)
        & (data["bearish"] <= 100)
    ].copy()

    # --------------------------------------------------------
    # Sort
    # --------------------------------------------------------

    data = (
        data
        .sort_values(
            "observation_date"
        )
        .reset_index(
            drop=True
        )
    )

    if data.empty:

        fail(
            "No valid AAII observations "
            "remain after normalization."
        )

    return data


# ============================================================
# Build PIT-safe records
# ============================================================

def build_records(
    data: pd.DataFrame,
) -> pd.DataFrame:

    print()
    print("Building PIT-safe AAII records...")

    records = pd.DataFrame()

    # --------------------------------------------------------
    # Dates
    # --------------------------------------------------------

    records[
        "observation_date"
    ] = data[
        "observation_date"
    ]

    # Conservative publication proxy:
    # AAII publishes results Thursday after
    # Wednesday survey close.
    records[
        "availability_date"
    ] = (
        records[
            "observation_date"
        ]
        + pd.Timedelta(
            days=1
        )
    )

    # --------------------------------------------------------
    # Sentiment
    # --------------------------------------------------------

    records[
        "bullish_pct"
    ] = data[
        "bullish"
    ]

    records[
        "neutral_pct"
    ] = data[
        "neutral"
    ]

    records[
        "bearish_pct"
    ] = data[
        "bearish"
    ]

    # --------------------------------------------------------
    # Descriptive spread
    # --------------------------------------------------------

    records[
        "bull_bear_spread_pp"
    ] = (
        records[
            "bullish_pct"
        ]
        -
        records[
            "bearish_pct"
        ]
    )

    # --------------------------------------------------------
    # Metadata
    # --------------------------------------------------------

    records[
        "source"
    ] = (
        "AAII Investor Sentiment Survey"
    )

    records[
        "source_url"
    ] = SOURCE_URL

    if "source_origin" in data.columns:
        # Rows taken from the public results page keep that provenance.
        records.loc[
            data["source_origin"].eq("RESULTS_PAGE").to_numpy(),
            "source_url",
        ] = SOURCE_PAGE_URL

    records[
        "source_page_url"
    ] = SOURCE_PAGE_URL

    records[
        "availability_semantics"
    ] = (
        AVAILABILITY_SEMANTICS
    )

    # --------------------------------------------------------
    # Research controls
    # --------------------------------------------------------

    records[
        "point_in_time_safe"
    ] = True

    records[
        "research_only"
    ] = True

    records[
        "decision_engine_ready"
    ] = False

    records[
        "sentiment_score_generated"
    ] = False

    return records


# ============================================================
# Schema validation
# ============================================================

def validate_schema(
    records: pd.DataFrame,
) -> None:

    print()
    print("Validating schema...")

    required_columns = [

        "observation_date",
        "availability_date",

        "bullish_pct",
        "neutral_pct",
        "bearish_pct",

        "bull_bear_spread_pp",

        "source",
        "source_url",
        "source_page_url",

        "availability_semantics",

        "point_in_time_safe",
        "research_only",
        "decision_engine_ready",
        "sentiment_score_generated",
    ]

    missing = [
        column
        for column in required_columns
        if column not in records.columns
    ]

    if missing:

        fail(
            "Schema validation failed.\n"
            "Missing columns:\n"
            + "\n".join(
                f"  - {column}"
                for column in missing
            )
        )

    print(
        "Schema validation: PASS"
    )


# ============================================================
# PIT validation
# ============================================================

def validate_pit(
    records: pd.DataFrame,
) -> None:

    print()
    print(
        "Validating point-in-time safety..."
    )

    observation = pd.to_datetime(
        records[
            "observation_date"
        ],
        errors="coerce",
    )

    availability = pd.to_datetime(
        records[
            "availability_date"
        ],
        errors="coerce",
    )

    # --------------------------------------------------------
    # Invalid dates
    # --------------------------------------------------------

    if observation.isna().any():

        fail(
            "PIT validation failed: "
            "invalid observation_date."
        )

    if availability.isna().any():

        fail(
            "PIT validation failed: "
            "invalid availability_date."
        )

    # --------------------------------------------------------
    # Availability must follow observation
    # --------------------------------------------------------

    invalid = (
        availability
        <= observation
    )

    if invalid.any():

        fail(
            "PIT validation failed: "
            f"{int(invalid.sum())} records have "
            "availability_date <= observation_date."
        )

    # --------------------------------------------------------
    # Explicit PIT flag
    # --------------------------------------------------------

    if not records[
        "point_in_time_safe"
    ].astype(bool).all():

        fail(
            "point_in_time_safe is not TRUE "
            "for all records."
        )

    # --------------------------------------------------------
    # Research-only
    # --------------------------------------------------------

    if not records[
        "research_only"
    ].astype(bool).all():

        fail(
            "research_only must be TRUE "
            "for all records."
        )

    # --------------------------------------------------------
    # Decision Engine
    # --------------------------------------------------------

    if records[
        "decision_engine_ready"
    ].astype(bool).any():

        fail(
            "Decision Engine integration detected."
        )

    # --------------------------------------------------------
    # Sentiment score
    # --------------------------------------------------------

    if records[
        "sentiment_score_generated"
    ].astype(bool).any():

        fail(
            "Sentiment score must not be generated "
            "by the collector."
        )

    print(
        "PIT validation: PASS"
    )


# ============================================================
# Data integrity validation
# ============================================================

def validate_integrity(
    records: pd.DataFrame,
) -> None:

    print()
    print(
        "Validating data integrity..."
    )

    # --------------------------------------------------------
    # Minimum records
    # --------------------------------------------------------

    if len(records) < MIN_EXPECTED_RECORDS:

        fail(
            "Unexpectedly low AAII record count: "
            f"{len(records)}. "
            f"Expected at least "
            f"{MIN_EXPECTED_RECORDS}."
        )

    # --------------------------------------------------------
    # Duplicate observations
    # --------------------------------------------------------

    duplicates = records.duplicated(
        subset=[
            "observation_date"
        ]
    ).sum()

    if duplicates > 0:

        fail(
            "Duplicate observation dates: "
            f"{duplicates}"
        )

    # --------------------------------------------------------
    # Chronological ordering
    # --------------------------------------------------------

    if not records[
        "observation_date"
    ].is_monotonic_increasing:

        fail(
            "Observation dates are not "
            "monotonically increasing."
        )

    # --------------------------------------------------------
    # Percentage ranges
    # --------------------------------------------------------

    percentage_columns = [

        "bullish_pct",
        "neutral_pct",
        "bearish_pct",

    ]

    for column in percentage_columns:

        values = records[
            column
        ]

        invalid = (
            values.isna()
            |
            (values < 0)
            |
            (values > 100)
        )

        if invalid.any():

            fail(
                f"Invalid percentage values "
                f"in {column}: "
                f"{int(invalid.sum())}"
            )

    # --------------------------------------------------------
    # Sentiment sum
    # --------------------------------------------------------

    total = (
        records[
            "bullish_pct"
        ]
        +
        records[
            "neutral_pct"
        ]
        +
        records[
            "bearish_pct"
        ]
    )

    error = (
        total - 100
    ).abs()

    # Allow rounding differences.
    invalid_sum = (
        error > 0.5
    )

    if invalid_sum.any():

        fail(
            "Bullish + Neutral + Bearish "
            "does not approximately equal 100 "
            f"for {int(invalid_sum.sum())} rows."
        )

    # --------------------------------------------------------
    # Bull-Bear spread
    # --------------------------------------------------------

    expected_spread = (
        records[
            "bullish_pct"
        ]
        -
        records[
            "bearish_pct"
        ]
    )

    if not np.allclose(
        records[
            "bull_bear_spread_pp"
        ],
        expected_spread,
        equal_nan=True,
    ):

        fail(
            "Bull-bear spread calculation mismatch."
        )

    # --------------------------------------------------------
    # Source
    # --------------------------------------------------------

    if not (
        records[
            "source"
        ]
        .astype(str)
        .str.contains(
            "AAII",
            case=False,
            na=False,
        )
        .all()
    ):

        fail(
            "Unexpected source metadata."
        )

    print(
        "Data integrity: PASS"
    )


# ============================================================
# Create collection summary
# ============================================================

def create_summary(
    records: pd.DataFrame,
) -> pd.DataFrame:

    first_date = records[
        "observation_date"
    ].min()

    last_date = records[
        "observation_date"
    ].max()

    summary = pd.DataFrame(
        [
            {
                "dataset": (
                    "AAII Investor Sentiment Survey"
                ),

                "records": len(records),

                "first_observation_date": (
                    first_date.date()
                ),

                "last_observation_date": (
                    last_date.date()
                ),

                "source": (
                    "AAII Investor Sentiment Survey"
                ),

                "source_url": SOURCE_URL,

                "availability_semantics": (
                    AVAILABILITY_SEMANTICS
                ),

                "point_in_time_safe": True,

                "research_only": True,

                "decision_engine_ready": False,

                "sentiment_score_generated": False,

                "duplicate_observations": 0,

                "min_expected_records": (
                    MIN_EXPECTED_RECORDS
                ),
            }
        ]
    )

    return summary


# ============================================================
# Main
# ============================================================

# ============================================================
# Results-page fallback (AAII spreadsheet can trail the results page)
# ============================================================

FALLBACK_MAX_ROWS = 26  # contiguity is enforced by the overlap gate
FALLBACK_MIN_OVERLAP = 4
FALLBACK_TOLERANCE_PP = 0.0501  # the page rounds to one decimal

_RESULTS_ROW = re.compile(
    r"\b(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+(\d{1,2})(?:,?\s+(\d{4}))?"
    r"\s+(\d{1,3}(?:\.\d+)?)\s*%\s+(\d{1,3}(?:\.\d+)?)\s*%\s+(\d{1,3}(?:\.\d+)?)\s*%"
)
_MONTHS = {m: i for i, m in enumerate(
    ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"], start=1)}


def html_to_text(html: str) -> str:
    """Visible text of an HTML page using only the standard library.

    The workflow installs just pandas, numpy, requests and xlrd, so the
    collector must not depend on BeautifulSoup.
    """
    import html as html_lib

    html = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", html)
    html = re.sub(r"(?s)<!--.*?-->", " ", html)
    html = re.sub(r"(?s)<[^>]+>", " ", html)
    return re.sub(r"\s+", " ", html_lib.unescape(html).replace("\xa0", " ")).strip()


def parse_results_page(html: str, today=None) -> pd.DataFrame:
    """Parse AAII's public 'Sentiment Survey Historical Data' table.

    The page lists the Wednesday survey-week end (newest first) with values
    rounded to one decimal. The spreadsheet convention is that date + 1 day, so
    the returned observation_date follows the spreadsheet (Thursday). Years are
    inferred from the newest-first ordering when the page omits them.
    """
    text = html_to_text(html)
    today = pd.Timestamp.now().normalize() if today is None else pd.Timestamp(today).normalize()
    rows = []
    year = today.year
    previous = None
    for m in _RESULTS_ROW.finditer(text):
        month, day = _MONTHS[m.group(1)], int(m.group(2))
        if m.group(3):
            year = int(m.group(3))
        else:
            if previous is not None and month > previous[0]:
                year -= 1
            elif previous is None:
                year = today.year
                if pd.Timestamp(year=year, month=month, day=day) > today + pd.Timedelta(days=2):
                    year -= 1
        previous = (month, day)
        try:
            page_date = pd.Timestamp(year=year, month=month, day=day)
        except ValueError:
            continue
        rows.append(dict(
            page_date=page_date,
            observation_date=page_date + pd.Timedelta(days=1),
            bullish=float(m.group(4)), neutral=float(m.group(5)), bearish=float(m.group(6)),
        ))
    return pd.DataFrame(rows, columns=["page_date", "observation_date", "bullish", "neutral", "bearish"])


def apply_results_page_fallback(data: pd.DataFrame, html: str, today=None) -> pd.DataFrame:
    """Append rows newer than the spreadsheet from AAII's own results page.

    Safety gates (anything failing leaves the spreadsheet data untouched):
    the page must agree with at least FALLBACK_MIN_OVERLAP spreadsheet rows
    (same dates after the +1 day convention, values within rounding), every new
    row must sum to ~100%, and at most FALLBACK_MAX_ROWS rows are added. Added
    rows carry the results page as source_url; a later spreadsheet update
    replaces them with the exact values automatically.
    """
    page = parse_results_page(html, today=today)
    if page.empty:
        print("AAII results-page fallback: no table rows found; not used.")
        return data
    latest = data["observation_date"].max()
    known = data.set_index("observation_date")[["bullish", "neutral", "bearish"]]
    overlap = page[page["observation_date"].isin(known.index)]
    if len(overlap) < FALLBACK_MIN_OVERLAP:
        print(f"AAII results-page fallback: only {len(overlap)} overlapping rows; not used.")
        return data
    for _, row in overlap.iterrows():
        ref = known.loc[row["observation_date"]]
        if max(abs(ref["bullish"] - row["bullish"]), abs(ref["neutral"] - row["neutral"]),
               abs(ref["bearish"] - row["bearish"])) > FALLBACK_TOLERANCE_PP:
            print("AAII results-page fallback: page disagrees with the spreadsheet on "
                  f"{row['observation_date'].date()}; not used.")
            return data
    new = page[page["observation_date"] > latest].sort_values("observation_date")
    new = new[(new[["bullish", "neutral", "bearish"]].sum(axis=1) - 100).abs() <= 0.31]
    new = new.head(FALLBACK_MAX_ROWS)
    if new.empty:
        print("AAII results-page fallback: spreadsheet is up to date.")
        return data
    add = new[["observation_date", "bullish", "neutral", "bearish"]].copy()
    add.insert(0, "observation_date_raw", add["observation_date"])
    add["source_origin"] = "RESULTS_PAGE"
    out = pd.concat([data, add], ignore_index=True, sort=False)
    out = out.sort_values("observation_date").reset_index(drop=True)
    print("AAII results-page fallback: ADDED rows not yet in the spreadsheet: "
          + ", ".join(str(d.date()) for d in add["observation_date"]))
    return out


def preserve_collected_history(data: pd.DataFrame, paths=HISTORY_FILES) -> pd.DataFrame:
    """Keep already-collected rows that are newer than the downloaded file.

    AAII has served an older copy of sentiment.xls after a newer one. Values
    for dates present in the download always come from the download.
    """
    latest = data["observation_date"].max()
    for name in paths:
        path = Path(name)
        if not path.is_file():
            continue
        old = pd.read_csv(path)
        old["observation_date"] = pd.to_datetime(old["observation_date"], errors="coerce")
        keep = old[(old["observation_date"] > latest)
                   & ~old["observation_date"].isin(data["observation_date"])]
        if keep.empty:
            continue
        add = keep[["observation_date", "bullish_pct", "neutral_pct", "bearish_pct"]].copy()
        add.columns = ["observation_date", "bullish", "neutral", "bearish"]
        add.insert(0, "observation_date_raw", add["observation_date"])
        add["source_origin"] = ["RESULTS_PAGE" if url == SOURCE_PAGE_URL else None
                                for url in keep["source_url"]]
        data = pd.concat([data, add], ignore_index=True, sort=False)
        data = data.sort_values("observation_date").reset_index(drop=True)
        print(f"AAII history preserved: {len(add)} rows from {name} (download ends {latest.date()}).")
    return data


def fetch_results_page() -> str | None:
    try:
        response = requests.get(
            SOURCE_PAGE_URL,
            headers={"User-Agent": "Mozilla/5.0 (compatible; US500-Macro-Intelligence/1.0)",
                     "Cache-Control": "no-cache"},
            timeout=30,
        )
        response.raise_for_status()
        return response.text
    except requests.RequestException as exc:
        print(f"AAII results-page fallback unavailable: {exc}")
        return None


def source_lag_diagnostic(
    data: pd.DataFrame,
    now=None,
) -> str:
    """Tell a lagging AAII file apart from a collector fault.

    AAII publishes results on Thursday; the spreadsheet can trail the results
    page. This never changes data or fails the run: it only reports when the
    newest row in the downloaded file is older than the latest Thursday release.
    """
    now = pd.Timestamp.now(tz="America/New_York") if now is None else pd.Timestamp(now)
    if now.tzinfo is None:
        now = now.tz_localize("America/New_York")
    today = now.tz_convert("America/New_York").tz_localize(None).normalize()
    expected = today - pd.Timedelta(days=(today.weekday() - 3) % 7)
    if expected == today and now.tz_convert("America/New_York").hour < 18:
        expected -= pd.Timedelta(days=7)
    latest = pd.Timestamp(data["observation_date"].max()).normalize()
    if latest >= expected - pd.Timedelta(days=1):
        return f"AAII source freshness: OK (latest row {latest.date()}, expected release {expected.date()})."
    return (
        f"AAII SOURCE LAG: the downloaded file ends at {latest.date()} but AAII's "
        f"Thursday release of {expected.date()} is already due. The collector parsed "
        "every row present; the spreadsheet has not been updated by AAII yet. "
        "No data was invented."
    )


def main() -> None:

    # --------------------------------------------------------
    # Download
    # --------------------------------------------------------

    content = download_source()

    # --------------------------------------------------------
    # Read
    # --------------------------------------------------------

    raw = read_source(
        content
    )

    # --------------------------------------------------------
    # Normalize
    # --------------------------------------------------------

    data = normalize_source(
        raw
    )

    print()
    print(source_lag_diagnostic(data))

    data = preserve_collected_history(data)

    # The results-page fallback is best effort: whatever goes wrong there must
    # never stop the spreadsheet collection itself.
    try:
        page_html = fetch_results_page()
        if page_html:
            data = apply_results_page_fallback(data, page_html)
    except Exception as exc:  # noqa: BLE001 - deliberate: fallback is optional
        print(f"AAII results-page fallback skipped: {type(exc).__name__}: {exc}")

    # --------------------------------------------------------
    # Build records
    # --------------------------------------------------------

    records = build_records(
        data
    )

    # --------------------------------------------------------
    # Validate schema
    # --------------------------------------------------------

    validate_schema(
        records
    )

    # --------------------------------------------------------
    # Validate PIT
    # --------------------------------------------------------

    validate_pit(
        records
    )

    # --------------------------------------------------------
    # Validate integrity
    # --------------------------------------------------------

    validate_integrity(
        records
    )

    # --------------------------------------------------------
    # Summary
    # --------------------------------------------------------

    summary = create_summary(
        records
    )

    # --------------------------------------------------------
    # Save records
    # --------------------------------------------------------

    records.to_csv(
        OUTPUT_RECORDS,
        index=False,
    )

    # --------------------------------------------------------
    # Save summary
    # --------------------------------------------------------

    summary.to_csv(
        OUTPUT_SUMMARY,
        index=False,
    )

    # --------------------------------------------------------
    # Final validation report
    # --------------------------------------------------------

    print()
    print("=" * 72)
    print(
        "AAII HISTORICAL COLLECTOR V1"
    )
    print(
        "FINAL VALIDATION REPORT"
    )
    print("=" * 72)

    print(
        f"Records:                    "
        f"{len(records):,}"
    )

    print(
        "First observation:          "
        f"{records['observation_date'].min().date()}"
    )

    print(
        "Last observation:           "
        f"{records['observation_date'].max().date()}"
    )

    print(
        "Duplicate observations:     0"
    )

    print(
        "PIT safe:                   TRUE"
    )

    print(
        "Research only:              TRUE"
    )

    print(
        "Decision Engine ready:      FALSE"
    )

    print(
        "Sentiment score generated:  FALSE"
    )

    print(
        "Schema validation:          PASS"
    )

    print(
        "PIT validation:             PASS"
    )

    print(
        "Data integrity:             PASS"
    )

    print()
    print(
        "Output files:"
    )

    print(
        f"  - {OUTPUT_RECORDS}"
    )

    print(
        f"  - {OUTPUT_SUMMARY}"
    )

    print()
    print("=" * 72)
    print(
        "VALIDATION: PASS"
    )
    print("=" * 72)


# ============================================================
# Entry point
# ============================================================

if __name__ == "__main__":
    main()
