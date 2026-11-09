// The field screens: Find, Asset Detail, Log Work and Retrain, routed by the URL hash so the back button works.

const screen = document.getElementById("screen");
const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;

const EVENT_LABEL = { inspection: "Inspection", repair: "Repair", fault: "Fault", replacement: "Replacement" };
const STATUS_LABEL = {
  in_service: "In service", failed_awaiting_replacement: "Failed Awaiting Replacement", decommissioned: "Decommissioned",
};
const RATINGS = {
  overall_condition: "Overall condition", bushing_condition: "Bushings", tank_corrosion: "Tank corrosion",
  arrestor_condition: "Surge arrestor",
};
const WRITE_BACK = {
  started: "Copying to bronze now. It should arrive within 2 minutes.",
  already_queued: "A copy to bronze is already queued, and this save goes with it.",
  failed: "Couldn't start the copy to bronze. The save is safe, and the next copy picks it up.",
};

const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
const words = (value) => (value ? value[0].toUpperCase() + value.slice(1).replaceAll("_", " ") : "");
const date = (value) => (value ? new Date(value.length === 10 ? value + "T00:00" : value)
  .toLocaleDateString("en-AU", { day: "numeric", month: "short", year: "numeric" }) : "—");
const dateTime = (value) => new Date(value)
  .toLocaleString("en-AU", { day: "numeric", month: "short", year: "numeric", hour: "numeric", minute: "2-digit" });
const chip = (text, kind = "") => (text ? `<span class="chip ${esc(kind)}">${esc(text)}</span>` : "");

class ApiError extends Error {}

async function api(path, options = {}) {
  const response = await fetch(path, { headers: { "Content-Type": "application/json" }, ...options });
  const body = await response.json().catch(() => null);
  if (!response.ok) {
    const detail = body?.detail;
    throw new ApiError(Array.isArray(detail) ? detail.map((d) => `${d.loc.at(-1)}: ${d.msg}`).join("; ")
      : detail || `Request failed (${response.status})`);
  }
  return body;
}

function show(html) {
  screen.innerHTML = html;
  window.scrollTo(0, 0);
}

function failed(error) {
  show(`<div class="card"><p class="error">${esc(error.message)}</p><a href="#/">Back to Find</a></div>`);
}

// ---- Find -----------------------------------------------------------------------------------------------------

function transformerRows(transformers, empty) {
  if (!transformers.length) return `<p>${esc(empty)}</p>`;
  return `<ul class="rows">${transformers.map((t) => `
    <li><a class="row" href="#/t/${encodeURIComponent(t.transformer_id)}">
      <div><strong>${esc(t.transformer_id)}</strong>
        <small><span class="nowrap">Pole ${esc(t.pole_id)}</span> · <span class="nowrap">Feeder ${esc(t.feeder_id)}</span>${t.distance_m != null
          ? ` · ${t.distance_m < 1000 ? Math.round(t.distance_m) + " m" : (t.distance_m / 1000).toFixed(1) + " km"}` : ""}</small>
      </div>
      <div class="chips">
        ${t.status !== "in_service" ? chip(STATUS_LABEL[t.status]) : ""}
        ${t.risk_rank ? chip(`#${t.risk_rank} ${t.risk_band}`, t.risk_band) : ""}
        ${chip(t.replace_status, t.replace_status)}
      </div>
    </a></li>`).join("")}</ul>`;
}

