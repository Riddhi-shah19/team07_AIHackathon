/* Light-theme TSR & Team Lead Console client script */

let allCases = [];
let selectedCase = null;
let currentFilter = "all";
let currentAnalysis = null;
let currentTab = "ranked";

const $ = (id) => document.getElementById(id);

function showToast(msg, isError = false) {
  const toast = $("toast");
  toast.textContent = msg;
  toast.className = `fixed bottom-5 right-5 z-50 px-4 py-2.5 rounded-lg text-white text-xs font-medium shadow-lg ${
    isError ? "bg-red-600" : "bg-slate-900"
  }`;
  setTimeout(() => toast.classList.add("hidden"), 2800);
}

function statusPill(st) {
  const map = {
    open: "bg-amber-50 text-amber-800 border-amber-200",
    investigating: "bg-blue-50 text-blue-800 border-blue-200",
    escalated: "bg-red-50 text-red-700 border-red-200 font-semibold",
    resolved: "bg-emerald-50 text-emerald-700 border-emerald-200",
  };
  return `<span class="px-2 py-0.5 rounded-full border text-[10px] uppercase tracking-wide ${map[st] || "bg-slate-100 text-slate-700 border-slate-200"}">${escapeHtml(st)}</span>`;
}

async function loadCases() {
  const q = $("case-search").value.trim();
  const params = new URLSearchParams();
  if (currentFilter === "mine") {
    params.set("owner", window.CURRENT_USER_NAME);
  } else if (currentFilter !== "all") {
    params.set("status_filter", currentFilter);
  }
  if (q) params.set("q", q);

  const res = await fetch(`/api/cases?${params.toString()}`);
  if (!res.ok) {
    if (res.status === 401) window.location.href = "/login";
    return;
  }
  const data = await res.json();
  allCases = data.cases;

  // Update Lead KPI strip if present
  if ($("kpi-total")) {
    $("kpi-total").textContent = data.summary.total;
    $("kpi-open").textContent = data.summary.open;
    $("kpi-investigating").textContent = data.summary.investigating;
    $("kpi-escalated").textContent = data.summary.escalated;
    $("kpi-resolved").textContent = data.summary.resolved;
  }

  renderCasesSidebar();
}

function renderCasesSidebar() {
  const box = $("cases-sidebar-list");
  if (!allCases.length) {
    box.innerHTML = `<div class="p-6 text-center text-xs text-slate-500">No cases match this filter.</div>`;
    return;
  }
  box.innerHTML = allCases
    .map((c) => {
      const active = selectedCase && selectedCase.id === c.id;
      return `
      <button type="button" onclick="selectCase('${escapeAttr(c.id)}')"
        class="w-full text-left p-3.5 transition ${active ? "bg-blue-50/80 border-l-4 border-l-blue-600" : "bg-white hover:bg-slate-50"}">
        <div class="flex items-center justify-between gap-1.5">
          <span class="mono text-[11px] font-bold text-blue-700">${escapeHtml(c.id)}</span>
          ${statusPill(c.status)}
        </div>
        <div class="mt-1 text-xs font-semibold text-slate-900 line-clamp-2">${escapeHtml(c.title)}</div>
        <div class="mt-1.5 flex items-center justify-between text-[11px] text-slate-500">
          <span>${escapeHtml(c.customer_name)}</span>
          <span>${escapeHtml(c.severity)}</span>
        </div>
        <div class="mt-0.5 text-[10px] text-slate-400 truncate">Owner: ${escapeHtml(c.assigned_tsr)}</div>
      </button>`;
    })
    .join("");
}

async function selectCase(caseId) {
  const res = await fetch(`/api/cases/${encodeURIComponent(caseId)}`);
  if (!res.ok) return;
  selectedCase = await res.json();
  renderCasesSidebar();
  renderCaseDetail();
  // Automatically run precedent analysis on click for seamless TSR/Lead experience
  await analyzeSelectedCase();
}

