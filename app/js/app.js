import { buildModel, DEFAULT_PARAMS, DEFAULT_ASSUMPTIONS } from "./model.js";
import { buildAccess, allocate } from "./optimize.js";

/* ------------------------------------------------------------------ constants */
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const MONTH_LONG = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
const SVG_NS = "http://www.w3.org/2000/svg";

const RAMPS = {
  cases: ["#0e2b36", "#17505a", "#247d76", "#4f9a63", "#c3a03c", "#e2693f", "#a92a21"],
  rate: ["#0e2b36", "#17505a", "#247d76", "#4f9a63", "#c3a03c", "#e2693f", "#a92a21"],
  gap: ["#2f8f7f", "#5aa06a", "#a3a24c", "#cf8b3c", "#c05030", "#8f241d"],
};

const state = {
  month: new Date().getMonth(),
  metric: "cases",
  scenario: "optimized",
  budget: 4.2e6,
  params: { ...DEFAULT_PARAMS },
  assumptions: { ...DEFAULT_ASSUMPTIONS },
  selected: null,
  playing: null,
  filter: "",
};

let districts = [];
let config = null;
let model = null;
let access = null;
let plans = { baseline: null, optimized: null };
let allocIndex = new Map();
const pathEls = new Map();
const byId = new Map();

/* ------------------------------------------------------------------ helpers */
const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];

function fmt(n) {
  if (!isFinite(n)) return "—";
  const a = Math.abs(n);
  if (a >= 1e6) return (n / 1e6).toFixed(2) + "M";
  if (a >= 1e4) return (n / 1e3).toFixed(1) + "K";
  if (a >= 1000) return Math.round(n).toLocaleString("en-IN");
  return Math.round(n).toLocaleString("en-IN");
}
const int = (n) => Math.round(n).toLocaleString("en-IN");
const pct = (x) => (x * 100).toFixed(x < 0.1 ? 2 : 1) + "%";

function hexToRgb(hex) {
  const h = hex.replace("#", "");
  return [parseInt(h.slice(0, 2), 16), parseInt(h.slice(2, 4), 16), parseInt(h.slice(4, 6), 16)];
}
function rampColor(ramp, t) {
  const x = Math.min(0.9999, Math.max(0, t)) * (ramp.length - 1);
  const i = Math.floor(x);
  const f = x - i;
  const a = hexToRgb(ramp[i]);
  const b = hexToRgb(ramp[Math.min(ramp.length - 1, i + 1)]);
  const c = a.map((v, k) => Math.round(v + (b[k] - v) * f));
  return `rgb(${c[0]},${c[1]},${c[2]})`;
}

/* ------------------------------------------------------------------ load */
async function load() {
  const [geo, climate, cfg] = await Promise.all([
    fetch("data/districts.geojson").then((r) => r.json()),
    fetch("data/climate.json").then((r) => r.json()),
    fetch("data/state_config.json").then((r) => r.json()),
  ]);
  config = cfg;
  districts = geo.features.map((f) => {
    const p = f.properties;
    const c = climate[p.id] || {};
    return {
      ...p,
      rain: c.rain || new Array(12).fill(0),
      temp: c.temp || new Array(12).fill(0),
      elevation: c.elevation_m,
      geometry: f.geometry,
    };
  });
  byId.clear();
  districts.forEach((d) => byId.set(d.id, d));
  access = buildAccess(districts, state.assumptions);
  $("#dataBadge").textContent = `${districts.length} districts · ERA5 2019–23 · Census 2011`;
  buildMap();
  recompute();
}