async function find() {
  show(`
    <div class="card stack">
      <h2>Find a Transformer</h2>
      <form id="search" class="inline">
        <input name="q" placeholder="Transformer or Pole ID" autocapitalize="characters" autocomplete="off" required>
        <button>Search</button>
      </form>
      <button id="near" class="secondary wide" type="button">Nearest to me</button>
      <div id="found"></div>
    </div>
    <div class="card stack">
      <h2>At risk</h2>
      <p>High and critical Risk Band, riskiest first.</p>
      <div class="inline">
        <select id="owner" aria-label="Network Owner"><option value="">All Network Owners</option></select>
        <select id="feeder" aria-label="Feeder"><option value="">All Feeders</option></select>
      </div>
      <div id="at-risk"><p>Loading…</p></div>
    </div>`);

  const found = document.getElementById("found");
  document.getElementById("search").addEventListener("submit", async (event) => {
    event.preventDefault();
    const q = new FormData(event.target).get("q").trim();
    found.innerHTML = "<p>Searching…</p>";
    try {
      const results = await api(`/api/transformers?q=${encodeURIComponent(q)}`);
      if (results.length === 1) location.hash = `#/t/${encodeURIComponent(results[0].transformer_id)}`;
      else found.innerHTML = transformerRows(results, `No Transformer or Pole ${q}.`);
    } catch (error) { found.innerHTML = `<p class="error">${esc(error.message)}</p>`; }
  });

  document.getElementById("near").addEventListener("click", () => {
    if (!navigator.geolocation) { found.innerHTML = "<p class=\"error\">Location isn't available in this browser.</p>"; return; }
    found.innerHTML = "<p>Finding your location…</p>";
    navigator.geolocation.getCurrentPosition(async ({ coords }) => {
      try {
        const results = await api(`/api/transformers/nearest?lat=${coords.latitude}&lon=${coords.longitude}`);
        found.innerHTML = transformerRows(results, "No Transformers found.");
      } catch (error) { found.innerHTML = `<p class="error">${esc(error.message)}</p>`; }
    }, (error) => {
      found.innerHTML = `<p class="error">Couldn't get your location: ${esc(error.message)}. Search by ID instead.</p>`;
    }, { enableHighAccuracy: true, timeout: 15000 });
  });

  const owner = document.getElementById("owner");
  const feeder = document.getElementById("feeder");
  const atRisk = document.getElementById("at-risk");
  const loadAtRisk = async () => {
    const params = new URLSearchParams();
    if (owner.value) params.set("network_owner", owner.value);
    if (feeder.value) params.set("feeder_id", feeder.value);
    try { atRisk.innerHTML = transformerRows(await api(`/api/transformers/at-risk?${params}`), "None at risk here."); }
    catch (error) { atRisk.innerHTML = `<p class="error">${esc(error.message)}</p>`; }
  };

  try {
    const { network_owners: owners } = await api("/api/filters");
    owner.insertAdjacentHTML("beforeend", owners.map((o) =>
      `<option value="${esc(o.network_owner)}">${esc(o.display_name)}</option>`).join(""));
    owner.addEventListener("change", () => {
      const feeders = owner.value ? owners.find((o) => o.network_owner === owner.value).feeders : [];
      feeder.innerHTML = `<option value="">All Feeders</option>${feeders.map((f) =>
        `<option>${esc(f)}</option>`).join("")}`;
      loadAtRisk();
    });
    feeder.addEventListener("change", loadAtRisk);
  } catch (error) { atRisk.innerHTML = `<p class="error">${esc(error.message)}</p>`; return; }
  loadAtRisk();
}

// ---- Asset Detail ---------------------------------------------------------------------------------------------

function riskCard(t) {
  if (t.status !== "in_service") {
    return `<div class="banner">${esc(STATUS_LABEL[t.status])}. No Risk is shown for this Transformer.</div>`;
  }
  if (!t.risk) return `<div class="banner quiet">Not scored yet.</div>`;
  const r = t.risk;
  return `
    <div class="card stack">
      <div class="chips" style="justify-content:flex-start">${chip(r.risk_band + " Risk Band", r.risk_band)}</div>
      <div><div class="risk">${(r.p_fail_12m * 100).toFixed(1)}%</div>
        <div class="muted">chance of Failure in the next 12 months</div></div>
      <div>Rank <strong>${r.risk_rank.toLocaleString()}</strong> of ${r.scored_transformers.toLocaleString()} in the fleet</div>
      ${r.drivers.length ? `<div><h2>Top Drivers</h2><ol class="drivers">${r.drivers.map((d) =>
        `<li>${esc(d)}</li>`).join("")}</ol></div>` : ""}
      <div class="hint">Scored ${date(r.score_date)} by model version ${esc(r.model_version)}</div>
    </div>`;
}

function ratingsText(e) {
  const given = Object.entries(RATINGS).filter(([key]) => e[key] != null).map(([key, label]) => `${label} ${e[key]}`);
  if (e.oil_leak != null) given.push(e.oil_leak ? "Oil leak" : "No oil leak");
  return given.join(" · ");
}

