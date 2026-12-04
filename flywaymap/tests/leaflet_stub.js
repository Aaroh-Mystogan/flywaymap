// Minimal Leaflet stand-in so the DOM test needs no network or tiles.
(function () {
  const log = (window.__leaflet = { polylines: [], markers: [], circles: [], clicks: null });
  const chain = o => new Proxy(o, { get: (t, k) => (k in t ? t[k] : () => chain(t)) });
  const layer = () => { const l = { items: [], clearLayers() { this.items.length = 0; }, addTo() { return l; } }; return l; };
  window.L = {
    map() { const m = { on(ev, fn) { if (ev === "click") log.clicks = fn; return m; }, setView() { return m; }, fitBounds() { return m; }, removeLayer() { return m; } }; return m; },
    tileLayer() { return { addTo() {} }; },
    layerGroup() { return layer(); },
    polyline(c) { const o = { addTo(g) { g.items.push(o); log.polylines.push(c); return o; }, bindTooltip() { return o; } }; return o; },
    circleMarker(c) { const o = { addTo(g) { g.items.push(o); log.circles.push(c); return o; }, bindTooltip() { return o; } }; return o; },
    marker(c) { const o = { addTo() { log.markers.push(c); return o; } }; return o; },
  };
})();
