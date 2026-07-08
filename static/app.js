let activeCaseId = null;
let cases = [];
let measurePoints = [];
let map = null;
let mapLayers = { exif: null, band: null, pins: [] };

// each init/bind step runs in its own try/catch - a failure in one
// (the map depends on Leaflet loading from a CDN, which isn't guaranteed)
// must never be able to stop the rest of the buttons from getting wired up
function safeInit(name, fn) {
  try {
    fn();
  } catch (err) {
    console.error(`spy-geoint: ${name} failed to initialize`, err);
  }
}

document.addEventListener("DOMContentLoaded", () => {
  safeInit("orbit background", initOrbitCanvas);
  safeInit("map", initMap);
  safeInit("case controls", bindCaseControls);
  safeInit("image upload", bindImageUpload);
  safeInit("measurement canvas", bindMeasurementCanvas);
  safeInit("vision panel", bindVision);
  safeInit("sun calculator", bindSunCalc);
  safeInit("reverse image search", bindReverseImage);
  safeInit("clue log", bindClueLog);
  safeInit("hypothesis panel", bindHypothesis);
  safeInit("load cases", loadCases);
});

function escapeHtml(str) {
  const div = document.createElement("div");
  div.textContent = str == null ? "" : String(str);
  return div.innerHTML;
}

function buildInlineSearchLink(text) {
  if (!text || !text.trim()) return "";
  const q = encodeURIComponent(text.trim());
  return `<a class="clue-search-link" href="https://www.google.com/search?q=${q}" target="_blank" rel="noopener" title="Search this clue on Google">&#128269;</a>`;
}

async function postJSON(url, body) {
  const res = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  return res.json();
}

// ---------------------------------------------------------------------------
// Animated orbit background — the signature element. A few slow-drifting
// rings representing satellite tracking passes, nothing that competes
// with the actual map for attention.
// ---------------------------------------------------------------------------
function initOrbitCanvas() {
  const canvas = document.getElementById("orbit-canvas");
  const ctx = canvas.getContext("2d");
  let rings = [];

  function resize() {
    canvas.width = window.innerWidth;
    canvas.height = window.innerHeight;
  }
  window.addEventListener("resize", resize);
  resize();

  const ringCount = 4;
  for (let i = 0; i < ringCount; i++) {
    rings.push({
      cx: canvas.width * (0.15 + Math.random() * 0.7),
      cy: canvas.height * (0.15 + Math.random() * 0.7),
      r: 40 + Math.random() * 60,
      speed: 0.15 + Math.random() * 0.2,
      angle: Math.random() * Math.PI * 2,
      color: Math.random() > 0.5 ? "0,229,255" : "255,180,84",
    });
  }

  function tick() {
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    rings.forEach((ring) => {
      ring.angle += 0.002 * ring.speed;
      ctx.beginPath();
      ctx.arc(ring.cx, ring.cy, ring.r, 0, Math.PI * 2);
      ctx.strokeStyle = `rgba(${ring.color}, 0.12)`;
      ctx.lineWidth = 1;
      ctx.stroke();

      const dotX = ring.cx + Math.cos(ring.angle) * ring.r;
      const dotY = ring.cy + Math.sin(ring.angle) * ring.r;
      ctx.beginPath();
      ctx.arc(dotX, dotY, 2.5, 0, Math.PI * 2);
      ctx.fillStyle = `rgba(${ring.color}, 0.6)`;
      ctx.fill();
    });
    requestAnimationFrame(tick);
  }

  if (!window.matchMedia("(prefers-reduced-motion: reduce)").matches) tick();
}