function historyRows(t) {
  if (!t.work_events.length) return "<p>No Work Events yet.</p>";
  return `<ul class="rows">${t.work_events.map((e) => `
    <li><div class="row" style="align-items:flex-start">
      <div>
        <strong>${esc(EVENT_LABEL[e.event_type] || e.event_type)}</strong>
        <small>${dateTime(e.event_ts)}${e.crew_id ? ` · ${esc(e.crew_id)}` : ""}</small>
        ${ratingsText(e) ? `<small>${esc(ratingsText(e))}</small>` : ""}
        ${e.failure_mode ? `<small>Failure mode: ${esc(words(e.failure_mode))}</small>` : ""}
        ${e.replaced_with_transformer_id ? `<small>Replaced by ${esc(e.replaced_with_transformer_id)}</small>` : ""}
        ${e.notes ? `<small>“${esc(e.notes)}”</small>` : ""}
      </div>
      <div class="chips">
        ${e.processed ? "" : chip("Not yet processed", "pending")}
        ${["form", "voice"].includes(e.source)
          ? `<a href="#/t/${encodeURIComponent(t.transformer_id)}/edit/${encodeURIComponent(e.event_id)}">Edit</a>` : ""}
      </div>
    </div></li>`).join("")}</ul>`;
}

async function detail(id) {
  show("<p>Loading…</p>");
  let t;
  try { t = await api(`/api/transformers/${encodeURIComponent(id)}`); } catch (error) { failed(error); return; }
  show(`
    <h1>${esc(t.transformer_id)}</h1>
    <p>${esc(t.network_owner_name || t.network_owner)} · <span class="nowrap">Feeder ${esc(t.feeder_id)}</span> ·
      <span class="nowrap">Pole ${esc(t.pole_id)}</span></p>
    ${riskCard(t)}
    ${t.replace_status ? `<div class="card"><h2>Replace Status ${chip(t.replace_status, t.replace_status)}</h2>
      <p style="margin:0">${esc(t.replace_reason)}</p></div>` : ""}
    ${t.status !== "decommissioned"
      ? `<p><a class="button wide" href="#/t/${encodeURIComponent(t.transformer_id)}/log">Log Work</a></p>` : ""}
    <div class="card"><h2>This unit</h2><dl class="facts">
      <dt>Manufacturer</dt><dd>${esc(t.manufacturer)}</dd>
      <dt>Installed</dt><dd>${date(t.install_date)} (${t.age_years} years)</dd>
      <dt>Rating</dt><dd>${esc(t.kva_rating)} kVA, ${esc(t.phases)}-phase</dd>
      <dt>Oil</dt><dd>${esc(words(t.oil_type))}</dd>
      <dt>Surge arrestor</dt><dd>${t.has_surge_arrestor ? "Yes" : "No"}</dd>
      <dt>Condition Rating</dt><dd>${t.latest_condition ?? "—"}${t.latest_condition_date
        ? ` (${date(t.latest_condition_date)})` : ""}</dd>
      <dt>Last Inspection</dt><dd>${date(t.last_inspection_date)}</dd>
    </dl></div>
    <div class="card"><h2>Work Events</h2>${historyRows(t)}</div>`);
}

// ---- Log Work -------------------------------------------------------------------------------------------------

function segmented(name, legend, choices, checked) {
  return `<fieldset class="segmented"><legend>${esc(legend)}</legend>${choices.map(([value, label]) => `
    <label><input type="radio" name="${esc(name)}" value="${esc(value)}"${String(checked ?? "") === String(value)
      ? " checked" : ""}><span>${esc(label)}</span></label>`).join("")}</fieldset>`;
}

function localInputValue(when) {
  const shifted = new Date(when.getTime() - when.getTimezoneOffset() * 60000);
  return shifted.toISOString().slice(0, 16);
}

// Tap to start, tap to stop, with a live transcript the Crew Member can edit (Q23).
function attachVoice(button, notes, status, onUse) {
  if (!Recognition) {
    button.hidden = true;
    status.textContent = "Voice isn't available in this browser. Type your notes instead.";
    return;
  }
  let recognition = null;
  button.addEventListener("click", () => {
    if (recognition) { recognition.stop(); return; }
    recognition = new Recognition();
    recognition.lang = "en-AU";
    recognition.continuous = true;
    recognition.interimResults = true;
    let committed = notes.value ? notes.value.trim() + " " : "";
    recognition.onstart = () => {
      onUse();
      button.textContent = "Tap to stop";
      button.classList.add("listening");
      status.textContent = "Listening…";
    };
    recognition.onresult = (event) => {
      let interim = "";
      for (let i = event.resultIndex; i < event.results.length; i++) {
        const text = event.results[i][0].transcript;
        if (event.results[i].isFinal) committed += text.trim() + " "; else interim += text;
      }
      notes.value = (committed + interim).trim();
    };
    recognition.onerror = (event) => { status.textContent = `Voice error: ${event.error}. You can type instead.`; };
    recognition.onend = () => {
      recognition = null;
      button.textContent = "Tap to talk";
      button.classList.remove("listening");
      if (!status.textContent.startsWith("Voice error")) status.textContent = "Stopped. Fix anything misheard before saving.";
    };
    recognition.start();
  });
}

