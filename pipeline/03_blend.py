"""Blend the two climate pulls into one homogeneous district climatology.

- MERRA-2 (NASA POWER) covers all districts.
- ERA5 (Open-Meteo) covers the 205 districts fetched before the free tier rate-limited us.
- We estimate a per-month temperature offset and a rainfall ratio from those 205
  overlapping districts and apply the correction field to every district, so the map is
  one consistent product rather than a source mosaic.

Output: data/climate.json  {"<id>": {"rain":[12 mm/month], "temp":[12 C], "src":...}}
"""
import json
import os
from statistics import median

MONTH_DAYS = [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
GEO = "data/districts.geojson"
POWER = "data/cache_power"
ERA5 = "data/cache_climate"
OUT = "data/climate.json"
META = "data/climate_correction.json"


def main():
    geo = json.load(open(GEO, encoding="utf-8"))
    feats = geo["features"]

    power = {}
    for ft in feats:
        path = os.path.join(POWER, f"{ft['properties']['id']}.json")
        if not os.path.exists(path):
            raise SystemExit(f"missing POWER cache for district {ft['properties']['id']} — run 02_climate.py")
        power[ft["properties"]["id"]] = json.load(open(path))

    pairs = []
    for ft in feats:
        did = ft["properties"]["id"]
        epath = os.path.join(ERA5, f"{did}.json")
        if os.path.exists(epath):
            pairs.append((json.load(open(epath)), power[did]))

    temp_bias = [0.0] * 12
    rain_ratio = [1.0] * 12
    if pairs:
        for m in range(12):
            temp_bias[m] = round(median(e["temp"][m] - p["temp"][m] for e, p in pairs), 2)
            ratios = []
            for e, p in pairs:
                pmonth = p["rain_mm_day"][m] * MONTH_DAYS[m]
                if pmonth > 5:  # skip near-dry months, the ratio explodes there
                    ratios.append(e["rain"][m] / pmonth)
            if ratios:
                rain_ratio[m] = round(min(2.0, max(0.5, median(ratios))), 3)

    out = {}
    for ft in feats:
        did = ft["properties"]["id"]
        p = power[did]
        out[str(did)] = {
            "rain": [round(p["rain_mm_day"][m] * MONTH_DAYS[m] * rain_ratio[m], 1) for m in range(12)],
            "temp": [round(p["temp"][m] + temp_bias[m], 1) for m in range(12)],
            "elevation_m": p["elevation_m"],
            "src": "era5" if os.path.exists(os.path.join(ERA5, f"{did}.json")) else "merra2_bc",
        }

    json.dump(out, open(OUT, "w", encoding="utf-8"), separators=(",", ":"))
    json.dump(
        {
            "overlap_districts": len(pairs),
            "temp_bias_era5_minus_merra": temp_bias,
            "rain_ratio_era5_over_merra": rain_ratio,
        },
        open(META, "w", encoding="utf-8"),
        indent=1,
    )
    print(f"overlap={len(pairs)} districts")
    print("temp bias by month (ERA5 - MERRA2, degC):", temp_bias)
    print("rain ratio by month (ERA5 / MERRA2):", rain_ratio)
    print(f"wrote {OUT} for {len(out)} districts")


if __name__ == "__main__":
    main()