// ---------------------------------------------------------------------------
// The map — EXIF exact pin, sun-calc latitude band, candidate pins
// ---------------------------------------------------------------------------
function initMap() {
  if (typeof L === "undefined") {
    const mapEl = document.getElementById("map");
    if (mapEl) {
      mapEl.innerHTML = `<div style="padding:24px; color:#5f7086; font-size:12px;">
        Map library didn't load (blocked by an ad blocker/extension, or a network issue reaching the CDN).
        Everything else on this page still works — reload the page or check your network to get the map back.
      </div>`;
    }
    throw new Error("Leaflet (L) is not defined - CDN script likely failed to load");
  }

  map = L.map("map", { worldCopyJump: true }).setView([20, 0], 2);
  L.tileLayer("https://{s}.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}{r}.png", {
    attribution: '&copy; OpenStreetMap &copy; CARTO',
    maxZoom: 18,
  }).addTo(map);

  map.on("click", async (e) => {
    if (!activeCaseId) {
      alert("Open a case first.");
      return;
    }
    const note = prompt("Note for this candidate location (why do you think it's here?):");
    if (note === null) return;
    await postJSON(`/api/cases/${activeCaseId}/pins`, { lat: e.latlng.lat, lng: e.latlng.lng, note });
    loadMapData();
    loadClues();
  });
}

async function loadMapData() {
  if (!map) return; // map failed to init (see initMap) - rest of the app still works fine without it
  clearMapLayers();
  if (!activeCaseId) return;
  const res = await fetch(`/api/cases/${activeCaseId}/map-data`);
  const data = await res.json();
  if (!data.ok) return;

  if (data.exif_gps) {
    const marker = L.circleMarker([data.exif_gps.lat, data.exif_gps.lon], {
      radius: 9, color: "#2dd4a7", fillColor: "#2dd4a7", fillOpacity: 0.85, weight: 2,
    }).addTo(map).bindPopup(`<b>EXIF GPS (exact)</b><br>${data.exif_gps.lat.toFixed(5)}, ${data.exif_gps.lon.toFixed(5)}`);
    mapLayers.exif = marker;
    map.setView([data.exif_gps.lat, data.exif_gps.lon], 6);
  }

  if (data.sun_calc && data.sun_calc.candidates && data.sun_calc.candidates.length) {
    data.sun_calc.candidates.forEach((lat) => {
      const band = L.rectangle(
        [[lat - 1.2, -180], [lat + 1.2, 180]],
        { color: "#ffb454", weight: 1, fillColor: "#ffb454", fillOpacity: 0.12 }
      ).addTo(map).bindPopup(`<b>Sun-calc candidate latitude</b><br>${lat}° (declination ${data.sun_calc.declination}°)`);
      mapLayers.band = mapLayers.band || [];
      mapLayers.band.push(band);
    });
  }

  data.pins.forEach((pin) => {
    const marker = L.circleMarker([pin.lat, pin.lng], {
      radius: 8, color: "#ff6b4a", fillColor: "#ff6b4a", fillOpacity: 0.8, weight: 2,
    }).addTo(map).bindPopup(`
      <b>Candidate pin</b><br>${escapeHtml(pin.note)}<br>
      <a href="#" onclick="deletePin(${pin.id}); return false;" style="color:#ff6b4a;">remove</a>
    `);
    mapLayers.pins.push(marker);
  });
}

function clearMapLayers() {
  if (mapLayers.exif) map.removeLayer(mapLayers.exif);
  if (mapLayers.band) mapLayers.band.forEach((b) => map.removeLayer(b));
  mapLayers.pins.forEach((p) => map.removeLayer(p));
  mapLayers = { exif: null, band: null, pins: [] };
}

async function deletePin(pinId) {
  if (!activeCaseId) return;
  await fetch(`/api/cases/${activeCaseId}/pins/${pinId}`, { method: "DELETE" });
  loadMapData();
  loadClues();
}

// ---------------------------------------------------------------------------
// Case management
// ---------------------------------------------------------------------------
function bindCaseControls() {
  document.getElementById("btn-new-case").addEventListener("click", () => {
    const form = document.getElementById("new-case-form");
    form.style.display = form.style.display === "none" ? "flex" : "none";
  });
  document.getElementById("btn-confirm-new-case").addEventListener("click", createCase);
  document.getElementById("case-select").addEventListener("change", (e) => {
    activeCaseId = e.target.value ? parseInt(e.target.value, 10) : null;
    onCaseChanged();
  });
}

async function loadCases() {
  const res = await fetch("/api/cases");
  cases = await res.json();
  const select = document.getElementById("case-select");
  select.innerHTML = cases.length
    ? cases.map((c) => `<option value="${c.id}">#${c.id} — ${escapeHtml(c.label)}</option>`).join("")
    : `<option value="">No cases yet</option>`;
  if (cases.length && !activeCaseId) {
    activeCaseId = cases[0].id;
    select.value = activeCaseId;
  }
  onCaseChanged();
}