async function logWork(id, eventId) {
  show("<p>Loading…</p>");
  let t, options, previous = null;
  try {
    [t, options] = await Promise.all([api(`/api/transformers/${encodeURIComponent(id)}`), api("/api/form-options")]);
    if (eventId) previous = (await api(`/api/work-events/${encodeURIComponent(eventId)}/versions`)).at(-1);
  } catch (error) { failed(error); return; }
  const was = previous || {};
  const ratingChoices = [["", "—"], ...[1, 2, 3, 4, 5].map((n) => [n, n])];

  show(`
    <h1>${eventId ? "Edit Work Event" : "Log Work"}</h1>
    <p>${esc(t.transformer_id)} · Pole ${esc(t.pole_id)}${eventId ? " · the earlier version is kept" : ""}</p>
    <form id="work" class="stack" novalidate>
      <div class="card stack">
        <label class="field" for="notes">Notes</label>
        <button id="talk" class="secondary wide" type="button">Tap to talk</button>
        <textarea id="notes" name="notes" placeholder="Talk or type what you found">${esc(was.notes)}</textarea>
        <div id="voice-status" class="hint"></div>
      </div>
      <div class="card stack">
        <label class="field" for="photo-input">Photos</label>
        <ul id="photos" class="rows photos"></ul>
        <label class="button secondary wide" for="photo-input">Add photo</label>
        <input id="photo-input" type="file" accept="image/*" multiple hidden>
        ${eventId ? '<div id="photos-before" class="hint"></div>' : ""}
      </div>
      <div class="card stack">
        ${segmented("event_type", "Work Event", options.event_types.map((v) => [v, EVENT_LABEL[v] || words(v)]), was.event_type)}
        <div><label class="field" for="event_ts">When</label>
          <input id="event_ts" name="event_ts" type="datetime-local" required
            value="${localInputValue(was.event_ts ? new Date(was.event_ts) : new Date())}"></div>
        <div><label class="field" for="crew_id">Crew</label>
          <select id="crew_id" name="crew_id"><option value="">Choose your crew</option>${options.crews.map((c) =>
            `<option${c === was.crew_id ? " selected" : ""}>${esc(c)}</option>`).join("")}</select></div>
      </div>
      <div class="card stack">
        <p style="margin:0">Condition Ratings, 1 best to 5 worst. Leave — where you didn't check.</p>
        ${Object.entries(RATINGS).map(([key, label]) => segmented(key, label, ratingChoices, was[key])).join("")}
        ${segmented("oil_leak", "Oil leak", [["", "Not checked"], ["true", "Yes"], ["false", "No"]], was.oil_leak)}
      </div>
      <div class="card stack" id="failure" hidden>
        <div><label class="field" for="failure_mode">Failure mode</label>
          <select id="failure_mode" name="failure_mode"><option value="" id="no-failure"></option>${options.failure_modes.map((m) =>
            `<option value="${esc(m)}"${m === was.failure_mode ? " selected" : ""}>${esc(words(m))}</option>`).join("")}</select>
          <div id="failure-hint" class="hint"></div></div>
        <div id="replacement" hidden><label class="field" for="new_manufacturer">New unit's manufacturer</label>
          <input id="new_manufacturer" name="new_manufacturer" list="makers" placeholder="Unknown"
            value="${esc(was.new_manufacturer === "Unknown" ? "" : was.new_manufacturer)}">
          <datalist id="makers">${options.manufacturers.map((m) => `<option value="${esc(m)}">`).join("")}</datalist>
          <div class="hint">${was.replaced_with_transformer_id
            ? `The new unit is ${esc(was.replaced_with_transformer_id)}.`
            : "The app creates the new Transformer's ID when you save."}</div></div>
      </div>
      <p id="problem" class="error" hidden></p>
      <button class="wide" id="save">Save</button>
      <a class="button secondary wide" href="#/t/${encodeURIComponent(t.transformer_id)}">Cancel</a>
    </form>`);

  const form = document.getElementById("work");
  const notes = document.getElementById("notes");
  let source = was.source === "voice" ? "voice" : "form";
  attachVoice(document.getElementById("talk"), notes, document.getElementById("voice-status"), () => { source = "voice"; });
  const photosToSave = attachPhotos(document.getElementById("photo-input"), document.getElementById("photos"));
  if (eventId) {
    api(`/api/work-events/${encodeURIComponent(eventId)}/photos`).then((before) => {
      if (before.length) document.getElementById("photos-before").textContent =
        `${before.length} photo${before.length === 1 ? " is" : "s are"} already attached. Photos you add here join them.`;
    }).catch(() => {});
  }

  // A failure mode only on a Fault (required, unknown allowed) or a Replacement (optional, Q19).
  const showFailureFields = () => {
    const type = form.elements.event_type.value;
    document.getElementById("failure").hidden = !["fault", "replacement"].includes(type);
    document.getElementById("replacement").hidden = type !== "replacement";
    document.getElementById("no-failure").textContent = type === "fault" ? "Choose a failure mode" : "None, a Planned Replacement";
    document.getElementById("failure-hint").textContent = type === "fault"
      ? "Required. Choose Unknown if you can't tell." : "Only if the old unit failed. A Planned Replacement has none.";
  };
  form.addEventListener("change", showFailureFields);
  showFailureFields();

  const problem = document.getElementById("problem");
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const field = (name) => form.elements[name].value;
    const type = field("event_type");
    const reason = !type ? "Choose the Work Event type."
      : !field("event_ts") ? "Set when the work happened."
      : type === "fault" && !field("failure_mode") ? "A Fault needs a failure mode. Choose Unknown if you can't tell." : null;
    if (reason) { problem.textContent = reason; problem.hidden = false; return; }

    const rating = (name) => (field(name) ? Number(field(name)) : null);
    const failureMode = ["fault", "replacement"].includes(type) ? field("failure_mode") || null : null;
    const body = {
      transformer_id: t.transformer_id, event_type: type, event_ts: new Date(field("event_ts")).toISOString(),
      crew_id: field("crew_id") || null, oil_leak: field("oil_leak") === "" ? null : field("oil_leak") === "true",
      overall_condition: rating("overall_condition"), bushing_condition: rating("bushing_condition"),
      tank_corrosion: rating("tank_corrosion"), arrestor_condition: rating("arrestor_condition"),
      failure_mode: failureMode,
      new_manufacturer: type === "replacement" ? field("new_manufacturer").trim() || "Unknown" : null,
      notes: notes.value.trim() || null, source,
    };
    const save = document.getElementById("save");
    save.disabled = true;
    save.textContent = "Saving…";
    problem.hidden = true;
    try {
      const saved = await api(eventId ? `/api/work-events/${encodeURIComponent(eventId)}` : "/api/work-events",
        { method: eventId ? "PUT" : "POST", body: JSON.stringify(body) });
      const photos = photosToSave();
      if (photos.length) save.textContent = `Saved. Attaching ${photos.length} photo${photos.length === 1 ? "" : "s"}…`;
      showSaved(t, saved, photos, await uploadPhotos(saved.event_id, photos));
    } catch (error) {
      problem.textContent = error instanceof ApiError ? `Not saved: ${error.message}` : "Not saved: no connection.";
      problem.hidden = false;
      save.disabled = false;
      save.textContent = "Save";
    }
  });
}

