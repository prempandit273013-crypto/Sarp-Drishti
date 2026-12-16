/**
 * Sarp-Drishti risk model
 * -----------------------
 * Two-stage, deliberately transparent:
 *
 *  1. LEVEL  — annual envenomings per district
 *     state burden weight (literature-informed, rescaled to the national anchor)
 *     x district population
 *     x eco multiplier (wetter districts carry more snakes, within a state)
 *
 *  2. SEASON — how that annual burden is spread across the 12 months
 *     rainfall (lagged, standardised per district)   -> prey/amphibian flush, flooded burrows
 *     temperature (unimodal activity curve)          -> snake activity window
 *     agricultural field-exposure calendar (state)   -> transplanting / harvest hand-work
 *
 * State anchors set the level; climate sets the shape. That split is what makes the
 * model usable before district-level surveillance exists, and every constant is
 * exposed in the app so a GBD / NVBDCP extract can replace it.
 */

export const DEFAULT_PARAMS = {
  rainSensitivity: 0.55,   // log-rainfall elasticity (0 = no rainfall effect)
  rainLag: 1,              // months; 1 = last month's rain drives this month's bites
  tempOptimum: 29,         // deg C, peak snake surface activity
  tempWidth: 4.5,          // deg C, width of the activity window
  harvestWeight: 0.60,     // strength of the crop-calendar signal
  ecoGradient: 0.35,       // annual burden gradient with district wetness
};

export const DEFAULT_ASSUMPTIONS = {
  vialsPerCase: 10,        // WHO: 10-vial initial dose of polyvalent AVS
  wastage: 0.10,           // cold-chain / expiry loss
  // Population-average case fatality across all recorded bites (including dry bites).
  // The pair is set so the status-quo allocation at the default budget reproduces the
  // published 58,000 deaths/yr anchor; they are structural, not estimated.
  cfrUntreated: 0.06,
  cfrTreated: 0.005,       // case fatality with timely antivenom
  saturation: 1.0,         // 1.0 => stock equal to full need converts to ~63% coverage
  capFactor: 1.25,         // a store may hold at most 1.25x its annual need (expiry limit)
  depotCount: 1,           // depots per state (largest-population districts)
};

const mean = (a) => a.reduce((s, v) => s + v, 0) / a.length;

function stdev(a, mu) {
  return Math.sqrt(mean(a.map((v) => (v - mu) ** 2)));
}

/** Standardise a 12-month series; guards against flat series (desert districts). */
function zSeries(values) {
  const mu = mean(values);
  const sd = stdev(values, mu);
  if (!(sd > 1e-6)) return values.map(() => 0);
  return values.map((v) => (v - mu) / sd);
}

/**
 * @param {Array} districts  [{id,name,state,lat,lon,pop,area_km2,rain[12],temp[12]}]
 * @param {Object} stateConfig  {national:{...}, field_exposure:{...}, states:{...}}
 * @param {Object} params
 */
export function buildModel(districts, stateConfig, params = DEFAULT_PARAMS) {
  const p = { ...DEFAULT_PARAMS, ...params };
  const national = stateConfig.national;
  const calendars = stateConfig.field_exposure;

  // --- 1. seasonal shape per district -------------------------------------------------
  const seasonal = new Map();
  for (const d of districts) {
    const rain = d.rain && d.rain.length === 12 ? d.rain : new Array(12).fill(0);
    const temp = d.temp && d.temp.length === 12 ? d.temp : new Array(12).fill(p.tempOptimum);

    // lagged log rainfall, standardised against the district's own climatology
    const lagged = rain.map((_, m) => Math.log1p(rain[(m - p.rainLag + 24) % 12]));
    const zRain = zSeries(lagged);
    const fRain = zRain.map((z) => Math.exp(p.rainSensitivity * z));

    // unimodal temperature activity, rescaled so the annual mean is 1
    const fTempRaw = temp.map((t) => Math.exp(-0.5 * ((t - p.tempOptimum) / p.tempWidth) ** 2));
    const tMean = mean(fTempRaw);
    const fTemp = fTempRaw.map((v) => v / (tMean || 1));

    // state crop calendar, centred so it modulates rather than shifts the annual total
    const zone = stateConfig.states[d.state]?.zone || "central_mixed";
    const cal = calendars[zone] || calendars.central_mixed;
    const calMean = mean(cal);
    const fAg = cal.map((c) => 1 + p.harvestWeight * (c - calMean));

    const s = fRain.map((_, m) => fRain[m] * fTemp[m] * fAg[m]);
    seasonal.set(d.id, s);
  }

  // --- 2. eco multiplier from wetness (standardised nationally) ------------------------
  const logRainAnnual = districts.map((d) => Math.log1p((d.rain || []).reduce((s, v) => s + v, 0)));
  const rainMu = mean(logRainAnnual);
  const rainSd = stdev(logRainAnnual, rainMu) || 1;
  const ecoByDistrict = new Map();
  districts.forEach((d, i) => {
    const z = (logRainAnnual[i] - rainMu) / rainSd;
    ecoByDistrict.set(d.id, Math.exp(p.ecoGradient * z));
  });

  // --- 3. state-level annual envenomings ---------------------------------------------
  const stateWeightSum = new Map();
  for (const d of districts) {
    const w = (stateConfig.states[d.state]?.weight ?? 3.0) * d.pop * ecoByDistrict.get(d.id);
    stateWeightSum.set(d.state, (stateWeightSum.get(d.state) || 0) + w);
  }
  const globalWeight = [...stateWeightSum.values()].reduce((s, v) => s + v, 0) || 1;

  const out = [];
  const nationalCases = new Array(12).fill(0);
  const nationalByState = new Map();

  for (const d of districts) {
    const s = seasonal.get(d.id);
    const sSum = s.reduce((a, b) => a + b, 0) || 1;
    const stateCfg = stateConfig.states[d.state] || {};
    const weight = (stateCfg.weight ?? 3.0) * d.pop * ecoByDistrict.get(d.id);
    const stateAnnual =
      (national.envenomings_per_year * stateWeightSum.get(d.state)) / globalWeight;
    const annual = (stateAnnual * weight) / (stateWeightSum.get(d.state) || 1);

    const cases = s.map((v) => (annual * v) / sSum);
    cases.forEach((c, m) => (nationalCases[m] += c));

    const enriched = {
      ...d,
      zone: stateCfg.zone || "central_mixed",
      burdenWeight: stateCfg.weight ?? 3.0,
      annualCases: annual,
      cases,
      season: s.map((v) => v / (sSum / 12)),
      rainZ: zSeries(d.rain || new Array(12).fill(0)),
      ratePer100k: cases.map((c) => (c / Math.max(1, d.pop)) * 100000),
    };
    out.push(enriched);
    nationalByState.set(d.state, (nationalByState.get(d.state) || 0) + annual);
  }

  return {
    districts: out,
    nationalCases,
    nationalAnnual: nationalCases.reduce((a, b) => a + b, 0),
    byState: nationalByState,
    params: p,
  };
}

/** Convenience: monthly deaths implied by a treated-coverage level. */
export function deathsFor(cases, treatedFraction, a) {
  const treated = cases * Math.min(1, Math.max(0, treatedFraction));
  return cases * a.cfrUntreated - treated * (a.cfrUntreated - a.cfrTreated);
}