async function createCase() {
  const label = document.getElementById("new-case-label").value.trim();
  if (!label) return;
  const data = await postJSON("/api/cases", { label });
  if (data.ok) {
    activeCaseId = data.case.id;
    document.getElementById("new-case-label").value = "";
    document.getElementById("new-case-form").style.display = "none";
    await loadCases();
    document.getElementById("case-select").value = activeCaseId;
  }
}

function onCaseChanged() {
  document.getElementById("no-case-banner").style.display = activeCaseId ? "none" : "block";
  document.getElementById("input-image-file").disabled = !activeCaseId;
  resetImageStage();
  loadClues();
  loadHypothesis();
  loadMapData();
}

// ---------------------------------------------------------------------------
// Image upload + EXIF
// ---------------------------------------------------------------------------
function bindImageUpload() {
  document.getElementById("input-image-file").addEventListener("change", async (e) => {
    const file = e.target.files[0];
    if (!file) return;
    if (!activeCaseId) {
      document.getElementById("results-exif").innerHTML = `<div class="warn-line">Open a case first (click + NEW CASE above).</div>`;
      return;
    }
    const formData = new FormData();
    formData.append("file", file);
    const res = await fetch(`/api/cases/${activeCaseId}/upload`, { method: "POST", body: formData });
    const data = await res.json();
    if (!data.ok) {
      document.getElementById("results-exif").innerHTML = `<div class="warn-line">${escapeHtml(data.error)}</div>`;
      return;
    }
    document.getElementById("case-image").src = `/api/cases/${activeCaseId}/image?t=${Date.now()}`;
    document.getElementById("image-stage").style.display = "block";
    document.getElementById("case-image").onload = sizeMeasurementCanvas;
    renderExif(data.exif);
    loadClues();
    loadMapData();
  });
}

function resetImageStage() {
  document.getElementById("image-stage").style.display = "none";
  document.getElementById("results-exif").innerHTML = "";
  measurePoints = [];
  if (activeCaseId) {
    const img = document.getElementById("case-image");
    img.src = `/api/cases/${activeCaseId}/image?t=${Date.now()}`;
    img.onload = () => {
      document.getElementById("image-stage").style.display = "block";
      sizeMeasurementCanvas();
    };
    img.onerror = () => { document.getElementById("image-stage").style.display = "none"; };
  }
}

function renderExif(exif) {
  const container = document.getElementById("results-exif");
  if (!exif.ok) {
    container.innerHTML = `<div class="warn-line">${escapeHtml(exif.error)}</div>`;
    return;
  }
  let body = "";
  if (exif.has_gps) {
    body += `<div class="kv-row"><span class="kv-key">GPS</span><span class="kv-val">${exif.gps.lat.toFixed(5)}, ${exif.gps.lon.toFixed(5)}</span></div>`;
    body += `<div class="kv-row"><span class="kv-key">Map</span><span class="kv-val" style="color:var(--teal);">plotted below &darr;</span></div>`;
  }
  if (exif.timestamp) body += `<div class="kv-row"><span class="kv-key">Timestamp</span><span class="kv-val">${escapeHtml(exif.timestamp)}</span></div>`;
  Object.entries(exif.camera || {}).forEach(([k, v]) => {
    body += `<div class="kv-row"><span class="kv-key">${escapeHtml(k)}</span><span class="kv-val">${escapeHtml(v)}</span></div>`;
  });
  if (!body) body = `<div class="manual-note">No GPS/camera EXIF found${(exif.warnings||[]).length ? ": " + escapeHtml(exif.warnings[0]) : "."}</div>`;
  container.innerHTML = `<div class="result-block"><div class="result-block-head">EXIF</div><div class="result-block-body">${body}</div></div>`;
}

// ---------------------------------------------------------------------------
// Shadow measurement canvas
// ---------------------------------------------------------------------------
function sizeMeasurementCanvas() {
  const img = document.getElementById("case-image");
  const canvas = document.getElementById("measure-canvas");
  canvas.width = img.clientWidth;
  canvas.height = img.clientHeight;
  redrawMeasurement();
}