function renderCaseDetail() {
  if (!selectedCase) return;
  $("case-empty-detail").classList.add("hidden");
  $("case-detail-panel").classList.remove("hidden");

  $("det-id").textContent = selectedCase.id;
  $("det-status-badge").innerHTML = statusPill(selectedCase.status);
  $("det-severity").textContent = selectedCase.severity;
  $("det-title").textContent = selectedCase.title;
  $("det-customer").textContent = selectedCase.customer_name;
  $("det-email").textContent = selectedCase.customer_email;
  $("det-category").textContent = selectedCase.component;
  $("det-version").textContent = `v${selectedCase.product_version || "2.5"}`;
  $("det-owner").textContent = selectedCase.assigned_tsr;
  $("det-description").textContent = selectedCase.customer_symptom;

  if (selectedCase.escalation_reason) {
    $("det-escalation-box").classList.remove("hidden");
    $("det-escalation-reason").textContent = selectedCase.escalation_reason;
  } else {
    $("det-escalation-box").classList.add("hidden");
  }

  if ($("lead-reassign-owner")) {
    $("lead-reassign-owner").value = selectedCase.assigned_tsr;
  }

  const auditBox = $("det-audit-log");
  const logs = selectedCase.audit_log || [];
  auditBox.innerHTML = logs.length
    ? logs
        .map(
          (l) => `<div class="border-l-2 border-slate-200 pl-2 py-0.5">
            <span class="font-semibold text-slate-800">${escapeHtml(l.action)}</span> by
            <span class="text-slate-700">${escapeHtml(l.actor)}</span>
            <div class="text-slate-500">${escapeHtml(l.details)}</div>
          </div>`
        )
        .join("")
    : `<div class="text-slate-400">Initial queue assignment.</div>`;
}

async function analyzeSelectedCase() {
  if (!selectedCase) return;
  const btn = $("btn-analyze-case");
  btn.disabled = true;
  btn.textContent = "Analyzing...";

  try {
    const res = await fetch(`/api/cases/${encodeURIComponent(selectedCase.id)}/analyze`, {
      method: "POST",
    });
    if (!res.ok) throw new Error(await res.text());
    const data = await res.json();
    renderAnalysis(data);
  } catch (err) {
    showToast("Analysis error: " + err.message, true);
  } finally {
    btn.disabled = false;
    btn.textContent = "Analyze Case";
  }
}

async function reRunAnalysis() {
  if (!currentAnalysis) return;
  const splitList = (v) => v.split(",").map((s) => s.trim()).filter(Boolean);
  const edited = {
    ...currentAnalysis.signals,
    component: $("sig-component").value,
    product_version: $("sig-version").value.trim() || null,
    error_signatures: splitList($("sig-errors").value),
    technical_hypotheses: splitList($("sig-hypotheses").value),
  };
  const res = await fetch("/api/retriage", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ticket: currentAnalysis.ticket, signals: edited }),
  });
  if (res.ok) {
    renderAnalysis(await res.json());
    showToast("Re-analyzed case with refined signals.");
  }
}

function renderAnalysis(data) {
  currentAnalysis = data;
  $("analysis-empty").classList.add("hidden");
  $("analysis-workspace").classList.remove("hidden");

  $("latency-badge").textContent = `${data.triage_latency_ms} ms`;

  // Total Similar Counts
  const sc = data.similar_counts;
  $("sim-resolved").textContent = sc.resolved_cases;
  $("sim-playbooks").textContent = sc.playbooks;
  $("sim-bugs").textContent = sc.bugs;
  $("sim-open").textContent = sc.open_cases;

  // Stage 1 Signals
  const sig = data.signals;
  $("sig-component").value = sig.component || "general";
  $("sig-version").value = sig.product_version || "";
  $("sig-errors").value = (sig.error_signatures || []).join(", ");
  $("sig-hypotheses").value = (sig.technical_hypotheses || []).join(", ");

  // Alerts
  const alertBox = $("alert-container");
  alertBox.innerHTML = "";
  if (data.emerging_incident_alert) {
    const a = data.emerging_incident_alert;
    alertBox.innerHTML += `
      <div class="rounded-xl border border-amber-200 bg-amber-50 p-3 text-xs space-y-1">
        <div class="font-semibold text-amber-900">${escapeHtml(a.title)}</div>
        <p class="text-amber-800">${escapeHtml(a.summary)}</p>
        <p class="text-[11px] text-amber-700">Peer Owners: ${escapeHtml(a.investigating_tsrs.join(", "))}</p>
      </div>`;
  }
  if (data.novel_issue_alert) {
    const n = data.novel_issue_alert;
    alertBox.innerHTML += `
      <div class="rounded-xl border border-blue-200 bg-blue-50 p-3 text-xs space-y-1">
        <div class="font-semibold text-blue-900">${escapeHtml(n.title)}</div>
        <p class="text-blue-800">${escapeHtml(n.reason)}</p>
        <p class="text-[11px] font-medium text-blue-700">${escapeHtml(n.recommended_action)}</p>
      </div>`;
  }

  $("cnt-resolved").textContent = data.results_by_source.resolved_cases.length;
  $("cnt-playbooks").textContent = data.results_by_source.playbooks.length;
  $("cnt-bugs").textContent = data.results_by_source.bugs.length;
  $("cnt-open").textContent = data.results_by_source.open_cases.length;

  $("draft-note").textContent = data.draft_internal_note;
  renderTabCards(currentTab);
}

