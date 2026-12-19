(() => {
  const DEFAULT_CENTER = [79.08375, 21.143];
  const DEFAULT_ZOOM = 15.5;

  const state = {
    demoMode: false,
    clusters: null,
    segments: null,
    suitabilitySegments: null,
    summary: null,
    colorMode: "suitability",
    selectedClusterId: null,
    selectedSegmentId: null,
    activePopup: null,
  };

  const els = {
    adminDemoToggle: document.getElementById("admin-demo-toggle"),
    resetDemoBtn: document.getElementById("reset-demo-btn"),
    adminDemoBanner: document.getElementById("admin-demo-banner"),
    backendStatusPill: document.getElementById("backend-status-pill"),
    suitabilityFilter: document.getElementById("suitability-filter"),
    verifySegmentMeta: document.getElementById("verify-segment-meta"),
    sidebar: document.getElementById("sidebar"),
    toggleSidebarBtn: document.getElementById("toggle-sidebar-btn"),
    openSidebarBtn: document.getElementById("open-sidebar-btn"),
    localityName: document.getElementById("locality-name"),
    statClusters: document.getElementById("stat-clusters"),
    statAssigned: document.getElementById("stat-assigned"),
    statUnassigned: document.getElementById("stat-unassigned"),
    toggleClusters: document.getElementById("toggle-clusters"),
    toggleSegments: document.getElementById("toggle-segments"),
    toggleUnassigned: document.getElementById("toggle-unassigned"),
    clusterDetails: document.getElementById("cluster-details"),
    closeDetailsBtn: document.getElementById("close-details-btn"),
    detailClusterId: document.getElementById("detail-cluster-id"),
    detailClusterName: document.getElementById("detail-cluster-name"),
    detailSegmentCount: document.getElementById("detail-segment-count"),
    detailTotalLength: document.getElementById("detail-total-length"),
    detailConnectivity: document.getElementById("detail-connectivity"),
    detailStatus: document.getElementById("detail-status"),
    detailSegmentIds: document.getElementById("detail-segment-ids"),
    clusterSearch: document.getElementById("cluster-search"),
    clusterList: document.getElementById("cluster-list"),
    clusterFilterCount: document.getElementById("cluster-filter-count"),
    loadingOverlay: document.getElementById("loading-overlay"),
    errorBanner: document.getElementById("error-banner"),
    verifyPanel: document.getElementById("verification-panel"),
    closeVerifyBtn: document.getElementById("close-verify-btn"),
    verifySegmentLabel: document.getElementById("verify-segment-label"),
    verifyForm: document.getElementById("verify-form"),
    verifyStatus: document.getElementById("verify-status"),
    verifyPermission: document.getElementById("verify-permission"),
    verifyVehicles: document.getElementById("verify-vehicles"),
    verifyCapacity: document.getElementById("verify-capacity"),
    verifyRestrictions: document.getElementById("verify-restrictions"),
    verifySource: document.getElementById("verify-source"),
    verifyDate: document.getElementById("verify-date"),
    verifyEvidence: document.getElementById("verify-evidence"),
    verifyNotes: document.getElementById("verify-notes"),
    verifyFeedback: document.getElementById("verify-feedback"),
  };

  const map = new maplibregl.Map({
    container: "map",
    style: {
      version: 8,
      sources: {
        osm: {
          type: "raster",
          tiles: ["https://tile.openstreetmap.org/{z}/{x}/{y}.png"],
          tileSize: 256,
          attribution: "&copy; OpenStreetMap contributors",
        },
      },
      layers: [
        {
          id: "osm-basemap",
          type: "raster",
          source: "osm",
          minzoom: 0,
          maxzoom: 19,
        },
      ],
    },
    center: DEFAULT_CENTER,
    zoom: DEFAULT_ZOOM,
  });

  map.addControl(new maplibregl.NavigationControl(), "top-right");
  map.addControl(new maplibregl.ScaleControl({ unit: "metric" }), "bottom-right");

  function showError(message) {
    els.errorBanner.textContent = message;
    els.errorBanner.hidden = false;
  }

  function hideLoading() {
    els.loadingOverlay.hidden = true;
  }

  function computeFeatureBounds(geometry) {
    const bounds = new maplibregl.LngLatBounds();
    if (!geometry || !geometry.coordinates) return bounds;
    if (geometry.type === "LineString") {
      geometry.coordinates.forEach((c) => bounds.extend(c));
    } else if (geometry.type === "Polygon") {
      geometry.coordinates.forEach((ring) => ring.forEach((c) => bounds.extend(c)));
    }
    return bounds;
  }

  function updateSummaryUI(summary) {
    els.localityName.textContent = summary.locality || "Sitabuldi, Nagpur";
    els.statClusters.textContent = summary.total_clusters ?? 0;
    els.statAssigned.textContent = summary.assigned_segments ?? 0;
    els.statUnassigned.textContent = summary.unassigned_segments ?? 0;
  }

  function renderClusterList(filterText = "") {
    if (!state.clusters) return;
    const query = filterText.trim().toLowerCase();
    const features = state.clusters.features.filter((f) => {
      if (!query) return true;
      const cid = String(f.properties.cluster_id || "").toLowerCase();
      const cname = String(f.properties.cluster_name || "").toLowerCase();
      return cid.includes(query) || cname.includes(query);
    });

    els.clusterFilterCount.textContent = String(features.length);
    els.clusterList.innerHTML = "";

    features.forEach((feat) => {
      const p = feat.properties;
      const li = document.createElement("li");
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "cluster-item";
      if (state.selectedClusterId === p.cluster_id) {
        btn.classList.add("active");
      }

      const dot = document.createElement("span");
      dot.className = "cluster-dot";
      dot.style.backgroundColor = p.color || "#2563eb";

      const main = document.createElement("div");
      main.className = "cluster-item-main";

      const nameEl = document.createElement("div");
      nameEl.className = "cluster-item-name";
      nameEl.textContent = p.cluster_name || p.cluster_id;

      const metaEl = document.createElement("div");
      metaEl.className = "cluster-item-meta";
      metaEl.textContent = `${p.segment_count} segs · ${p.total_road_length_meters} m`;

      main.appendChild(nameEl);
      main.appendChild(metaEl);
      btn.appendChild(dot);
      btn.appendChild(main);

      btn.addEventListener("click", () => selectCluster(p.cluster_id, true));
      li.appendChild(btn);
      els.clusterList.appendChild(li);
    });
  }

  function updateMapHighlight() {
    const cid = state.selectedClusterId || "";
    if (map.getLayer("clusters-fill")) {
      map.setPaintProperty("clusters-fill", "fill-opacity", [
        "case",
        ["==", ["get", "cluster_id"], cid],
        0.48,
        0.22,
      ]);
    }
    if (map.getLayer("clusters-outline")) {
      map.setPaintProperty("clusters-outline", "line-width", [
        "case",
        ["==", ["get", "cluster_id"], cid],
        3.5,
        1.5,
      ]);
    }
    if (map.getLayer("segments-assigned")) {
      map.setPaintProperty("segments-assigned", "line-width", [
        "case",
        ["==", ["get", "cluster_id"], cid],
        5,
        3,
      ]);
    }
  }

  function selectCluster(clusterId, zoomToCluster = false) {
    if (!state.clusters) return;
    const feat = state.clusters.features.find(
      (f) => f.properties.cluster_id === clusterId
    );
    if (!feat) return;

    state.selectedClusterId = clusterId;
    const p = feat.properties;

    els.clusterDetails.hidden = false;
    els.detailClusterId.textContent = p.cluster_id;
    els.detailClusterName.textContent = p.cluster_name || "Unnamed Cluster";
    els.detailSegmentCount.textContent = String(p.segment_count ?? 0);
    els.detailTotalLength.textContent = `${p.total_road_length_meters ?? 0} m`;
    els.detailConnectivity.textContent =
      p.connectivity_score !== undefined && p.connectivity_score !== null
        ? String(p.connectivity_score)
        : "N/A";
    els.detailStatus.textContent = "UNVERIFIED PARKING CANDIDATES";

    els.detailSegmentIds.innerHTML = "";
    (p.segment_ids || []).forEach((sid) => {
      const li = document.createElement("li");
      const btn = document.createElement("button");
      btn.type = "button";
      btn.textContent = sid;
      btn.addEventListener("click", () => focusSegment(sid));
      li.appendChild(btn);
      els.detailSegmentIds.appendChild(li);
    });

    updateMapHighlight();
    renderClusterList(els.clusterSearch.value);

    if (zoomToCluster) {
      const bounds = computeFeatureBounds(feat.geometry);
      if (!bounds.isEmpty()) {
        map.fitBounds(bounds, { padding: 70, maxZoom: 17.5 });
      }
    }
  }

  function clearClusterSelection() {
    state.selectedClusterId = null;
    els.clusterDetails.hidden = true;
    updateMapHighlight();
    renderClusterList(els.clusterSearch.value);
  }

  function openVerificationForm(props) {
    state.selectedSegmentId = props.segment_id;
    els.verifyPanel.hidden = false;
    els.verifySegmentLabel.textContent = `${props.segment_id} (${props.road_name || "Unnamed"})`;
    if (els.verifySegmentMeta) {
      const missing = Array.isArray(props.missing_data_fields) && props.missing_data_fields.length
        ? props.missing_data_fields.join(", ")
        : "None reported";
      els.verifySegmentMeta.innerHTML =
        `<strong>OSM ID:</strong> ${props.osm_id ?? "—"} · <strong>Length:</strong> ${props.length_meters ?? "—"} m<br>` +
        `<strong>Suitability Score:</strong> ${props.suitability_score ?? "—"} / 100<br>` +
        `<strong>Missing Data:</strong> ${missing}`;
    }
    els.verifyStatus.value = props.suitability_status || "Candidate for field inspection";
    els.verifyPermission.checked = Boolean(props.legal_parking_permission);
    els.verifyVehicles.value = Array.isArray(props.vehicle_types_permitted)
      ? props.vehicle_types_permitted.join(", ")
      : "";
    els.verifyCapacity.value = props.verified_capacity ?? "";
    els.verifyRestrictions.value = props.restrictions || "";
    els.verifySource.value = props.verification_source || "";
    els.verifyDate.value = props.verification_date || new Date().toISOString().slice(0, 10);
    els.verifyEvidence.value = props.verification_evidence || "";
    els.verifyNotes.value = props.verification_notes || "";
    els.verifyFeedback.textContent = "";
  }

  async function showSegmentPopup(feature, lngLat) {
    const p = feature.properties || {};
    if (state.activePopup) {
      state.activePopup.remove();
    }
    const roadName = p.road_name ? p.road_name : "Unnamed local road";
    const clusterText = p.cluster_id ? p.cluster_id : "Unassigned";
    const statusText = p.suitability_status || "Needs more information";

    let availHtml = `<div><strong>Availability:</strong> Unverified / Unavailable</div>`;
    try {
      const resp = await fetch(`/api/parking/segments/${encodeURIComponent(p.segment_id)}/availability`);
      if (resp.ok) {
        const av = await resp.json();
        if (av.eligible) {
          availHtml = `
            <div><strong>Verified Capacity:</strong> ${av.verified_capacity} bays</div>
            <div><strong>Available Spaces:</strong> ${av.available_count} (${av.availability_state.toUpperCase()})</div>
            <div><strong>Confidence / Freshness:</strong> ${Math.round((av.confidence || 0) * 100)}% (${av.freshness})</div>
            <div><strong>Last Updated:</strong> ${av.last_updated ? new Date(av.last_updated).toLocaleString() : "—"}</div>
          `;
        }
      }
    } catch (_) {
      // Keep default unverified fallback
    }

    const html = `
      <div class="popup-card">
        <div class="popup-title">${roadName}</div>
        <div class="popup-badge">${statusText.toUpperCase()}</div>
        <div><strong>Segment ID:</strong> <span class="mono">${p.segment_id || "—"}</span></div>
        <div><strong>OSM ID:</strong> ${p.osm_id ?? "—"}</div>
        <div><strong>Length:</strong> ${p.length_meters ?? "—"} m</div>
        <div><strong>Suitability Score:</strong> ${p.suitability_score ?? "—"} / 100</div>
        ${availHtml}
        <div><strong>Cluster ID:</strong> <span class="mono">${clusterText}</span></div>
      </div>
    `;
    state.activePopup = new maplibregl.Popup({ closeOnClick: true })
      .setLngLat(lngLat)
      .setHTML(html)
      .addTo(map);
    openVerificationForm(p);
  }

  function focusSegment(segmentId) {
    if (!state.segments) return;
    const feat = state.segments.features.find(
      (f) => f.properties.segment_id === segmentId
    );
    if (!feat) return;
    const bounds = computeFeatureBounds(feat.geometry);
    if (!bounds.isEmpty()) {
      map.fitBounds(bounds, { padding: 90, maxZoom: 18 });
      const coords = feat.geometry.coordinates;
      const mid = coords[Math.floor(coords.length / 2)];
      showSegmentPopup(feat, mid);
    }
  }

  function setLayerVisibility(layerIds, visible) {
    const vis = visible ? "visible" : "none";
    layerIds.forEach((id) => {
      if (map.getLayer(id)) {
        map.setLayoutProperty(id, "visibility", vis);
      }
    });
  }

  function applyColorMode() {
    const segColorExpr =
      state.colorMode === "suitability"
        ? ["coalesce", ["get", "map_color"], "#64748b"]
        : ["coalesce", ["get", "color"], "#2563eb"];

    if (map.getLayer("segments-assigned")) {
      map.setPaintProperty("segments-assigned", "line-color", segColorExpr);
    }
    if (map.getLayer("segments-unassigned")) {
      map.setPaintProperty(
        "segments-unassigned",
        "line-color",
        state.colorMode === "suitability"
          ? ["coalesce", ["get", "map_color"], "#64748b"]
          : "#64748b"
      );
    }
  }

  async function loadMapData() {
    try {
      if (state.demoMode) {
        const demoResp = await fetch("/api/demo/feed");
        if (!demoResp.ok) throw new Error("Failed to load demo dataset.");
        const feed = await demoResp.json();
        state.summary = feed.summary;
        state.clusters = feed.clusters;
        state.segments = feed.segments;
      } else {
        const [summaryResp, clustersResp, segmentsResp, suitResp] = await Promise.all([
          fetch("/api/map/summary"),
          fetch("/api/map/clusters"),
          fetch("/api/map/segments"),
          fetch("/api/suitability/segments"),
        ]);

        if (!summaryResp.ok || !clustersResp.ok || !segmentsResp.ok) {
          throw new Error("Failed to load geospatial datasets from backend API.");
        }

        state.summary = await summaryResp.json();
        state.clusters = await clustersResp.json();
        const baseSegments = await segmentsResp.json();
        state.suitabilitySegments = suitResp.ok ? await suitResp.json() : null;
        state.segments = state.suitabilitySegments || baseSegments;
      }

      if (els.backendStatusPill && state.summary?.storage_backend === "postgresql_postgis") {
        els.backendStatusPill.textContent = "PostGIS Connected";
      }

      updateSummaryUI(state.summary);
      renderClusterList();

      if (map.getSource("clusters-src")) {
        map.getSource("clusters-src").setData(state.clusters);
        map.getSource("segments-src").setData(state.segments);
        applyColorMode();
        hideLoading();
        return;
      }

      map.addSource("clusters-src", {
        type: "geojson",
        data: state.clusters,
      });

      map.addSource("segments-src", {
        type: "geojson",
        data: state.segments,
      });

      map.addLayer({
        id: "clusters-fill",
        type: "fill",
        source: "clusters-src",
        paint: {
          "fill-color": ["get", "color"],
          "fill-opacity": 0.22,
        },
      });

      map.addLayer({
        id: "clusters-outline",
        type: "line",
        source: "clusters-src",
        paint: {
          "line-color": ["get", "color"],
          "line-width": 1.5,
        },
      });

      map.addLayer({
        id: "segments-unassigned",
        type: "line",
        source: "segments-src",
        filter: ["==", ["get", "assignment_status"], "unassigned"],
        paint: {
          "line-color": "#64748b",
          "line-width": 2.5,
          "line-dasharray": [2, 2],
        },
      });

      map.addLayer({
        id: "segments-assigned",
        type: "line",
        source: "segments-src",
        filter: ["==", ["get", "assignment_status"], "assigned"],
        layout: {
          "line-cap": "round",
          "line-join": "round",
        },
        paint: {
          "line-color": ["get", "color"],
          "line-width": 3,
        },
      });

      if (Array.isArray(state.summary.bounds) && state.summary.bounds.length === 4) {
        const [w, s, e, n] = state.summary.bounds;
        map.fitBounds([[w, s], [e, n]], { padding: 40 });
      }
      applyColorMode();

      // Click handlers (segments prioritized over cluster polygon underneath)
      map.on("click", "segments-assigned", (e) => {
        if (!e.features || !e.features.length) return;
        e.originalEvent.cancelBubble = true;
        const feat = e.features[0];
        showSegmentPopup(feat, e.lngLat);
        if (feat.properties.cluster_id) {
          selectCluster(feat.properties.cluster_id, false);
        }
      });

      map.on("click", "segments-unassigned", (e) => {
        if (!e.features || !e.features.length) return;
        e.originalEvent.cancelBubble = true;
        showSegmentPopup(e.features[0], e.lngLat);
      });

      map.on("click", "clusters-fill", (e) => {
        if (!e.features || !e.features.length) return;
        if (e.originalEvent.cancelBubble) return;
        const cid = e.features[0].properties.cluster_id;
        selectCluster(cid, false);
      });

      ["clusters-fill", "segments-assigned", "segments-unassigned"].forEach((layerId) => {
        map.on("mouseenter", layerId, () => {
          map.getCanvas().style.cursor = "pointer";
        });
        map.on("mouseleave", layerId, () => {
          map.getCanvas().style.cursor = "";
        });
      });

      hideLoading();
    } catch (err) {
      hideLoading();
      showError(err instanceof Error ? err.message : "Unexpected error loading map data.");
    }
  }

  els.toggleClusters.addEventListener("change", (e) => {
    setLayerVisibility(["clusters-fill", "clusters-outline"], e.target.checked);
  });
  els.toggleSegments.addEventListener("change", (e) => {
    setLayerVisibility(["segments-assigned"], e.target.checked);
  });
  els.toggleUnassigned.addEventListener("change", (e) => {
    setLayerVisibility(["segments-unassigned"], e.target.checked);
  });

  els.clusterSearch.addEventListener("input", (e) => {
    renderClusterList(e.target.value);
  });
  els.closeDetailsBtn.addEventListener("click", clearClusterSelection);
  els.closeVerifyBtn.addEventListener("click", () => {
    els.verifyPanel.hidden = true;
  });

  document.querySelectorAll('input[name="color-mode"]').forEach((radio) => {
    radio.addEventListener("change", (e) => {
      state.colorMode = e.target.value;
      applyColorMode();
    });
  });

  els.verifyForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!state.selectedSegmentId) return;
    const statusVal = els.verifyStatus.value;
    const permVal = els.verifyPermission.checked;
    const capRaw = els.verifyCapacity.value.trim();
    const capVal = capRaw === "" ? null : Number(capRaw);
    const sourceVal = els.verifySource.value.trim();

    if (!sourceVal) {
      els.verifyFeedback.style.color = "#dc2626";
      els.verifyFeedback.textContent = "Verification source is required.";
      return;
    }
    if (statusVal === "Legally verified") {
      if (!permVal) {
        els.verifyFeedback.style.color = "#dc2626";
        els.verifyFeedback.textContent = "Check 'Legal parking permitted' before marking Legally verified.";
        return;
      }
      if (capVal === null || Number.isNaN(capVal) || capVal <= 0) {
        els.verifyFeedback.style.color = "#dc2626";
        els.verifyFeedback.textContent = "Verified capacity > 0 is required for Legally verified segments.";
        return;
      }
    }

    const vehicles = els.verifyVehicles.value
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean);
    const payload = {
      suitability_status: statusVal,
      legal_parking_permission: permVal,
      vehicle_types_permitted: vehicles,
      verified_capacity: capVal,
      restrictions: els.verifyRestrictions.value.trim() || null,
      verification_source: sourceVal,
      verification_date: els.verifyDate.value || null,
      evidence: els.verifyEvidence.value.trim() || null,
      notes: els.verifyNotes.value.trim() || null,
    };

    try {
      const verifyUrl = state.demoMode
        ? `/api/demo/segments/${state.selectedSegmentId}/verify`
        : `/api/segments/${state.selectedSegmentId}/verify`;
      const resp = await fetch(verifyUrl, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const body = await resp.json();
      if (!resp.ok) {
        throw new Error(body.detail || "Failed to save verification");
      }

      if (state.demoMode) {
        const feedResp = await fetch("/api/demo/feed");
        if (feedResp.ok) {
          const feed = await feedResp.json();
          state.segments = feed.segments;
          map.getSource("segments-src").setData(state.segments);
        }
        els.verifyFeedback.style.color = "#219765";
        els.verifyFeedback.textContent = `Demo Saved (${body.map_color_state.toUpperCase()})`;
      } else {
        const [segResp, sumResp] = await Promise.all([
          fetch("/api/suitability/segments"),
          fetch("/api/suitability/summary"),
        ]);
        if (segResp.ok) {
          state.segments = await segResp.json();
          map.getSource("segments-src").setData(state.segments);
          const updatedFeat = state.segments.features.find(
            (f) => f.properties.segment_id === state.selectedSegmentId
          );
          if (updatedFeat) {
            const coords = updatedFeat.geometry.coordinates;
            const mid = coords[Math.floor(coords.length / 2)];
            await showSegmentPopup(updatedFeat, mid);
          }
        }
        const suitSummary = sumResp.ok ? await sumResp.json() : null;
        const verifiedTotal = suitSummary?.status_counts?.["Legally verified"] ?? "";
        els.verifyFeedback.style.color = "#219765";
        els.verifyFeedback.textContent =
          verifiedTotal !== ""
            ? `Saved (${body.map_color_state.toUpperCase()} · ${verifiedTotal} verified)`
            : `Saved (${body.map_color_state.toUpperCase()})`;
      }
    } catch (err) {
      els.verifyFeedback.style.color = "#D95757";
      els.verifyFeedback.textContent = err instanceof Error ? err.message : "Error saving";
    }
  });

  els.suitabilityFilter?.addEventListener("change", (e) => {
    const val = e.target.value;
    if (val === "all") {
      map.setFilter("segments-assigned", ["==", ["get", "assignment_status"], "assigned"]);
      map.setFilter("segments-unassigned", ["==", ["get", "assignment_status"], "unassigned"]);
    } else {
      map.setFilter("segments-assigned", [
        "all",
        ["==", ["get", "assignment_status"], "assigned"],
        ["==", ["get", "suitability_status"], val],
      ]);
      map.setFilter("segments-unassigned", [
        "all",
        ["==", ["get", "assignment_status"], "unassigned"],
        ["==", ["get", "suitability_status"], val],
      ]);
    }
  });

  els.adminDemoToggle?.addEventListener("change", async (e) => {
    state.demoMode = e.target.checked;
    if (els.adminDemoBanner) els.adminDemoBanner.hidden = !state.demoMode;
    if (els.resetDemoBtn) els.resetDemoBtn.hidden = !state.demoMode;
    els.verifyPanel.hidden = true;
    await loadMapData();
  });

  els.resetDemoBtn?.addEventListener("click", async () => {
    if (!window.confirm("Reset all Demo Mode verifications and simulated sessions?")) return;
    const resp = await fetch("/api/demo/reset", { method: "POST" });
    if (resp.ok) {
      await loadMapData();
    }
  });

  els.toggleSidebarBtn.addEventListener("click", () => {
    els.sidebar.classList.add("collapsed");
    els.openSidebarBtn.hidden = false;
    map.resize();
  });
  els.openSidebarBtn.addEventListener("click", () => {
    els.sidebar.classList.remove("collapsed");
    els.openSidebarBtn.hidden = true;
    map.resize();
  });

  map.on("load", loadMapData);
})();