function bindMeasurementCanvas() {
  const canvas = document.getElementById("measure-canvas");
  canvas.addEventListener("click", (e) => {
    const rect = canvas.getBoundingClientRect();
    const x = e.clientX - rect.left;
    const y = e.clientY - rect.top;
    if (measurePoints.length >= 3) return;
    measurePoints.push({ x, y });
    redrawMeasurement();
    if (measurePoints.length === 3) computeElevationFromPoints();
  });

  document.getElementById("btn-reset-measurement").addEventListener("click", () => {
    measurePoints = [];
    redrawMeasurement();
    document.getElementById("measure-readout").textContent = "";
  });

  window.addEventListener("resize", () => {
    if (document.getElementById("image-stage").style.display !== "none") sizeMeasurementCanvas();
  });
}

function redrawMeasurement() {
  const canvas = document.getElementById("measure-canvas");
  const ctx = canvas.getContext("2d");
  ctx.clearRect(0, 0, canvas.width, canvas.height);

  const labels = ["BASE", "TOP", "SHADOW TIP"];
  measurePoints.forEach((p, i) => {
    ctx.beginPath();
    ctx.arc(p.x, p.y, 5, 0, Math.PI * 2);
    ctx.fillStyle = "#ff6b4a";
    ctx.fill();
    ctx.font = "10px JetBrains Mono, monospace";
    ctx.fillStyle = "#dce6f0";
    ctx.fillText(labels[i], p.x + 8, p.y - 8);
  });

  if (measurePoints.length >= 2) drawLine(ctx, measurePoints[0], measurePoints[1], "#00e5ff");
  if (measurePoints.length >= 3) drawLine(ctx, measurePoints[0], measurePoints[2], "#ff6b4a");

  const instructions = document.getElementById("measure-instructions");
  const steps = ["Click the BASE of a vertical object.", "Now click its TOP.", "Now click the TIP of its shadow."];
  instructions.innerHTML = measurePoints.length < 3
    ? `<b>${steps[measurePoints.length]}</b>`
    : "Measurement complete — reset to try another object/shadow.";
}

function drawLine(ctx, a, b, color) {
  ctx.beginPath();
  ctx.moveTo(a.x, a.y);
  ctx.lineTo(b.x, b.y);
  ctx.strokeStyle = color;
  ctx.lineWidth = 2;
  ctx.stroke();
}

function pixelDistance(a, b) {
  return Math.sqrt((a.x - b.x) ** 2 + (a.y - b.y) ** 2);
}

function computeElevationFromPoints() {
  const [base, top, shadowTip] = measurePoints;
  const objectHeightPx = pixelDistance(base, top);
  const shadowLengthPx = pixelDistance(base, shadowTip);
  if (shadowLengthPx === 0) return;
  const elevationDeg = Math.atan(objectHeightPx / shadowLengthPx) * (180 / Math.PI);
  document.getElementById("measure-readout").textContent = `Measured elevation angle: ${elevationDeg.toFixed(1)}°`;
  document.getElementById("input-elevation").value = elevationDeg.toFixed(1);
}

