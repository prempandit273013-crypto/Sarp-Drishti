# Sarp-Drishti

**Snakebite risk forecasting and antivenom pre-positioning for India.**

India records an estimated 58,000 snakebite deaths and ~1.2 million envenomings a year, overwhelmingly in rural districts — and antivenom is chronically unavailable exactly where and when the burden lands. Sarp-Drishti forecasts month-level bite risk for all 594 districts and then answers the operational question that follows: *given a fixed antivenom budget, where should the vials physically sit?*

Open `index.html` (served over HTTP, see below) — no build step, no runtime dependencies.

---

## What it does

1. **Monthly district risk.** Each district's annual burden is spread across the year by three drivers: lagged rainfall (prey flush, flooded burrows, field flooding), a unimodal temperature activity curve, and the state's transplanting/harvest calendar.
2. **Hotspot map.** Choropleth of expected envenomings, per-capita rate, or unreached demand, for any month, with a play control to step through the year.
3. **Antivenom allocation.** A fixed annual vial budget is placed across district stores either *status quo* (per head of population) or *optimised* (water-filling on marginal deaths averted, respecting last-mile transport loss and per-store expiry caps). The delta is the headline: same vials, different map.
4. **Exportable plan.** Per-district vials, coverage, last-mile loss and depot distance as CSV.

## Model

**Level.** `annual_cases_d = state_burden_weight × population_d × wetness_multiplier_d`, with state weights rescaled so the national total matches the published anchor. Within a state, burden is redistributed across districts by population and rainfall.

**Season.** `cases_d,m ∝ annual_cases_d × f_rain(m) × f_temp(m) × f_ag(m)`, where

- `f_rain = exp(β · z[log(1 + rain_{m-lag})])`, standardised against each district's own climatology
- `f_temp = exp(−½((T_m − T_opt)/width)²)`, rescaled to annual mean 1
- `f_ag = 1 + w · (crop_calendar_m − mean(crop_calendar))`

**Antivenom.** `need_d = cases_d × 10 vials × (1 + wastage)`. Delivered stock converts to treated patients through a saturating response, `treated = cases · (1 − e^{−delivered / (need · saturation)})`, and loses `last_mile_loss` on the way out from the state depot. The optimiser equalises marginal deaths averted per vial by binary search on the shadow price.

Every constant (rainfall elasticity, temperature optimum, CFRs, saturation, caps) is exposed as a live control in **Model parameters**.

## Data

| Layer | Source | Notes |
|---|---|---|
| District boundaries | GADM district polygons via `geohacker/india` | 594 districts, c.2014 — Telangana sits inside Andhra Pradesh |
| Population | Census of India 2011 (PCA, district totals) | 498 matched by name; 96 filled from state density |
| Rainfall, temperature | MERRA-2 monthly climatology via NASA POWER (1991–2020), bias-corrected against ERA5 via Open-Meteo | ERA5 was the first pull and rate-limited at 205 districts; those are used to derive a per-month temperature offset and rainfall ratio applied across all districts |
| Burden anchors | Suraweera et al., *eLife* 2020 | 58,000 deaths, ~1.2M envenomings/yr |
| Crop calendars | Curated state agro-zones | Five zones, transplanting and harvest windows |
| Dosing | WHO SEARO snakebite management | 10-vial polyvalent initial dose |
| Case fatality | Structural assumption | 6% untreated / 0.5% treated, calibrated so the status-quo plan reproduces the 58,000-death anchor at the default budget |

## Run it

```bash
python -m http.server 8123
# open http://127.0.0.1:8123
```

Rebuild the data layer (only needed if you change the inputs):

```bash
python pipeline/01_geo.py       # simplify polygons, centroids, population join
python pipeline/02_climate.py   # NASA POWER climatology, one point per district, resumable
python pipeline/03_blend.py     # ERA5 bias correction -> data/climate.json
```

`data/raw/` holds the downloaded source files; `data/cache_climate/` caches each district's climatology so the fetch resumes after a rate-limit or interruption.

## Limits — read before quoting a number

- District totals are **modelled disaggregation, not measurement**. India has no routine district snakebite surveillance.
- Seasonality coefficients are expert-set and uncalibrated. The right next step is fitting them against HMIS/NVBDCP monthly case counts in states that publish them.
- The within-state rainfall → snake-density gradient is a hypothesis, not a fitted effect.
- The antivenom response curve, CFRs and last-mile loss function are structural assumptions. They are transparent and adjustable precisely so they can be argued with.
- 2014-era boundaries: districts created since (and all of Telangana) are not represented individually.

The interface is built so each of those can be replaced piece by piece: load a GBD or NVBDCP district extract into the calibration table and the same screen becomes an operational tool.
