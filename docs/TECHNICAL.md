# Flat Finder — Technical Documentation (`v1.1`)

This document describes the architecture, data pipelines, statistical models, frontend rendering, and operational considerations for Flat Finder.

---

## 1. Architecture Overview

Flat Finder is a **static-data-first** geospatial application: a Python offline pipeline collects, cleans, enriches, and merges real-estate and OpenStreetMap data into compact static JSON/GeoJSON/CSV bundles under `web/public/data/`, which are consumed identically by:

1. **Web Client (`web/src/`)** — Vite + MapLibre GL 5.6.0 SPA running all filtering client-side.
2. **MCP Server (`web/functions/mcp.js`)** — Cloudflare Pages Function exposing the dataset to AI assistants over Streamable HTTP.
3. **Terminal CLI (`cli/flatfinder.mjs`)** — Node.js CLI sharing `web/src/filters.js`.

```text
  Magicbricks (list + project pages) ──▶ pipeline/mb_crawl.py + mb_parse.py ──▶ mb_index.json / mb_projects.json
  OpenStreetMap Overpass API         ──▶ pipeline/osm_fetch.py              ──▶ osm_areas / osm_buildings / osm_pois
  Brochures / RERA / Floor Plans     ──▶ data/verified/<city>*.json         ─┐
                                                                             ▼
                                                                   pipeline/build_city.py
                                                                     (+ geo.py, pricing.py,
                                                                        rooms_model.py, verified.py)
                                                                             │
                                                                             ▼
                                                                   web/public/data/
                                                ┌────────────────────────────┼────────────────────────────┐
                                                ▼                            ▼                            ▼
                                         web/src/main.js             web/functions/mcp.js        cli/flatfinder.mjs
                                      (MapLibre GL + UI)          (Cloudflare Pages /mcp)          (Node.js CLI)
```

---

## 2. Repository Structure

| Path | Role |
| :--- | :--- |
| `data/cities.json` | City registry (`name`, `magicbricks` slug, `bbox` `[S, W, N, E]`, `center` `[lng, lat]`, `zoom`). |
| `data/verified/` | Hand-verified (`<city>.json`), Jev AI (`*-ai.json`), local OCR (`*-ocr.json`), brochure OCR (`*-brochures.json`), HRERA (`*-hrera.json`), and web-found (`*-found.json`) room data. |
| `pipeline/mb_crawl.py`, `mb_parse.py` | Polite cached Magicbricks crawler and `window.SERVER_PRELOADED_STATE_` parser. |
| `pipeline/osm_fetch.py` | Overpass API extractor with adaptive bbox tiling for residential polygons, building footprints, and POIs. |
| `pipeline/build_city.py` | Core ETL merger producing web JSON, GeoJSON shapes, CSV exports, and `cities.json`. |
| `pipeline/pricing.py` | Per-BHK buy/rent stats, rental-yield regression, outlier flagging, and missing-price estimation. |
| `pipeline/geo.py` | Planar metre-projection geometry helpers, point-in-polygon, and deterministic tower placement. |
| `pipeline/rooms_model.py` | Log-linear conservative lower-bound room-size model fitted on verified units. |
| `pipeline/verified.py` | Loader and unit parser (`feet'inches"`, `mm`) for hand-verified JSON files. |
| `pipeline/ocr.py`, `plan_ocr.py`, `brochure_ocr.py`, `found_ocr.py`, `hrera.py`, `jev_reader.py` | Phase 2 automated floor-plan/brochure/RERA reading scripts. |
| `web/src/` | Frontend modules (`main.js`, `map.js`, `filters.js`, `search.js`, `feed.js`, `style.css`). |
| `web/functions/mcp.js` | Streamable HTTP MCP server (`2025-06-18` protocol). |
| `cli/flatfinder.mjs` | CLI search tool sharing `web/src/filters.js`. |

---

## 3. Data Pipeline (`pipeline/`)

### 3.1 Magicbricks Crawl & Parse (`mb_crawl.py`, `mb_parse.py`)