// ---------------------------------------------------------------------------
// Vision-assisted clue extraction
// ---------------------------------------------------------------------------
function bindVision() {
  document.getElementById("btn-run-vision").addEventListener("click", async () => {
    const container = document.getElementById("results-vision");
    if (!activeCaseId) {
      container.innerHTML = `<div class="warn-line">Open a case and upload a photo first.</div>`;
      return;
    }
    const provider = document.getElementById("input-vision-provider").value;
    const apiKey = document.getElementById("input-vision-key").value.trim();
    const includeHypothesis = document.getElementById("input-include-hypothesis").checked;
    if (!apiKey) {
      container.innerHTML = `<div class="warn-line">An API key is required for this step.</div>`;
      return;
    }
    const btn = document.getElementById("btn-run-vision");
    btn.disabled = true;
    btn.textContent = "ANALYZING...";
    try {
      const data = await postJSON(`/api/cases/${activeCaseId}/vision`, { provider, api_key: apiKey, include_hypothesis: includeHypothesis });
      if (!data.ok) {
        container.innerHTML = `<div class="warn-line">${escapeHtml(data.error)}</div>`;
        return;
      }
      const rows = data.clues.map((c) => `<div class="clue-row"><span class="clue-cat">${escapeHtml(c.category)}</span>: ${escapeHtml(c.detail)} ${buildInlineSearchLink(c.detail)}</div>`).join("");
      let html = "";
      if (data.fell_back_from_search) {
        html += `<div class="manual-note" style="margin-bottom:8px;">Web-search-assisted analysis was declined for this image, showing standard clue extraction instead.</div>`;
      }
      html += `<div class="result-block"><div class="result-block-head">VISUAL CLUES (${data.provider}/${data.model})</div><div class="result-block-body">${rows}</div></div>`;
      if (data.candidates && data.candidates.length) {
        html += data.candidates.map((c) => `
          <div class="result-block hypothesis-block">
            <div class="result-block-head">
              CANDIDATE — UNVERIFIED
              <span class="confidence-badge confidence-${escapeHtml(c.confidence || "low")}">${escapeHtml((c.confidence || "low").toUpperCase())}</span>
            </div>
            <div class="result-block-body">
              <div class="candidate-location">${escapeHtml(c.country || "Unknown country")}${c.region ? ", " + escapeHtml(c.region) : ""}</div>
              ${(c.evidence || []).length ? `<div class="candidate-evidence-label">Evidence:</div><ul class="candidate-evidence-list">${(c.evidence || []).map((e) => `<li>${escapeHtml(e)}</li>`).join("")}</ul>` : ""}
              ${(c.verification_queries || []).length ? `<div class="candidate-evidence-label">Verify this yourself:</div>${(c.verification_queries || []).map((q) => `<div class="clue-row">${escapeHtml(q)} ${buildInlineSearchLink(q)}</div>`).join("")}` : ""}
            </div>
          </div>
        `).join("");
      } else if (data.ai_hypothesis) {
        html += `<div class="result-block hypothesis-block">
          <div class="result-block-head">AI HYPOTHESIS — UNVERIFIED</div>
          <div class="result-block-body">${escapeHtml(data.ai_hypothesis)}</div>
        </div>`;
      }
      if (data.citations && data.citations.length) {
        const sourceLinks = data.citations.map((c) => `<a href="${c.url}" target="_blank" rel="noopener">${escapeHtml(c.title)}</a>`).join(", ");
        html += `<div class="citations-footer">Sources consulted: ${sourceLinks}</div>`;
      }
      container.innerHTML = html;
      loadClues();
    } finally {
      btn.disabled = false;
      btn.textContent = "EXTRACT VISUAL CLUES ▸";
    }
  });
}

// ---------------------------------------------------------------------------
// Sun / shadow calculator
// ---------------------------------------------------------------------------
function bindSunCalc() {
  document.getElementById("input-advanced-hour").addEventListener("change", (e) => {
    document.getElementById("input-hour-angle").style.display = e.target.checked ? "block" : "none";
  });

  document.getElementById("btn-run-suncalc").addEventListener("click", async () => {
    const container = document.getElementById("results-suncalc");
    if (!activeCaseId) {
      container.innerHTML = `<div class="warn-line">Open a case first.</div>`;
      return;
    }
    const dateVal = document.getElementById("input-sun-date").value;
    const elevation = parseFloat(document.getElementById("input-elevation").value);
    if (!dateVal || isNaN(elevation)) {
      container.innerHTML = `<div class="warn-line">Date and elevation angle are both required.</div>`;
      return;
    }
    const date = new Date(dateVal + "T00:00:00Z");
    const startOfYear = new Date(Date.UTC(date.getUTCFullYear(), 0, 1));
    const dayOfYear = Math.floor((date - startOfYear) / 86400000) + 1;
    const useAdvanced = document.getElementById("input-advanced-hour").checked;
    const hourAngle = useAdvanced ? parseFloat(document.getElementById("input-hour-angle").value) || 0 : 0;

    const data = await postJSON(`/api/cases/${activeCaseId}/sun-calc`, {
      day_of_year: dayOfYear, elevation_deg: elevation, hour_angle_deg: hourAngle,
    });
    if (!data.ok) {
      container.innerHTML = `<div class="warn-line">${escapeHtml(data.error)}</div>`;
      return;
    }
    if (!data.candidate_latitudes.length) {
      container.innerHTML = `<div class="manual-note">No valid latitude solves for that combination — double check the elevation angle.</div>`;
      return;
    }
    const note = data.candidate_latitudes.length > 1
      ? `Two candidates at solar noon — plotted as bands on the map. Narrow it with a season/hemisphere clue.`
      : `Single candidate for this hour angle — plotted on the map.`;
    container.innerHTML = `
      <div class="result-block">
        <div class="result-block-head">CANDIDATE LATITUDES (declination ${data.declination}°)</div>
        <div class="result-block-body">
          ${data.candidate_latitudes.map((l) => `<div class="kv-row"><span class="kv-key">Latitude</span><span class="kv-val">${l}°</span></div>`).join("")}
          <div class="manual-note">${note}</div>
        </div>
      </div>`;
    loadClues();
    loadMapData();
  });
}