/* ------------------------------------------------------------------ map */
function buildMap() {
  const svg = $("#map");
  let minLon = 1e9, maxLon = -1e9, minLat = 1e9, maxLat = -1e9;
  const visit = (coords) => {
    if (typeof coords[0] === "number") {
      const [lon, lat] = coords;
      if (lon < minLon) minLon = lon;
      if (lon > maxLon) maxLon = lon;
      if (lat < minLat) minLat = lat;
      if (lat > maxLat) maxLat = lat;
      return;
    }
    coords.forEach(visit);
  };
  districts.forEach((d) => visit(d.geometry.coordinates));

  const W = 620, H = 700, pad = 10;
  const kx = Math.cos((((minLat + maxLat) / 2) * Math.PI) / 180);
  const spanX = (maxLon - minLon) * kx;
  const spanY = maxLat - minLat;
  const s = Math.min((W - 2 * pad) / spanX, (H - 2 * pad) / spanY);
  const ox = (W - spanX * s) / 2;
  const oy = (H - spanY * s) / 2;
  const project = (lon, lat) => [ox + (lon - minLon) * kx * s, oy + (maxLat - lat) * s];

  const frag = document.createDocumentFragment();
  for (const d of districts) {
    const parts = [];
    for (const poly of d.geometry.coordinates) {
      for (const ring of poly) {
        let started = false;
        for (const pt of ring) {
          const [x, y] = project(pt[0], pt[1]);
          parts.push(`${started ? "L" : "M"}${x.toFixed(1)},${y.toFixed(1)}`);
          started = true;
        }
        parts.push("Z");
      }
    }
    const el = document.createElementNS(SVG_NS, "path");
    el.setAttribute("d", parts.join(""));
    el.setAttribute("class", "district");
    el.dataset.id = d.id;
    el.addEventListener("pointerenter", (ev) => showTip(ev, d.id));
    el.addEventListener("pointermove", (ev) => moveTip(ev));
    el.addEventListener("pointerleave", hideTip);
    el.addEventListener("click", () => select(d.id));
    frag.appendChild(el);
    pathEls.set(d.id, el);
  }
  svg.appendChild(frag);
}

function tipData(id) {
  const d = model?.districts.find((x) => x.id === id);
  const row = allocIndex.get(id);
  if (!d) return null;
  return {
    name: d.name,
    state: d.state,
    cases: d.cases[state.month],
    rate: d.ratePer100k[state.month],
    annual: d.annualCases,
    coverage: row ? row.coverage : 0,
    vials: row ? row.vials : 0,
  };
}

function showTip(ev, id) {
  const t = tipData(id);
  const tip = $("#tooltip");
  if (!t) return;
  tip.hidden = false;
  tip.innerHTML = `
    <div class="tt-name">${t.name}</div>
    <div class="tt-state">${t.state}</div>
    <div class="tt-row"><span>Cases · ${MONTHS[state.month]}</span><span>${Math.round(t.cases).toLocaleString("en-IN")}</span></div>
    <div class="tt-row"><span>Rate /100k</span><span>${t.rate.toFixed(2)}</span></div>
    <div class="tt-row"><span>Coverage</span><span>${pct(t.coverage)}</span></div>`;
  moveTip(ev);
}
function moveTip(ev) {
  const wrap = $(".map-wrap").getBoundingClientRect();
  const tip = $("#tooltip");
  tip.style.left = `${ev.clientX - wrap.left}px`;
  tip.style.top = `${ev.clientY - wrap.top - 6}px`;
}
function hideTip() {
  $("#tooltip").hidden = true;
}

function select(id) {
  state.selected = state.selected === id ? null : id;
  for (const [did, el] of pathEls) el.classList.toggle("sel", did === state.selected);
  renderDetail();
  if (state.selected) {
    const el = pathEls.get(state.selected);
    el.parentNode.appendChild(el); // bring to front
  }
}

/* ------------------------------------------------------------------ compute */
function recompute() {
  model = buildModel(districts, config, state.params);
  plans.baseline = allocate(model.districts, state.budget, "baseline", access, state.assumptions);
  plans.optimized = allocate(model.districts, state.budget, "optimized", access, state.assumptions);
  allocIndex = new Map(plan().rows.map((r) => [r.id, r]));
  renderAll();
}

const plan = () => plans[state.scenario];

/* ------------------------------------------------------------------ render */
function renderAll() {
  renderMap();
  renderKpis();
  renderHotspots();
  renderDetail();
  renderPlan();
  $("#mapSub").textContent =
    state.metric === "gap"
      ? "Share of modelled district demand the current allocation does not reach"
      : "District-month forecast from rainfall, temperature and crop calendars";
}

