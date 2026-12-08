# Flat Finder (`v1.1`)

Every housing society in a city on one interactive 3D map. Filter by the smallest bedroom you can live with, unit size, BHK, buy or rent budget, amenities, and nearby places — with every number linked back to its source.

## Cities

- **Gurugram** — ~2,700 projects from Magicbricks, OpenStreetMap outlines, and bedroom sizes verified from builder brochures, floor plans, and HRERA filings.
- **Bengaluru (Phase 1)** — `7,785` societies mapped (from the first `8,000` of `29,224` Magicbricks projects), `42,457` homes for sale, `10,574` for rent, `2,979` residential areas, and `5,813` nearby POIs from OpenStreetMap. *(Phase 2 will add Bengaluru bedroom-size extraction from floor plans and brochures.)*

## Map Legend

- **Bright**: Matches your search.
- **Amber**: Likely match (rooms read so far pass, not all bedrooms read yet).
- **Muted gold**: Probably fits (estimated lower bound from unit size; floor plan unread).
- **Faint outline**: Not checked yet (no room-size data).
- **Dark**: Does not match.

## Quick Start

### 1. Run the web app

```bash
cd web
npm install
npm run dev
```

Open:
- Bengaluru: `http://localhost:5173/?city=bangalore`
- Gurugram: `http://localhost:5173/?city=gurgaon`

Useful URL flags: `?map=streets` or `?map=light`, `?nointro` (skip globe fly-in), `?open=<society_id>`, `?list=id1,id2`.

### 2. Run the data pipeline (Python 3.9+, stdlib only for Phase 1)

```bash
cd pipeline
python mb_crawl.py list bangalore
python mb_crawl.py projects bangalore 8000
python osm_fetch.py bangalore
python build_city.py bangalore
```

### 3. Tests

```bash
cd web
npx vitest run src
```

## Features

- **Buy & Rent medians + estimates**: Live Magicbricks listing medians per BHK, outlier typo flagging (`⚠`), and locality/city rental-yield cross-estimates (`~`).
- **3D & Street Maps**: Night satellite view, dark street map, and day map powered by MapLibre GL, Esri World Imagery, and OpenFreeMap.
- **Exports & Saved Lists**: Star or paste society names, share via URL, and export matching societies or full city datasets as CSV (`/data/<city>-societies.csv`, `/data/<city>-units.csv`).
- **Terminal CLI & MCP Server**: Query the same filter engine from `cli/flatfinder.mjs` or via the Cloudflare Pages MCP endpoint (`web/functions/mcp.js`).

## Documentation

- [Technical Documentation](docs/TECHNICAL.md) — system architecture, pipeline stages, Overpass tiling, pricing/yield math, room-size OCR/verification, frontend rendering, MCP server, and Phase 2 notes.

## Sources & License

Data from Magicbricks project pages, OpenStreetMap contributors (ODbL), Esri World Imagery, OpenFreeMap, HRERA Gurugram, and builder brochures. Licensed under MIT.
