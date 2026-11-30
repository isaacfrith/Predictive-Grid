// The Plan page (issue #2): pick candidate Transformers, set Crews and days, and solve with OR-Tools on the server.
// A Plan is a what-if: nothing here is kept, and nothing writes a record.

// One hue per Crew, in fixed order (validated categorical palette). Crews past the eighth share a grey.
const CREW_COLOURS = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#008300", "#4a3aa7", "#e34948"];
const OTHER_CREWS = "#8a8a86";
const WORK_COLOUR = ["match", ["get", "work"], "replacement", "#d92d20", "#f2a900"];
const SETTINGS = ["days", "day_start", "shift_hours", "replacement_hours", "inspection_hours", "speed_kmh", "detour_factor"];
const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
const words = (value) => (value ? value[0].toUpperCase() + value.slice(1).replaceAll("_", " ") : "—");
const $ = (id) => document.getElementById(id);
const state = $("state");

const candidates = new Map();  // transformer_id -> candidate, with .picked
let depots = [];
let cap = 300;
let plan = null;
let shownDay = 0;  // 0 shows every day

const map = new maplibregl.Map({
  container: "map",
  style: {
    version: 8,
    glyphs: "https://demotiles.maplibre.org/font/{fontstack}/{range}.pbf",
    sources: {
      osm: {
        type: "raster", tiles: ["https://tile.openstreetmap.org/{z}/{x}/{y}.png"], tileSize: 256, maxzoom: 19,
        attribution: "© <a href=\"https://www.openstreetmap.org/copyright\">OpenStreetMap</a> contributors",
      },
    },
    layers: [{ id: "osm", type: "raster", source: "osm", paint: { "raster-saturation": -0.6, "raster-opacity": 0.85 } }],
  },
  center: [144.7, -38.15],
  zoom: 9,
  maxZoom: 19,
});
map.addControl(new maplibregl.NavigationControl({ showCompass: false }));
map.addControl(new maplibregl.ScaleControl());

const empty = () => ({ type: "FeatureCollection", features: [] });
const point = (lon, lat, properties) => ({ type: "Feature", geometry: { type: "Point", coordinates: [lon, lat] }, properties });

function crewColour(index) {
  return index < CREW_COLOURS.length ? CREW_COLOURS[index] : OTHER_CREWS;
}

function crewIndex() {
  // Colour follows the Crew, so a day filter never repaints the routes it keeps.
  const crews = [...new Set((plan?.routes ?? []).map((route) => route.crew))];
  return new Map(crews.map((crew, index) => [crew, index]));
}

// --- Candidates ----------------------------------------------------------------------------------------------

function band(candidate) {
  return candidate.status === "failed_awaiting_replacement" ? "failed" : candidate.risk_band || "low";
}

function visible(candidate) {
  const owner = $("owner").value;
  const bands = [...document.querySelectorAll("input[name=band]:checked")].map((box) => box.value);
  return (!owner || candidate.network_owner === owner) && bands.includes(band(candidate));
}

function chosen() {
  return [...candidates.values()].filter((candidate) => candidate.picked && visible(candidate));
}

async function loadCandidates(extra = []) {
  const params = new URLSearchParams({ inspection_credit: $("inspection_credit").value / 100 });
  for (const id of [...candidates.keys(), ...extra]) params.append("extra", id);
  const response = await fetch(`/api/plan/candidates?${params}`);
  if (!response.ok) throw new Error(`Couldn't load candidates (${response.status})`);
  const body = await response.json();
  for (const candidate of body.candidates) {
    const known = candidates.get(candidate.transformer_id);
    candidates.set(candidate.transformer_id, { ...candidate, picked: known ? known.picked : true });
  }
  return body;
}