function metricValue(d) {
  const row = allocIndex.get(d.id);
  if (state.metric === "rate") return d.ratePer100k[state.month];
  if (state.metric === "gap") return row ? 1 - row.coverage : 0;
  return d.cases[state.month];
}

function renderMap() {
  const values = model.districts.map(metricValue);
  const sorted = [...values].filter((v) => isFinite(v)).sort((a, b) => a - b);
  const q = (t) => sorted[Math.min(sorted.length - 1, Math.max(0, Math.floor(t * (sorted.length - 1))))];
  const ramp = RAMPS[state.metric];
  const edges = Array.from({ length: ramp.length + 1 }, (_, i) => q(i / ramp.length));
  const colorFor = (v) => {
    if (!isFinite(v)) return "#141c26";
    let bin = 0;
    while (bin < ramp.length - 1 && v > edges[bin + 1]) bin += 1;
    return rampColor(ramp, bin / (ramp.length - 1));
  };
  for (const d of model.districts) {
    const el = pathEls.get(d.id);
    if (el) el.style.fill = colorFor(metricValue(d));
  }

  const legend = $("#legend");
  legend.innerHTML = `<span>${fmt(edges[0])}</span>
    <span class="ramp" style="background:linear-gradient(90deg,${ramp.join(",")})"></span>
    <span>${fmt(edges[edges.length - 1])}</span>`;
  $("#legendNote").textContent =
    state.metric === "gap"
      ? `Coverage gap · ${state.scenario === "optimized" ? "optimised" : "status-quo"} allocation`
      : state.metric === "rate"
      ? "Monthly rate per 100,000 people · quantile scale"
      : "Monthly envenomings per district · quantile scale";
  $("#mapTitle").textContent =
    (state.metric === "gap" ? "Unreached demand · " : state.metric === "rate" ? "Envenoming rate · " : "Expected envenomings · ") +
    MONTH_LONG[state.month];
}

function renderKpis() {
  const m = state.month;
  const a = state.assumptions;
  const casesMonth = model.districts.reduce((s, d) => s + d.cases[m], 0);
  const deathsMonth = model.districts.reduce((s, d) => {
    const row = allocIndex.get(d.id);
    const cov = row ? row.coverage : 0;
    return s + d.cases[m] * a.cfrUntreated - d.cases[m] * cov * (a.cfrUntreated - a.cfrTreated);
  }, 0);
  const saved = plans.baseline.totals.deaths - plans.optimized.totals.deaths;
  const cov = plan().totals.coverage;
  const unmet = plan().totals.unmetVials;

  const cards = [
    { label: `Envenomings · ${MONTHS[m]}`, value: fmt(casesMonth), sub: `${fmt(model.nationalAnnual)} modelled this year`, cls: "" },
    { label: `Deaths · ${MONTHS[m]}`, value: fmt(deathsMonth), sub: `at ${pct(plan().totals.coverage)} coverage`, cls: "bad" },
    { label: "Demand met", value: pct(cov), sub: `${fmt(plan().totals.treated)} of ${fmt(plan().totals.cases)} cases`, cls: cov < 0.3 ? "warn" : "good" },
    { label: "Lives saved / yr", value: saved > 0 ? "+" + fmt(saved) : "0", sub: "same budget, reallocated", cls: saved > 0 ? "good" : "" },
  ];
  $("#kpis").innerHTML = cards
    .map(
      (c) => `<div class="kpi ${c.cls}">
        <div class="k-label">${c.label}</div>
        <div class="k-value">${c.value}</div>
        <div class="k-sub">${c.sub}</div>
      </div>`
    )
    .join("");
  $("#planSummary").textContent =
    `${fmt(plan().totals.budget)} vials allocated across ${districts.length} districts · ` +
    `${fmt(unmet)} vials of unmet need · ${fmt(plan().totals.deaths)} modelled deaths/yr ` +
    `(${state.scenario === "optimized" ? "optimised" : "status-quo"} plan)`;
}

function hotspotValue(d) {
  if (state.metric === "rate") return d.ratePer100k[state.month];
  if (state.metric === "gap") {
    const row = allocIndex.get(d.id);
    return d.cases[state.month] * (1 - (row ? row.coverage : 0));
  }
  return d.cases[state.month];
}