- **Caching & politeness**: Every HTTP response is gzip-compressed and cached in `pipeline/cache/mb/<sha1>.html.gz` with a `1.0s` delay per request (`ThreadPoolExecutor(max_workers=3)` for project pages). Re-runs are resumable and read cached pages directly.
- **List crawl (`mb_crawl.py list <city>`)**: Fetches `https://www.magicbricks.com/residential-projects-in-<slug>-nprid/page-{n}`, extracts `totalCount`, and deduplicates by `psmid`.
- **Project crawl (`mb_crawl.py projects <city> [limit]`)**: Fetches each project page, writes checkpoints every 100 projects to `pipeline/out/<city>/mb_projects.json`, and parses `window.SERVER_PRELOADED_STATE_` for:
  - Coordinates (`psmLatitude`, `psmLongitude`), RERA ID (`reraId`), tower/unit counts, status, amenities.
  - Unit configs (`mUnitInfo` + `pdpUnitPricing` per-BHK `plan_images`).
  - Live sale/rent sample listings (`groupedResult`, `groupedRentResult`), sale/rent counts, ratings (`ratingBean`), non-sponsored deduplicated reviews (`projectReviews`), and 5-year quarterly price trends (`projectTrendsGraph`).

### 3.2 OpenStreetMap Extraction (`osm_fetch.py`)

Queries Overpass API mirrors (`overpass-api.de`, `lz4.overpass-api.de`, `z.overpass-api.de`, `overpass.private.coffee`) for:
1. **Residential areas**: `way["landuse"="residential"]["name"]` and `relation["landuse"="residential"]["name"]` (outer relation ways stitched via `ring_from_relation()`).
2. **Building footprints**: `way["building"]` with height extracted from `height` or `building:levels * 3.2`.
   - **Adaptive tiling (`tiles_of` + `fetch_buildings_tile`)**: For bboxes larger than `0.15°`, queries are split into cached `0.15°` tiles. If Overpass returns a 502/504/timeout/empty response on dense urban tiles (as occurs in central Bengaluru), the tile is marked with `<name>.split` and recursively subdivided into 4 quadrants down to `0.02°`, deduplicating ways by OSM `id`.
3. **POIs**: `park`, `metro` (`station=subway` / `subway=yes` / name contains `"metro"`), `rail` (`railway=station|halt`), `school`, `hospital`, and `shopping` (`shop=mall|supermarket`).

### 3.3 City Merge (`build_city.py`)

1. **Bbox filtering**: Keeps projects with valid `(lat, lng)` inside `cfg["bbox"]` expanded by `±0.15°`. Projects outside or lacking coordinates are counted in `counts.not_located`.
2. **Deduplication (`dedupe`)**: Groups projects by `frozenset(tokens(name))` (excluding `GENERIC` words like `residency`, `apartments`, city names) and merges listings within `400 m` (`geo.dist_m`), running in $O(N)$ expected time.
3. **Type classification (`kind_of`)**: Maps `config_text` or Magicbricks unit/type codes (`10002`/`10021`/`10022` → `apartment`, `10003` → `builder floor`, `10000` → `plot`, `10017` → `villa`, `10007`–`10009` → `commercial`), falling back to `infer_kind_from_name()` flagged with `kind_inferred: true`.
4. **Spatial indexing (`Grid`)**: Buckets OSM areas, buildings, and POIs into `0.01°` grid cells (~1.1 km).
   - `match_area()`: Associates a project with an OSM residential polygon containing its point or sharing non-generic name tokens within `300 m`, rejecting neighbourhood-wide polygons larger than `max(250,000 m², 3 * acres * 4047)`.
   - `shapes_for()`: Uses actual OSM building polygons inside the matched site (`shape: "osm"`), or generates deterministic tower footprints inside the OSM/circular site (`shape: "osm-site"` or `"generated"`, `geo.generate_towers()` using farthest-point sampling).