function renderCandidates() {
  const shown = [...candidates.values()].filter(visible);
  const picked = shown.filter((candidate) => candidate.picked);
  const over = picked.length > cap;
  $("candidates-view").innerHTML = `
    <p><b>${picked.length}</b> of ${shown.length} candidates picked${over ? `, over the limit of ${cap}` : ""}.
      Outage Exposure is Risk × customers supplied.</p>
    <div class="row-actions">
      <button class="button secondary" type="button" data-pick="all">Pick all shown</button>
      <button class="button secondary" type="button" data-pick="none">Pick none</button>
    </div>
    <table>
      <thead><tr><th></th><th>Transformer</th><th>Band</th><th class="num">Rating</th><th class="num">Customers</th>
        <th class="num">Exposure</th><th>Work</th></tr></thead>
      <tbody>${shown.map((c) => `
        <tr class="${c.picked ? "" : "off"}">
          <td><input class="pick" type="checkbox" data-id="${esc(c.transformer_id)}" ${c.picked ? "checked" : ""}
                aria-label="Pick ${esc(c.transformer_id)}"></td>
          <td><a href="/#/t/${encodeURIComponent(c.transformer_id)}">${esc(c.transformer_id)}</a><br>
            <span class="muted">${esc(c.network_owner)}</span></td>
          <td>${esc(words(band(c)))}</td>
          <td class="num">${c.latest_condition ?? "—"}</td>
          <td class="num">${c.customers ?? "—"}${c.customers_estimated ? "*" : ""}</td>
          <td class="num">${c.outage_exposure.toFixed(2)}</td>
          <td><span class="work ${c.work}">${words(c.work)}</span></td>
        </tr>`).join("")}</tbody>
    </table>
    ${shown.some((c) => c.customers_estimated) ? '<p class="hint">* No meters on this Pole: estimated from Transformers of the same kVA.</p>' : ""}`;
  drawCandidates();
}

$("candidates-view").addEventListener("change", (event) => {
  if (!event.target.matches("input.pick")) return;
  candidates.get(event.target.dataset.id).picked = event.target.checked;
  renderCandidates();
});
$("candidates-view").addEventListener("click", (event) => {
  const pick = event.target.dataset.pick;
  if (!pick) return;
  for (const candidate of candidates.values()) if (visible(candidate)) candidate.picked = pick === "all";
  renderCandidates();
});

function drawCandidates() {
  const visited = new Set((plan?.routes ?? []).flatMap((route) => route.stops.map((stop) => stop.transformer_id)));
  map.getSource("candidates")?.setData({
    type: "FeatureCollection",
    features: [...candidates.values()].filter(visible).map((c) => point(c.lon, c.lat, {
      id: c.transformer_id, work: c.work, picked: c.picked, routed: visited.has(c.transformer_id),
      exposure: c.outage_exposure.toFixed(2), band: words(band(c)),
    })),
  });
}

// Every at-risk Transformer in view: the map API's individual features at street zoom, whatever the map shows.
async function addAtRiskInView() {
  const bounds = map.getBounds();
  const params = new URLSearchParams({
    west: bounds.getWest(), south: bounds.getSouth(), east: bounds.getEast(), north: bounds.getNorth(), zoom: 14,
    asset_type: "transformer",
  });
  const response = await fetch(`/api/map?${params}`);
  const features = (await response.json()).features ?? [];
  const ids = features.map((f) => f.properties)
    .filter((p) => p.kind === "transformer" && ["high", "critical"].includes(p.risk_band) && !candidates.has(p.id))
    .map((p) => p.id);
  if (!ids.length) {
    state.textContent = "No more at-risk Transformers in view.";
    return;
  }
  await loadCandidates(ids);
  state.textContent = `Added ${ids.length} at-risk Transformers.`;
  renderCandidates();
}

// --- Solving -------------------------------------------------------------------------------------------------

function request() {
  const settings = Object.fromEntries(SETTINGS.map((key) => [key, key === "day_start" ? $(key).value : Number($(key).value)]));
  return {
    transformer_ids: chosen().map((candidate) => candidate.transformer_id),
    crews: Object.fromEntries(depots.map((depot) => [depot.network_owner, Number($(`crews-${depot.network_owner}`).value)])),
    inspection_credit: Number($("inspection_credit").value) / 100,
    ...settings,
  };
}

