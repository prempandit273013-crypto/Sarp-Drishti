"""Fetch a monthly rainfall/temperature climatology for every district centroid.

Source: NASA POWER climate API (MERRA-2 reanalysis), 1991-2020 monthly climatology,
community AG. Free, no key, one point per request, cached per district.

Open-Meteo/ERA5 was the first choice and 205 districts were pulled from it before the
free tier rate-limited the client; pipeline/03_blend.py uses those 205 overlapping
districts to bias-correct the MERRA-2 temperature field (MERRA-2 runs warm over India
in the pre-monsoon).

Output: data/cache_power/<id>.json  {"rain_mm_day":[12], "temp":[12], "elevation_m":..}
"""
import json
import os
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor

GEO = "data/districts.geojson"
CACHE = "data/cache_power"
MONTHS = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"]
WORKERS = 4
os.makedirs(CACHE, exist_ok=True)


def fetch(ft, tries=5):
    p = ft["properties"]
    url = (
        "https://power.larc.nasa.gov/api/temporal/climatology/point"
        f"?parameters=PRECTOTCORR,T2M&community=AG"
        f"&longitude={p['lon']:.4f}&latitude={p['lat']:.4f}"
        "&format=JSON&start=1991&end=2020"
    )
    last = None
    for attempt in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "sarp-drishti/1.0"})
            with urllib.request.urlopen(req, timeout=90) as r:
                data = json.loads(r.read().decode())
            par = data["properties"]["parameter"]
            fill = data.get("header", {}).get("fill_value", -999.0)
            rain = [par["PRECTOTCORR"][m] for m in MONTHS]
            temp = [par["T2M"][m] for m in MONTHS]
            if any(v == fill for v in rain + temp):
                raise ValueError("fill value in response")
            return {
                "rain_mm_day": [round(v, 2) for v in rain],
                "temp": [round(v, 2) for v in temp],
                "elevation_m": data["geometry"]["coordinates"][2],
            }
        except Exception as exc:  # noqa: BLE001
            last = exc
            time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"district {p['id']} failed: {last}")


def one(ft):
    did = ft["properties"]["id"]
    path = os.path.join(CACHE, f"{did}.json")
    if os.path.exists(path):
        return did, None
    return did, fetch(ft)


def main():
    geo = json.load(open(GEO, encoding="utf-8"))
    feats = geo["features"]
    todo = [f for f in feats if not os.path.exists(os.path.join(CACHE, f"{f['properties']['id']}.json"))]
    print(f"{len(feats)} districts, {len(todo)} to fetch", flush=True)
    done = 0
    t0 = time.time()
    failed = []
    with ThreadPoolExecutor(max_workers=WORKERS) as ex:
        for did, data in ex.map(one, todo):
            if data is None:
                continue
            with open(os.path.join(CACHE, f"{did}.json"), "w") as fh:
                json.dump(data, fh)
            done += 1
            if done % 25 == 0 or done == len(todo):
                print(f"{done}/{len(todo)} fetched  {time.time()-t0:.0f}s", flush=True)
    missing = [f["properties"]["id"] for f in feats if not os.path.exists(os.path.join(CACHE, f"{f['properties']['id']}.json"))]
    print(f"missing={len(missing)}", flush=True)
    return 0 if not missing else 1


if __name__ == "__main__":
    sys.exit(main())
