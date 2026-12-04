// Port of flywaymap.nearme.query. Keep identical to the Python version;
// tests/test_web_parity.py compares the two on random queries.
(function (root, factory) {
  if (typeof module === "object" && module.exports) module.exports = factory();
  else root.NearMe = factory();
})(typeof self !== "undefined" ? self : this, function () {
  const PHASE_TEXT = ["passing through on migration", "resting at a stopover", "staying (breeding or wintering area)"];

  function dayOfYear(y, m, d) { // m is 1-12, UTC based
    return Math.round((Date.UTC(y, m - 1, d) - Date.UTC(y, 0, 0)) / 86400000);
  }
  function weekOf(y, m, d) { return Math.min(Math.floor((dayOfYear(y, m, d) - 1) / 7) + 1, 52); }
  function wrapWeek(w) { return ((w - 1) % 52 + 52) % 52 + 1; }

  function buildIndex(payload) {
    const idx = new Map();
    for (const r of payload.nearme) {
      const k = r[1] + "_" + r[2] + "_" + r[3];
      if (!idx.has(k)) idx.set(k, []);
      idx.get(k).push(r);
    }
    return idx;
  }

  function query(payload, idx, lat, lon, y, m, d, topK) {
    const deg = payload.params.cell_deg, nr = payload.params.near_radius_cells, wr = payload.params.week_radius;
    const ci = Math.floor((lat + 90) / deg), cj = Math.floor((lon + 180) / deg);
    const w0 = weekOf(y, m, d);
    const best = new Map();
    for (let di = -nr; di <= nr; di++) for (let dj = -nr; dj <= nr; dj++) for (let dw = -wr; dw <= wr; dw++) {
      const w = wrapWeek(w0 + dw);
      const rows = idx.get((ci + di) + "_" + (cj + dj) + "_" + w);
      if (!rows) continue;
      const cs = Math.max(Math.abs(di), Math.abs(dj)), ws = Math.abs(dw);
      for (const r of rows) {
        const val = r[4] * Math.pow(0.7, cs) * Math.pow(0.85, ws);
        const cur = best.get(r[0]);
        if (!cur || val > cur.score + 1e-12) best.set(r[0], { sp: r[0], score: val, phase: r[5], n_birds: r[6], n_total: r[7], week: w });
      }
    }
    const out = [...best.values()].sort((a, b) => b.score - a.score || (payload.species[a.sp].code < payload.species[b.sp].code ? -1 : 1)).slice(0, topK);
    return out.map(r => {
      const sp = payload.species[r.sp];
      return { species: sp.code, common: sp.name, score: Math.round(r.score * 1e4) / 1e4, phase: r.phase, n_birds: r.n_birds, n_total: r.n_total, week: r.week,
        reason: r.n_birds + " of " + r.n_total + " tracked " + sp.name + " were " + PHASE_TEXT[r.phase] + " here around week " + r.week };
    });
  }
  return { query, buildIndex, weekOf };
});
