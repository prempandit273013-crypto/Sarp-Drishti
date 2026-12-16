"""Build the district geometry + population layer.

Input : data/raw/india_district.geojson  (GADM 2.8-style district polygons, 594 features)
        data/raw/district_population_2011.csv (Census 2011 district population)
Output: data/districts.geojson  (simplified polygons + centroid + area + population)

Boundaries are c.2014 vintage: Telangana districts sit inside Andhra Pradesh and
newer districts (post-2014 splits) are absent. Population comes from Census 2011.
"""
import csv
import difflib
import json
import math
import re
import sys

RAW_GEO = "data/raw/india_district.geojson"
RAW_POP = "data/raw/district_population_2011.csv"
OUT = "data/districts.geojson"

STATE_ALIASES = {
    "Orissa": "Odisha (Orissa)",
    "Uttaranchal": "Uttarakhand",
    "Andaman and Nicobar": "Andaman & Nicobar Islands",
    "Dadra and Nagar Haveli": "Dadra & Nagar Haveli",
    "Daman and Diu": "Daman & Diu",
    "Jammu and Kashmir": "Jammu & Kashmir",
    "Puducherry": "Puducherry (Pondicherry)",
    "Delhi": "Delhi",
}


def norm(s):
    s = (s or "").lower()
    s = s.replace("&", " and ")
    s = re.sub(r"\((orissa|pondicherry)\)", " ", s)
    s = re.sub(r"\b(district|dist|rural|urban|north|south|east|west)\b", " ", s)
    s = re.sub(r"[^a-z0-9]+", "", s)
    return s


def ring_area(ring):
    """Signed planar area in deg^2 (x scaled by cos(lat))."""
    if len(ring) < 3:
        return 0.0
    lat0 = sum(p[1] for p in ring) / len(ring)
    k = math.cos(math.radians(lat0))
    a = 0.0
    for i in range(len(ring) - 1):
        x1, y1 = ring[i][0] * k, ring[i][1]
        x2, y2 = ring[i + 1][0] * k, ring[i + 1][1]
        a += x1 * y2 - x2 * y1
    return abs(a) / 2.0


def perp(p, a, b):
    (x1, y1), (x2, y2), (x, y) = a, b, p
    dx, dy = x2 - x1, y2 - y1
    if dx == 0 and dy == 0:
        return math.hypot(x - x1, y - y1)
    t = ((x - x1) * dx + (y - y1) * dy) / (dx * dx + dy * dy)
    t = max(0.0, min(1.0, t))
    return math.hypot(x - (x1 + t * dx), y - (y1 + t * dy))


def rdp(pts, eps):
    if len(pts) < 3:
        return pts
    dmax, idx = 0.0, 0
    for i in range(1, len(pts) - 1):
        d = perp(pts[i], pts[0], pts[-1])
        if d > dmax:
            dmax, idx = d, i
    if dmax > eps:
        left = rdp(pts[: idx + 1], eps)
        right = rdp(pts[idx:], eps)
        return left[:-1] + right
    return [pts[0], pts[-1]]


def simplify_ring(ring, eps):
    closed = ring[0] == ring[-1]
    pts = ring[:-1] if closed else ring
    if len(pts) < 4:
        return None
    # split at the two extreme points so a ring is not collapsed by RDP
    mid = max(range(len(pts)), key=lambda i: (pts[i][0] - pts[0][0]) ** 2 + (pts[i][1] - pts[0][1]) ** 2)
    a = rdp(pts[: mid + 1], eps)
    b = rdp(pts[mid:] + [pts[0]], eps)
    out = a[:-1] + b
    if len(out) < 4:
        return None
    out = [[round(x, 3), round(y, 3)] for x, y in out]
    out.append(out[0])
    # de-dupe consecutive duplicates created by rounding
    clean = [out[0]]
    for p in out[1:]:
        if p != clean[-1]:
            clean.append(p)
    if len(clean) < 4:
        return None
    return clean


