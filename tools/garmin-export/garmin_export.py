#!/usr/bin/env python3
"""Export your own Garmin Connect data per day, read-only, via Garmin's official Personal API.

Writes one JSON file per day (<out>/<YYYY-MM-DD>.json) with daily summary, sleep, HRV,
Body Battery, stress, steps, hydration, weight, VO2 max, SpO2, heart rate, food log and
activities. Location data (GPS coordinates, routes) is removed and long time series are
replaced by their length, so the files stay small and do not reveal where you live or train.

Only GET requests are made (plus the token exchange). The API key is read from a file.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Callable

from garmin_personal_api import (
    GarminPersonalApiClient,
    GarminPersonalApiError,
    PersonalApiAuthenticator,
    resolve_api_key,
)

# Keys that can reveal location. Matched case-insensitively against dict keys.
LOCATION_KEY = re.compile(
    r"(latitude|longitude|^lat$|^lon$|^lng$|polyline|geopoint|geoPolyline|location|"
    r"startPoint|endPoint|^gps|mapData|routeId)",
    re.IGNORECASE,
)
MAX_LIST_ITEMS = 60  # longer lists are time series; keep only their length


def sanitize(value: Any) -> Any:
    """Remove location keys recursively and collapse long time series."""
    if isinstance(value, dict):
        return {k: sanitize(v) for k, v in value.items() if not LOCATION_KEY.search(str(k))}
    if isinstance(value, list):
        if len(value) > MAX_LIST_ITEMS:
            return {"_omitted_time_series_items": len(value)}
        return [sanitize(v) for v in value]
    return value


def collect_day(client: GarminPersonalApiClient, day: date) -> dict[str, Any]:
    """Fetch every supported data set for one calendar day. Errors are recorded, not raised."""
    d = day.isoformat()
    calls: dict[str, Callable[[], Any]] = {
        "daily_summary": lambda: client.get_daily_summaries(d, d),
        "sleep": lambda: client.get_daily_sleep(d),
        "hrv": lambda: client.get_daily_hrv(d),
        "body_battery": lambda: client.get_daily_body_battery(d, d),
        "stress": lambda: client.get_daily_stress(d, d),
        "steps": lambda: client.get_daily_steps(d, d),
        "hydration": lambda: client.get_daily_hydration(d, d),
        "heart_rate": lambda: client.get_daily_heart_rate(d),
        "spo2": lambda: client.get_daily_spo2(d),
        "weight": lambda: client.get_weight_measurements(d, d),
        "vo2_max": lambda: client.get_daily_vo2_max(d, d),
        "fitness_age": lambda: client.get_fitness_age(d),
        "food_log": lambda: client.get_daily_food_logs(d),
        "activities": lambda: client.search_activities(start_date=d, end_date=d, limit=50),
    }
    result: dict[str, Any] = {"date": d}
    errors: dict[str, str] = {}
    for name, call in calls.items():
        try:
            result[name] = sanitize(call())
        except GarminPersonalApiError as e:
            errors[name] = type(e).__name__ + ": " + str(e)[:300]
        except Exception as e:  # noqa: BLE001 - one failing data set must not stop the export
            errors[name] = type(e).__name__
    if errors:
        result["_errors"] = errors
    return result


def write_atomic(path: Path, data: dict[str, Any]) -> None:
    """Write via a temp file and rename.

    The file is created with default permissions (no chmod) so it inherits the folder's
    ACL. On Synology, restricting the mode breaks ACL inheritance and Synology Drive can
    then no longer read (and sync) the file. Protect the output folder instead.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / f".tmp-{os.getpid()}-{path.name}"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    # Synology Drive does not notice a rename onto an existing file from outside DSM,
    # but it does notice a timestamp change on the file itself.
    os.utime(path)


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--days", type=int, default=2, help="number of days up to today (default 2)")
    p.add_argument("--out", default="/out", help="output directory (default /out)")
    p.add_argument("--key-file", default="/secrets/api-key", help="file holding the API key")
    p.add_argument(
        "--token-cache", default="/secrets/bearer-token.json", help="bearer token cache file"
    )
    args = p.parse_args()
    if not 1 <= args.days <= 31:
        p.error("--days must be between 1 and 31")

    key = resolve_api_key(key_file=args.key_file)
    with PersonalApiAuthenticator(bearer_token_cache_file=args.token_cache) as auth:
        token = auth.obtain_token(key)

    today = date.today()
    failed_days = 0
    with GarminPersonalApiClient(token.access_token) as client:
        for offset in range(args.days - 1, -1, -1):
            day = today - timedelta(days=offset)
            data = collect_day(client, day)
            write_atomic(Path(args.out) / f"{day.isoformat()}.json", data)
            n_err = len(data.get("_errors", {}))
            n_ok = sum(1 for k in data if k not in ("date", "_errors"))
            print(f"{day.isoformat()}: written ({n_ok} data sets ok, {n_err} failed)")
            if n_ok == 0:
                failed_days += 1
    return 1 if failed_days else 0


if __name__ == "__main__":
    sys.exit(main())
