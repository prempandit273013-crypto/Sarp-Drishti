/**
 * Antivenom pre-positioning optimiser
 * -----------------------------------
 * Same vials, better places. Given a fixed annual vial budget, allocate stock across
 * district stores to minimise modelled deaths, instead of spreading it per head.
 *
 * Response model at a district store:
 *   need      = annualCases * vialsPerCase * (1 + wastage)          [vials]
 *   delivered = stock * (1 - lastMileLoss)                          [vials]
 *   treated   = annualCases * (1 - exp(-delivered / (need * saturation)))
 *
 * The exponential is the honest part: stock cannot be converted to treated patients
 * one-for-one. Facility capacity, staff and the patient's journey are the binding
 * constraint well before every vial is used, so marginal returns fall as a district's
 * stock grows. With a concave response and per-store expiry caps, the optimum is
 * textbook water-filling: equalise marginal deaths averted per vial.
 */

import { DEFAULT_ASSUMPTIONS } from "./model.js";

const R_EARTH = 6371;

export function haversine(a, b) {
  const toRad = (d) => (d * Math.PI) / 180;
  const dLat = toRad(b.lat - a.lat);
  const dLon = toRad(b.lon - a.lon);
  const h =
    Math.sin(dLat / 2) ** 2 +
    Math.cos(toRad(a.lat)) * Math.cos(toRad(b.lat)) * Math.sin(dLon / 2) ** 2;
  return 2 * R_EARTH * Math.asin(Math.min(1, Math.sqrt(h)));
}

/**
 * Last-mile loss proxy: distance from the state depot (largest-population district,
 * standing in for the state medical store) reduces the share of vials that reach a
 * patient in time. 5% floor for handling/expiry, 40% ceiling for the most remote
 * districts.
 */
export function buildAccess(districts, opts = DEFAULT_ASSUMPTIONS) {
  const byState = new Map();
  for (const d of districts) {
    if (!byState.has(d.state)) byState.set(d.state, []);
    byState.get(d.state).push(d);
  }
  const depotOf = new Map();
  for (const [state, list] of byState) {
    const depots = [...list].sort((a, b) => b.pop - a.pop).slice(0, opts.depotCount);
    for (const d of list) {
      let best = depots[0];
      let bestD = Infinity;
      for (const dep of depots) {
        const km = haversine(d, dep);
        if (km < bestD) {
          bestD = km;
          best = dep;
        }
      }
      const loss = Math.min(0.4, Math.max(0.05, 0.05 + 0.35 * Math.min(1, bestD / 900)));
      depotOf.set(d.id, { loss, km: bestD, depot: best.name, depotId: best.id });
    }
  }
  return depotOf;
}

/**
 * @param {Array} districts  model districts (need annualCases)
 * @param {number} totalVials  annual budget
 * @param {string} scenario  "baseline" | "optimized"
 * @param {Object} access  map id -> {loss,...}
 */
export function allocate(districts, totalVials, scenario, access, assumptions = DEFAULT_ASSUMPTIONS) {
  const a = { ...DEFAULT_ASSUMPTIONS, ...assumptions };
  const rows = districts.map((d) => {
    const acc = access.get(d.id) || { loss: 0.1, km: 0, depot: d.name };
    const need = d.annualCases * a.vialsPerCase * (1 + a.wastage);
    return {
      id: d.id,
      name: d.name,
      state: d.state,
      pop: d.pop,
      cases: d.annualCases,
      monthly: d.cases,
      need,
      cap: need * a.capFactor,
      loss: acc.loss,
      km: acc.km,
      depot: acc.depot,
      vials: 0,
    };
  });

  const capTotal = rows.reduce((s, r) => s + r.cap, 0);
  const budget = Math.min(totalVials, capTotal);

  if (scenario === "baseline") {
    // status quo: stock spread per head of population, ignoring burden
    const popTotal = rows.reduce((s, r) => s + r.pop, 0) || 1;
    for (const r of rows) r.vials = Math.min(r.cap, (budget * r.pop) / popTotal);
  } else {
    // water-filling on marginal deaths averted per vial
    const lift = a.cfrUntreated - a.cfrTreated;
    const alpha = (r) => lift * (r.cases * (1 - r.loss)) / Math.max(1e-9, r.need * a.saturation);
    const vialsAt = (r, lambda) => {
      const arg = alpha(r) / lambda;
      if (arg <= 1) return 0;
      const v = (Math.log(arg) * r.need * a.saturation) / (1 - r.loss);
      return Math.min(r.cap, Math.max(0, v));
    };
    let lo = 1e-12;
    let hi = Math.max(...rows.map(alpha));
    let guard = 0;
    while (hi - lo > 1e-9 * hi && guard++ < 200) {
      const mid = Math.sqrt(lo * hi); // geometric search suits a log-linear system
      const used = rows.reduce((s, r) => s + vialsAt(r, mid), 0);
      if (used > budget) lo = mid;
      else hi = mid;
    }
    const lambda = hi;
    for (const r of rows) r.vials = vialsAt(r, lambda);
    // hand out rounding remainder to the highest marginal districts still under cap
    let used = rows.reduce((s, r) => s + r.vials, 0);
    let remainder = budget - used;
    if (remainder > 0) {
      const order = [...rows].sort((x, y) => alpha(y) * Math.exp(-y.vials / (y.need || 1)) - alpha(x) * Math.exp(-x.vials / (x.need || 1)));
      for (const r of order) {
        if (remainder <= 0) break;
        const room = r.cap - r.vials;
        const give = Math.min(room, remainder);
        r.vials += give;
        remainder -= give;
      }
    }
  }

  let treatedTotal = 0;
  let casesTotal = 0;
  let needTotal = 0;
  let unmetVials = 0;
  for (const r of rows) {
    const delivered = r.vials * (1 - r.loss);
    const coverage = r.need > 0 ? delivered / (r.need * a.saturation) : 0;
    r.coverage = 1 - Math.exp(-coverage);
    r.treated = r.cases * r.coverage;
    r.deaths = r.cases * a.cfrUntreated - r.treated * (a.cfrUntreated - a.cfrTreated);
    r.unmet = Math.max(0, r.need - r.vials);
    treatedTotal += r.treated;
    casesTotal += r.cases;
    needTotal += r.need;
    unmetVials += r.unmet;
  }

  rows.sort((x, y) => y.vials - x.vials);
  return {
    rows,
    totals: {
      vials: rows.reduce((s, r) => s + r.vials, 0),
      budget: totalVials,
      needTotal,
      unmetVials,
      cases: casesTotal,
      treated: treatedTotal,
      deaths: rows.reduce((s, r) => s + r.deaths, 0),
      coverage: treatedTotal / (casesTotal || 1),
      shortfallRatio: needTotal > 0 ? rows.reduce((s, r) => s + r.vials, 0) / needTotal : 0,
    },
  };
}