async function solve() {
  const body = request();
  if (!body.transformer_ids.length) {
    state.textContent = "Pick at least one candidate.";
    return;
  }
  if (body.transformer_ids.length > cap) {
    state.textContent = `Narrow the list to ${cap} candidates or fewer, by owner or Risk Band.`;
    return;
  }
  $("solve").disabled = true;
  state.textContent = `Solving ${body.transformer_ids.length} candidates (up to 30 seconds)…`;
  try {
    const response = await fetch("/api/plan", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
    });
    const result = await response.json();
    if (!response.ok) {
      const detail = Array.isArray(result.detail) ? result.detail.map((d) => d.msg).join("; ") : result.detail;
      state.textContent = detail || `The solve failed (${response.status}).`;
      return;
    }
    plan = result;
    shownDay = 0;
    state.textContent = "";
    renderPlan();
    showTab("plan");
  } catch (error) {
    state.textContent = `The solve failed: ${error.message}`;
  } finally {
    $("solve").disabled = false;
  }
}

function hours(value) {
  return `${value.toFixed(1)} h`;
}

function renderPlan() {
  const colours = crewIndex();
  const { totals, routes, skipped } = plan;
  const days = [...new Set(routes.map((route) => route.day))].sort((a, b) => a - b);
  const crews = [...colours.keys()];
  const sheets = routes.filter((route) => !shownDay || route.day === shownDay);
  $("plan-view").innerHTML = `
    <p class="print-only">Predictive Grid Plan. Network, Depots and travel times are synthetic estimates.</p>
    <div class="totals">
      <div class="stat"><b>${Math.round(totals.covered_share * 100)}%</b><span>of Outage Exposure covered
        (${totals.earned.toFixed(1)} of ${totals.candidate_total.toFixed(1)})</span></div>
      <div class="stat"><b>${routes.reduce((n, route) => n + route.stops.length, 0)}</b><span>stops, ${skipped.length} skipped</span></div>
      <div class="stat"><b>${hours(totals.work_hours)}</b><span>working</span></div>
      <div class="stat"><b>${hours(totals.drive_hours)}</b><span>driving (estimated)</span></div>
    </div>
    <div class="legend" aria-label="Crews">${crews.slice(0, CREW_COLOURS.length).map((crew) =>
      `<span><i class="swatch" style="background:${crewColour(colours.get(crew))}"></i>${esc(crew)}</span>`).join("")}
      ${crews.length > CREW_COLOURS.length ? `<span><i class="swatch" style="background:${OTHER_CREWS}"></i>Other Crews</span>` : ""}
    </div>
    <div class="row-actions" id="day-filter-row">
      <select id="day-filter" aria-label="Day shown">
        <option value="0">Every day</option>
        ${days.map((day) => `<option value="${day}" ${day === shownDay ? "selected" : ""}>Day ${day}</option>`).join("")}
      </select>
      <button class="button secondary" type="button" id="print">Print day sheets</button>
    </div>
    ${routes.length ? "" : '<p class="muted">No candidate fits in a day from any Depot. Add Crews, lengthen the shift or pick nearer units.</p>'}
    ${routes.map((route) => `
      <div class="sheet" ${!shownDay || route.day === shownDay ? "" : 'style="display:none"'}>
        <h3><i class="swatch" style="background:${crewColour(colours.get(route.crew))}"></i>${esc(route.crew)}, day ${route.day}</h3>
        <p class="hint">Leave ${esc(route.depot.name)} Depot ${route.leave}, back ${route.back}.
          ${hours(route.work_hours)} working, ${hours(route.drive_hours)} driving.</p>
        <table>
          <thead><tr><th>#</th><th>Transformer</th><th>Work</th><th class="num">Arrive</th><th class="num">Finish</th></tr></thead>
          <tbody>${route.stops.map((stop, index) => `
            <tr><td>${index + 1}</td><td>${esc(stop.transformer_id)}<br><span class="muted">${esc(stop.network_owner)},
              ${esc(words(band(stop)))}</span></td>
              <td><span class="work ${stop.work}">${words(stop.work)}</span></td>
              <td class="num">${stop.arrive}</td><td class="num">${stop.finish}</td></tr>`).join("")}</tbody>
        </table>
      </div>`).join("")}
    <div id="skipped">
      <h2>Skipped (${skipped.length})</h2>
      ${skipped.length ? `<table><thead><tr><th>Transformer</th><th>Work</th><th class="num">Exposure</th></tr></thead>
        <tbody>${skipped.map((c) => `<tr><td>${esc(c.transformer_id)}<br><span class="muted">${esc(c.network_owner)}</span></td>
          <td><span class="work ${c.work}">${words(c.work)}</span></td>
          <td class="num">${c.outage_exposure.toFixed(2)}</td></tr>`).join("")}</tbody></table>`
        : '<p class="muted">Every candidate is visited.</p>'}
    </div>`;
  $("day-filter").addEventListener("change", (event) => {
    shownDay = Number(event.target.value);
    renderPlan();
  });
  $("print").addEventListener("click", () => window.print());
  drawPlan(sheets, colours);
}