def main():
    geo = json.load(open(RAW_GEO, encoding="utf-8"))

    pop = {}
    state_rows = {}
    with open(RAW_POP, encoding="utf-8-sig") as fh:
        for row in csv.DictReader(fh):
            st, dist = row["State"].strip(), row["District"].strip()
            if not st or not dist or st == "State":
                continue
            try:
                p = int(row["Population in 2011"])
            except (KeyError, ValueError):
                continue
            pop[(norm(st), norm(dist))] = p
            state_rows.setdefault(norm(st), []).append((norm(dist), p))

    features = []
    matched = 0
    for i, ft in enumerate(geo["features"]):
        props = ft["properties"]
        name = (props.get("NAME_2") or "").strip()
        state = (props.get("NAME_1") or "").strip()
        geom = ft["geometry"]
        if not geom:
            continue
        polys = geom["coordinates"] if geom["type"] == "MultiPolygon" else [geom["coordinates"]]

        out_polys = []
        for poly in polys:
            rings = []
            for j, ring in enumerate(poly):
                eps = 0.015 if j == 0 else 0.03
                s = simplify_ring(ring, eps)
                if s is None:
                    continue
                if j > 0 and ring_area(s) < 0.002:
                    continue  # drop slivers / small islands
                rings.append(s)
            if rings:
                out_polys.append(rings)
        if not out_polys:
            continue

        # centroid + area from the largest part
        biggest = max(out_polys, key=lambda p: ring_area(p[0]))
        main = biggest[0]
        lat0 = sum(p[1] for p in main) / len(main)
        kx = 111.32 * math.cos(math.radians(lat0))
        a = 0.0
        cx = 0.0
        cy = 0.0
        for n in range(len(main) - 1):
            x1, y1 = main[n][0] * kx, main[n][1] * 110.57
            x2, y2 = main[n + 1][0] * kx, main[n + 1][1] * 110.57
            cross = x1 * y2 - x2 * y1
            a += cross
            cx += (x1 + x2) * cross
            cy += (y1 + y2) * cross
        a /= 2.0
        if abs(a) < 1e-6:
            lon = sum(p[0] for p in main) / len(main)
            lat = lat0
            area_km2 = 100.0
        else:
            cx /= 6.0 * a
            cy /= 6.0 * a
            lon = cx / kx
            lat = cy / 110.57
            area_km2 = abs(a)

        # population join
        st_key = STATE_ALIASES.get(state, state)
        key = (norm(st_key), norm(name))
        population = pop.get(key)
        estimated = False
        if population is None:
            cands = difflib.get_close_matches(norm(name), [d for d, _ in state_rows.get(norm(st_key), [])], n=1, cutoff=0.86)
            if cands:
                for d, p in state_rows[norm(st_key)]:
                    if d == cands[0]:
                        population = p
                        break
        if population:
            matched += 1
        else:
            population = 0
            estimated = True

        features.append(
            {
                "type": "Feature",
                "geometry": {"type": "MultiPolygon", "coordinates": out_polys},
                "properties": {
                    "id": i,
                    "name": name,
                    "state": st_key,
                    "lat": round(lat, 4),
                    "lon": round(lon, 4),
                    "area_km2": round(area_km2, 1),
                    "pop": population,
                    "pop_estimated": estimated,
                },
            }
        )

    # fill missing populations from state average density
    by_state = {}
    for ft in features:
        p = ft["properties"]
        if p["pop"]:
            by_state.setdefault(p["state"], []).append(p)
    for ft in features:
        p = ft["properties"]
        if p["pop"]:
            continue
        peers = by_state.get(p["state"], [])
        if peers:
            density = sum(q["pop"] for q in peers) / max(1e-6, sum(q["area_km2"] for q in peers))
        else:
            density = 350.0
        p["pop"] = int(max(8000, p["area_km2"] * density))

    # GADM artifact: a coastal sliver polygon can repeat a district name inside the
    # wrong state (e.g. Junagadh appearing under Daman & Diu). Keep the largest part.
    unique = {}
    for ft in features:
        key = ft["properties"]["name"].strip().lower()
        cur = unique.get(key)
        if cur is None or ft["properties"]["area_km2"] > cur["properties"]["area_km2"]:
            unique[key] = ft
    dropped = len(features) - len(unique)
    features = sorted(unique.values(), key=lambda f: f["properties"]["id"])
    if dropped:
        print(f"dropped {dropped} duplicate-name sliver features")

    out = {"type": "FeatureCollection", "features": features}
    with open(OUT, "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False, separators=(",", ":"))
    total_pop = sum(f["properties"]["pop"] for f in features)
    print(f"districts={len(features)} census_matched={matched} estimated={len(features)-matched}")
    print(f"population_total={total_pop:,} (Census 2011 national = 1,210,854,977)")
    print(f"wrote {OUT} {round(len(json.dumps(out))/1e6,2)} MB")


if __name__ == "__main__":
    sys.exit(main())