function renderTabCards(tab) {
  currentTab = tab;
  document.querySelectorAll(".tab-btn").forEach((b) => {
    const active = b.dataset.tab === tab;
    b.className = `tab-btn px-2.5 py-1 rounded-md text-xs font-medium transition ${
      active ? "bg-blue-600 text-white" : "bg-slate-100 text-slate-700 hover:bg-slate-200"
    }`;
  });

  if (!currentAnalysis) return;
  const container = $("cards-container");

  if (tab === "ranked") {
    // Render strictly in order: 1. Resolved Cases -> 2. Playbooks -> 3. Bugs -> 4. Open Cases
    const sections = [
      { key: "resolved_cases", title: "1. Resolved Closed Cases (Existing Solutions)", count: currentAnalysis.similar_counts.resolved_cases },
      { key: "playbooks", title: "2. Troubleshooting Playbooks & Policies", count: currentAnalysis.similar_counts.playbooks },
      { key: "bugs", title: "3. Known Engineering Bugs", count: currentAnalysis.similar_counts.bugs },
      { key: "open_cases", title: "4. Open Peer Cases", count: currentAnalysis.similar_counts.open_cases },
    ];
    let html = "";
    sections.forEach((sec) => {
      const items = currentAnalysis.results_by_source[sec.key] || [];
      if (!items.length) return;
      html += `
        <div class="space-y-2">
          <div class="flex items-center justify-between pt-1">
            <h3 class="text-xs font-bold uppercase tracking-wider text-slate-600">${sec.title}</h3>
            <span class="text-[11px] text-slate-500">${sec.count} similar</span>
          </div>
          ${items.slice(0, 2).map(renderCardHtml).join("")}
        </div>`;
    });
    container.innerHTML = html || `<div class="p-6 text-center text-xs text-slate-500">No matching precedents found.</div>`;
    return;
  }

  const list = currentAnalysis.results_by_source[tab] || [];
  container.innerHTML = list.length
    ? list.map(renderCardHtml).join("")
    : `<div class="p-6 text-center text-xs text-slate-500 border border-slate-200 rounded-xl">No records in this category.</div>`;
}

function sourceBadge(st) {
  const map = {
    past_case: ["RESOLVED CASE", "bg-emerald-50 text-emerald-700 border-emerald-200"],
    playbook: ["PLAYBOOK", "bg-blue-50 text-blue-700 border-blue-200"],
    bug: ["KNOWN BUG", "bg-red-50 text-red-700 border-red-200"],
    active_case: ["OPEN CASE", "bg-amber-50 text-amber-800 border-amber-200"],
  };
  const [label, cls] = map[st] || [st, "bg-slate-100 text-slate-700 border-slate-200"];
  return `<span class="px-2 py-0.5 rounded border text-[10px] font-semibold ${cls}">${label}</span>`;
}

