(() => {
  async function syncRealMetrics() {
    try {
      const [mapResp, intelResp] = await Promise.all([
        fetch("/api/map/summary"),
        fetch("/api/intelligence/summary"),
      ]);
      if (mapResp.ok) {
        const m = await mapResp.json();
        const cEl = document.getElementById("metric-clusters");
        const sEl = document.getElementById("metric-segments");
        const aEl = document.getElementById("metric-assigned");
        if (cEl && m.total_clusters !== undefined) cEl.textContent = String(m.total_clusters);
        if (sEl && m.total_segments !== undefined) sEl.textContent = String(m.total_segments);
        if (aEl && m.assigned_segments !== undefined) aEl.textContent = String(m.assigned_segments);
      }
      if (intelResp.ok) {
        const intel = await intelResp.json();
        const vEl = document.getElementById("metric-verified");
        if (vEl && intel.eligible_segments !== undefined) {
          vEl.textContent = String(intel.eligible_segments);
        }
      }
    } catch (_) {
      // Keep static fallback Sitabuldi pilot numbers
    }
  }

  syncRealMetrics();
})();