function drawPlan(routes, colours) {
  map.getSource("routes")?.setData({
    type: "FeatureCollection",
    features: routes.map((route) => ({
      type: "Feature", geometry: { type: "LineString", coordinates: route.path },
      properties: { colour: crewColour(colours.get(route.crew)) },
    })),
  });
  map.getSource("stops")?.setData({
    type: "FeatureCollection",
    features: routes.flatMap((route) => route.stops.map((stop, index) => point(stop.lon, stop.lat, {
      id: stop.transformer_id, label: String(index + 1), colour: crewColour(colours.get(route.crew)),
      crew: route.crew, day: route.day, work: words(stop.work), arrive: stop.arrive, finish: stop.finish,
    }))),
  });
  drawCandidates();
}

// --- Page ----------------------------------------------------------------------------------------------------

function showTab(name) {
  $("tab-candidates").setAttribute("aria-selected", name === "candidates");
  $("tab-plan").setAttribute("aria-selected", name === "plan");
  $("candidates-view").hidden = name !== "candidates";
  $("plan-view").hidden = name !== "plan";
}
$("tab-candidates").addEventListener("click", () => showTab("candidates"));
$("tab-plan").addEventListener("click", () => showTab("plan"));

function popup() {
  const hover = new maplibregl.Popup({ closeButton: false, closeOnClick: false, offset: 10 });
  const show = (html) => (event) => {
    map.getCanvas().style.cursor = "pointer";
    hover.setLngLat(event.lngLat).setHTML(html(event.features[0].properties)).addTo(map);
  };
  const hide = () => { map.getCanvas().style.cursor = ""; hover.remove(); };
  map.on("mousemove", "candidates", show((p) =>
    `<b>${esc(p.id)}</b><br>${esc(p.band)}, Outage Exposure ${p.exposure}<br>${p.picked ? "Picked" : "Not picked"}: click to change`));
  map.on("mousemove", "stops", show((p) =>
    `<b>${esc(p.id)}</b>: stop ${p.label}<br>${esc(p.crew)}, day ${p.day}<br>${esc(p.work)} ${p.arrive}–${p.finish}`));
  map.on("mousemove", "depots", show((p) => `<b>${esc(p.name)} Depot</b><br>${esc(p.owner)}, synthetic`));
  for (const layer of ["candidates", "stops", "depots"]) map.on("mouseleave", layer, hide);
}

