"""Fetch residential areas and building footprints for a city bbox from Overpass, once.

usage: python osm_fetch.py <city>  -> out/<city>/osm_areas.geojson, out/<city>/osm_buildings.geojson
"""
import json
import pathlib
import sys
import time
import urllib.parse
import urllib.request

ROOT = pathlib.Path(__file__).parent
CACHE = ROOT / "cache" / "osm"
OUT = ROOT / "out"
CITIES = json.loads((ROOT.parent / "data" / "cities.json").read_text(encoding="utf-8"))
CITY = next((a for a in sys.argv[1:] if a in CITIES), "gurgaon")
BBOX = tuple(CITIES[CITY]["bbox"])  # south, west, north, east
OUT = OUT / CITY
CACHE = CACHE / CITY
MIRRORS = [
    "https://overpass-api.de/api/interpreter",
    "https://lz4.overpass-api.de/api/interpreter",
    "https://z.overpass-api.de/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
]


def overpass(query, name, rounds=2):
    CACHE.mkdir(parents=True, exist_ok=True)
    f = CACHE / f"{name}.json"
    if f.exists():
        return json.loads(f.read_text(encoding="utf-8"))
    body = urllib.parse.urlencode({"data": query}).encode()
    for i, url in enumerate(MIRRORS * rounds):
        try:
            req = urllib.request.Request(url, data=body, headers={"User-Agent": "flat-finder/0.1"})
            raw = urllib.request.urlopen(req, timeout=150).read()
            data = json.loads(raw)
            if "elements" not in data or ("remark" in data and "error" in str(data["remark"]).lower()):
                raise ValueError(data.get("remark") or "missing elements")
            f.write_bytes(raw)
            print(f"  fetched {name}: {len(data['elements'])} elements", flush=True)
            time.sleep(6)
            return data
        except Exception as e:
            print("mirror failed", url, e, flush=True)
            time.sleep(15 * (1 + i // len(MIRRORS)))
    raise RuntimeError(f"all Overpass mirrors failed for {name}")


def fetch_buildings_tile(ts, tw, tn, te, name):
    """Fetch buildings for a tile, subdividing into quadrants if Overpass rejects/times out on dense areas."""
    f = CACHE / f"{name}.json"
    if f.exists():
        return [json.loads(f.read_text(encoding="utf-8"))]
    split_mark = CACHE / f"{name}.split"
    if not split_mark.exists():
        try:
            data = overpass(f'[out:json][timeout:120];way["building"]({ts},{tw},{tn},{te});out geom;', name, rounds=2)
            return [data]
        except Exception as e:
            if (tn - ts) <= 0.02 and (te - tw) <= 0.02:
                raise
            print(f"splitting tile {name} ({ts},{tw},{tn},{te}) after error: {e}", flush=True)
            split_mark.write_text("1", encoding="utf-8")
    tm = round((ts + tn) / 2, 5)
    wm = round((tw + te) / 2, 5)
    out = []
    for a, b, c, d in ((ts, tw, tm, wm), (ts, wm, tm, te), (tm, tw, tn, wm), (tm, wm, tn, te)):
        sub = f"b_{a:.4f}_{b:.4f}_{c:.4f}_{d:.4f}"
        out.extend(fetch_buildings_tile(a, b, c, d, sub))
    return out


def tiles_of(bbox, step=0.15):
    """Split large city bboxes into cached Overpass tiles so building queries do not time out."""
    s, w, n, e = bbox
    if (n - s) <= step and (e - w) <= step:
        return [(bbox, "")]
    tiles = []
    lat, iy = s, 0
    while lat < n - 1e-9:
        lat2 = min(n, round(lat + step, 4))
        lng, ix = w, 0
        while lng < e - 1e-9:
            lng2 = min(e, round(lng + step, 4))
            tiles.append(((lat, lng, lat2, lng2), f"_{iy}_{ix}"))
            lng, ix = lng2, ix + 1
        lat, iy = lat2, iy + 1
    return tiles


def _pts(geom):
    return [(round(p["lon"], 6), round(p["lat"], 6)) for p in geom]


def ring_from_relation(el):
    """Join a multipolygon relation's outer member ways into closed rings."""
    segs = [_pts(m["geometry"]) for m in el.get("members", []) if m.get("role") == "outer" and m.get("geometry")]
    rings = []
    while segs:
        ring = segs.pop(0)
        changed = True
        while ring[0] != ring[-1] and changed:
            changed = False
            for i, s in enumerate(segs):
                if s[0] == ring[-1]:
                    ring += s[1:]
                elif s[-1] == ring[-1]:
                    ring += s[::-1][1:]
                elif s[-1] == ring[0]:
                    ring = s[:-1] + ring
                elif s[0] == ring[0]:
                    ring = s[::-1][:-1] + ring
                else:
                    continue
                segs.pop(i)
                changed = True
                break
        if ring[0] != ring[-1]:
            ring.append(ring[0])
        if len(ring) >= 4:
            rings.append(ring)
    return rings


def height_of(tags):
    try:
        if tags.get("height"):
            return float(str(tags["height"]).split()[0])
        if tags.get("building:levels"):
            return float(tags["building:levels"]) * 3.2
    except ValueError:
        pass
    return None


def main():
    s, w, n, e = BBOX
    bb = f"({s},{w},{n},{e})"
    areas = overpass(f'[out:json][timeout:280];(way["landuse"="residential"]["name"]{bb};relation["landuse"="residential"]["name"]{bb};);out geom;', "areas")
    feats = []
    for el in areas["elements"]:
        rings = ring_from_relation(el) if el["type"] == "relation" else [_pts(el["geometry"])]
        for r in rings:
            feats.append({"type": "Feature", "properties": {"osm": f"{el['type']}/{el['id']}", "name": el["tags"]["name"]},
                          "geometry": {"type": "Polygon", "coordinates": [r]}})
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "osm_areas.geojson").write_text(json.dumps({"type": "FeatureCollection", "features": feats}), encoding="utf-8")
    print("areas", len(feats))

    bf, seen_blds = [], set()
    tiles = tiles_of(BBOX)
    for idx, ((ts, tw, tn, te), suffix) in enumerate(tiles, 1):
        print(f"buildings tile {idx}/{len(tiles)} ({ts},{tw},{tn},{te})", flush=True)
        for blds in fetch_buildings_tile(ts, tw, tn, te, f"buildings{suffix}"):
            for el in blds["elements"]:
                if "geometry" not in el or el["id"] in seen_blds:
                    continue
                seen_blds.add(el["id"])
                r = _pts(el["geometry"])
                if r[0] != r[-1]:
                    r.append(r[0])
                bf.append({"type": "Feature", "properties": {"osm": el["id"], "h": height_of(el.get("tags", {}))},
                           "geometry": {"type": "Polygon", "coordinates": [r]}})
    (OUT / "osm_buildings.geojson").write_text(json.dumps({"type": "FeatureCollection", "features": bf}), encoding="utf-8")
    print("buildings", len(bf))


POI_QUERY = """[out:json][timeout:280];(
  way["leisure"="park"]{bb};relation["leisure"="park"]{bb};node["leisure"="park"]{bb};
  node["railway"="station"]{bb};node["station"="subway"]{bb};node["railway"="halt"]{bb};
  node["amenity"="school"]{bb};way["amenity"="school"]{bb};
  node["amenity"="hospital"]{bb};way["amenity"="hospital"]{bb};
  node["shop"="mall"]{bb};way["shop"="mall"]{bb};way["shop"="supermarket"]{bb};node["shop"="supermarket"]{bb};
);out center tags;"""


def poi_kind(t):
    if t.get("leisure") == "park":
        return "park"
    if t.get("station") == "subway" or "metro" in (t.get("name") or "").lower() or t.get("subway") == "yes":
        return "metro"
    if t.get("railway") in ("station", "halt"):
        return "rail"
    if t.get("amenity") in ("school", "hospital"):
        return t["amenity"]
    if t.get("shop") in ("mall", "supermarket"):
        return "shopping"
    return None


def fetch_pois():
    s, w, n, e = BBOX
    data = overpass(POI_QUERY.replace("{bb}", f"({s},{w},{n},{e})"), "pois")
    out = []
    for el in data["elements"]:
        c = el.get("center") or ({"lat": el["lat"], "lon": el["lon"]} if "lat" in el else None)
        k = poi_kind(el.get("tags", {}))
        if c and k:
            out.append({"k": k, "name": el.get("tags", {}).get("name"), "lng": round(c["lon"], 5), "lat": round(c["lat"], 5)})
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "osm_pois.json").write_text(json.dumps(out), encoding="utf-8")
    from collections import Counter
    print("pois", Counter(p["k"] for p in out))


if __name__ == "__main__":
    if "pois" in sys.argv:
        fetch_pois()
    else:
        main()
        fetch_pois()