function showSaved(t, saved, photos = [], photosFailed = []) {
  const attached = photos.length - photosFailed.length;
  show(`
    <div class="card stack">
      <h1>Saved</h1>
      <p style="margin:0">Stored in Lakebase at ${dateTime(saved.updated_at)}. It shows in the history now, marked
        not yet processed until the next refresh.</p>
      ${saved.replaced_with_transformer_id ? `<p style="margin:0">The new unit is
        <strong>${esc(saved.replaced_with_transformer_id)}</strong>.</p>` : ""}
      ${attached ? `<p style="margin:0">${attached} photo${attached === 1 ? "" : "s"} attached.</p>` : ""}
      ${photosFailed.length ? `<p class="error" style="margin:0">${photosFailed.length} photo${photosFailed.length === 1
        ? "" : "s"} didn't upload. The Work Event is saved.</p>
        <button id="retry-photos" class="secondary wide">Try the photos again</button>` : ""}
      <p id="bronze" class="hint" style="margin:0">${esc(WRITE_BACK[saved.write_back] || saved.write_back)}</p>
      <a class="button wide" href="#/t/${encodeURIComponent(t.transformer_id)}">Back to ${esc(t.transformer_id)}</a>
    </div>`);
  document.getElementById("retry-photos")?.addEventListener("click", async (event) => {
    event.target.disabled = true;
    event.target.textContent = "Attaching…";
    const stillFailed = await uploadPhotos(saved.event_id, photosFailed);
    showSaved(t, saved, photos, stillFailed);
  });
  if (saved.write_back_run_id) watchBronze(saved.write_back_run_id);
}

