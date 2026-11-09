// The Network Map: loads only what's in view from /api/map each time the map stops moving (Q35).

const COLOURS = { replace: "#d92d20", monitor: "#f2a900", ok: "#5f9e78" };
const STATUS_COLOUR = ["match", ["get", "replace_status"], "replace", COLOURS.replace, "monitor", COLOURS.monitor, COLOURS.ok];
const URGENT_FIRST = ["match", ["get", "replace_status"], "replace", 2, "monitor", 1, 0];
const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
const words = (value) => (value ? value[0].toUpperCase() + value.slice(1).replaceAll("_", " ") : "—");
const state = document.getElementById("state");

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
  hash: true,  // the view lives in the URL, so a Planner can share or reload it
});
map.addControl(new maplibregl.NavigationControl({ showCompass: false }));
map.addControl(new maplibregl.ScaleControl());

map.on("load", async () => {
  map.addSource("assets", { type: "geojson", data: { type: "FeatureCollection", features: [] } });
  map.addLayer({
    id: "spans", type: "line", source: "assets", filter: ["==", ["get", "kind"], "span"],
    layout: { "line-sort-key": URGENT_FIRST }, paint: { "line-color": STATUS_COLOUR, "line-width": 3 },
  });
  map.addLayer({
    id: "clusters", type: "circle", source: "assets", filter: ["==", ["get", "kind"], "cluster"],
    paint: {
      "circle-color": STATUS_COLOUR, "circle-opacity": 0.85, "circle-stroke-color": "#fff", "circle-stroke-width": 1.5,
      "circle-radius": ["interpolate", ["linear"], ["sqrt", ["get", "count"]], 1, 8, 30, 26, 100, 40],
    },
  });
  map.addLayer({
    id: "cluster-counts", type: "symbol", source: "assets", filter: ["==", ["get", "kind"], "cluster"],
    layout: { "text-field": ["to-string", ["get", "count"]], "text-font": ["Open Sans Semibold"], "text-size": 12 },
    paint: { "text-color": "#fff", "text-halo-color": "rgba(0,0,0,.35)", "text-halo-width": 1 },
  });
  map.addLayer({
    id: "poles", type: "circle", source: "assets", filter: ["==", ["get", "kind"], "pole"],
    layout: { "circle-sort-key": URGENT_FIRST },
    paint: { "circle-color": STATUS_COLOUR, "circle-radius": 4, "circle-stroke-color": "#fff", "circle-stroke-width": 1 },
  });
  map.addLayer({
    id: "transformers", type: "circle", source: "assets", filter: ["==", ["get", "kind"], "transformer"],
    layout: { "circle-sort-key": URGENT_FIRST },
    paint: { "circle-color": STATUS_COLOUR, "circle-radius": 7, "circle-stroke-color": "#1a1a1a", "circle-stroke-width": 2 },
  });

  for (const layer of ["clusters", "poles", "transformers", "spans"]) {
    map.on("mouseenter", layer, () => { map.getCanvas().style.cursor = "pointer"; });
    map.on("mouseleave", layer, () => { map.getCanvas().style.cursor = ""; });
  }
  map.on("click", "clusters", (event) => {
    map.easeTo({ center: event.lngLat, zoom: Math.min(map.getZoom() + 2, 14) });
  });
  map.on("click", (event) => {
    // A Transformer sits on its Pole, so a click there shows both cards; a Span only when nothing else is hit.
    const hits = map.queryRenderedFeatures(event.point, { layers: ["transformers", "poles", "spans"] });
    const transformer = hits.find((f) => f.layer.id === "transformers");
    const pole = hits.find((f) => f.layer.id === "poles");
    const shown = transformer || pole ? [transformer, pole].filter(Boolean) : hits.slice(0, 1);
    if (shown.length) {
      new maplibregl.Popup({ maxWidth: "300px" }).setLngLat(event.lngLat)
        .setHTML(shown.map((f) => card(f.properties)).join("<hr>")).addTo(map);
    }
  });

  await loadFilters();
  if (!location.hash) {
    try {
      const extent = await (await fetch("/api/map/extent")).json();
      map.fitBounds([[extent.west, extent.south], [extent.east, extent.north]], { padding: 30, animate: false });
    } catch { /* stays on the default view */ }
  }
  map.on("moveend", load);
  document.querySelectorAll("aside select, aside input").forEach((input) => input.addEventListener("change", load));
  load();
});