function renderHotspots() {
  const top = [...model.districts].sort((a, b) => hotspotValue(b) - hotspotValue(a)).slice(0, 8);
  $("#hotspotBasis").textContent =
    state.metric === "rate" ? "by rate" : state.metric === "gap" ? "by unreached cases" : "by burden";
  $("#hotspots").innerHTML = top
    .map(
      (d, i) => `<li data-id="${d.id}">
        <span class="rank">${i + 1}</span>
        <span><span class="h-name">${d.name}</span><br><span class="h-sub">${d.state}</span></span>
        <span class="h-val">${fmt(hotspotValue(d))}</span>
      </li>`
    )
    .join("");
  $$("#hotspots li").forEach((li) => li.addEventListener("click", () => select(Number(li.dataset.id))));
}

function renderDetail() {
  const box = $("#detail");
  const d = state.selected != null ? model.districts.find((x) => x.id === state.selected) : null;
  if (!d) {
    box.innerHTML = `<div class="d-placeholder">Select a district on the map — or a hotspot — to see its month-by-month forecast, the climate drivers behind it, and what the plan pre-positions there.</div>`;
    return;
  }
  const row = allocIndex.get(d.id);
  const max = Math.max(...d.cases);
  const W = 300, H = 54, bw = W / 12;
  const bars = d.cases
    .map((c, m) => {
      const h = Math.max(2, (c / max) * (H - 6));
      const on = m === state.month;
      return `<rect x="${(m * bw + 3).toFixed(1)}" y="${(H - h).toFixed(1)}" width="${(bw - 6).toFixed(1)}" height="${h.toFixed(1)}"
        rx="2" fill="${on ? "#f0a33c" : "#2a3d50"}" />`;
    })
    .join("");
  const cov = row ? row.coverage : 0;
  box.innerHTML = `
    <div class="d-head">
      <div class="d-name">${d.name}</div>
      <div class="d-state">${d.state} · ${fmt(d.pop)} people · ${d.zone.replace(/_/g, " ")}</div>
    </div>
    <div class="d-body">
      <div class="d-grid">
        <div class="d-cell"><span>Cases ${MONTHS[state.month]}</span><b>${Math.round(d.cases[state.month]).toLocaleString("en-IN")}</b></div>
        <div class="d-cell"><span>Rate /100k</span><b>${d.ratePer100k[state.month].toFixed(2)}</b></div>
        <div class="d-cell"><span>Vials here</span><b>${fmt(row ? row.vials : 0)}</b></div>
      </div>
      <svg class="spark" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none">${bars}</svg>
      <div class="cov-row">
        <span>Coverage</span><span class="cov-bar"><i style="width:${(cov * 100).toFixed(1)}%"></i></span>
        <span>${pct(cov)}</span>
      </div>
      <div class="cov-note">
        Rain ${Math.round(d.rain[state.month])} mm/mo · ${d.temp[state.month].toFixed(1)} °C ·
        last-mile loss ${pct(row ? row.loss : 0.1)} from ${row ? row.depot : "state depot"} (${Math.round(row ? row.km : 0)} km).
        Annual modelled burden ${fmt(d.annualCases)} cases.
      </div>
    </div>`;
}

function renderPlan() {
  const f = state.filter.trim().toLowerCase();
  const rows = plan()
    .rows.filter((r) => !f || r.name.toLowerCase().includes(f) || r.state.toLowerCase().includes(f))
    .slice(0, 60);
  const maxNeed = Math.max(...plan().rows.map((r) => r.need), 1);
  $("#planBody").innerHTML = rows
    .map((r) => {
      const color = r.coverage > 0.5 ? "#3fbfa5" : r.coverage > 0.2 ? "#f0a33c" : "#c05030";
      return `<tr data-id="${r.id}">
        <td><span class="dist-name">${r.name}</span></td>
        <td><span class="state-name">${r.state}</span></td>
        <td class="num">${fmt(r.cases)}</td>
        <td class="num">${fmt(r.need)}</td>
        <td class="num"><span class="bar"><i style="width:${Math.min(100, (r.vials / maxNeed) * 100).toFixed(0)}%;background:${color}"></i></span>${fmt(r.vials)}</td>
        <td class="num" style="color:${color}">${pct(r.coverage)}</td>
        <td class="num">${pct(r.loss)}</td>
        <td class="num">${Math.round(r.km)}</td>
      </tr>`;
    })
    .join("");
  $$("#planBody tr").forEach((tr) => tr.addEventListener("click", () => select(Number(tr.dataset.id))));
}