// ---------------------------------------------------------------------------
// Reverse image search
// ---------------------------------------------------------------------------
function bindReverseImage() {
  document.getElementById("btn-run-reverse").addEventListener("click", async () => {
    const container = document.getElementById("results-reverse");
    if (!activeCaseId) {
      container.innerHTML = `<div class="warn-line">Open a case first.</div>`;
      return;
    }
    const url = document.getElementById("input-image-url").value.trim();
    if (!url) {
      container.innerHTML = `<div class="warn-line">A public image URL is required.</div>`;
      return;
    }
    const data = await postJSON(`/api/cases/${activeCaseId}/reverse-image`, { image_url: url });
    if (!data.ok) {
      container.innerHTML = `<div class="warn-line">${escapeHtml(data.error)}</div>`;
      return;
    }
    container.innerHTML = data.links.map((l) => `<div class="dork-row"><a href="${l.url}" target="_blank" rel="noopener">${escapeHtml(l.engine)} &rsaquo;</a></div>`).join("");
  });
}

// ---------------------------------------------------------------------------
// Clue log
// ---------------------------------------------------------------------------
function bindClueLog() {
  document.getElementById("btn-add-clue").addEventListener("click", async () => {
    if (!activeCaseId) {
      alert("Open a case first.");
      return;
    }
    const category = document.getElementById("input-manual-category").value.trim() || "NOTE";
    const detail = document.getElementById("input-manual-detail").value.trim();
    if (!detail) return;
    const data = await postJSON(`/api/cases/${activeCaseId}/clues`, { category, detail });
    if (data.ok) {
      document.getElementById("input-manual-category").value = "";
      document.getElementById("input-manual-detail").value = "";
      loadClues();
    }
  });
}

async function loadClues() {
  const container = document.getElementById("clue-list");
  if (!activeCaseId) {
    container.innerHTML = `<div class="ticker-empty">Open a case to start logging clues.</div>`;
    return;
  }
  const res = await fetch(`/api/cases/${activeCaseId}/clues`);
  const clues = await res.json();
  container.innerHTML = clues.length
    ? clues.map((c) => `<div class="clue-row"><span class="clue-cat">${escapeHtml(c.category)}</span> <span style="color:var(--text-dim); font-size:9px;">[${escapeHtml(c.source)}]</span>: ${escapeHtml(c.detail)} ${buildInlineSearchLink(c.detail)}</div>`).join("")
    : `<div class="ticker-empty">No clues logged yet.</div>`;
}

// ---------------------------------------------------------------------------
// Hypothesis
// ---------------------------------------------------------------------------
function bindHypothesis() {
  document.getElementById("btn-save-hypothesis").addEventListener("click", async () => {
    if (!activeCaseId) {
      alert("Open a case first.");
      return;
    }
    const text = document.getElementById("input-hypothesis").value;
    await postJSON(`/api/cases/${activeCaseId}/hypothesis`, { hypothesis: text });
  });
}

async function loadHypothesis() {
  const textarea = document.getElementById("input-hypothesis");
  if (!activeCaseId) {
    textarea.value = "";
    return;
  }
  const caseData = cases.find((c) => c.id === activeCaseId);
  textarea.value = (caseData && caseData.hypothesis) || "";
}