5. **Nearby POIs & Flat Finder Score (`0–10`)**:
   - Finds nearest POI distance (rounded to 10 m) and count within `1 km` up to `3 km`.
   - Score weights available components: `residents` (`rating * 2`, weight `0.5`), `nearby` (fraction of 5 reachability thresholds met: park `<= 500 m`, metro/rail `<= 1500 m`, school `<= 1000 m`, hospital `<= 2000 m`, shopping `<= 1500 m`, weight `0.3`), and `amenities` (`min(10, len(amenities) / 3)`, weight `0.2`).
6. **Payload split**: Heavy fields (`reviews`, `description`, `trend`, `ratings`, `images`) are popped into `<city>-details.json` and lazy-loaded only when a user opens a society card.

---

## 4. Pricing, Rental Yield & Outlier Model (`pricing.py`)

- **Live listing stats (`listing_stats`)**: Computes `median`, `min`, `max`, `n`, and median `psf` per `(society, BHK)` from `sale_listings` and `rent_listings`.
- **Rental yield (`fit_yields`)**: Collects `(society, BHK)` pairs having both buy and rent medians with plausible annual yield `0.5% < (rent * 12 / buy) < 12%`. Fits:
  - `locality_yield`: median yield for localities with `>= 4` pairs.
  - `bhk_yield`: city median per BHK (`>= 3` pairs).
  - `city_yield`: overall city median (fallback `3%`), plus `log_price_rent_correlation`.
- **Outlier flagging (`flag_outliers`)**: Flags listing medians (`p["flags"]`) without deleting them:
  - Median `> 8×` or `< 1/8×` of locality/city peers (`>= 5` peers), unless backed by a sane yield (`1.2%–6%`) or builder `price_min..price_max` (`0.6×..1.6×`).
  - Spread anomalies (`max > 8× median` or `min < median / 8`) tagged `*_range`.
  - Implausible annual yield (`> 10%` or `< 0.6%`) or outlier `psf` (`> 8×` or `< 1/8×` of peers).
  - Flagged cells render with `⚠` in the UI and are ignored by `priceFor()` during filtering, sorting, and yield estimation.
- **Cross-estimation (`add_estimates`)**: Fills missing `buy_est` from `rent * 12 / yield`, or from `unit_sqft * psf_fallback` (own median PSF → `psf_now` → locality median PSF with `>= 3` societies), then derives `rent_est = buy * yield / 12`.

---

## 5. Bedroom-Size Verification & Estimation

`build_city.py` merges bedroom sizes in strict precedence (higher tiers prevent lower tiers from overwriting a society):

1. **Hand-verified (`data/verified/<city>.json`, `verified.py`)**: Primary dimensions read from builder brochures or RERA plans with URL and page citation. Supports `feet'inches"` and `mm` (`÷ 304.8`). `rooms_complete` is true only if not `smallest_only` and (`others_larger` or `len(bedrooms) >= bhk`).
2. **Floor plan image OCR (`plan_ocr.py` + `ocr.py`)**: Runs tiled (`1600 px`, 20% overlap) OCR, parses `ft-in` / `mm` / `m` dimensions, pairs each size box to its nearest room label (`bedrooms_from_boxes()`), drops `< 8 ft` mis-pairings, and cross-checks against Jev (`<= 2 in` tolerance on `min_short`).
3. **Brochure & RERA PDF OCR (`brochure_ocr.py`, `hrera.py`, `found_ocr.py`)**: Two-pass `pdftoppm` rendering (`60 dpi` scan → `220 dpi` tiled OCR on candidate plan pages). Marked `rooms_complete: false` since a single PDF page may contain multiple unit types.
4. **AI fallback (`jev_reader.py`)**: Calls TypeSafe `jev-latest` with typed questions (`is_plan`, `bhk`, `min_short` in 3-inch options, plus `long_lb` / `area_lb` yes/no ladders at `0.75` / `0.3` confidence). Never promoted above `"likely"`.
5. **Size lower bound (`rooms_model.py`)**: When `>= 8` complete verified unit types exist, fits OLS of `min_short` and `min_area` on `ln(super_sqft / bhk)` (converting `carpet_sqft * 1.35` if needed), subtracts the maximum positive residual across the training set so the curve never overstates a verified unit, and caps extrapolation at `1,600 sq ft / BHK`.