function versionPill(status, note) {
  const map = {
    exact_match: ["Exact Version", "bg-emerald-50 text-emerald-700 border-emerald-200"],
    compatible: ["Compatible", "bg-emerald-50 text-emerald-700 border-emerald-200"],
    verify_version: ["Verify Version", "bg-slate-100 text-slate-700 border-slate-200"],
    minor_drift: ["Minor Drift", "bg-amber-50 text-amber-800 border-amber-200"],
    version_mismatch: ["Version Mismatch", "bg-red-50 text-red-700 border-red-200"],
  };
  const [lbl, cls] = map[status] || [status, "bg-slate-100 text-slate-700 border-slate-200"];
  return `<span title="${escapeHtml(note)}" class="px-2 py-0.5 rounded border text-[10px] font-medium ${cls}">${lbl}</span>`;
}

function qualityPill(q) {
  const map = {
    confirmed_fix: ["Confirmed Fix", "bg-emerald-50 text-emerald-700 border-emerald-200"],
    official_playbook: ["Verified Policy/Playbook", "bg-blue-50 text-blue-700 border-blue-200"],
    known_bug: ["Engineering Bug", "bg-red-50 text-red-700 border-red-200"],
    active_peer: ["Live Peer Case", "bg-amber-50 text-amber-800 border-amber-200"],
    unverified_workaround: ["Unverified Workaround", "bg-amber-50 text-amber-800 border-amber-300"],
    no_response_dead_end: ["Closed: No Response", "bg-slate-100 text-slate-500 border-slate-200"],
  };
  const [lbl, cls] = map[q] || [q, "bg-slate-100 text-slate-700 border-slate-200"];
  return `<span class="px-2 py-0.5 rounded border text-[10px] ${cls}">${lbl}</span>`;
}