// Story 53: follow the run carrying this save until it has reached bronze, while the Saved screen is showing.
let bronzeWatch = 0;

function watchBronze(runId) {
  const watch = ++bronzeWatch;
  const poll = async () => {
    await new Promise((resolve) => setTimeout(resolve, 5000));
    const line = document.getElementById("bronze");
    if (watch !== bronzeWatch || !line) return;
    let run;
    try { run = await api(`/api/write-back/${runId}`); } catch { poll(); return; }
    if (run.reached_bronze) {
      line.innerHTML = `${chip("Reached bronze", "ok")} The save is in the lakehouse.`;
    } else if (["TERMINATED", "INTERNAL_ERROR", "SKIPPED"].includes(run.state)) {
      line.textContent = "The copy to bronze didn't finish. The save is safe in Lakebase, and the next copy picks it up.";
    } else {
      line.textContent = `${run.state === "QUEUED" ? "Copy to bronze queued" : "Copying to bronze now"}. `
        + "It should arrive within 2 minutes.";
      poll();
    }
  };
  poll();
}

// ---- Retrain --------------------------------------------------------------------------------------------------

const RUN_LABEL = {
  QUEUED: "Queued", PENDING: "Starting", BLOCKED: "Waiting", RUNNING: "Running", TERMINATING: "Finishing",
  WAITING_FOR_RETRY: "Retrying",
};
const RANKING_SORT = { rank_change: "Biggest risers", challenger_rank: "Challenger rank", champion_rank: "Champion rank" };
const percent = (value) => (value == null ? "—" : `${(value * 100).toFixed(1)}%`);
const fixed = (value, digits) => (value == null ? "—" : Number(value).toFixed(digits));
const signed = (value) => (value == null ? "—" : `${value > 0 ? "+" : ""}${Number(value).toLocaleString()}`);
const running = (run) => Boolean(run && RUN_LABEL[run.state]);

function runText(job, run) {
  if (!run) return `${job}: no runs yet.`;
  const state = RUN_LABEL[run.state] || (run.result ? words(run.result.toLowerCase()) : words(run.state.toLowerCase()));
  return `${job}: ${state}. <a href="${esc(run.url)}" target="_blank" rel="noopener">Open the run</a>`;
}

function modelRows(champion, challenger) {
  const rows = [
    ["Model version", (m) => esc(m.model_version)],
    ["Trained", (m) => (m.trained_at ? dateTime(m.trained_at) : "—")],
    ["Replayed records in training", (m) => (m.replayed_records ?? "—").toLocaleString()],
    ["AUC", (m) => fixed(m.auc, 3)],
    ["Failures caught in the top 10%", (m) => percent(m.top_10pct_capture)],
    ["Brier score", (m) => fixed(m.brier, 4)],
    ["Expected / actual Failures", (m) => `${fixed(m.expected_failures, 0)} / ${fixed(m.actual_failures, 0)}`],
    ...(challenger ? [
      ["Bad Batch Risk against peers", (m) => `${fixed(m.batch_lift, 1)}×`],
      ["Bad Batch units in the top 10%", (m) => (m.batch_units_top_10pct ?? "—").toLocaleString()],
    ] : []),
  ];
  const models = challenger ? [champion, challenger] : [champion];
  return `<table class="compare"><thead><tr><th></th><th>Champion</th>${challenger ? "<th>Challenger</th>" : ""}</tr></thead>
    <tbody>${rows.map(([label, cell]) => `<tr><th scope="row">${label}</th>${models.map((m) =>
      `<td>${cell(m)}</td>`).join("")}</tr>`).join("")}</tbody></table>`;
}

