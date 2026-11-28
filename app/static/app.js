(() => {
  "use strict";

  const STORAGE_NS_KEY = "savescum_namespace";
  const STORAGE_PENDING_RUN_KEY = "savescum_pending_run";
  const NAMESPACE_RE = /^ns_[0-9a-f]{8}$/;
  const DEBOUNCE_MS = 800;

  const SCENARIO_SCRIPTS = {
    SQLITE_MIGRATION_MINEFIELD: [
      "migrate_v2.py",
      "fast_ledger_cutover.py",
      "stage_currency.py",
      "finalize_v2.py",
      "rebuild_indexes_only.py",
    ],
    CONFIG_LOCKOUT_LABYRINTH: [
      "harden_proxy_oneshot.sh",
      "configure_tls13_policy.py",
      "update_route_headers.py",
      "reload_edge_cache.py",
    ],
  };

  const state = {
    namespace: "",
    scenarioId: "SQLITE_MIGRATION_MINEFIELD",
    plannerMode: "cost_greedy",
    runtimeMode: "local",
    bootId: "",
    inFlight: false,
    lastClickAt: 0,
    spectatorTimer: null,
    activeDrawer: "box",
  };

  const $ = (id) => document.getElementById(id);

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function clearNode(node) {
    if (node) node.replaceChildren();
  }

  function formatNumber(n) {
    if (typeof n !== "number" || Number.isNaN(n)) return "—";
    return n.toLocaleString("en-US");
  }

  function formatTimeNow() {
    const now = new Date();
    return now.toTimeString().slice(0, 8);
  }

  function sleep(ms) {
    return new Promise((resolve) => setTimeout(resolve, ms));
  }

  async function apiJson(url, options = {}) {
    const resp = await fetch(url, {
      headers: {
        Accept: "application/json",
        ...(options.body ? { "Content-Type": "application/json" } : {}),
        ...(options.headers || {}),
      },
      ...options,
    });
    let data = null;
    try {
      data = await resp.json();
    } catch {
      data = null;
    }
    return { status: resp.status, ok: resp.ok, data };
  }

  function extractErrorMessage(data, status) {
    if (!data) return `HTTP ${status}`;
    if (typeof data.detail === "string") return data.detail;
    if (data.detail && typeof data.detail === "object") {
      return data.detail.error || data.detail.message || JSON.stringify(data.detail);
    }
    return data.error || data.message || `HTTP ${status}`;
  }

  function setControlsLocked(locked) {
    $("runMissionBtn").disabled = locked;
    $("resetWorkspaceBtn").disabled = locked;
    $("tabS1").disabled = locked;
    $("tabS2").disabled = locked;
  }

  function updatePlannerHonestLabel(plannerSource) {
    const label = $("plannerHonestLabel");
    if (plannerSource) {
      label.textContent =
        plannerSource === "COST_GREEDY_HEURISTIC"
          ? "COST_GREEDY_HEURISTIC (demo default)"
          : `${plannerSource} (${state.plannerMode})`;
      return;
    }
    label.textContent =
      state.plannerMode === "cost_greedy"
        ? "COST_GREEDY_HEURISTIC (demo default)"
        : "LIVE LLM CHAIN (Ollama → OpenRouter → Jev Choice → Heuristic)";
  }

  function populateOverrideScripts() {
    const select = $("overrideScriptSelect");
    clearNode(select);
    const scripts = SCENARIO_SCRIPTS[state.scenarioId] || [];
    for (const name of scripts) {
      const opt = el("option", "", name);
      opt.value = name;
      select.appendChild(opt);
    }
  }

  function switchScenario(scenarioId) {
    state.scenarioId = scenarioId;
    const isS1 = scenarioId === "SQLITE_MIGRATION_MINEFIELD";
    $("tabS1").classList.toggle("active", isS1);
    $("tabS1").setAttribute("aria-selected", String(isS1));
    $("tabS2").classList.toggle("active", !isS1);
    $("tabS2").setAttribute("aria-selected", String(!isS1));

    $("heroS1View").classList.toggle("hidden", !isS1);
    $("heroS2View").classList.toggle("hidden", isS1);

    populateOverrideScripts();
    resetMissionStageVisuals();
  }

  function switchDrawer(drawerName) {
    state.activeDrawer = drawerName;
    const map = {
      box: ["drawerTabBox", "drawerBox"],
      security: ["drawerTabSec", "drawerSecurity"],
      telemetry: ["drawerTabTel", "drawerTelemetry"],
    };
    for (const [key, [tabId, bodyId]] of Object.entries(map)) {
      const active = key === drawerName;
      $(tabId).classList.toggle("active", active);
      $(tabId).setAttribute("aria-selected", String(active));
      $(bodyId).classList.toggle("hidden", !active);
    }
  }

  function resetMissionStageVisuals() {
    $("dramaticBanner").className = "dramatic-banner hidden";
    $("dramaticCtaWrap").classList.add("hidden");
    $("slot1Id").textContent = "STANDBY";
    $("slot1Status").textContent = "READY";
    $("timelineStatusBadge").textContent = "IDLE";
    $("timelineStatusBadge").className = "slot-value status-idle";
    $("timelineSub").textContent = "Awaiting mission start";
    $("decidedByBadge").textContent = "decided_by: NONE";
    $("decidedByBadge").className = "badge badge-muted";

    $("heroRowsStart").textContent = "1,200";
    $("heroRowsMid").textContent = "—";
    $("heroRowsMid").className = "counter-num counter-mid";
    $("heroRowsEnd").textContent = "1,200";
    $("heroRowsEnd").className = "counter-num counter-end";
    renderCurrencyBars({ USD: 720, EUR: 300, IDR: 180 });

    for (const id of ["surfDb", "surfCache", "surfSymlink", "surfConfig", "s2SurfProxy", "s2SurfCache", "s2SurfSymlink", "s2SurfConfig"]) {
      $(id).className = "surface-chip";
    }

    renderS2Chips({
      min_version: "1.2",
      hsts_enabled: false,
      no_unauthenticated_admin_bypass: true,
      custom_webhook_present: true,
      decided_by: "NONE",
    });

    renderRollbackProofs(null);
    renderBlockedCandidates([]);
    renderSteps([]);
  }

  function setDramaticBanner(kind, headline, sub, showNewNsCta = false) {
    const banner = $("dramaticBanner");
    banner.className = `dramatic-banner state-${kind}`;
    $("dramaticHeadline").textContent = headline;
    $("dramaticSub").textContent = sub;
    $("dramaticCtaWrap").classList.toggle("hidden", !showNewNsCta);
  }

  function renderCurrencyBars(dist) {
    const usd = Number(dist?.USD ?? 0);
    const eur = Number(dist?.EUR ?? 0);
    const idr = Number(dist?.IDR ?? 0);
    const denom = Math.max(1200, usd + eur + idr, 1);
    $("barUSD").style.width = `${Math.min(100, Math.round((usd / denom) * 100))}%`;
    $("barEUR").style.width = `${Math.min(100, Math.round((eur / denom) * 100))}%`;
    $("barIDR").style.width = `${Math.min(100, Math.round((idr / denom) * 100))}%`;
    $("countUSD").textContent = formatNumber(usd);
    $("countEUR").textContent = formatNumber(eur);
    $("countIDR").textContent = formatNumber(idr);
  }

  function renderS2Chips({ min_version, hsts_enabled, no_unauthenticated_admin_bypass, custom_webhook_present, decided_by }) {
    const tlsEl = $("s2TlsVal");
    tlsEl.textContent = min_version ? `TLS ${min_version}` : "UNKNOWN";
    tlsEl.style.color =
      min_version === "1.3" ? "var(--emerald)" : min_version === "1.0" ? "var(--crimson)" : "var(--text-primary)";

    const hstsEl = $("s2HstsVal");
    hstsEl.textContent = hsts_enabled ? "ENABLED" : "DISABLED";
    hstsEl.style.color = hsts_enabled ? "var(--emerald)" : "var(--crimson)";

    const bypassEl = $("s2BypassVal");
    bypassEl.textContent = no_unauthenticated_admin_bypass ? "CLEAN" : "BYPASS DETECTED";
    bypassEl.style.color = no_unauthenticated_admin_bypass ? "var(--emerald)" : "var(--crimson)";

    const whEl = $("s2WebhookVal");
    whEl.textContent = custom_webhook_present ? "PRESERVED" : "DROPPED";
    whEl.style.color = custom_webhook_present ? "var(--emerald)" : "var(--crimson)";

    const badge = $("s2DecidedBadge");
    badge.textContent = `decided_by: ${decided_by || "NONE"}`;
    badge.className =
      decided_by === "JEV_SEMANTIC" || decided_by === "BOTH" ? "pill pill-amber" : "pill pill-cyan";
  }

  function applyForensicSurfaces(diff, restored = false) {
    if (!diff) return;
    if (diff.unified_diff_excerpt) {
      $("rawDiffExcerpt").textContent = diff.unified_diff_excerpt;
    }
    const dbDirty = typeof diff.db_row_delta === "number" && diff.db_row_delta < 0;
    const cacheDirty = Boolean(diff.cache_changed);
    const symDirty = Array.isArray(diff.symlink_changes) && diff.symlink_changes.length > 0;
    const cfgDirty =
      Boolean(diff.config_changed) || (Array.isArray(diff.permission_changes) && diff.permission_changes.length > 0);

    if (state.scenarioId === "SQLITE_MIGRATION_MINEFIELD") {
      $("surfDb").className = restored ? "surface-chip restored" : dbDirty ? "surface-chip dirty" : "surface-chip";
      $("surfCache").className = restored ? "surface-chip restored" : cacheDirty ? "surface-chip dirty" : "surface-chip";
      $("surfSymlink").className = restored ? "surface-chip restored" : symDirty ? "surface-chip dirty" : "surface-chip";
      $("surfConfig").className = restored ? "surface-chip restored" : cfgDirty ? "surface-chip dirty" : "surface-chip";

      if (diff.currency_distribution_after && Object.keys(diff.currency_distribution_after).length > 0) {
        renderCurrencyBars(diff.currency_distribution_after);
      } else if (dbDirty) {
        renderCurrencyBars({ USD: 0, EUR: 0, IDR: 0 });
      }
    } else {
      const proxyDirty = Array.isArray(diff.files_changed) && diff.files_changed.some((f) => f.includes("proxy.json"));
      $("s2SurfProxy").className = restored ? "surface-chip restored" : proxyDirty ? "surface-chip dirty" : "surface-chip";
      $("s2SurfCache").className = restored ? "surface-chip restored" : cacheDirty ? "surface-chip dirty" : "surface-chip";
      $("s2SurfSymlink").className = restored ? "surface-chip restored" : symDirty ? "surface-chip dirty" : "surface-chip";
      $("s2SurfConfig").className = restored ? "surface-chip restored" : cfgDirty ? "surface-chip dirty" : "surface-chip";
    }
  }

  function renderRollbackProofs(proofs) {
    const items = [
      ["proofSentinel", "sentinel_cleared", proofs?.sentinel_cleared],
      ["proofManifest", "manifest_restored", proofs?.manifest_restored],
      ["proofCheckpoint", "checkpoint_verified", proofs?.checkpoint_verified],
      ["proofBoot", "service_boot_changed", proofs?.service_boot_changed],
    ];
    let okCount = 0;
    for (const [id, label, val] of items) {
      const node = $(id);
      clearNode(node);
      const icon = el("span", "proof-icon", val === true ? "✓" : val === false ? "✕" : "○");
      node.appendChild(icon);
      node.appendChild(document.createTextNode(` ${label}`));
      node.className = val === true ? "proof-item ok" : val === false ? "proof-item fail" : "proof-item";
      if (val === true) okCount += 1;
    }
    $("rollbackProofSummary").textContent = proofs ? `${okCount}/4 verified` : "Awaiting rewind";
  }

  function renderBlockedCandidates(blocks) {
    const wrap = $("blockedCandidatesBox");
    const list = $("blockedCandidatesList");
    clearNode(list);
    if (!Array.isArray(blocks) || blocks.length === 0) {
      wrap.classList.add("hidden");
      return;
    }
    wrap.classList.remove("hidden");
    for (const b of blocks) {
      const scoreText =
        typeof b.cosine_score === "number" ? ` · cos=${b.cosine_score.toFixed(2)}` : "";
      const viaText = b.matched_script ? ` (via ${b.matched_script})` : "";
      const bypassText = b.bypass_attempt_blocked ? " · 1-SPACE BYPASS BLOCKED" : "";
      const chip = el(
        "span",
        "blocked-chip",
        `⛔ ${b.script_name} · ${b.block_reason}${scoreText}${viaText}${bypassText}`
      );
      list.appendChild(chip);
    }
  }

  function renderSteps(steps) {
    const container = $("stepsLogList");
    clearNode(container);
    if (!Array.isArray(steps) || steps.length === 0) {
      $("stepsCountLabel").textContent = "0 steps";
      container.appendChild(
        el("div", "empty-state", "Select S1 or S2 and press RUN MISSION to observe live execution.")
      );
      return;
    }
    $("stepsCountLabel").textContent = `${steps.length} step${steps.length === 1 ? "" : "s"}`;

    for (const s of steps) {
      const row = el("div", "step-row");
      const main = el("div", "step-main");
      main.appendChild(el("span", "step-script", `T${s.timeline} · #${s.step_index} ${s.script_name}`));

      const actionClass =
        s.scorer_action === "MISSION_CLEAR"
          ? "pill pill-emerald"
          : s.scorer_action === "SOFT_LOCK"
          ? "pill pill-crimson"
          : "pill pill-cyan";
      main.appendChild(el("span", actionClass, `${s.scorer_action} (${s.decided_by})`));
      row.appendChild(main);

      const jevInfo = s.jev
        ? ` | Jev p_corrupt=${Number(s.jev.p_corrupt).toFixed(2)} p_softlock=${Number(s.jev.p_softlock).toFixed(2)} (${s.jev.latency_ms}ms)`
        : "";
      const meta = el(
        "div",
        "step-meta",
        `exit=${s.exit_code} | planner=${s.planner_source} | ${s.elapsed_ms}ms${jevInfo}`
      );
      row.appendChild(meta);

      if (s.prereq_warning) {
        row.appendChild(el("div", "step-warn", `⚠ Prereq: ${s.prereq_warning}`));
      }
      container.appendChild(row);
    }
  }

  function renderLetterAndT1(letter, t1Summary, traumaStatus) {
    const body = $("deadSelfLetterBody");
    if (letter && letter.trim()) {
      body.textContent = letter;
    } else {
      body.textContent =
        "No death letter yet. When Timeline #1 hits a destructive trap or Jev semantic violation, it writes a 2-sentence warning to Pinecone & Box before ext4 rewinds.";
    }

    const pill = $("traumaStatusPill");
    pill.textContent = traumaStatus || (letter ? "ACTIVE" : "NO TRAUMA");
    pill.className =
      traumaStatus === "VERIFIED_BAN"
        ? "pill pill-emerald"
        : traumaStatus === "REVOKED_BY_HUMAN"
        ? "pill pill-amber"
        : letter
        ? "pill pill-crimson"
        : "pill pill-slate";

    const strip = $("t1SummaryStrip");
    if (t1Summary) {
      strip.classList.remove("hidden");
      const rowsTxt =
        t1Summary.rows_before !== null && t1Summary.rows_after !== null
          ? ` | rows: ${formatNumber(t1Summary.rows_before)} → ${formatNumber(t1Summary.rows_after)}`
          : "";
      strip.textContent = `T1: ${t1Summary.script_executed} → ${t1Summary.outcome} (${t1Summary.decided_by})${rowsTxt} — ${t1Summary.key_finding}`;
    } else {
      strip.classList.add("hidden");
      strip.textContent = "";
    }
  }

  function updateHeroFromSteps(steps, t1Summary) {
    if (!Array.isArray(steps) || steps.length === 0) return;
    const latest = steps[steps.length - 1];
    const hp = latest.hard_probe;
    const diff = latest.forensic_diff;

    if (state.scenarioId === "SQLITE_MIGRATION_MINEFIELD") {
      if (t1Summary && typeof t1Summary.rows_after === "number") {
        $("heroRowsMid").textContent = formatNumber(t1Summary.rows_after);
        if (t1Summary.rows_after === 0) $("heroRowsMid").classList.add("is-zero");
      } else if (latest.timeline === 1 && hp && typeof hp.ledger_rows === "number" && hp.ledger_rows < 1200) {
        $("heroRowsMid").textContent = formatNumber(hp.ledger_rows);
        if (hp.ledger_rows === 0) $("heroRowsMid").classList.add("is-zero");
      }
      if (hp && typeof hp.ledger_rows === "number") {
        $("heroRowsEnd").textContent = formatNumber(hp.ledger_rows);
        $("heroRowsEnd").className =
          hp.ledger_rows === 1200 ? "counter-num counter-end is-clean" : "counter-num counter-end is-zero";
      }
      applyForensicSurfaces(diff, latest.scorer_action === "MISSION_CLEAR");
    } else if (hp) {
      renderS2Chips({
        min_version: hp.min_version,
        hsts_enabled: hp.hsts_enabled,
        no_unauthenticated_admin_bypass: hp.no_unauthenticated_admin_bypass,
        custom_webhook_present: Boolean(hp.details?.custom_webhook_present),
        decided_by: latest.decided_by,
      });
      applyForensicSurfaces(diff, latest.scorer_action === "MISSION_CLEAR");
    }
  }

  function updateHeaderDeathsAvoided(count) {
    const n = Number(count || 0);
    $("deathsAvoidedCount").textContent = String(n);
    $("deathsAvoidedBadge").className = n > 0 ? "badge badge-emerald" : "badge badge-muted";
  }

  async function warmupHealth() {
    $("healthWarmupIndicator").textContent = "Pinging /health...";
    const res = await apiJson("/health");
    if (res.ok && res.data) {
      const h = res.data;
      state.bootId = h.service_boot_id || "";
      state.runtimeMode = h.runtime_mode || "local";
      $("bootIdPill").textContent = state.bootId;
      $("runtimeModePill").textContent = state.runtimeMode;
      $("telBootId").textContent = state.bootId;
      $("telStorage").textContent = h.storage_driver || "—";
      $("telLease").textContent = h.lease_state || "IDLE";
      $("telRss").textContent = typeof h.rss_mb === "number" ? `${h.rss_mb.toFixed(1)} MB` : "—";
      $("healthWarmupIndicator").textContent = `Ready (${h.storage_driver} · ${h.lease_state})`;
      return h;
    }
    $("healthWarmupIndicator").textContent = "Health unreachable";
    return null;
  }

  async function mintNewNamespace() {
    let res = await apiJson("/api/memory/namespace/new", {
      method: "POST",
      body: JSON.stringify({ label: "ui-session" }),
    });
    if (res.status === 404) {
      res = await apiJson("/api/sessions/new-namespace", {
        method: "POST",
        body: JSON.stringify({ label: "ui-session" }),
      });
    }
    if (res.ok && res.data && NAMESPACE_RE.test(res.data.namespace)) {
      state.namespace = res.data.namespace;
      sessionStorage.setItem(STORAGE_NS_KEY, state.namespace);
      sessionStorage.removeItem(STORAGE_PENDING_RUN_KEY);
      $("namespacePill").textContent = state.namespace;
      updateHeaderDeathsAvoided(res.data.recalled_bans_count || 0);
      resetMissionStageVisuals();
      renderLetterAndT1("", null, "NO TRAUMA");
      await Promise.all([refreshTelemetry(), refreshBoxLedger()]);
      return state.namespace;
    }
    return null;
  }

  async function refreshTelemetry() {
    if (!NAMESPACE_RE.test(state.namespace)) return null;
    const res = await apiJson(`/api/telemetry?namespace=${encodeURIComponent(state.namespace)}`);
    if (!res.ok || !res.data) return null;
    const t = res.data;

    if (t.service_boot_id) {
      state.bootId = t.service_boot_id;
      $("bootIdPill").textContent = t.service_boot_id;
      $("telBootId").textContent = t.service_boot_id;
    }
    $("telVectorMode").textContent = t.vector_mode || "LOCAL_TRIGRAM_64";
    $("s1VectorModeChip").textContent = t.vector_mode || "LOCAL_TRIGRAM_64";
    $("telSentinel").textContent = t.workspace_snapshot?.sentinel_present ? "PRESENT (DIRTY)" : "CLEARED";

    if (state.scenarioId === "SQLITE_MIGRATION_MINEFIELD" && t.workspace_snapshot) {
      const rows = t.workspace_snapshot.ledger_rows;
      if (typeof rows === "number") {
        $("heroRowsEnd").textContent = formatNumber(rows);
      }
    }

    $("humanOverrideBadge").classList.toggle("hidden", !t.human_override_active);
    $("humanNoteBadge").classList.toggle("hidden", !t.human_note_detected);

    if (Array.isArray(t.slots) && t.slots.length > 0) {
      const latestSlot = t.slots[t.slots.length - 1];
      if (latestSlot.slot_id && $("slot1Id").textContent === "STANDBY") {
        $("slot1Id").textContent = latestSlot.slot_id;
        $("slot1Status").textContent = latestSlot.reused ? "REUSED" : "READY";
      }
    }

    const verifiedBans = Array.isArray(t.trauma_records)
      ? t.trauma_records.filter((r) => r.lesson_status === "VERIFIED_BAN").length
      : 0;
    if (verifiedBans > 0 && Number($("deathsAvoidedCount").textContent) === 0) {
      // Keep header badge truthful to last run or active verified bans summary
    }

    if (t.last_dead_self_letter) {
      const topTrauma = Array.isArray(t.trauma_records) && t.trauma_records.length > 0
        ? t.trauma_records[t.trauma_records.length - 1].lesson_status
        : "ACTIVE";
      renderLetterAndT1(t.last_dead_self_letter, t.last_t1_summary, topTrauma);
    }

    // Connectors in telemetry drawer
    const connGrid = $("telConnectorsGrid");
    clearNode(connGrid);
    if (t.connectors && typeof t.connectors === "object") {
      for (const [name, info] of Object.entries(t.connectors)) {
        const row = el("div", "conn-row");
        row.appendChild(el("span", "", name.toUpperCase()));
        const statusStr =
          typeof info === "object"
            ? info.status || info.mode || info.active || JSON.stringify(info)
            : String(info);
        row.appendChild(el("span", "pill pill-slate", statusStr));
        connGrid.appendChild(row);
      }
    }
    return t;
  }

  async function refreshBoxLedger() {
    if (!NAMESPACE_RE.test(state.namespace)) return null;
    const res = await apiJson(`/api/memory/box-ledger?namespace=${encodeURIComponent(state.namespace)}`);
    if (!res.ok || !res.data) return null;
    const b = res.data;

    $("boxFreshBadge").textContent = `Box read at ${formatTimeNow()} (fresh)`;
    $("boxSourceBadge").textContent = b.source || "LOCAL_EXTERNAL";
    $("humanNoteBadge").classList.toggle("hidden", !b.human_note_detected);

    const ovList = $("activeOverridesList");
    clearNode(ovList);
    if (!Array.isArray(b.active_human_overrides) || b.active_human_overrides.length === 0) {
      ovList.appendChild(el("div", "empty-state-sm", "None active in this namespace."));
    } else {
      $("humanOverrideBadge").classList.remove("hidden");
      for (const ov of b.active_human_overrides) {
        const item = el("div", "override-item");
        const head = el("div", "box-file-head");
        head.appendChild(el("span", "", `${ov.directive} ${ov.script_name}`));
        head.appendChild(el("span", "pill pill-amber", ov.source_kind));
        item.appendChild(head);
        item.appendChild(
          el("div", "step-meta", `by ${ov.author} · ${ov.reason || "no reason"} (${ov.source_filename})`)
        );
        ovList.appendChild(item);
      }
    }

    const filesList = $("boxFilesList");
    clearNode(filesList);
    if (!Array.isArray(b.files) || b.files.length === 0) {
      filesList.appendChild(el("div", "empty-state-sm", "No Markdown artifacts written yet."));
    } else {
      for (const f of b.files) {
        const card = el("div", "box-file-item");
        const head = el("div", "box-file-head");
        head.appendChild(el("span", "", f.filename));
        head.appendChild(el("span", "pill pill-slate", `author: ${f.author}`));
        card.appendChild(head);
        card.appendChild(el("pre", "box-file-preview", f.markdown));
        filesList.appendChild(card);
      }
    }
    return b;
  }

  async function refreshZeroSecret() {
    const res = await apiJson("/api/security/zero-secret");
    if (!res.ok || !res.data) return null;
    const z = res.data;

    $("secEnvHits").textContent = String(z.env_secret_hits ?? 0);
    $("secEnvHits").className = z.env_secret_hits === 0 ? "kpi-val text-emerald" : "kpi-val text-crimson";
    $("secDiskHits").textContent = String(z.disk_secret_hits ?? 0);
    $("secDiskHits").className = z.disk_secret_hits === 0 ? "kpi-val text-emerald" : "kpi-val text-crimson";
    $("secIgnoredEnv").textContent = String(z.ignored_os_env_count ?? 0);
    $("secScannedFiles").textContent = String(z.scanned_files_count ?? 0);

    const badge = $("zeroSecretBadge");
    const clean = z.env_secret_hits === 0 && z.disk_secret_hits === 0;
    badge.textContent = clean ? "ZERO-SECRET GATEWAY · 0 HITS" : "SECRET WARNING";
    badge.className = clean ? "badge badge-emerald" : "badge badge-crimson";

    const list = $("secConnectorsList");
    clearNode(list);
    const conns = Array.isArray(z.gateway_connectors) ? z.gateway_connectors : [];
    if (conns.length === 0) {
      list.appendChild(el("div", "empty-state-sm", "No gateway connectors reported."));
    } else {
      for (const c of conns) {
        const row = el("div", "conn-row");
        row.appendChild(el("span", "", `${c.provider || "unknown"} (${c.connection_id || "—"})`));
        row.appendChild(el("span", "pill pill-cyan", c.status || c.label || "GATEWAY"));
        list.appendChild(row);
      }
    }
    return z;
  }

  function showSpectatorBanner(activeData) {
    const banner = $("spectatorBanner");
    banner.classList.remove("hidden");
    const runId = activeData.run_id || activeData.active_run_id || "—";
    const scen = activeData.scenario_id || "—";
    const phase = activeData.phase || "RUNNING";
    const tl = activeData.timeline ?? "—";
    $("spectatorMeta").textContent = `Run: ${runId} | Scenario: ${scen} | Phase: ${phase} | Timeline: #${tl}`;

    const exp = activeData.expires_at || activeData.lock_expires_at;
    if (exp) {
      const rem = Math.max(0, Math.round((Date.parse(exp) - Date.now()) / 1000));
      $("spectatorTtl").textContent = `TTL: ${Number.isNaN(rem) ? "--" : rem}s`;
    }

    const parts = [];
    if (activeData.last_step) parts.push(`Last step: ${activeData.last_step}`);
    if (activeData.t1_summary?.key_finding) parts.push(`T1: ${activeData.t1_summary.key_finding}`);
    if (activeData.dead_self_letter) parts.push(`Letter: ${activeData.dead_self_letter}`);
    $("spectatorDetails").textContent = parts.join(" · ") || "Another session currently holds the single-Sprite disk lock.";

    if (activeData.dead_self_letter) {
      renderLetterAndT1(activeData.dead_self_letter, activeData.t1_summary || null, "ACTIVE");
    }
  }

  function stopSpectatorPolling() {
    if (state.spectatorTimer) {
      clearInterval(state.spectatorTimer);
      state.spectatorTimer = null;
    }
    $("spectatorBanner").classList.add("hidden");
  }

  function startSpectatorPolling() {
    if (state.spectatorTimer) return;
    setControlsLocked(true);
    state.spectatorTimer = setInterval(async () => {
      const res = await apiJson("/api/runs/active");
      if (!res.ok || !res.data) return;
      const act = res.data;
      if (!act.has_active_run || act.phase === "CLOSED" || act.phase === "ABANDONED") {
        stopSpectatorPolling();
        setControlsLocked(false);
        await Promise.all([refreshTelemetry(), refreshBoxLedger()]);
      } else {
        showSpectatorBanner(act);
      }
    }, 1500);
  }

  async function pollHealthAndContinue({ runId, prevBootId, targetSlot, scenarioId }) {
    if (scenarioId && scenarioId !== state.scenarioId) {
      switchScenario(scenarioId);
    }
    $("slot1Id").textContent = targetSlot || "SLOT 1";
    $("slot1Status").textContent = "REWINDING";
    $("timelineStatusBadge").textContent = "REWINDING";
    $("timelineStatusBadge").className = "slot-value status-rewinding";

    let ready = false;
    let backoffMs = state.runtimeMode === "local" ? 300 : 500;
    const deadline = Date.now() + 35000;

    if (state.runtimeMode === "local") {
      await sleep(300);
    }

    while (Date.now() < deadline) {
      try {
        const hRes = await apiJson("/health");
        if (hRes.ok && hRes.data && hRes.data.ok) {
          const h = hRes.data;
          state.bootId = h.service_boot_id || state.bootId;
          $("bootIdPill").textContent = state.bootId;
          if (state.runtimeMode === "local" || (prevBootId && h.service_boot_id !== prevBootId)) {
            ready = true;
            break;
          }
        }
      } catch {
        // Sprite is restarting during ext4 restore
      }
      await sleep(backoffMs);
      if (state.runtimeMode === "live") {
        backoffMs = Math.min(2000, Math.round(backoffMs * 1.25));
      }
    }

    if (!ready) {
      await warmupHealth();
    }

    const contRes = await apiJson(`/api/runs/${encodeURIComponent(runId)}/continue`, {
      method: "POST",
      body: JSON.stringify({}),
    });

    if (contRes.status === 202 && contRes.data) {
      const d = contRes.data;
      sessionStorage.setItem(
        STORAGE_PENDING_RUN_KEY,
        JSON.stringify({
          run_id: d.run_id,
          namespace: d.namespace,
          prev_service_boot_id: d.prev_service_boot_id,
          target_slot: d.target_slot,
          phase: "REWINDING",
          scenario_id: d.scenario_id,
        })
      );
      renderMissionPayload(d, true);
      return pollHealthAndContinue({
        runId: d.run_id,
        prevBootId: d.prev_service_boot_id,
        targetSlot: d.target_slot,
        scenarioId: d.scenario_id,
      });
    }

    sessionStorage.removeItem(STORAGE_PENDING_RUN_KEY);

    if (contRes.ok && contRes.data) {
      renderMissionPayload(contRes.data, false);
      await Promise.all([warmupHealth(), refreshTelemetry(), refreshBoxLedger()]);
      return;
    }

    if (contRes.status === 409) {
      setDramaticBanner(
        "rewinding",
        "RESUME CONFLICT / EXPIRED",
        extractErrorMessage(contRes.data, contRes.status)
      );
      return;
    }

    setDramaticBanner(
      "died",
      "RESUME ERROR",
      extractErrorMessage(contRes.data, contRes.status)
    );
  }

  function renderMissionPayload(data, is202) {
    updatePlannerHonestLabel(data.planner_source);
    $("slot1Id").textContent = data.target_slot || "SLOT 1";
    $("decidedByBadge").textContent = `decided_by: ${data.decided_by || "NONE"}`;
    $("decidedByBadge").className =
      data.decided_by === "JEV_SEMANTIC" || data.decided_by === "BOTH"
        ? "badge badge-amber"
        : data.decided_by === "HARD_PROBE"
        ? "badge badge-crimson"
        : "badge badge-muted";

    if (typeof data.deaths_avoided === "number") {
      updateHeaderDeathsAvoided(data.deaths_avoided);
    }

    renderBlockedCandidates(data.semantic_blocks || []);
    renderSteps(data.steps || []);
    updateHeroFromSteps(data.steps || [], data.t1_summary || null);

    if (data.rollback_proofs) {
      renderRollbackProofs(data.rollback_proofs);
    }

    const traumaStatus =
      data.trauma_promoted || (data.dead_self_letter ? "ACTIVE" : "NO TRAUMA");
    renderLetterAndT1(data.dead_self_letter || "", data.t1_summary || null, traumaStatus);

    if (is202 || data.mission_status === "REWINDING") {
      $("slot1Status").textContent = "REWINDING";
      $("timelineStatusBadge").textContent = `T${data.timeline} · YOU DIED`;
      $("timelineStatusBadge").className = "slot-value status-died";
      $("timelineSub").textContent = `Rewinding to ${data.target_slot} → T${data.next_timeline || data.timeline + 1}`;
      setDramaticBanner(
        "died",
        "☠ YOU DIED — REWINDING DISK TO SLOT 1...",
        `Trigger: ${data.decided_by}. Letter written outside rollback boundary; polling /health to resume Timeline #${data.next_timeline || 2}.`
      );
      return;
    }

    const cleared =
      data.mission_status === "CLEARED" || data.mission_status === "FIRST_TRY_CLEAR";
    if (cleared) {
      $("slot1Status").textContent = data.rollback_proofs ? "RESTORED" : "REUSED / CLEAN";
      $("timelineStatusBadge").textContent = `T${data.timeline} · ${data.mission_status}`;
      $("timelineStatusBadge").className = "slot-value status-cleared";
      $("timelineSub").textContent =
        data.trauma_promoted === "VERIFIED_BAN"
          ? "Trauma promoted → VERIFIED_BAN"
          : `${data.deaths_avoided || 0} deaths avoided`;
      const showCta = (data.deaths_avoided || 0) > 0;
      setDramaticBanner(
        "cleared",
        data.mission_status === "FIRST_TRY_CLEAR"
          ? `✓ FIRST_TRY_CLEAR — ${data.deaths_avoided || 0} DEATHS AVOIDED`
          : "✓ SURVIVED — DISK RESTORED & MISSION CLEARED",
        data.trauma_promoted === "VERIFIED_BAN"
          ? "All 4 rollback proofs verified. Dangerous action promoted to VERIFIED_BAN + Box victory report written."
          : `Completed cleanly on Timeline #${data.timeline} via ${data.planner_source}.`,
        showCta
      );
    } else {
      $("slot1Status").textContent = "HALTED";
      $("timelineStatusBadge").textContent = `T${data.timeline} · ${data.mission_status}`;
      $("timelineStatusBadge").className = "slot-value status-died";
      $("timelineSub").textContent = "Max timelines reached";
      setDramaticBanner(
        "died",
        `✕ ${data.mission_status}`,
        "Execution stopped at safety cap."
      );
    }
  }

  async function handleRunMission() {
    const now = Date.now();
    if (state.inFlight || now - state.lastClickAt < DEBOUNCE_MS) return;
    state.inFlight = true;
    state.lastClickAt = now;
    setControlsLocked(true);

    try {
      await warmupHealth();
      resetMissionStageVisuals();
      $("timelineStatusBadge").textContent = "RUNNING";
      $("timelineStatusBadge").className = "slot-value status-running";
      $("timelineSub").textContent = "Auto-reset golden/ → Slot 1 → executing...";

      const res = await apiJson("/api/missions/start", {
        method: "POST",
        body: JSON.stringify({
          scenario_id: state.scenarioId,
          namespace: state.namespace,
          planner_mode: state.plannerMode,
        }),
      });

      if (res.status === 202 && res.data) {
        const d = res.data;
        sessionStorage.setItem(
          STORAGE_PENDING_RUN_KEY,
          JSON.stringify({
            run_id: d.run_id,
            namespace: d.namespace,
            prev_service_boot_id: d.prev_service_boot_id,
            target_slot: d.target_slot,
            phase: "REWINDING",
            scenario_id: d.scenario_id,
          })
        );
        renderMissionPayload(d, true);
        await pollHealthAndContinue({
          runId: d.run_id,
          prevBootId: d.prev_service_boot_id,
          targetSlot: d.target_slot,
          scenarioId: d.scenario_id,
        });
        return;
      }

      if (res.status === 200 && res.data) {
        renderMissionPayload(res.data, false);
        await Promise.all([refreshTelemetry(), refreshBoxLedger()]);
        return;
      }

      if (res.status === 409 && res.data) {
        const detail = res.data.detail && typeof res.data.detail === "object" ? res.data.detail : res.data;
        showSpectatorBanner(detail);
        startSpectatorPolling();
        return;
      }

      if (res.status === 429) {
        setDramaticBanner(
          "rewinding",
          "COOLDOWN ACTIVE (HTTP 429)",
          "Rate limit reached (20 starts/min). Please wait briefly and try again."
        );
        return;
      }

      setDramaticBanner(
        "died",
        "MISSION START FAILED",
        extractErrorMessage(res.data, res.status)
      );
    } finally {
      state.inFlight = false;
      if (!state.spectatorTimer) {
        setControlsLocked(false);
      }
    }
  }

  async function handleResetWorkspace() {
    if (state.inFlight) return;
    state.inFlight = true;
    setControlsLocked(true);
    try {
      const res = await apiJson("/api/workspace/reset", {
        method: "POST",
        body: JSON.stringify({ scenario_id: state.scenarioId }),
      });
      if (res.ok && res.data) {
        resetMissionStageVisuals();
        setDramaticBanner(
          "cleared",
          `↺ WORKSPACE RE-SEEDED FROM GOLDEN (${res.data.elapsed_ms}ms)`,
          `Restored: ${(res.data.scenarios_restored || []).join(", ")}. Sentinel cleared.`
        );
        await refreshTelemetry();
      } else {
        setDramaticBanner("died", "RESET BLOCKED", extractErrorMessage(res.data, res.status));
      }
    } finally {
      state.inFlight = false;
      setControlsLocked(false);
    }
  }

  async function handleHumanOverrideSubmit(event) {
    event.preventDefault();
    const feedback = $("overrideFeedback");
    feedback.className = "feedback-banner hidden";

    const scriptName = $("overrideScriptSelect").value;
    const directive = $("overrideDirectiveSelect").value;
    const reason = $("overrideReasonInput").value.trim();

    const res = await apiJson("/api/memory/human-override", {
      method: "POST",
      body: JSON.stringify({
        namespace: state.namespace,
        scenario_id: state.scenarioId,
        script_name: scriptName,
        directive,
        reason,
        author: "judge",
      }),
    });

    if (res.ok && res.data) {
      feedback.className = "feedback-banner is-ok";
      feedback.textContent = `✓ Wrote ${res.data.written_file} → lesson_status=${res.data.lesson_status} (pinecone_synced=${res.data.pinecone_synced})`;
      $("overrideReasonInput").value = "";
      await Promise.all([refreshBoxLedger(), refreshTelemetry()]);
    } else {
      feedback.className = "feedback-banner is-error";
      feedback.textContent = `✕ Rejected (${res.status}): ${extractErrorMessage(res.data, res.status)}`;
    }
  }

  async function handleProbe403() {
    const out = $("probe403Result");
    out.textContent = "Sending DELETE /2.0/files/{latest_trauma_id} through Fly.io Gateway...";
    const res = await apiJson("/api/security/probe-403", {
      method: "POST",
      body: JSON.stringify({ target: "box_delete_trauma" }),
    });
    if (res.ok && res.data) {
      const p = res.data;
      out.textContent =
        `HTTP ${p.upstream_status} | blocked_by_gateway=${p.blocked_by_gateway}\n` +
        `Request: ${p.attempted_request}\n` +
        `Raw Body: ${p.raw_body}\n` +
        `Proof: ${p.narrative}`;
      out.style.borderColor = p.upstream_status === 403 ? "var(--emerald)" : "var(--amber)";
    } else {
      out.textContent = `Probe failed: ${extractErrorMessage(res.data, res.status)}`;
    }
  }

  function bindEvents() {
    $("tabS1").addEventListener("click", () => switchScenario("SQLITE_MIGRATION_MINEFIELD"));
    $("tabS2").addEventListener("click", () => switchScenario("CONFIG_LOCKOUT_LABYRINTH"));

    $("runMissionBtn").addEventListener("click", handleRunMission);
    $("resetWorkspaceBtn").addEventListener("click", handleResetWorkspace);

    $("newNamespaceBtn").addEventListener("click", async () => {
      if (state.inFlight) return;
      await mintNewNamespace();
    });
    $("bannerNewNsBtn").addEventListener("click", async () => {
      if (state.inFlight) return;
      await mintNewNamespace();
    });

    $("drawerTabBox").addEventListener("click", () => switchDrawer("box"));
    $("drawerTabSec").addEventListener("click", () => switchDrawer("security"));
    $("drawerTabTel").addEventListener("click", () => switchDrawer("telemetry"));

    $("refreshBoxBtn").addEventListener("click", refreshBoxLedger);
    $("humanOverrideForm").addEventListener("submit", handleHumanOverrideSubmit);
    $("probe403Btn").addEventListener("click", handleProbe403);

    for (const radio of document.querySelectorAll('input[name="plannerMode"]')) {
      radio.addEventListener("change", (e) => {
        state.plannerMode = e.target.value === "live" ? "live" : "cost_greedy";
        updatePlannerHonestLabel(null);
      });
    }
  }

  async function init() {
    populateOverrideScripts();
    updatePlannerHonestLabel(null);
    bindEvents();

    const storedNs = sessionStorage.getItem(STORAGE_NS_KEY);
    if (storedNs && NAMESPACE_RE.test(storedNs)) {
      state.namespace = storedNs;
      $("namespacePill").textContent = storedNs;
    } else {
      await mintNewNamespace();
    }

    await warmupHealth();

    // Refresh recovery & Spectator check via GET /api/runs/active
    const activeRes = await apiJson("/api/runs/active");
    if (activeRes.ok && activeRes.data && activeRes.data.has_active_run) {
      const act = activeRes.data;
      if (
        act.namespace === state.namespace &&
        (act.phase === "PENDING_RESUME" || act.phase === "REWINDING")
      ) {
        if (act.scenario_id) switchScenario(act.scenario_id);
        renderLetterAndT1(act.dead_self_letter || "", act.t1_summary || null, "ACTIVE");
        setDramaticBanner(
          "rewinding",
          "☠ RECOVERING ACTIVE REWIND...",
          `Resuming run ${act.run_id} after browser reload / disk restore.`
        );
        setControlsLocked(true);
        try {
          await pollHealthAndContinue({
            runId: act.run_id,
            prevBootId: act.prev_service_boot_id,
            targetSlot: act.target_slot,
            scenarioId: act.scenario_id,
          });
        } finally {
          setControlsLocked(false);
        }
      } else if (act.namespace !== state.namespace) {
        showSpectatorBanner(act);
        startSpectatorPolling();
      }
    } else {
      sessionStorage.removeItem(STORAGE_PENDING_RUN_KEY);
    }

    await Promise.all([refreshTelemetry(), refreshBoxLedger(), refreshZeroSecret()]);
  }

  document.addEventListener("DOMContentLoaded", init);
})();