function renderCardHtml(card) {
  const pct = Math.round(card.score_breakdown.final_score * 100);
  const sb = card.score_breakdown;
  const cmds = card.commands.length
    ? `<div class="space-y-1">
        <div class="text-[11px] font-semibold text-slate-600">Verification Commands</div>
        ${card.commands
          .map(
            (c) => `<div class="flex items-center justify-between gap-2 bg-slate-50 border border-slate-200 rounded px-2 py-1">
              <code class="text-[11px] text-slate-800 mono break-all">${escapeHtml(c)}</code>
              <button type="button" onclick="copyText('${escapeAttr(c)}')" class="text-[10px] text-blue-600 hover:underline shrink-0">Copy</button>
            </div>`
          )
          .join("")}
      </div>`
    : "";

  const linkBtn =
    card.source_type === "active_case"
      ? `<button type="button" onclick="linkDuplicate('${escapeAttr(card.id)}')"
           class="px-2 py-1 rounded bg-amber-50 hover:bg-amber-100 border border-amber-200 text-amber-800 text-[11px]">
           Link Duplicate
         </button>`
      : "";

  return `
  <article class="bg-white border border-slate-200 rounded-xl p-3.5 shadow-xs space-y-2.5">
    <div class="flex items-start justify-between gap-2">
      <div>
        <div class="flex flex-wrap items-center gap-1.5">
          ${sourceBadge(card.source_type)}
          <span class="mono text-xs font-bold text-slate-900">${escapeHtml(card.id)}</span>
          <span class="text-[11px] text-slate-500">&bull; ${escapeHtml(card.version_info)}</span>
        </div>
        <h4 class="mt-1 text-xs font-semibold text-slate-900">${escapeHtml(card.title)}</h4>
      </div>
      <div class="text-right shrink-0">
        <div class="text-sm font-bold text-blue-700">${pct}%</div>
        <div class="text-[10px] text-slate-500">Relevance</div>
      </div>
    </div>

    <div class="flex flex-wrap gap-1">
      ${versionPill(card.version_status, card.version_note)}
      ${qualityPill(card.resolution_quality)}
      <span class="px-2 py-0.5 rounded bg-slate-100 text-slate-600 text-[10px]">Status: ${escapeHtml(card.status)}</span>
      ${
        sb.feedback_boost > 0
          ? `<span class="px-2 py-0.5 rounded bg-emerald-50 border border-emerald-200 text-emerald-700 text-[10px] font-medium">Boosted by Feedback (+${Math.round(sb.feedback_boost * 100)}%)</span>`
          : sb.feedback_boost < 0
          ? `<span class="px-2 py-0.5 rounded bg-red-50 border border-red-200 text-red-700 text-[10px] font-medium">Downweighted (${Math.round(sb.feedback_boost * 100)}%)</span>`
          : ""
      }
    </div>

    <div class="text-xs text-slate-700 bg-blue-50/50 border border-blue-100 rounded-lg p-2">
      <strong class="text-blue-800">Why matched:</strong> ${escapeHtml(card.why_matched)}
    </div>

    ${
      card.key_differences.length
        ? `<div class="text-[11px] text-amber-900 bg-amber-50/70 border border-amber-200 rounded-lg p-2">
            <strong>Watch-outs:</strong> ${card.key_differences.map(escapeHtml).join(" | ")}
          </div>`
        : ""
    }

    <ol class="list-decimal list-inside text-xs text-slate-700 space-y-0.5">
      ${card.action_steps.map((s) => `<li>${escapeHtml(s)}</li>`).join("")}
    </ol>

    ${cmds}

    <details class="text-[11px] text-slate-600 bg-slate-50 border border-slate-200 rounded-lg p-2">
      <summary class="cursor-pointer font-medium text-slate-700">Citations &amp; Score Breakdown</summary>
      <div class="mt-1.5 space-y-1.5">
        <div class="mono text-[10px] text-slate-600">
          Sem: ${sb.semantic_score} | Lex: ${sb.lexical_score} | Comp: ${sb.component_score} | Ver×: ${sb.version_multiplier} | Qual×: ${sb.quality_multiplier} | FB: ${sb.feedback_boost >= 0 ? "+" : ""}${sb.feedback_boost}
        </div>
        ${card.citations
          .map(
            (cit) => `<div class="border-l-2 border-blue-400 pl-2">
              <strong>[${escapeHtml(cit.source_id)} &sect; ${escapeHtml(cit.section)}]</strong> "${escapeHtml(cit.snippet)}"
            </div>`
          )
          .join("")}
      </div>
    </details>

    <div class="flex flex-wrap items-center justify-between gap-2 pt-1.5 border-t border-slate-100">
      <div class="flex flex-wrap gap-1.5">
        <button type="button" onclick="sendFeedback('${escapeAttr(card.id)}', '${card.source_type}', 'helpful_confirmed')"
          class="px-2 py-1 rounded bg-emerald-50 hover:bg-emerald-100 border border-emerald-200 text-emerald-700 text-[11px] font-medium">
          Helpful (${card.metadata.helpful_count || 0})
        </button>
        <button type="button" onclick="sendFeedback('${escapeAttr(card.id)}', '${card.source_type}', 'not_relevant')"
          class="px-2 py-1 rounded bg-red-50/70 hover:bg-red-100 border border-red-200 text-red-700 text-[11px] font-medium">
          Not Relevant (${card.metadata.not_relevant_count || 0})
        </button>
        ${linkBtn}
      </div>
      <span class="text-[10px] text-slate-500">
        Feedback impact: ${sb.feedback_boost >= 0 ? "+" : ""}${Math.round(sb.feedback_boost * 100)}%
      </span>
    </div>
  </article>`;
}

async function updateStatus(newStatus) {
  if (!selectedCase) return;
  const res = await fetch(`/api/cases/${encodeURIComponent(selectedCase.id)}/status`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ status: newStatus }),
  });
  if (res.ok) {
    const data = await res.json();
    selectedCase = data.case;
    renderCaseDetail();
    await loadCases();
    showToast(`Case ${selectedCase.id} marked as ${newStatus}.`);
  }
}

async function submitEscalation() {
  if (!selectedCase) return;
  const reason = $("in-escalate-reason").value.trim();
  if (reason.length < 3) {
    showToast("Please enter an escalation reason.", true);
    return;
  }
  const res = await fetch(`/api/cases/${encodeURIComponent(selectedCase.id)}/escalate`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ reason }),
  });
  if (res.ok) {
    const data = await res.json();
    selectedCase = data.case;
    $("escalate-form").classList.add("hidden");
    $("in-escalate-reason").value = "";
    renderCaseDetail();
    await loadCases();
    showToast(`Case ${selectedCase.id} escalated to Team Lead.`);
  }
}