/* ------------------------------------------------------------------ params */
const PARAM_FIELDS = [
  { key: "rainSensitivity", label: "Rainfall sensitivity", min: 0, max: 1.5, step: 0.05, fmt: (v) => v.toFixed(2), hint: "Elasticity on last month's rainfall. 0 = rainfall has no effect." },
  { key: "rainLag", label: "Rainfall lag (months)", min: 0, max: 2, step: 1, fmt: (v) => `${v} mo`, hint: "Delay between the monsoon flush and the bite peak." },
  { key: "tempOptimum", label: "Peak activity temperature", min: 20, max: 36, step: 0.5, fmt: (v) => `${v.toFixed(1)} °C`, hint: "Surface activity is unimodal around this temperature." },
  { key: "tempWidth", label: "Activity window width", min: 2, max: 8, step: 0.5, fmt: (v) => `${v.toFixed(1)} °C`, hint: "Wider = bites persist across a broader temperature range." },
  { key: "harvestWeight", label: "Crop-calendar weight", min: 0, max: 1.5, step: 0.05, fmt: (v) => v.toFixed(2), hint: "How strongly transplanting and harvest months lift risk." },
  { key: "ecoGradient", label: "Wetness gradient", min: 0, max: 1, step: 0.05, fmt: (v) => v.toFixed(2), hint: "Annual burden gradient across wet and dry districts." },
  { key: "vialsPerCase", label: "Vials per case", min: 6, max: 20, step: 1, fmt: (v) => `${v}`, hint: "WHO polyvalent initial dose, plus likely repeats.", group: "assumptions" },
  { key: "wastage", label: "Wastage / expiry", min: 0, max: 0.3, step: 0.01, fmt: (v) => `${(v * 100).toFixed(0)}%`, hint: "Share of procured vials never reaching a patient.", group: "assumptions" },
  { key: "cfrUntreated", label: "Case fatality, untreated", min: 0.05, max: 0.3, step: 0.005, fmt: (v) => `${(v * 100).toFixed(1)}%`, hint: "Deaths per case without timely antivenom.", group: "assumptions" },
  { key: "cfrTreated", label: "Case fatality, treated", min: 0.002, max: 0.05, step: 0.002, fmt: (v) => `${(v * 100).toFixed(1)}%`, hint: "Deaths per case with timely antivenom.", group: "assumptions" },
  { key: "saturation", label: "System saturation", min: 0.4, max: 2, step: 0.1, fmt: (v) => v.toFixed(1), hint: "Higher = stock converts to treated patients less efficiently.", group: "assumptions" },
  { key: "capFactor", label: "Store capacity cap", min: 1, max: 3, step: 0.05, fmt: (v) => `${v.toFixed(2)}× need`, hint: "Expiry limit on how much one store may hold.", group: "assumptions" },
];

function buildParams() {
  $("#paramFields").innerHTML = PARAM_FIELDS.map((f) => {
    const bucket = f.group === "assumptions" ? state.assumptions : state.params;
    return `<div class="param">
      <div class="param-top"><label for="p-${f.key}">${f.label}</label><output id="o-${f.key}">${f.fmt(bucket[f.key])}</output></div>
      <input type="range" id="p-${f.key}" min="${f.min}" max="${f.max}" step="${f.step}" value="${bucket[f.key]}" />
      <p>${f.hint}</p>
    </div>`;
  }).join("");
  for (const f of PARAM_FIELDS) {
    $(`#p-${f.key}`).addEventListener("input", (ev) => {
      const v = Number(ev.target.value);
      const bucket = f.group === "assumptions" ? state.assumptions : state.params;
      bucket[f.key] = v;
      $(`#o-${f.key}`).textContent = f.fmt(v);
      recompute();
    });
  }
}