map.on("load", async () => {
  for (const source of ["candidates", "routes", "stops", "depots"]) map.addSource(source, { type: "geojson", data: empty() });
  map.addLayer({
    id: "routes", type: "line", source: "routes", layout: { "line-join": "round", "line-cap": "round" },
    paint: { "line-color": ["get", "colour"], "line-width": 2.5, "line-opacity": 0.9 },
  });
  map.addLayer({
    id: "candidates", type: "circle", source: "candidates",
    paint: {
      "circle-radius": ["case", ["get", "routed"], 4, 6],
      "circle-color": ["case", ["get", "picked"], WORK_COLOUR, "rgba(255,255,255,0.6)"],
      "circle-stroke-color": ["case", ["get", "picked"], "#ffffff", "#8a8a86"], "circle-stroke-width": 2,
    },
  });
  map.addLayer({
    id: "stops", type: "circle", source: "stops",
    paint: { "circle-radius": 9, "circle-color": "#ffffff", "circle-stroke-color": ["get", "colour"], "circle-stroke-width": 3 },
  });
  map.addLayer({
    id: "stop-labels", type: "symbol", source: "stops",
    layout: { "text-field": ["get", "label"], "text-font": ["Open Sans Semibold"], "text-size": 11, "text-allow-overlap": true },
    paint: { "text-color": "#1a1a1a" },
  });
  map.addLayer({
    id: "depots", type: "circle", source: "depots",
    paint: { "circle-radius": 8, "circle-color": "#1a1a1a", "circle-stroke-color": "#ffffff", "circle-stroke-width": 2 },
  });
  map.addLayer({
    id: "depot-labels", type: "symbol", source: "depots",
    layout: { "text-field": ["get", "name"], "text-font": ["Open Sans Semibold"], "text-size": 12, "text-offset": [0, 1.3] },
    paint: { "text-color": "#1a1a1a", "text-halo-color": "#ffffff", "text-halo-width": 1.5 },
  });
  popup();
  map.on("click", "candidates", (event) => {
    const candidate = candidates.get(event.features[0].properties.id);
    candidate.picked = !candidate.picked;
    renderCandidates();
  });

  try {
    const [body, filters] = await Promise.all([loadCandidates(), (await fetch("/api/filters")).json()]);
    depots = body.depots;
    cap = body.cap;
    const defaults = body.defaults;
    $("crews").innerHTML = depots.map((depot) => `
      <label>${esc(depot.name)} (${esc(depot.network_owner)})
        <input id="crews-${depot.network_owner}" type="number" min="0" max="10" step="1" value="${defaults.crews[depot.network_owner]}">
      </label>`).join("");
    for (const key of SETTINGS) $(key).value = defaults[key];
    $("inspection_credit").value = Math.round(defaults.inspection_credit * 100);
    $("crew_size").value = body.crew_size;
    for (const owner of filters.network_owners) {
      $("owner").insertAdjacentHTML("beforeend", `<option value="${esc(owner.network_owner)}">${esc(owner.display_name)}</option>`);
    }
    map.getSource("depots").setData({
      type: "FeatureCollection",
      features: depots.map((depot) => point(depot.lon, depot.lat, { name: depot.name, owner: depot.network_owner })),
    });
    renderCandidates();
    const lons = [...candidates.values()].map((c) => c.lon).concat(depots.map((d) => d.lon));
    const lats = [...candidates.values()].map((c) => c.lat).concat(depots.map((d) => d.lat));
    map.fitBounds([[Math.min(...lons), Math.min(...lats)], [Math.max(...lons), Math.max(...lats)]], { padding: 40, duration: 0 });
  } catch (error) {
    state.textContent = error.message;
  }
});

for (const control of [$("owner"), ...document.querySelectorAll("input[name=band]")]) {
  control.addEventListener("change", renderCandidates);
}
$("inspection_credit").addEventListener("change", async () => {
  await loadCandidates();
  renderCandidates();
});
$("add-in-view").addEventListener("click", () => addAtRiskInView().catch((error) => { state.textContent = error.message; }));
$("solve").addEventListener("click", solve);