async function reassignOwner() {
  if (!selectedCase) return;
  const newOwner = $("lead-reassign-owner").value;
  const notes = $("lead-reassign-notes").value.trim();
  const res = await fetch(`/api/lead/cases/${encodeURIComponent(selectedCase.id)}/reassign`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ new_owner: newOwner, notes }),
  });
  if (res.ok) {
    const data = await res.json();
    selectedCase = data.case;
    $("lead-reassign-notes").value = "";
    renderCaseDetail();
    await loadCases();
    showToast(`Reassigned ${selectedCase.id} to ${newOwner}.`);
  } else {
    showToast("Reassignment failed.", true);
  }
}

async function sendFeedback(precedentId, sourceType, verdict) {
  if (!selectedCase) return;
  const comp = currentAnalysis?.signals?.component || selectedCase.component || "";
  const res = await fetch("/api/feedback", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      ticket_id: selectedCase.id,
      precedent_id: precedentId,
      source_type: sourceType,
      verdict,
      component: comp,
    }),
  });
  if (res.ok) {
    showToast(
      verdict === "helpful_confirmed"
        ? `Marked ${precedentId} Helpful — boosting relevance for upcoming ${comp} cases.`
        : `Marked ${precedentId} Not Relevant — downweighting for upcoming ${comp} cases.`
    );
    await analyzeSelectedCase();
  }
}

async function linkDuplicate(activeCaseId) {
  if (!selectedCase) return;
  const res = await fetch("/api/link-duplicate", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ticket_id: selectedCase.id, active_case_id: activeCaseId }),
  });
  if (res.ok) showToast(`Linked ${selectedCase.id} as duplicate of ${activeCaseId}.`);
}

async function flagGap() {
  if (!selectedCase || !currentAnalysis) return;
  const res = await fetch("/api/flag-gap", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      ticket_id: selectedCase.id,
      component: currentAnalysis.signals.component,
      product_version: currentAnalysis.signals.product_version,
      symptom_summary: selectedCase.title,
    }),
  });
  if (res.ok) showToast("Flagged Knowledge Gap for Engineering & Ops.");
}

async function openEvalModal() {
  $("eval-modal").classList.remove("hidden");
  $("eval-body").innerHTML = "Running Gemini Enterprise Trap Coverage Matrix...";
  const res = await fetch("/api/eval");
  const data = await res.json();
  $("eval-body").innerHTML = `
    <div class="p-3 bg-slate-50 border border-slate-200 rounded-lg mb-3">
      <strong>Pass Rate: ${data.pass_rate}% (${data.passed_scenarios}/${data.total_scenarios})</strong>
      <span class="ml-2 text-slate-500">Provider: ${escapeHtml(data.provider)}</span>
    </div>
    <table class="w-full text-left border-collapse">
      <thead><tr class="border-b border-slate-200 text-slate-500">
        <th class="py-2 pr-2">ID</th><th class="py-2 pr-2">Scenario</th><th class="py-2 pr-2">Mode</th><th class="py-2 pr-2">Matched</th><th class="py-2">Status</th>
      </tr></thead>
      <tbody class="divide-y divide-slate-100">
        ${data.scenarios
          .map(
            (s) => `<tr>
              <td class="py-2 pr-2 mono font-semibold text-blue-700">${s.eval_id}</td>
              <td class="py-2 pr-2"><div class="font-medium text-slate-900">${escapeHtml(s.name)}</div><div class="text-[11px] text-slate-500">${escapeHtml(s.trap_category)}</div></td>
              <td class="py-2 pr-2 mono">${s.actual_mode}</td>
              <td class="py-2 pr-2 mono text-[11px]">${s.matched_ids.join(", ")}</td>
              <td class="py-2"><span class="px-2 py-0.5 rounded text-[11px] font-semibold ${s.passed ? "bg-emerald-50 text-emerald-700 border border-emerald-200" : "bg-red-50 text-red-700"}">${s.passed ? "PASS" : "FAIL"}</span></td>
            </tr>`
          )
          .join("")}
      </tbody>
    </table>`;
}