---

## 6. Frontend, Filtering, MCP & CLI

### 6.1 Filter Engine (`web/src/filters.js`)
- Verdicts are ordered by `RANK`: `match (4) > likely (3) > probable (2) > unknown (1) > no (0)`.
- `roomPasses([short, long], {a, b})` is orientation-free (`short >= min(a,b)` and `long >= max(a,b)`).
- A society's verdict is the highest-ranking verdict across its matching-BHK units (`matchSociety`).

### 6.2 Map Rendering (`web/src/map.js`)
- MapLibre GL (`projection: 'globe'`) using `promoteId: 'sid'` on `shapes` (GeoJSON) and `pts` (centroids).
- Base modes: `night` (Esri World Imagery desaturated + OpenFreeMap roads), `streets` (dark vector street map via `tiles.openfreemap.org/planet`), and `light` (day palette).
- Match states update dynamically via `map.setFeatureState(...)` without re-uploading GeoJSON geometry.

### 6.3 MCP Server (`web/functions/mcp.js`)
Stateless Cloudflare Pages Function at `/mcp` reading `env.ASSETS.fetch(/data/<city>.json)` and exposing:
- `search_societies` (multi-filter search + `within_km_of` haversine distance + custom `nearby_within_m` + sorting + pagination up to 200)
- `breakdown` (aggregate counts, median price/rent/size/rating grouped by `locality`, `bhk`, `type`, `status`, `developer`, `amenity`, `metro_distance`, `rent_band`, `price_band`)
- `list_localities`
- `get_society`
- `compare_societies`

---

## 7. Bengaluru Phase 1 Metrics & Phase 2 Notes

### Phase 1 Status (Commit `c535d2c`)
- Indexed `29,224` Magicbricks projects; crawled the top `8,000` project detail pages.
- Built `7,785` societies (`42,457` sale listings, `10,574` rent listings, `945` OSM building-matched societies, `105` OSM site-matched, `6,735` generated shapes).
- Output sizes: `bangalore.json` (`33.4 MB`), `bangalore-details.json` (`17.2 MB`), `bangalore-shapes.geojson` (`12.7 MB`), `bangalore-societies.csv` (`4.9 MB`), `bangalore-units.csv` (`6.0 MB`).

### Considerations for Phase 2 & Deployment
1. **Windows OCR Compatibility**: `pipeline/ocr.py`, `plan_ocr.py`, `brochure_ocr.py`, and `found_ocr.py` currently import macOS `Vision` / `Quartz` (`pyobjc`), and `jev_reader.py` uses macOS `sips`. On Windows, Phase 2 requires replacing `ocr.ocr(path)` with a cross-platform engine (e.g., `rapidocr-onnxruntime` or `easyocr` returning normalized `(text, cx, cy, height, conf)` tuples) and using `Pillow` for image resizing + Poppler (`pdftoppm`) for PDFs.
2. **Karnataka RERA**: `pipeline/hrera.py` targets `haryanarera.gov.in` only; Bengaluru bedroom data will come from Magicbricks `plan_links`, `brochure_url` PDFs, web-found plans, and hand-verified `data/verified/bangalore.json` (note `>= 8` verified unit types unlock `rooms_model.py` `"probable"` estimates city-wide).
3. **Cloudflare Pages 25 MiB Limit**: `bangalore.json` (`33.4 MB`) currently exceeds Cloudflare Pages' `25 MiB` static asset limit, largely due to repeated `p["url"]` strings in `unit_types` (~`7.8 MB`) and `"Unit type listed"` events (`events`, ~`8.9 MB`). Deduplicating or moving unit-list events to `-details.json` will bring `bangalore.json` well below `25 MiB` before hosting on Pages.
