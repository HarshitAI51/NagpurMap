(() => {
  const DEFAULT_CENTER = { lat: 21.143, lng: 79.08375 };
  const DEFAULT_ZOOM = 16;

  const state = {
    map: null,
    trafficLayer: null,
    destinationMarker: null,
    clusters: [],
    segments: [],
    intelSummary: null,
    polylines: new Map(),
    polygons: [],
    selectedSegment: null,
    activeSessionId: null,
    focusCenter: DEFAULT_CENTER,
  };

  const els = {
    localityName: document.getElementById("locality-name"),
    pilotBanner: document.getElementById("pilot-eligibility-banner"),
    destinationInput: document.getElementById("destination-input"),
    searchBtn: document.getElementById("search-btn"),
    verifiedOnlyToggle: document.getElementById("verified-only-toggle"),
    trafficToggle: document.getElementById("traffic-layer-toggle"),
    refreshBtn: document.getElementById("refresh-availability-btn"),
    feedSyncStatus: document.getElementById("feed-sync-status"),
    segmentPanel: document.getElementById("segment-panel"),
    closeSegmentBtn: document.getElementById("close-segment-btn"),
    segStatusBadge: document.getElementById("seg-status-badge"),
    segRoadName: document.getElementById("seg-road-name"),
    segLengthPill: document.getElementById("seg-length-pill"),
    segIdPill: document.getElementById("seg-id-pill"),
    segOsmPill: document.getElementById("seg-osm-pill"),
    segVerStatus: document.getElementById("seg-ver-status"),
    segLengthVal: document.getElementById("seg-length-val"),
    segCapacity: document.getElementById("seg-capacity"),
    segConfirmedAvail: document.getElementById("seg-confirmed-avail"),
    segExpectedAvail: document.getElementById("seg-expected-avail"),
    segProb1: document.getElementById("seg-prob1"),
    segProb2: document.getElementById("seg-prob2"),
    segConfidence: document.getElementById("seg-confidence"),
    segUpdated: document.getElementById("seg-updated"),
    segWhyUnavailable: document.getElementById("seg-why-unavailable"),
    navigateBtn: document.getElementById("navigate-btn"),
    confirmParkedBtn: document.getElementById("confirm-parked-btn"),
    confirmDepartBtn: document.getElementById("confirm-depart-btn"),
    reportForm: document.getElementById("report-form"),
    reportOccupiedInput: document.getElementById("report-occupied-input"),
    reportSubmitBtn: document.getElementById("report-submit-btn"),
    actionFeedback: document.getElementById("action-feedback"),
    nearbyList: document.getElementById("nearby-list"),
    nearbyCount: document.getElementById("nearby-count"),
    mapFallbackBanner: document.getElementById("map-fallback-banner"),
    loadingOverlay: document.getElementById("loading-overlay"),
  };

  function showMapFallback(message) {
    els.mapFallbackBanner.textContent = message;
    els.mapFallbackBanner.hidden = false;
  }

  function hideLoading() {
    els.loadingOverlay.hidden = true;
  }

  function getSegmentMidpoint(feature) {
    const coords = feature?.geometry?.coordinates || [];
    if (!coords.length) return DEFAULT_CENTER;
    const mid = coords[Math.floor(coords.length / 2)];
    return { lat: mid[1], lng: mid[0] };
  }

  function haversineMeters(a, b) {
    const R = 6371000;
    const toRad = (deg) => (deg * Math.PI) / 180;
    const dLat = toRad(b.lat - a.lat);
    const dLng = toRad(b.lng - a.lng);
    const s1 = Math.sin(dLat / 2);
    const s2 = Math.sin(dLng / 2);
    const h = s1 * s1 + Math.cos(toRad(a.lat)) * Math.cos(toRad(b.lat)) * s2 * s2;
    return 2 * R * Math.atan2(Math.sqrt(h), Math.sqrt(1 - h));
  }

  function isLegallyVerifiedSegment(props) {
    return (
      props?.suitability_status === "Legally verified" &&
      Boolean(props?.legal_parking_permission) &&
      Number(props?.verified_capacity || 0) > 0
    );
  }

  function getAnonymousDriverId() {
    const key = "parkease_anon_driver_id";
    try {
      let existing = window.localStorage.getItem(key);
      if (!existing) {
        const rand = window.crypto?.randomUUID
          ? window.crypto.randomUUID().slice(0, 12)
          : `${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 8)}`;
        existing = `drv_${rand}`;
        window.localStorage.setItem(key, existing);
      }
      return existing;
    } catch (_) {
      return `drv_${Math.random().toString(36).slice(2, 10)}`;
    }
  }

  function getDriverColorForSegment(props) {
    if (isLegallyVerifiedSegment(props)) {
      const av = props.live_availability;
      if (av) {
        if (av.availability_state === "full") {
          return "#dc2626"; // Red: legally verified and confirmed full
        }
        if (av.availability_state === "uncertain" || av.freshness === "stale") {
          return "#eab308"; // Yellow: legally verified but uncertain or stale
        }
        if (av.availability_state === "available" && av.freshness === "fresh") {
          return "#16a34a"; // Green: legally verified, confirmed available and fresh
        }
        return "#eab308";
      }
      return "#eab308";
    }
    if (props?.suitability_status === "Candidate for field inspection") {
      return "#eab308"; // Yellow: awaiting field verification
    }
    // Grey: restricted, rejected, or insufficient information
    return "#64748b";
  }

  function getDriverStatusLabel(props) {
    if (isLegallyVerifiedSegment(props)) {
      const av = props.live_availability;
      if (av?.availability_state === "full") return "LEGALLY VERIFIED · FULL";
      if (av?.availability_state === "uncertain" || av?.freshness === "stale") {
        return "LEGALLY VERIFIED · UNCERTAIN";
      }
      return "LEGALLY VERIFIED PARKING";
    }
    if (props?.suitability_status === "Candidate for field inspection") {
      return "PENDING FIELD VERIFICATION";
    }
    if (props?.suitability_status === "Restricted" || props?.suitability_status === "Rejected") {
      return String(props.suitability_status).toUpperCase();
    }
    return "UNVERIFIED / INSUFFICIENT DATA";
  }

  function formatRoadName(props) {
    const raw = typeof props?.road_name === "string" ? props.road_name.trim() : "";
    return raw || "Unnamed local street.";
  }

  function renderNearbyList() {
    const query = els.destinationInput.value.trim().toLowerCase();
    const verifiedOnly = els.verifiedOnlyToggle.checked;

    const filtered = state.segments
      .map((feat) => {
        const mid = getSegmentMidpoint(feat);
        const dist = Math.round(haversineMeters(state.focusCenter, mid));
        return { feat, mid, dist };
      })
      .filter(({ feat }) => {
        const p = feat.properties || {};
        if (verifiedOnly && !isLegallyVerifiedSegment(p)) return false;
        if (!query) return true;
        const name = String(p.road_name || "").toLowerCase();
        const cid = String(p.cluster_name || p.cluster_id || "").toLowerCase();
        const sid = String(p.segment_id || "").toLowerCase();
        return name.includes(query) || cid.includes(query) || sid.includes(query);
      })
      .sort((a, b) => {
        const va = isLegallyVerifiedSegment(a.feat.properties) ? 0 : 1;
        const vb = isLegallyVerifiedSegment(b.feat.properties) ? 0 : 1;
        if (va !== vb) return va - vb;
        return a.dist - b.dist;
      })
      .slice(0, 40);

    els.nearbyCount.textContent = String(filtered.length);
    els.nearbyList.innerHTML = "";

    if (!filtered.length) {
      const li = document.createElement("li");
      li.className = "nearby-item-sub";
      li.textContent = verifiedOnly
        ? "No legally verified parking segments in this area yet."
        : "No matching street segments found.";
      els.nearbyList.appendChild(li);
      return;
    }

    filtered.forEach(({ feat, dist }) => {
      const p = feat.properties || {};
      const li = document.createElement("li");
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "nearby-item";
      if (state.selectedSegment?.properties?.segment_id === p.segment_id) {
        btn.classList.add("active");
      }

      const title = document.createElement("div");
      title.className = "nearby-item-title";
      title.textContent = formatRoadName(p);

      const sub = document.createElement("div");
      sub.className = "nearby-item-sub";
      sub.textContent = `${getDriverStatusLabel(p)} · ${dist} m away · ${p.length_meters ?? "—"} m`;

      btn.appendChild(title);
      btn.appendChild(sub);
      btn.addEventListener("click", () => selectSegment(feat, true));
      li.appendChild(btn);
      els.nearbyList.appendChild(li);
    });
  }

  function setMetricValue(el, text, muted = false) {
    el.textContent = text;
    el.classList.toggle("muted-value", muted);
  }

  async function selectSegment(feat, panToSegment = false) {
    state.selectedSegment = feat;
    const p = feat.properties || {};
    const mid = getSegmentMidpoint(feat);
    const verified = isLegallyVerifiedSegment(p);
    const lengthText = p.length_meters !== undefined && p.length_meters !== null ? `${p.length_meters} m` : "—";

    els.segmentPanel.hidden = false;
    els.segRoadName.textContent = formatRoadName(p);
    els.segLengthPill.textContent = lengthText;
    els.segIdPill.textContent = p.segment_id || "—";
    els.segOsmPill.textContent = `OSM ${p.osm_id ?? "—"}`;

    els.segStatusBadge.textContent = getDriverStatusLabel(p);
    els.segStatusBadge.classList.toggle("verified", verified);
    els.segVerStatus.textContent = p.suitability_status || "Unverified";
    els.segLengthVal.textContent = lengthText;
    els.navigateBtn.href = `https://www.google.com/maps/dir/?api=1&destination=${mid.lat},${mid.lng}`;

    els.confirmParkedBtn.disabled = !verified;
    els.confirmDepartBtn.disabled = !verified || !state.activeSessionId;
    els.reportSubmitBtn.disabled = !verified;
    els.reportOccupiedInput.disabled = !verified;
    els.actionFeedback.textContent = "";

    if (!verified) {
      const pendingMsg = "Unavailable — legal verification pending.";
      setMetricValue(els.segCapacity, "Parking capacity has not been verified.", true);
      setMetricValue(els.segConfirmedAvail, pendingMsg, true);
      setMetricValue(els.segExpectedAvail, pendingMsg, true);
      setMetricValue(els.segProb1, pendingMsg, true);
      setMetricValue(els.segProb2, pendingMsg, true);
      setMetricValue(els.segConfidence, pendingMsg, true);
      setMetricValue(els.segUpdated, "No verified observations", true);
      els.segWhyUnavailable.hidden = false;
    } else {
      els.segWhyUnavailable.hidden = true;
      try {
        let est = p.live_intelligence;
        let av = p.live_availability;
        if (!est || !av) {
          const [estResp, availResp] = await Promise.all([
            fetch(`/api/intelligence/segments/${encodeURIComponent(p.segment_id)}/estimate`),
            fetch(`/api/parking/segments/${encodeURIComponent(p.segment_id)}/availability`),
          ]);
          if (estResp.ok) est = await estResp.json();
          if (availResp.ok) av = await availResp.json();
        }
        if (av) {
          setMetricValue(
            els.segCapacity,
            av.verified_capacity ? `${av.verified_capacity} bays` : "Parking capacity has not been verified.",
            !av.verified_capacity
          );
          setMetricValue(
            els.segConfirmedAvail,
            av.available_count !== null && av.available_count !== undefined
              ? `${av.available_count} spaces (${String(av.availability_state || "").toUpperCase()})`
              : "Unavailable — legal verification pending.",
            av.available_count === null || av.available_count === undefined
          );
        }
        if (est) {
          setMetricValue(
            els.segExpectedAvail,
            est.expected_available_spaces !== null ? `${est.expected_available_spaces} spaces` : "Unavailable — legal verification pending.",
            est.expected_available_spaces === null
          );
          setMetricValue(
            els.segProb1,
            est.prob_at_least_1_available !== null ? `${Math.round(est.prob_at_least_1_available * 100)}%` : "Unavailable — legal verification pending.",
            est.prob_at_least_1_available === null
          );
          setMetricValue(
            els.segProb2,
            est.prob_at_least_2_available !== null ? `${Math.round(est.prob_at_least_2_available * 100)}%` : "Unavailable — legal verification pending.",
            est.prob_at_least_2_available === null
          );
          setMetricValue(
            els.segConfidence,
            `${Math.round((est.confidence_level || 0) * 100)}% (${est.freshness})`,
            false
          );
          setMetricValue(
            els.segUpdated,
            est.last_observation_time ? new Date(est.last_observation_time).toLocaleString() : "No live observations",
            !est.last_observation_time
          );
        }
      } catch (_) {
        setMetricValue(els.segExpectedAvail, "Error loading estimate", true);
      }
    }

    if (panToSegment && state.map) {
      state.map.panTo(mid);
      state.map.setZoom(18);
    }
    renderNearbyList();
  }

  function renderGoogleOverlays() {
    if (!state.map || !window.google?.maps) return;

    state.polygons.forEach((poly) => poly.setMap(null));
    state.polygons = [];
    state.polylines.forEach((line) => line.setMap(null));
    state.polylines.clear();

    state.clusters.forEach((feat) => {
      const ring = feat?.geometry?.coordinates?.[0] || [];
      if (!ring.length) return;
      const path = ring.map(([lng, lat]) => ({ lat, lng }));
      const polygon = new google.maps.Polygon({
        paths: path,
        strokeColor: "#475569",
        strokeOpacity: 0.45,
        strokeWeight: 1,
        fillColor: "#94a3b8",
        fillOpacity: 0.08,
        clickable: false,
      });
      polygon.setMap(state.map);
      state.polygons.push(polygon);
    });

    const verifiedOnly = els.verifiedOnlyToggle.checked;
    state.segments.forEach((feat) => {
      const p = feat.properties || {};
      if (verifiedOnly && !isLegallyVerifiedSegment(p)) return;
      const coords = feat?.geometry?.coordinates || [];
      if (coords.length < 2) return;

      const path = coords.map(([lng, lat]) => ({ lat, lng }));
      const color = getDriverColorForSegment(p);
      const line = new google.maps.Polyline({
        path,
        strokeColor: color,
        strokeOpacity: isLegallyVerifiedSegment(p) ? 0.95 : 0.72,
        strokeWeight: isLegallyVerifiedSegment(p) ? 5 : 3.5,
      });
      line.addListener("click", () => selectSegment(feat, false));
      line.setMap(state.map);
      state.polylines.set(p.segment_id, line);
    });
  }

  function initGoogleMap() {
    state.map = new google.maps.Map(document.getElementById("map"), {
      center: DEFAULT_CENTER,
      zoom: DEFAULT_ZOOM,
      mapTypeControl: false,
      streetViewControl: false,
      fullscreenControl: true,
    });
    state.trafficLayer = new google.maps.TrafficLayer();
    renderGoogleOverlays();
  }

  function loadGoogleMapsScript(apiKey) {
    return new Promise((resolve, reject) => {
      window.gm_authFailure = () => {
        reject(new Error("Google Maps authentication failed. Check PARKEASE_GOOGLE_MAPS_API_KEY."));
      };
      window.__parkeaseInitMap = () => {
        initGoogleMap();
        resolve();
      };
      const script = document.createElement("script");
      script.src = `https://maps.googleapis.com/maps/api/js?key=${encodeURIComponent(apiKey)}&libraries=places&callback=__parkeaseInitMap`;
      script.async = true;
      script.defer = true;
      script.onerror = () => reject(new Error("Failed to load Google Maps JavaScript API."));
      document.head.appendChild(script);
    });
  }

  async function handleDestinationSearch() {
    const query = els.destinationInput.value.trim();
    if (query && window.google?.maps?.Geocoder && state.map) {
      const geocoder = new google.maps.Geocoder();
      geocoder.geocode({ address: `${query}, Nagpur, India` }, (results, status) => {
        if (status === "OK" && results && results[0]) {
          const loc = results[0].geometry.location;
          state.focusCenter = { lat: loc.lat(), lng: loc.lng() };
          state.map.panTo(state.focusCenter);
          state.map.setZoom(17);
          if (state.destinationMarker) {
            state.destinationMarker.setMap(null);
          }
          state.destinationMarker = new google.maps.Marker({
            position: state.focusCenter,
            map: state.map,
            title: results[0].formatted_address,
          });
        }
        renderNearbyList();
      });
    } else {
      renderNearbyList();
    }
  }

  async function refreshDriverFeed(manual = false) {
    if (manual && els.refreshBtn) {
      els.refreshBtn.disabled = true;
      els.feedSyncStatus.textContent = "Refreshing availability…";
    }
    try {
      const feedResp = await fetch("/api/driver/feed");
      if (!feedResp.ok) {
        throw new Error("Failed to refresh driver feed.");
      }
      const feed = await feedResp.json();
      const mapSummary = feed.summary || {};
      const clustersFc = feed.clusters || { features: [] };
      const suitFc = feed.segments || { features: [] };

      state.intelSummary = {
        eligible_segments: feed.eligible_segments ?? 0,
        estimates_available: Boolean(feed.estimates_available),
      };
      state.clusters = clustersFc.features || [];
      state.segments = suitFc.features || [];

      if (mapSummary.locality) {
        els.localityName.textContent = mapSummary.locality;
      }

      const eligibleCount = Number(state.intelSummary.eligible_segments || 0);
      if (eligibleCount === 0) {
        els.pilotBanner.classList.remove("verified-active");
        els.pilotBanner.textContent =
          "Pilot Notice: 0 legally verified segments yet. Real parking availability is not enabled; roads are shown as PENDING FIELD VERIFICATION.";
      } else {
        els.pilotBanner.classList.add("verified-active");
        els.pilotBanner.textContent = `${eligibleCount} legally verified parking segment(s) active.`;
      }

      renderNearbyList();
      renderGoogleOverlays();

      if (state.selectedSegment) {
        const sid = state.selectedSegment.properties?.segment_id;
        const updatedFeat = state.segments.find((f) => f.properties?.segment_id === sid);
        if (updatedFeat) {
          await selectSegment(updatedFeat, false);
        }
      }

      if (els.feedSyncStatus) {
        els.feedSyncStatus.textContent = `Updated ${new Date().toLocaleTimeString()}`;
      }
    } catch (err) {
      if (els.feedSyncStatus) {
        els.feedSyncStatus.textContent = "Refresh failed; retrying automatically";
      }
      if (manual) {
        showMapFallback(err instanceof Error ? err.message : "Failed to refresh driver feed.");
      }
    } finally {
      if (els.refreshBtn) {
        els.refreshBtn.disabled = false;
      }
    }
  }

  async function init() {
    try {
      const [cfgResp] = await Promise.all([
        fetch("/api/config/public"),
        refreshDriverFeed(false),
      ]);

      const cfg = cfgResp.ok ? await cfgResp.json() : { google_maps_configured: false };

      if (!cfg.google_maps_configured || !cfg.google_maps_api_key) {
        showMapFallback(
          "Google Maps API key is not configured (set PARKEASE_GOOGLE_MAPS_API_KEY). You can still browse parking candidates in the sidebar."
        );
      } else {
        try {
          await loadGoogleMapsScript(cfg.google_maps_api_key);
        } catch (mapErr) {
          showMapFallback(mapErr instanceof Error ? mapErr.message : "Google Maps failed to load.");
        }
      }

      window.setInterval(() => refreshDriverFeed(false), 30000);
    } catch (err) {
      showMapFallback(err instanceof Error ? err.message : "Failed to initialize driver portal.");
    } finally {
      hideLoading();
    }
  }

  els.searchBtn.addEventListener("click", handleDestinationSearch);
  els.destinationInput.addEventListener("input", renderNearbyList);
  if (els.refreshBtn) {
    els.refreshBtn.addEventListener("click", () => refreshDriverFeed(true));
  }
  els.verifiedOnlyToggle.addEventListener("change", () => {
    renderNearbyList();
    renderGoogleOverlays();
  });
  els.trafficToggle.addEventListener("change", (e) => {
    if (state.trafficLayer && state.map) {
      state.trafficLayer.setMap(e.target.checked ? state.map : null);
    }
  });
  els.closeSegmentBtn.addEventListener("click", () => {
    els.segmentPanel.hidden = true;
    state.selectedSegment = null;
    renderNearbyList();
  });

  els.confirmParkedBtn.addEventListener("click", async () => {
    const segId = state.selectedSegment?.properties?.segment_id;
    if (!segId) return;
    try {
      const resp = await fetch("/api/parking/sessions", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          segment_id: segId,
          user_id: getAnonymousDriverId(),
          vehicle_type: "car",
          confirmation_source: "driver_app",
        }),
      });
      const body = await resp.json();
      if (!resp.ok) throw new Error(body.detail || "Could not confirm parking.");
      state.activeSessionId = body.session.session_id;
      els.actionFeedback.style.color = "#16a34a";
      els.actionFeedback.textContent = `Confirmed parked (${body.availability.available_count} available).`;
      await refreshDriverFeed(false);
    } catch (err) {
      els.actionFeedback.style.color = "#dc2626";
      els.actionFeedback.textContent = err instanceof Error ? err.message : "Error confirming parking.";
    }
  });

  els.confirmDepartBtn.addEventListener("click", async () => {
    if (!state.activeSessionId) return;
    try {
      const resp = await fetch(`/api/parking/sessions/${encodeURIComponent(state.activeSessionId)}/departure`, {
        method: "POST",
      });
      const body = await resp.json();
      if (!resp.ok) throw new Error(body.detail || "Could not confirm departure.");
      state.activeSessionId = null;
      els.actionFeedback.style.color = "#16a34a";
      els.actionFeedback.textContent = "Departure confirmed.";
      await refreshDriverFeed(false);
    } catch (err) {
      els.actionFeedback.style.color = "#dc2626";
      els.actionFeedback.textContent = err instanceof Error ? err.message : "Error confirming departure.";
    }
  });

  els.reportForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const segId = state.selectedSegment?.properties?.segment_id;
    const rawVal = els.reportOccupiedInput.value.trim();
    if (!segId || rawVal === "") return;
    try {
      const resp = await fetch("/api/parking/reports", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          segment_id: segId,
          source: "driver_app",
          observed_occupied: Number(rawVal),
          confidence: 0.7,
          reporter_id: "driver_web_reporter",
        }),
      });
      const body = await resp.json();
      if (!resp.ok) throw new Error(body.detail || "Report rejected.");
      els.actionFeedback.style.color = "#16a34a";
      els.actionFeedback.textContent = "Availability report submitted.";
      await refreshDriverFeed(false);
    } catch (err) {
      els.actionFeedback.style.color = "#dc2626";
      els.actionFeedback.textContent = err instanceof Error ? err.message : "Error submitting report.";
    }
  });

  init();
})();
