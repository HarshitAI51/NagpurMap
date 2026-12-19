(() => {
  const DEFAULT_CENTER = { lat: 21.143, lng: 79.08375 };
  const DEFAULT_ZOOM = 16;

  const urlParams = new URLSearchParams(window.location.search);
  const state = {
    demoMode: urlParams.get("demo") === "1",
    map: null,
    trafficLayer: null,
    clusters: [],
    segments: [],
    intelSummary: null,
    polylines: new Map(),
    markers: new Map(),
    selectedSegment: null,
    activeSessionId: null,
    focusCenter: DEFAULT_CENTER,
  };

  const els = {
    filtersSidebar: document.getElementById("filters-sidebar"),
    openDrawerBtn: document.getElementById("open-filters-drawer-btn"),
    closeDrawerBtn: document.getElementById("close-filters-drawer-btn"),
    localityName: document.getElementById("locality-name"),
    demoModeToggle: document.getElementById("demo-mode-toggle"),
    demoBanner: document.getElementById("demo-banner"),
    pilotBanner: document.getElementById("pilot-eligibility-banner"),
    destinationInput: document.getElementById("destination-input"),
    searchBtn: document.getElementById("search-btn"),
    sortSelect: document.getElementById("sort-select"),
    verifiedOnlyToggle: document.getElementById("verified-only-toggle"),
    availableNowToggle: document.getElementById("available-now-toggle"),
    nearbyOnlyToggle: document.getElementById("nearby-only-toggle"),
    otherCandidatesToggle: document.getElementById("other-candidates-toggle"),
    trafficToggle: document.getElementById("traffic-layer-toggle"),
    refreshBtn: document.getElementById("refresh-availability-btn"),
    feedSyncStatus: document.getElementById("feed-sync-status"),
    segmentPanel: document.getElementById("segment-panel"),
    closeSegmentBtn: document.getElementById("close-segment-btn"),
    segStatusBadge: document.getElementById("seg-status-badge"),
    segRoadName: document.getElementById("seg-road-name"),
    segDistanceLine: document.getElementById("seg-distance-line"),
    verifiedHeroBox: document.getElementById("verified-hero-box"),
    segHeroAvailNum: document.getElementById("seg-hero-avail-num"),
    segHeroAvailLabel: document.getElementById("seg-hero-avail-label"),
    segCapacity: document.getElementById("seg-capacity"),
    segOccupied: document.getElementById("seg-occupied"),
    segUpdated: document.getElementById("seg-updated"),
    unverifiedNoticeBox: document.getElementById("unverified-notice-box"),
    unverifiedNoticeText: document.getElementById("unverified-notice-text"),
    driverActionsBox: document.getElementById("driver-actions-box"),
    rowExpectedAvail: document.getElementById("row-expected-avail"),
    rowProb1: document.getElementById("row-prob1"),
    rowConfidence: document.getElementById("row-confidence"),
    segExpectedAvail: document.getElementById("seg-expected-avail"),
    segProb1: document.getElementById("seg-prob1"),
    segConfidence: document.getElementById("seg-confidence"),
    segVerStatus: document.getElementById("seg-ver-status"),
    segLengthVal: document.getElementById("seg-length-val"),
    segIdsVal: document.getElementById("seg-ids-val"),
    navigateBtn: document.getElementById("navigate-btn"),
    confirmParkedBtn: document.getElementById("confirm-parked-btn"),
    confirmDepartBtn: document.getElementById("confirm-depart-btn"),
    reportForm: document.getElementById("report-form"),
    reportOccupiedInput: document.getElementById("report-occupied-input"),
    reportSubmitBtn: document.getElementById("report-submit-btn"),
    actionFeedback: document.getElementById("action-feedback"),
    nearbyList: document.getElementById("nearby-list"),
    nearbyCount: document.getElementById("nearby-count"),
    locateMeBtn: document.getElementById("locate-me-btn"),
    mapFallbackBanner: document.getElementById("map-fallback-banner"),
    loadingOverlay: document.getElementById("loading-overlay"),
    toast: document.getElementById("toast"),
  };

  if (els.demoModeToggle) {
    els.demoModeToggle.checked = state.demoMode;
  }

  function showToast(msg) {
    if (!els.toast) return;
    els.toast.textContent = msg;
    els.toast.hidden = false;
    window.setTimeout(() => {
      els.toast.hidden = true;
    }, 3200);
  }

  function showMapFallback(message) {
    els.mapFallbackBanner.textContent = message;
    els.mapFallbackBanner.hidden = false;
  }

  function hideLoading() {
    els.loadingOverlay.hidden = true;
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

  function formatRoadName(props) {
    const raw = typeof props?.road_name === "string" ? props.road_name.trim() : "";
    return raw || "Unnamed local street.";
  }

  function formatUpdatedTime(isoStr) {
    if (!isoStr) return "Just now";
    const diffMs = Date.now() - new Date(isoStr).getTime();
    const mins = Math.max(0, Math.round(diffMs / 60000));
    if (mins < 1) return "Updated just now";
    if (mins < 60) return `Updated ${mins}m ago`;
    return `Updated ${new Date(isoStr).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}`;
  }

  function getVerificationBucket(props) {
    if (isLegallyVerifiedSegment(props)) return "verified";
    if (props?.suitability_status === "Candidate for field inspection") return "pending";
    return "other";
  }

  function getAvailabilityBucket(props) {
    if (!isLegallyVerifiedSegment(props)) return "uncertain";
    const av = props.live_availability;
    if (av?.availability_state === "full") return "full";
    if (av?.availability_state === "available" && av?.freshness === "fresh") return "available";
    return "uncertain";
  }

  function getDriverColorForSegment(props) {
    if (isLegallyVerifiedSegment(props)) {
      const av = props.live_availability;
      if (av?.availability_state === "full") return "#D95757";
      if (av?.availability_state === "available" && av?.freshness === "fresh") return "#219765";
      return "#D9A441";
    }
    if (props?.suitability_status === "Candidate for field inspection") return "#D9A441";
    return "#7C8580";
  }

  function getDriverStatusLabel(props) {
    const prefix = props?.is_demo ? "DEMO PARKING · " : "";
    if (isLegallyVerifiedSegment(props)) {
      const av = props.live_availability;
      if (av?.availability_state === "full") return `${prefix}FULL`;
      if (av?.availability_state === "uncertain" || av?.freshness === "stale") {
        return `${prefix}UNCERTAIN`;
      }
      return `${prefix}VERIFIED`;
    }
    if (props?.suitability_status === "Candidate for field inspection") {
      return `${prefix}PENDING FIELD VERIFICATION`;
    }
    if (props?.suitability_status === "Restricted" || props?.suitability_status === "Rejected") {
      return `${prefix}${String(props.suitability_status).toUpperCase()}`;
    }
    return `${prefix}INSUFFICIENT INFORMATION`;
  }

  function getFilteredSegments() {
    const query = els.destinationInput.value.trim().toLowerCase();
    const verifiedOnly = els.verifiedOnlyToggle.checked;
    const availableNowOnly = els.availableNowToggle.checked;
    const nearbyOnly = els.nearbyOnlyToggle.checked;
    const includeOther = els.otherCandidatesToggle.checked;
    const sortMode = els.sortSelect.value;

    const verChecked = new Set(
      Array.from(document.querySelectorAll(".ver-filter:checked")).map((el) => el.value)
    );
    const availChecked = new Set(
      Array.from(document.querySelectorAll(".avail-filter:checked")).map((el) => el.value)
    );

    return state.segments
      .map((feat) => {
        const mid = getSegmentMidpoint(feat);
        const dist = Math.round(haversineMeters(state.focusCenter, mid));
        return { feat, mid, dist };
      })
      .filter(({ feat, dist }) => {
        const p = feat.properties || {};
        const verified = isLegallyVerifiedSegment(p);
        const bucket = getVerificationBucket(p);
        const availBucket = getAvailabilityBucket(p);

        if (verifiedOnly && !verified) return false;
        if (availableNowOnly && !(verified && availBucket === "available")) return false;
        if (nearbyOnly && dist > 400) return false;

        if (bucket === "other" && !includeOther) return false;
        if (bucket !== "other" && !verChecked.has(bucket)) return false;
        if (!availChecked.has(availBucket)) return false;

        if (!query) return true;
        const name = String(p.road_name || "").toLowerCase();
        const cid = String(p.cluster_name || p.cluster_id || "").toLowerCase();
        const sid = String(p.segment_id || "").toLowerCase();
        return name.includes(query) || cid.includes(query) || sid.includes(query);
      })
      .sort((a, b) => {
        if (sortMode === "distance") return a.dist - b.dist;
        if (sortMode === "length_desc") {
          return Number(b.feat.properties?.length_meters || 0) - Number(a.feat.properties?.length_meters || 0);
        }
        const va = isLegallyVerifiedSegment(a.feat.properties) ? 0 : 1;
        const vb = isLegallyVerifiedSegment(b.feat.properties) ? 0 : 1;
        if (va !== vb) return va - vb;
        return a.dist - b.dist;
      });
  }

  function renderNearbyList() {
    const filtered = getFilteredSegments().slice(0, 50);
    els.nearbyCount.textContent = String(filtered.length);
    els.nearbyList.innerHTML = "";

    if (!filtered.length) {
      const li = document.createElement("li");
      li.className = "nearby-item-sub";
      li.textContent = "No parking locations match your active filters.";
      els.nearbyList.appendChild(li);
      return;
    }

    filtered.forEach(({ feat, mid, dist }) => {
      const p = feat.properties || {};
      const verified = isLegallyVerifiedSegment(p);
      const av = p.live_availability;

      const li = document.createElement("li");
      const card = document.createElement("div");
      card.className = "nearby-item";
      card.setAttribute("role", "button");
      card.tabIndex = 0;
      if (state.selectedSegment?.properties?.segment_id === p.segment_id) {
        card.classList.add("active");
      }

      const topRow = document.createElement("div");
      topRow.className = "card-top-row";
      const badge = document.createElement("span");
      badge.className = "status-badge";
      if (verified) {
        badge.classList.add(av?.availability_state === "full" ? "full" : "verified");
      }
      badge.textContent = getDriverStatusLabel(p);

      const distSpan = document.createElement("span");
      distSpan.className = "nearby-item-sub";
      distSpan.textContent = `${dist} m`;
      topRow.appendChild(badge);
      topRow.appendChild(distSpan);

      const title = document.createElement("div");
      title.className = "nearby-item-title";
      title.textContent = formatRoadName(p);
      card.appendChild(topRow);
      card.appendChild(title);

      if (verified && av) {
        const availLine = document.createElement("div");
        availLine.className = "card-avail-line";
        if (av.availability_state === "full") availLine.classList.add("full");
        else if (av.availability_state === "uncertain") availLine.classList.add("uncertain");
        availLine.textContent =
          av.available_count > 0
            ? `${av.available_count} space${av.available_count === 1 ? "" : "s"} available`
            : "Full — 0 spaces available";

        const meta = document.createElement("div");
        meta.className = "nearby-item-sub";
        meta.textContent = `Capacity: ${av.verified_capacity} vehicles · ${formatUpdatedTime(av.last_updated)}`;

        const actions = document.createElement("div");
        actions.className = "card-actions-row";
        const viewBtn = document.createElement("button");
        viewBtn.type = "button";
        viewBtn.className = "pe-btn pe-btn-secondary";
        viewBtn.textContent = "View on map";
        viewBtn.addEventListener("click", (e) => {
          e.stopPropagation();
          selectSegment(feat, true);
        });

        const navLink = document.createElement("a");
        navLink.className = "pe-btn pe-btn-primary";
        navLink.href = `https://www.google.com/maps/dir/?api=1&destination=${mid.lat},${mid.lng}`;
        navLink.target = "_blank";
        navLink.rel = "noopener noreferrer";
        navLink.textContent = "Navigate";
        navLink.addEventListener("click", (e) => e.stopPropagation());

        actions.appendChild(viewBtn);
        actions.appendChild(navLink);
        card.appendChild(availLine);
        card.appendChild(meta);
        card.appendChild(actions);
      } else {
        const sub = document.createElement("div");
        sub.className = "nearby-item-sub";
        sub.textContent = "Parking permission not confirmed.";
        const actions = document.createElement("div");
        actions.className = "card-actions-row";
        const detBtn = document.createElement("button");
        detBtn.type = "button";
        detBtn.className = "pe-btn pe-btn-secondary";
        detBtn.textContent = "View details";
        detBtn.addEventListener("click", (e) => {
          e.stopPropagation();
          selectSegment(feat, true);
        });
        actions.appendChild(detBtn);
        card.appendChild(sub);
        card.appendChild(actions);
      }

      card.addEventListener("click", () => selectSegment(feat, true));
      card.addEventListener("keydown", (e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          selectSegment(feat, true);
        }
      });

      li.appendChild(card);
      els.nearbyList.appendChild(li);
    });
  }

  async function selectSegment(feat, panToSegment = false) {
    state.selectedSegment = feat;
    const p = feat.properties || {};
    const mid = getSegmentMidpoint(feat);
    const dist = Math.round(haversineMeters(state.focusCenter, mid));
    const verified = isLegallyVerifiedSegment(p);
    const lengthText = p.length_meters !== undefined && p.length_meters !== null ? `${p.length_meters} m` : "—";

    els.segmentPanel.hidden = false;
    els.segRoadName.textContent = formatRoadName(p);
    els.segDistanceLine.textContent = `${dist} m away · ${lengthText} curb`;

    els.segStatusBadge.textContent = getDriverStatusLabel(p);
    els.segStatusBadge.classList.remove("verified", "full");
    if (verified) {
      els.segStatusBadge.classList.add(p.live_availability?.availability_state === "full" ? "full" : "verified");
    }

    els.navigateBtn.href = `https://www.google.com/maps/dir/?api=1&destination=${mid.lat},${mid.lng}`;
    els.segVerStatus.textContent = p.suitability_status || "Unverified";
    els.segLengthVal.textContent = lengthText;
    els.segIdsVal.textContent = `${p.segment_id} · OSM ${p.osm_id ?? "—"}`;
    els.actionFeedback.textContent = "";

    if (!verified) {
      els.verifiedHeroBox.hidden = true;
      els.driverActionsBox.hidden = true;
      els.unverifiedNoticeBox.hidden = false;
      els.rowExpectedAvail.hidden = true;
      els.rowProb1.hidden = true;
      els.rowConfidence.hidden = true;
      els.confirmParkedBtn.disabled = true;
      els.confirmDepartBtn.disabled = true;
      els.reportSubmitBtn.disabled = true;
    } else {
      els.unverifiedNoticeBox.hidden = true;
      els.verifiedHeroBox.hidden = false;
      els.driverActionsBox.hidden = false;
      els.rowExpectedAvail.hidden = false;
      els.rowProb1.hidden = false;
      els.rowConfidence.hidden = false;
      els.confirmParkedBtn.disabled = false;
      els.confirmDepartBtn.disabled = !state.activeSessionId;
      els.reportSubmitBtn.disabled = false;

      let est = p.live_intelligence;
      let av = p.live_availability;
      if (!state.demoMode && (!est || !av)) {
        try {
          const [estResp, availResp] = await Promise.all([
            fetch(`/api/intelligence/segments/${encodeURIComponent(p.segment_id)}/estimate`),
            fetch(`/api/parking/segments/${encodeURIComponent(p.segment_id)}/availability`),
          ]);
          if (estResp.ok) est = await estResp.json();
          if (availResp.ok) av = await availResp.json();
        } catch (_) {
          // keep current
        }
      }

      if (av) {
        els.segHeroAvailNum.textContent = String(av.available_count ?? 0);
        els.segHeroAvailNum.classList.remove("full", "uncertain");
        if (av.availability_state === "full") els.segHeroAvailNum.classList.add("full");
        else if (av.availability_state === "uncertain") els.segHeroAvailNum.classList.add("uncertain");
        els.segHeroAvailLabel.textContent = av.available_count === 1 ? "space available" : "spaces available";
        els.segCapacity.textContent = `${av.verified_capacity} vehicles`;
        els.segOccupied.textContent = `${av.occupied_count ?? 0}`;
        els.segUpdated.textContent = formatUpdatedTime(av.last_updated);
      }
      if (est) {
        els.segExpectedAvail.textContent =
          est.expected_available_spaces !== null ? `${est.expected_available_spaces} spaces` : "—";
        els.segProb1.textContent =
          est.prob_at_least_1_available !== null ? `${Math.round(est.prob_at_least_1_available * 100)}%` : "—";
        els.segConfidence.textContent = `${Math.round((est.confidence_level || 0) * 100)}% (${est.freshness})`;
      }
    }

    if (panToSegment && state.map) {
      state.map.panTo(mid);
      state.map.setZoom(18);
    }
    renderNearbyList();
    renderGoogleOverlays();
  }

  function renderGoogleOverlays() {
    if (!state.map || !window.google?.maps) return;

    state.polylines.forEach((line) => line.setMap(null));
    state.polylines.clear();
    state.markers.forEach((m) => m.setMap(null));
    state.markers.clear();

    const selectedId = state.selectedSegment?.properties?.segment_id;
    const filtered = getFilteredSegments();

    filtered.forEach(({ feat, mid }) => {
      const p = feat.properties || {};
      const coords = feat?.geometry?.coordinates || [];
      if (coords.length < 2) return;

      const path = coords.map(([lng, lat]) => ({ lat, lng }));
      const color = getDriverColorForSegment(p);
      const isSelected = p.segment_id === selectedId;
      const verified = isLegallyVerifiedSegment(p);

      const line = new google.maps.Polyline({
        path,
        strokeColor: color,
        strokeOpacity: isSelected ? 1.0 : verified ? 0.9 : 0.45,
        strokeWeight: isSelected ? 8 : verified ? 5 : 2.5,
      });
      line.addListener("click", () => selectSegment(feat, false));
      line.setMap(state.map);
      state.polylines.set(p.segment_id, line);

      if (verified || isSelected) {
        const marker = new google.maps.Marker({
          position: mid,
          map: state.map,
          title: formatRoadName(p),
          icon: {
            path: google.maps.SymbolPath.CIRCLE,
            scale: isSelected ? 9 : 6.5,
            fillColor: verified ? color : "#D99A55",
            fillOpacity: 1,
            strokeColor: "#FFFFFF",
            strokeWeight: 2,
          },
        });
        marker.addListener("click", () => selectSegment(feat, false));
        state.markers.set(p.segment_id, marker);
      }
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

  async function refreshDriverFeed(manual = false) {
    if (manual && els.refreshBtn) {
      els.refreshBtn.disabled = true;
      els.feedSyncStatus.textContent = "Refreshing…";
    }
    const endpoint = state.demoMode ? "/api/demo/feed" : "/api/driver/feed";
    try {
      const feedResp = await fetch(endpoint);
      if (!feedResp.ok) throw new Error("Failed to load parking availability feed.");
      const feed = await feedResp.json();

      state.clusters = feed.clusters?.features || [];
      state.segments = feed.segments?.features || [];
      state.intelSummary = {
        eligible_segments: feed.eligible_segments ?? 0,
        estimates_available: Boolean(feed.estimates_available),
      };

      if (feed.summary?.locality) {
        els.localityName.textContent = feed.summary.locality;
      }
      if (els.demoBanner) {
        els.demoBanner.hidden = !state.demoMode;
      }

      const eligibleCount = Number(state.intelSummary.eligible_segments || 0);
      if (state.demoMode) {
        els.pilotBanner.classList.add("verified-active");
        els.pilotBanner.textContent = `Demo Mode: ${eligibleCount} simulated verified road(s) ready to test.`;
      } else if (eligibleCount === 0) {
        els.pilotBanner.classList.remove("verified-active");
        els.pilotBanner.textContent =
          "Sitabuldi Pilot: 0 legally verified segments yet. Switch on Demo Mode in the sidebar to test live parking discovery.";
      } else {
        els.pilotBanner.classList.add("verified-active");
        els.pilotBanner.textContent = `${eligibleCount} legally verified parking segment(s) active.`;
      }

      // Ensure selectedSegment always belongs to the active dataset (fixes demo/real mismatch)
      if (state.selectedSegment) {
        const sid = state.selectedSegment.properties?.segment_id;
        const match = state.segments.find((f) => f.properties?.segment_id === sid);
        if (match) {
          await selectSegment(match, false);
        } else {
          state.selectedSegment = null;
          els.segmentPanel.hidden = true;
        }
      }

      renderNearbyList();
      renderGoogleOverlays();

      if (els.feedSyncStatus) {
        els.feedSyncStatus.textContent = `Updated ${new Date().toLocaleTimeString()}`;
      }
    } catch (err) {
      if (els.feedSyncStatus) {
        els.feedSyncStatus.textContent = "Refresh failed; retrying";
      }
      if (manual) {
        showMapFallback(err instanceof Error ? err.message : "Failed to refresh parking feed.");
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
          "Google Maps API key is not configured (set PARKEASE_GOOGLE_MAPS_API_KEY). You can still explore all parking cards in the central panel."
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

  els.demoModeToggle?.addEventListener("change", async (e) => {
    state.demoMode = e.target.checked;
    state.selectedSegment = null;
    state.activeSessionId = null;
    els.segmentPanel.hidden = true;
    await refreshDriverFeed(true);
    if (state.demoMode && state.map && state.segments.length) {
      state.map.panTo(getSegmentMidpoint(state.segments[0]));
      state.map.setZoom(17);
    }
    showToast(state.demoMode ? "Switched to Demo Mode (Simulated Data)" : "Switched to Real Sitabuldi Pilot Data");
  });

  els.openDrawerBtn?.addEventListener("click", () => els.filtersSidebar.classList.add("open"));
  els.closeDrawerBtn?.addEventListener("click", () => els.filtersSidebar.classList.remove("open"));

  els.searchBtn.addEventListener("click", () => {
    const query = els.destinationInput.value.trim();
    if (query && window.google?.maps?.Geocoder && state.map) {
      const geocoder = new google.maps.Geocoder();
      geocoder.geocode({ address: `${query}, Nagpur, India` }, (results, status) => {
        if (status === "OK" && results && results[0]) {
          const loc = results[0].geometry.location;
          state.focusCenter = { lat: loc.lat(), lng: loc.lng() };
          state.map.panTo(state.focusCenter);
          state.map.setZoom(17);
        }
        renderNearbyList();
        renderGoogleOverlays();
      });
    } else {
      renderNearbyList();
      renderGoogleOverlays();
    }
  });

  els.destinationInput.addEventListener("input", () => {
    renderNearbyList();
    renderGoogleOverlays();
  });
  els.sortSelect.addEventListener("change", renderNearbyList);
  [
    els.verifiedOnlyToggle,
    els.availableNowToggle,
    els.nearbyOnlyToggle,
    els.otherCandidatesToggle,
  ].forEach((el) =>
    el?.addEventListener("change", () => {
      renderNearbyList();
      renderGoogleOverlays();
    })
  );
  document.querySelectorAll(".ver-filter, .avail-filter").forEach((el) =>
    el.addEventListener("change", () => {
      renderNearbyList();
      renderGoogleOverlays();
    })
  );
  els.trafficToggle.addEventListener("change", (e) => {
    if (state.trafficLayer && state.map) {
      state.trafficLayer.setMap(e.target.checked ? state.map : null);
    }
  });
  els.refreshBtn.addEventListener("click", () => refreshDriverFeed(true));
  els.closeSegmentBtn.addEventListener("click", () => {
    els.segmentPanel.hidden = true;
    state.selectedSegment = null;
    renderNearbyList();
    renderGoogleOverlays();
  });

  els.locateMeBtn?.addEventListener("click", () => {
    if (!navigator.geolocation) {
      showToast("Geolocation is not supported by this browser.");
      return;
    }
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        state.focusCenter = { lat: pos.coords.latitude, lng: pos.coords.longitude };
        if (state.map) {
          state.map.panTo(state.focusCenter);
          state.map.setZoom(17);
        }
        renderNearbyList();
        showToast("Centered on your current location.");
      },
      () => showToast("Location permission denied or unavailable.")
    );
  });

  els.confirmParkedBtn.addEventListener("click", async () => {
    const segId = state.selectedSegment?.properties?.segment_id;
    if (!segId) return;
    const url = state.demoMode ? "/api/demo/parking/sessions" : "/api/parking/sessions";
    try {
      const resp = await fetch(url, {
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
      els.actionFeedback.style.color = "#219765";
      els.actionFeedback.textContent = `Confirmed parked (${body.availability.available_count} available).`;
      showToast("Parking confirmed.");
      await refreshDriverFeed(false);
    } catch (err) {
      els.actionFeedback.style.color = "#D95757";
      els.actionFeedback.textContent = err instanceof Error ? err.message : "Error confirming parking.";
    }
  });

  els.confirmDepartBtn.addEventListener("click", async () => {
    if (!state.activeSessionId) return;
    const url = state.demoMode
      ? `/api/demo/parking/sessions/${encodeURIComponent(state.activeSessionId)}/departure`
      : `/api/parking/sessions/${encodeURIComponent(state.activeSessionId)}/departure`;
    try {
      const resp = await fetch(url, { method: "POST" });
      const body = await resp.json();
      if (!resp.ok) throw new Error(body.detail || "Could not confirm departure.");
      state.activeSessionId = null;
      els.actionFeedback.style.color = "#219765";
      els.actionFeedback.textContent = "Departure confirmed.";
      showToast("Departure confirmed; space released.");
      await refreshDriverFeed(false);
    } catch (err) {
      els.actionFeedback.style.color = "#D95757";
      els.actionFeedback.textContent = err instanceof Error ? err.message : "Error confirming departure.";
    }
  });

  els.reportForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const segId = state.selectedSegment?.properties?.segment_id;
    const rawVal = els.reportOccupiedInput.value.trim();
    if (!segId || rawVal === "") return;
    const url = state.demoMode ? "/api/demo/parking/reports" : "/api/parking/reports";
    try {
      const resp = await fetch(url, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          segment_id: segId,
          source: "driver_app",
          observed_occupied: Number(rawVal),
          confidence: 0.7,
          reporter_id: getAnonymousDriverId(),
        }),
      });
      const body = await resp.json();
      if (!resp.ok) throw new Error(body.detail || "Report rejected.");
      els.actionFeedback.style.color = "#219765";
      els.actionFeedback.textContent = "Availability report submitted.";
      showToast("Community report recorded.");
      await refreshDriverFeed(false);
    } catch (err) {
      els.actionFeedback.style.color = "#D95757";
      els.actionFeedback.textContent = err instanceof Error ? err.message : "Error submitting report.";
    }
  });

  init();
})();