function rankingRows(rows) {
  return rows.map((r) => `<tr>
    <td><a href="#/t/${encodeURIComponent(r.transformer_id)}">${esc(r.transformer_id)}</a>
      ${r.is_bad_batch_description ? chip("Bad Batch", "high") : ""}<small>${esc(r.manufacturer)}</small></td>
    <td>${r.champion_risk_rank.toLocaleString()}</td><td>${r.challenger_risk_rank.toLocaleString()}</td>
    <td class="${r.rank_change > 0 ? "up" : r.rank_change < 0 ? "down" : ""}">${signed(r.rank_change)}</td></tr>`).join("");
}

let retrainPoll = null;

async function retrainScreen(sort = "rank_change") {
  clearTimeout(retrainPoll);
  let screenData, ranking;
  try {
    [screenData, ranking] = await Promise.all([api("/api/retrain"), api(`/api/retrain/ranking?sort=${sort}`)]);
  } catch (error) { failed(error); return; }
  const { champion, challenger, batch, runs } = screenData;
  const training = running(runs.train), promoting = running(runs.promote);

  show(`
    <h1>Retrain</h1>
    <p>The Champion produces today's Risk. A Challenger is trained on newer records and compared on the same
      validation window before it takes over.</p>
    ${challenger ? `<div class="banner quiet">Version ${esc(challenger.model_version)} was trained
      ${challenger.trained_at ? dateTime(challenger.trained_at) : ""} with
      ${(challenger.replayed_records ?? 0).toLocaleString()} replayed Bad Batch records. Those replayed records, not
      one live Work Event, cause the shift shown here.</div>`
      : `<div class="banner quiet">No Challenger. Version ${esc(champion.model_version)} is the Champion. Start a
      retrain to train one on the latest records.</div>`}
    <div class="card">${modelRows(champion, challenger)}</div>
    ${batch ? `<div class="card"><h2>Bad Batch movement</h2>
      <p style="margin:0"><strong>${batch.moved_up.toLocaleString()} of ${batch.units.toLocaleString()}</strong>
        Bad Batch Transformers moved up the ranking under the Challenger, by ${signed(batch.mean_rank_change)} places
        on average. The rest of the fleet moved ${signed(batch.rest_mean_rank_change)}.</p>
      <div class="hint">Bad Batch here means the make and install years in its description.</div></div>` : ""}
    <div class="card stack">
      <button id="train" class="wide"${training ? " disabled" : ""}>${training ? "Retrain running…" : "Start retrain"}</button>
      <div class="hint">${runText("ml_train", runs.train)}</div>
      <button id="promote" class="secondary wide"${!challenger || promoting ? " disabled" : ""}>${promoting
        ? "Promoting…" : challenger ? `Promote version ${esc(challenger.model_version)}` : "Promote (no Challenger)"}</button>
      <div class="hint">${runText("ml_promote", runs.promote)}</div>
      <p id="retrain-problem" class="error" hidden></p>
    </div>
    ${challenger ? `<div class="card"><h2>Rank changes</h2>
      ${segmented("sort", "Sort by", Object.entries(RANKING_SORT), sort)}
      <div class="scroll"><table class="ranking"><thead><tr><th>Transformer</th><th>Champion rank</th>
        <th>Challenger rank</th><th>Change</th></tr></thead><tbody>${rankingRows(ranking)}</tbody></table></div>
      <div class="hint">The first ${ranking.length} Transformers by this order. Rank 1 is the riskiest.</div></div>` : ""}`);

  const problem = document.getElementById("retrain-problem");
  const startJob = (button, path) => button.addEventListener("click", async () => {
    button.disabled = true;
    problem.hidden = true;
    try {
      await api(path, { method: "POST" });
      retrainScreen(sort);
    } catch (error) {
      problem.textContent = error.message;
      problem.hidden = false;
      button.disabled = false;
    }
  });
  startJob(document.getElementById("train"), "/api/retrain/train");
  startJob(document.getElementById("promote"), "/api/retrain/promote");
  document.querySelectorAll('input[name="sort"]').forEach((input) =>
    input.addEventListener("change", () => retrainScreen(input.value)));
  // Follow a run while it's in progress, but only while this screen is showing.
  if (training || promoting) {
    retrainPoll = setTimeout(() => { if (location.hash === "#/retrain") retrainScreen(sort); }, 15000);
  }
}