async function openOpsModal() {
  $("ops-modal").classList.remove("hidden");
  const res = await fetch("/api/ops-state");
  const data = await res.json();
  $("ops-body").innerHTML = `
    <div class="space-y-3">
      <div><h4 class="font-semibold mb-1">Duplicate Links (${data.duplicate_links.length})</h4>
        <pre class="bg-slate-50 border border-slate-200 rounded p-2 mono overflow-x-auto">${escapeHtml(JSON.stringify(data.duplicate_links, null, 2))}</pre></div>
      <div><h4 class="font-semibold mb-1">Knowledge Gaps (${data.knowledge_gaps.length})</h4>
        <pre class="bg-slate-50 border border-slate-200 rounded p-2 mono overflow-x-auto">${escapeHtml(JSON.stringify(data.knowledge_gaps, null, 2))}</pre></div>
      <div><h4 class="font-semibold mb-1">Precedent Feedback (${data.feedback.length})</h4>
        <pre class="bg-slate-50 border border-slate-200 rounded p-2 mono overflow-x-auto">${escapeHtml(JSON.stringify(data.feedback, null, 2))}</pre></div>
    </div>`;
}

async function openReportModal() {
  $("report-modal").classList.remove("hidden");
  $("report-body").innerHTML = "Loading Team Lead Operations Report...";
  const res = await fetch("/api/lead/report");
  const r = await res.json();

  const catRows = Object.entries(r.by_category)
    .map(
      ([cat, v]) => `<tr>
        <td class="py-1.5 font-medium text-slate-900">${escapeHtml(cat)}</td>
        <td class="py-1.5">${v.total}</td>
        <td class="py-1.5 text-amber-700">${v.open_or_active}</td>
        <td class="py-1.5 text-red-700 font-semibold">${v.escalated}</td>
        <td class="py-1.5 text-emerald-700">${v.resolved}</td>
      </tr>`
    )
    .join("");

  const tsrRows = Object.entries(r.by_tsr)
    .map(
      ([tsr, v]) => `<tr>
        <td class="py-1.5 font-medium text-slate-900">${escapeHtml(tsr)}</td>
        <td class="py-1.5">${v.total}</td>
        <td class="py-1.5">${v.open}</td>
        <td class="py-1.5">${v.investigating}</td>
        <td class="py-1.5 text-red-700 font-semibold">${v.escalated}</td>
        <td class="py-1.5 text-emerald-700">${v.resolved}</td>
      </tr>`
    )
    .join("");

  $("report-body").innerHTML = `
    <div class="space-y-5">
      <div class="grid grid-cols-2 sm:grid-cols-4 gap-3">
        <div class="bg-slate-50 border border-slate-200 rounded-lg p-3"><div class="text-slate-500">Live Queue Total</div><div class="text-xl font-bold text-slate-900">${r.counts.live_cases_total}</div></div>
        <div class="bg-red-50 border border-red-200 rounded-lg p-3"><div class="text-red-700">Escalated Cases</div><div class="text-xl font-bold text-red-700">${r.counts.escalated}</div></div>
        <div class="bg-emerald-50 border border-emerald-200 rounded-lg p-3"><div class="text-emerald-700">KB Resolved Cases</div><div class="text-xl font-bold text-emerald-700">${r.counts.kb_resolved_cases + r.counts.resolved_live}</div></div>
        <div class="bg-blue-50 border border-blue-200 rounded-lg p-3"><div class="text-blue-700">KB Playbooks / Bugs</div><div class="text-xl font-bold text-blue-700">${r.counts.kb_playbooks} / ${r.counts.kb_bugs}</div></div>
      </div>

      <div>
        <h4 class="font-semibold text-slate-900 mb-2">Cases by Gemini Enterprise Category</h4>
        <table class="w-full text-left border-collapse border border-slate-200 rounded-lg">
          <thead><tr class="bg-slate-50 border-b border-slate-200 text-slate-600">
            <th class="p-2">Category</th><th class="p-2">Total</th><th class="p-2">Active/Open</th><th class="p-2">Escalated</th><th class="p-2">Resolved</th>
          </tr></thead>
          <tbody class="divide-y divide-slate-100 [&>tr>td]:px-2">${catRows}</tbody>
        </table>
      </div>

      <div>
        <h4 class="font-semibold text-slate-900 mb-2">TSR Workload Distribution</h4>
        <table class="w-full text-left border-collapse border border-slate-200 rounded-lg">
          <thead><tr class="bg-slate-50 border-b border-slate-200 text-slate-600">
            <th class="p-2">Owner</th><th class="p-2">Total</th><th class="p-2">Open</th><th class="p-2">Investigating</th><th class="p-2">Escalated</th><th class="p-2">Resolved</th>
          </tr></thead>
          <tbody class="divide-y divide-slate-100 [&>tr>td]:px-2">${tsrRows}</tbody>
        </table>
      </div>

      <div>
        <h4 class="font-semibold text-slate-900 mb-1">Active Escalations (${r.escalated_cases.length})</h4>
        <ul class="space-y-1">
          ${r.escalated_cases.map((e) => `<li class="p-2 rounded bg-red-50 border border-red-200"><strong class="mono">${escapeHtml(e.id)}</strong> (${escapeHtml(e.assigned_tsr)}): ${escapeHtml(e.title)} &mdash; <em>${escapeHtml(e.escalation_reason)}</em></li>`).join("") || "<li class='text-slate-500'>No active escalations.</li>"}
        </ul>
      </div>
    </div>`;
}