async function loadFilters() {
  try {
    const { network_owners: owners } = await (await fetch("/api/filters")).json();
    document.getElementById("owner").insertAdjacentHTML("beforeend", owners.map((o) =>
      `<option value="${esc(o.network_owner)}">${esc(o.display_name)}</option>`).join(""));
  } catch { state.textContent = "Couldn't load the Network Owners."; }
}

let pending = null;
async function load() {
  const bounds = map.getBounds();
  const params = new URLSearchParams({
    west: bounds.getWest(), south: bounds.getSouth(), east: bounds.getEast(), north: bounds.getNorth(),
    zoom: Math.floor(map.getZoom()),
  });
  const owner = document.getElementById("owner").value;
  if (owner) params.set("network_owner", owner);
  const statuses = [...document.querySelectorAll("input[name=status]:checked")].map((i) => i.value);
  const types = [...document.querySelectorAll("input[name=type]:checked")].map((i) => i.value);
  // All three statuses ticked means no filter; none ticked shows nothing.
  if (!statuses.length || !types.length) { show({ type: "FeatureCollection", features: [] }); state.textContent = "Nothing selected."; return; }
  if (statuses.length < 3) statuses.forEach((s) => params.append("replace_status", s));
  types.forEach((t) => params.append("asset_type", t));

  pending?.abort();
  pending = new AbortController();
  const started = performance.now();
  state.textContent = "Loading…";
  try {
    const response = await fetch(`/api/map?${params}`, { signal: pending.signal });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const body = await response.json();
    show({ type: "FeatureCollection", features: body.features });
    const seconds = ((performance.now() - started) / 1000).toFixed(2);
    const count = body.mode === "clusters"
      ? `${body.features.reduce((sum, f) => sum + f.properties.count, 0).toLocaleString()} assets in ${body.features.length} clusters`
      : `${body.features.length.toLocaleString()} assets`;
    state.textContent = `${count} · loaded in ${seconds}s${body.truncated ? " · capped, zoom in to see all" : ""}`;
  } catch (error) {
    if (error.name !== "AbortError") state.textContent = `Couldn't load the map: ${error.message}`;
  }
}

function show(collection) {
  map.getSource("assets").setData(collection);
}

function card(p) {
  const status = `<span class="chip ${esc(p.replace_status)}">${esc(p.replace_status || "—")}</span>`;
  if (p.kind === "transformer") {
    const id = encodeURIComponent(p.id);
    const risk = p.status === "in_service" && p.risk_band
      ? `Risk Band ${esc(p.risk_band)}, rank ${Number(p.risk_rank).toLocaleString()}` : esc(words(p.status));
    return `<strong>Transformer ${esc(p.id)}</strong> ${status}
      <div>${risk}</div>
      <div class="muted">${esc(p.manufacturer)} · Feeder ${esc(p.feeder_id)} · Pole ${esc(p.pole_id)}</div>
      <div class="card-actions"><a class="button" href="/#/t/${id}">Asset Detail</a>
        <a class="button secondary" href="/#/t/${id}/log">Log Work</a></div>`;
  }
  const name = p.kind === "pole" ? "Pole" : "Span";
  const extra = p.kind === "pole"
    ? (p.transformer_id ? `Transformer <a href="/#/t/${encodeURIComponent(p.transformer_id)}">${esc(p.transformer_id)}</a>` : "No Transformer")
    : `${Math.round(p.length_m)} m · ${esc(p.from_pole_id)} to ${esc(p.to_pole_id)}`;
  return `<strong>${name} ${esc(p.id)}</strong> ${status}
    <div>${esc(p.status_reason)}</div>
    <div class="rule">Rule-based status, not a prediction</div>
    <div class="muted">Installed ${esc(p.install_year)} · Feeder ${esc(p.feeder_id)}</div>
    <div>${extra}</div>`;
}
