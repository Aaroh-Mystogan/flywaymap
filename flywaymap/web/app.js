(function () {
  "use strict";
  const MONTHS = ["Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"];
  const COLORS = { autumn: "#c4571f", spring: "#1d6f5b" };
  let data = null, idx = null, current = null, pin = null;
  const el = id => document.getElementById(id);
  const map = L.map("map", { worldCopyJump: true }).setView([30, 20], 3);
  L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", { maxZoom: 12, attribution: "&copy; OpenStreetMap contributors" }).addTo(map);
  const routeLayer = L.layerGroup().addTo(map), hotLayer = L.layerGroup().addTo(map);

  function doyToDate(d) { const t = new Date(Date.UTC(2021, 0, d)); return MONTHS[t.getUTCMonth()] + " " + t.getUTCDate(); }
  function nameOf(code) { const s = data.species.find(s => s.code === code); return s ? s.name : code; }
  function esc(s) { return String(s).replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c])); }

  function drawSpecies() {
    routeLayer.clearLayers(); hotLayer.clearLayers(); el("timing").innerHTML = "";
    if (!current) return;
    const month = +el("month").value;
    el("month-out").textContent = month ? MONTHS[month - 1] : "All year";
    const rows = [];
    let bounds = [];
    for (const r of data.routes.filter(r => r.species === current)) {
      bounds = bounds.concat(r.coords);
      const t = data.timing.find(t => t.species === r.species && t.season === r.season);
      const active = !month || (t && t.monthly_share[month - 1] > 0.05);
      if (el("show-routes").checked && active) {
        L.polyline(r.coords, { color: COLORS[r.season] || "#336", weight: 3, opacity: 0.85 })
          .bindTooltip(esc(r.season) + " route, " + r.n_birds + " birds, about " + Math.round(r.length_km) + " km").addTo(routeLayer);
      }
    }
    for (const h of data.hotspots.filter(h => h.species === current)) {
      if (!el("show-hot").checked) break;
      if (month && !h.months.includes(month)) continue;
      L.circleMarker([h.lat, h.lon], { radius: 6, color: "#222", weight: 1, fillColor: "#f2c14e", fillOpacity: 0.9 })
        .bindTooltip("Stopover site: " + h.n_birds + " birds, median stay " + h.median_days + " days, months " + h.months.map(m => MONTHS[m - 1]).join(", ")).addTo(hotLayer);
    }
    for (const t of data.timing.filter(t => t.species === current)) {
      rows.push("<tr><td>" + esc(t.season) + "</td><td>" + doyToDate(t.dep_doy_q25) + " to " + doyToDate(t.dep_doy_q75) + "</td><td>" + doyToDate(t.arr_doy_median) + "</td><td>" + Math.round(t.median_days) + " d</td></tr>");
    }
    el("timing").innerHTML = "<table><tr><th>Season</th><th>Departs (middle half)</th><th>Arrives (median)</th><th>Takes</th></tr>" + rows.join("") + "</table>";
    if (bounds.length) map.fitBounds(bounds, { padding: [30, 30] });
  }

  function runNearMe() {
    const list = el("nearme"); list.innerHTML = "";
    if (!pin || !el("date").value) return;
    const [y, m, d] = el("date").value.split("-").map(Number);
    const res = NearMe.query(data, idx, pin.lat, pin.lng, y, m, d, 10);
    if (!res.length) { list.innerHTML = "<li>No tracked migrants found near here at this time of year. This covers only the species in the data set.</li>"; return; }
    for (const r of res) {
      const li = document.createElement("li");
      li.innerHTML = "<strong>" + esc(r.common) + "</strong> <span>" + Math.round(r.score * 100) + "%</span><span class='bar'><i style='width:" + Math.round(r.score * 100) + "%'></i></span><span class='reason'>" + esc(r.reason) + "</span>";
      li.querySelector("strong").style.cursor = "pointer";
      li.querySelector("strong").addEventListener("click", () => selectSpecies(r.species));
      list.appendChild(li);
    }
  }

  function setPin(lat, lng) {
    pin = { lat, lng };
    if (window._pinMarker) map.removeLayer(window._pinMarker);
    window._pinMarker = L.marker([lat, lng]).addTo(map);
    runNearMe();
  }
  function selectSpecies(code) { current = code; el("search").value = nameOf(code); drawSpecies(); }

  fetch("data/flyway.json").then(r => r.json()).then(j => {
    data = j; idx = NearMe.buildIndex(j);
    const dl = el("species-list");
    for (const s of data.species) { const o = document.createElement("option"); o.value = s.name; dl.appendChild(o); }
    el("note").textContent = data.note + " Scores are the share of tracked birds present, not a probability of seeing one.";
    el("date").value = new Date().toISOString().slice(0, 10);
    if (data.species.length) selectSpecies(data.species[0].code);
  }).catch(e => { el("note").textContent = "Could not load data/flyway.json. Run the demo first (python -m flywaymap demo). " + e; });

  el("search").addEventListener("change", e => { const s = data && data.species.find(s => s.name.toLowerCase() === e.target.value.trim().toLowerCase()); if (s) selectSpecies(s.code); });
  for (const id of ["month", "show-routes", "show-hot"]) el(id).addEventListener("input", drawSpecies);
  el("date").addEventListener("change", runNearMe);
  map.on("click", e => setPin(e.latlng.lat, e.latlng.lng));
  el("locate").addEventListener("click", () => {
    if (!navigator.geolocation) return alert("Geolocation is not available in this browser.");
    navigator.geolocation.getCurrentPosition(p => { setPin(p.coords.latitude, p.coords.longitude); map.setView([p.coords.latitude, p.coords.longitude], 6); },
      () => { el("note").textContent = "Location was denied. Click the map instead."; });
  });
})();