function copyText(text) {
  navigator.clipboard.writeText(text);
  showToast("Copied to clipboard.");
}

function escapeHtml(str) {
  return String(str ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
}

function escapeAttr(str) {
  return String(str ?? "").replace(/'/g, "\\'").replace(/"/g, "&quot;");
}

document.addEventListener("DOMContentLoaded", async () => {
  document.querySelectorAll(".filter-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      currentFilter = btn.dataset.filter;
      document.querySelectorAll(".filter-btn").forEach((b) => {
        b.className = `filter-btn px-2 py-1 rounded text-[11px] font-medium ${
          b.dataset.filter === currentFilter ? "bg-blue-600 text-white" : "bg-slate-100 text-slate-700 hover:bg-slate-200"
        }`;
      });
      loadCases();
    });
  });

  $("case-search").addEventListener("input", loadCases);
  $("btn-refresh-cases").addEventListener("click", loadCases);
  $("btn-analyze-case").addEventListener("click", analyzeSelectedCase);
  $("btn-retriage").addEventListener("click", reRunAnalysis);
  $("btn-mark-investigating").addEventListener("click", () => updateStatus("investigating"));
  $("btn-mark-resolved").addEventListener("click", () => updateStatus("resolved"));
  if ($("btn-toggle-escalate")) {
    $("btn-toggle-escalate").addEventListener("click", () => $("escalate-form").classList.toggle("hidden"));
  }
  if ($("btn-submit-escalate")) {
    $("btn-submit-escalate").addEventListener("click", submitEscalation);
  }
  if ($("btn-lead-reassign")) {
    $("btn-lead-reassign").addEventListener("click", reassignOwner);
  }

  document.querySelectorAll(".tab-btn").forEach((b) => {
    b.addEventListener("click", () => renderTabCards(b.dataset.tab));
  });

  $("btn-flag-gap").addEventListener("click", flagGap);
  $("btn-copy-note").addEventListener("click", () => copyText($("draft-note").textContent));
  $("btn-open-eval").addEventListener("click", openEvalModal);
  $("btn-close-eval").addEventListener("click", () => $("eval-modal").classList.add("hidden"));
  $("btn-open-ops").addEventListener("click", openOpsModal);
  $("btn-close-ops").addEventListener("click", () => $("ops-modal").classList.add("hidden"));

  if ($("btn-open-report")) {
    $("btn-open-report").addEventListener("click", openReportModal);
    $("btn-close-report").addEventListener("click", () => $("report-modal").classList.add("hidden"));
  }

  await loadCases();
  if (allCases.length > 0) {
    await selectCase(allCases[0].id);
  }
});