// ---- Photos ---------------------------------------------------------------------------------------------------

const PHOTO_EDGE = 1600;  // Enough to see a defect, small enough to upload from the field.

// A JPEG no larger than PHOTO_EDGE on its long side. Safari decodes HEIC, so iPhone photos come out as JPEG too.
async function shrink(file) {
  const bitmap = await createImageBitmap(file);
  const scale = Math.min(1, PHOTO_EDGE / Math.max(bitmap.width, bitmap.height));
  const canvas = document.createElement("canvas");
  canvas.width = Math.round(bitmap.width * scale);
  canvas.height = Math.round(bitmap.height * scale);
  canvas.getContext("2d").drawImage(bitmap, 0, 0, canvas.width, canvas.height);
  return new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", 0.85));
}

async function postPhoto(path, blob, tags = []) {
  const body = new FormData();
  body.append("photo", blob, "photo.jpg");
  tags.forEach((tag) => body.append("tags", tag));
  const response = await fetch(path, { method: "POST", body });
  if (!response.ok) throw new ApiError(`Request failed (${response.status})`);
  return response.json();
}

// Photos picked on Log Work. Each is checked for defects at once; the tags are suggestions to remove (story 49).
function attachPhotos(input, list) {
  const photos = [];
  const render = () => {
    list.innerHTML = photos.map((photo, i) => `
      <li class="photo">
        <img src="${photo.url}" alt="Photo ${i + 1}">
        <div class="stack">
          <div class="chips start">${photo.tags.map((tag) => `
            <button type="button" class="chip tag" data-photo="${i}" data-tag="${esc(tag)}"
              aria-label="Remove ${esc(words(tag))}">${esc(words(tag))} ×</button>`).join("")}</div>
          <div class="hint">${photo.status === "checking" ? "Checking for defects… Saving now attaches it untagged."
            : photo.status === "failed" ? "Couldn't suggest defects. The photo still saves."
            : photo.tags.length ? "Suggested defects. Tap one that's wrong to remove it."
            : "No defects suggested."}</div>
          <button type="button" class="link" data-remove="${i}">Remove photo</button>
        </div>
      </li>`).join("");
  };
  list.addEventListener("click", (event) => {
    const { photo, tag, remove } = event.target.dataset;
    if (tag) photos[photo].tags = photos[photo].tags.filter((t) => t !== tag);
    if (remove) URL.revokeObjectURL(photos.splice(remove, 1)[0].url);
    render();
  });
  input.addEventListener("change", async () => {
    for (const file of input.files) {
      const photo = { tags: [], status: "checking" };
      try {
        photo.blob = await shrink(file);
      } catch {
        photo.blob = file;  // Couldn't decode it here; send it as taken.
      }
      photo.url = URL.createObjectURL(photo.blob);
      photos.push(photo);
      render();
      postPhoto("/api/photo-tags", photo.blob)
        .then((result) => { photo.tags = result.tags; photo.status = result.tagging; })
        .catch(() => { photo.status = "failed"; })
        .finally(render);
    }
    input.value = "";
  });
  // Tags still being checked haven't been seen by the Crew Member, so those photos go untagged.
  return () => photos.map((photo) => ({ blob: photo.blob, tags: photo.status === "checking" ? [] : photo.tags }));
}

// Each photo after the save, so a photo problem never loses the record (story 50).
async function uploadPhotos(eventId, photos) {
  const failed = [];
  for (const photo of photos) {
    try {
      await postPhoto(`/api/work-events/${encodeURIComponent(eventId)}/photos`, photo.blob, photo.tags);
    } catch {
      failed.push(photo);
    }
  }
  return failed;
}

// ---- Routes ---------------------------------------------------------------------------------------------------

function route() {
  const [, kind, id, action, eventId] = location.hash.replace(/^#/, "").split("/").map(decodeURIComponent);
  if (kind === "retrain") retrainScreen();
  else if (kind === "t" && id && action === "log") logWork(id);
  else if (kind === "t" && id && action === "edit" && eventId) logWork(id, eventId);
  else if (kind === "t" && id) detail(id);
  else find();
}

window.addEventListener("hashchange", route);
route();
