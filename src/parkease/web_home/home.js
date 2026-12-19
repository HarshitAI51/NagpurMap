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
      // Keep grounded Sitabuldi pilot baseline values
    }
  }

  function initScrollReveal() {
    const prefersReduced =
      window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (prefersReduced || !("IntersectionObserver" in window)) return;

    const nodes = document.querySelectorAll(".reveal");
    const observer = new IntersectionObserver(
      (entries) => {
        entries.forEach((entry) => {
          if (entry.isIntersecting) {
            entry.target.classList.remove("is-hidden");
            observer.unobserve(entry.target);
          }
        });
      },
      { threshold: 0.12 }
    );

    nodes.forEach((el) => {
      const rect = el.getBoundingClientRect();
      if (rect.top > window.innerHeight * 0.92) {
        el.classList.add("is-hidden");
        observer.observe(el);
      }
    });
  }

  syncRealMetrics();
  initScrollReveal();
})();