/* ------------------------------------------------------------------ wiring */
function wiring() {
  $("#monthChips").innerHTML = MONTHS.map(
    (m, i) => `<button data-m="${i}" class="${i === state.month ? "on" : ""}">${m}</button>`
  ).join("");
  $$("#monthChips button").forEach((b) =>
    b.addEventListener("click", () => {
      state.month = Number(b.dataset.m);
      $$("#monthChips button").forEach((x) => x.classList.toggle("on", x === b));
      renderAll();
    })
  );

  $("#playBtn").addEventListener("click", () => {
    const btn = $("#playBtn");
    if (state.playing) {
      clearInterval(state.playing);
      state.playing = null;
      btn.classList.remove("on");
      btn.querySelector("span").textContent = "Play";
      return;
    }
    btn.classList.add("on");
    btn.querySelector("span").textContent = "Pause";
    state.playing = setInterval(() => {
      state.month = (state.month + 1) % 12;
      $$("#monthChips button").forEach((x) => x.classList.toggle("on", Number(x.dataset.m) === state.month));
      renderAll();
    }, 1100);
  });

  $$("#metricSeg button").forEach((b) =>
    b.addEventListener("click", () => {
      state.metric = b.dataset.metric;
      $$("#metricSeg button").forEach((x) => x.classList.toggle("on", x === b));
      renderAll();
    })
  );

  $$("#scenarioSeg button").forEach((b) =>
    b.addEventListener("click", () => {
      state.scenario = b.dataset.scenario;
      $$("#scenarioSeg button").forEach((x) => x.classList.toggle("on", x === b));
      allocIndex = new Map(plan().rows.map((r) => [r.id, r]));
      renderAll();
    })
  );

  $("#budget").addEventListener("input", (ev) => {
    state.budget = Number(ev.target.value) * 1e6;
    $("#budgetOut").textContent = `${Number(ev.target.value).toFixed(1)}M vials / yr`;
    recompute();
  });

  $("#planSearch").addEventListener("input", (ev) => {
    state.filter = ev.target.value;
    renderPlan();
  });

  $("#exportCsv").addEventListener("click", () => {
    const head = ["district", "state", "population", "annual_cases", "vials_need", "vials_allocated", "coverage", "last_mile_loss", "depot", "depot_km"];
    const lines = [head.join(",")];
    for (const r of plan().rows) {
      lines.push([
        `"${r.name}"`, `"${r.state}"`, Math.round(r.pop), Math.round(r.cases), Math.round(r.need),
        Math.round(r.vials), (r.coverage * 100).toFixed(1), (r.loss * 100).toFixed(1), `"${r.depot}"`, Math.round(r.km),
      ].join(","));
    }
    const blob = new Blob([lines.join("\n")], { type: "text/csv" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `sarp-drishti-plan-${state.scenario}.csv`;
    a.click();
    URL.revokeObjectURL(url);
  });

  const drawer = $("#paramsDrawer");
  const scrim = $("#scrim");
  const openDrawer = (open) => {
    drawer.hidden = !open;
    scrim.hidden = !open;
  };
  $("#paramsBtn").addEventListener("click", () => openDrawer(drawer.hidden));
  $("#closeParams").addEventListener("click", () => openDrawer(false));
  scrim.addEventListener("click", () => openDrawer(false));

  $("#methodsBtn").addEventListener("click", () => {
    const box = $("#methods");
    box.hidden = !box.hidden;
    if (!box.hidden) box.scrollIntoView({ behavior: "smooth", block: "start" });
  });

  $("#resetParams").addEventListener("click", () => {
    state.params = { ...DEFAULT_PARAMS };
    state.assumptions = { ...DEFAULT_ASSUMPTIONS };
    buildParams();
    recompute();
  });

  window.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape") openDrawer(false);
  });
}

/* ------------------------------------------------------------------ go */
wiring();
load().catch((err) => {
  console.error(err);
  $("#dataBadge").textContent = "failed to load district data";
});
