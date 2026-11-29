"use strict";
/* ToolMesh dashboard - dependency-free vanilla JS */

const $ = (s, el = document) => el.querySelector(s);
const esc = (x) => String(x ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const VERDICT = { passed: "All checks passed", passed_with_warnings: "Passed with warnings", issues: "Failures found", failed: "Could not complete testing" };
const FAILURE_CATEGORY = {
  command_not_found: "Command not found",
  process_crashed: "Process crashed",
  timeout: "Timeout",
  handshake_failed: "Handshake failed",
  invalid_json_rpc: "Invalid JSON-RPC",
  auth_error: "Authentication error",
  connection_refused: "Connection refused",
  connection_error: "Connection error",
  configuration_error: "Configuration error",
  protocol_error: "Protocol error",
  tool_error: "Tool error",
  server_error: "Server error",
};
const MODES = [
  ["none", "Discovery only", "Connect, handshake and inspect tools. No tool is called."],
  ["read_only", "Read-only tools", "Call only tools the server marks readOnlyHint=true."],
  ["non_destructive", "Non-destructive tools", "Call every tool except those marked destructiveHint=true."],
  ["all", "All tools", "Run every eligible tool; unsafe tools still require explicit opt-in."],
];
const TRANSPORTS = { stdio: "stdio", http: "Streamable HTTP", sse: "Legacy SSE" };
const state = { servers: [], runs: [], meta: null, poll: null, editing: null, importPreview: [] };

async function api(path, opts = {}) {
  const res = await fetch(path, { headers: { "Content-Type": "application/json" }, ...opts });
  const data = res.headers.get("content-type")?.includes("json") ? await res.json() : await res.text();
  if (!res.ok) throw new Error((data && data.error) || `HTTP ${res.status}`);
  return data;
}
function toast(msg) {
  const t = document.createElement("div"); t.className = "toast"; t.textContent = msg; t.setAttribute("role", "status");
  document.body.appendChild(t); setTimeout(() => t.remove(), 3200);
}
const fmtDate = (iso) => iso ? new Date(iso).toLocaleString() : "";
const targetOf = (s) => s.transport !== "stdio" ? s.url : [s.command, ...(s.args || [])].join(" ");
const latestTestLabel = (run) => !run ? "Not tested"
  : run.status === "queued" || run.status === "running" ? "Test in progress"
  : run.status === "error" ? "Latest test ended with an internal error"
  : `Latest test: ${VERDICT[run.summary?.verdict] || run.summary?.verdict || "completed"}`;

/* ------------------------------------------------------------------ sidebar */
async function loadServers() {
  [state.servers, state.runs] = await Promise.all([api("/api/servers"), api("/api/runs")]);
  renderSidebar();
}
function renderSidebar() {
  const cur = location.hash.match(/server\/([\w]+)/)?.[1] || state.currentServer;
  const view = location.hash.match(/^#\/(servers|runs|reports|settings|help)/)?.[1]
    || (location.hash.startsWith("#/server/") ? "servers" : location.hash.startsWith("#/run/") ? "runs" : "")
    || (location.hash === "#/" || !location.hash ? "/" : "");
  document.querySelectorAll("#main-nav [data-view]").forEach((link) => {
    link.classList.toggle("active", link.dataset.view === (view === "/" ? "/" : `/${view}`));
  });
  $("#server-list").innerHTML = state.servers.map((s) => {
    const lr = s.last_run; const v = lr ? (lr.status === "done" ? lr.summary?.verdict : lr.status === "error" ? "failed" : "running") : "";
    return `<a class="srv ${s.id === cur ? "active" : ""}" href="#/server/${s.id}">
      <span class="dot ${esc(v)}" title="${esc(VERDICT[v] || v || "Not tested yet")}"></span>
      <span><div class="nm">${esc(s.name)}${s.sample ? " · Sample" : ""}</div><div class="sub">${esc(TRANSPORTS[s.transport] || s.transport)} · ${s.run_count} run${s.run_count === 1 ? "" : "s"}</div></span>
      <span class="sc">${lr?.summary ? lr.summary.score : ""}</span></a>`;
  }).join("") || `<p class="note">No servers yet.</p>`;
  if (state.meta) $("#side-foot").innerHTML = `ToolMesh ${esc(state.meta.version)} · MCP SDK ${esc(state.meta.mcp_sdk)}<br>Data: <span class="mono" style="font-size:11px;word-break:break-all">${esc(state.meta.data_dir)}</span>`;
}

/* ------------------------------------------------------------------ router */
async function route() {
  clearInterval(state.poll);
  const h = location.hash;
  let m;
  try {
    if ((m = h.match(/^#\/server\/(\w+)(?:\/(history))?/))) await viewServer(m[1], m[2] || "latest");
    else if ((m = h.match(/^#\/run\/(\w+)/))) await viewRun(m[1]);
    else if (h === "#/servers") viewServers();
    else if (h === "#/runs") viewRunList(false);
    else if (h === "#/reports") viewRunList(true);
    else if (h === "#/settings") viewSettings();
    else if (h === "#/help") viewHelp();
    else viewHome();
  } catch (e) {
    $("#main").innerHTML = `<div class="empty"><h1>Something went wrong</h1><p>${esc(e.message)}</p><a class="btn" href="#/">Back to start</a></div>`;
  }
  renderSidebar();
}

function viewHome() {
  state.currentServer = null;
  const completed = state.runs.filter((run) => run.status === "done").length;
  const running = state.runs.filter((run) => run.status === "queued" || run.status === "running").length;
  const latest = state.runs.slice(0, 5);
  $("#main").innerHTML = `<div class="head"><div style="flex:1"><h1>Dashboard</h1><p class="note">Manage your MCP servers and review actual test runs.</p></div>
    <button class="btn primary" id="e-add">Add server</button></div>
    ${state.servers.length ? `<div class="metric-grid">
      <div class="panel metric"><span class="note">Servers</span><strong>${state.servers.length}</strong></div>
      <div class="panel metric"><span class="note">Completed runs in latest 100</span><strong>${completed}</strong></div>
      <div class="panel metric"><span class="note">In progress</span><strong>${running}</strong></div>
    </div>
    <section class="panel flush"><div class="ph"><h2>Your servers</h2><a class="spacer" href="#/servers">Manage servers</a></div>
      ${state.servers.slice(0, 5).map((s) => `<a class="dashboard-server" href="#/server/${s.id}">
        <span><b>${esc(s.name)}</b>${s.sample ? ' <span class="tag">Sample</span>' : ""}<small>${esc(TRANSPORTS[s.transport] || s.transport)} · ${s.run_count} runs</small></span>
        <span>${s.last_run?.summary ? `${s.last_run.summary.score}/100 · ${esc(VERDICT[s.last_run.summary.verdict] || s.last_run.summary.verdict)}` : "Not tested yet"}</span>
      </a>`).join("")}</section>
    <section class="panel flush"><div class="ph"><h2>Recent test runs</h2><a class="spacer" href="#/runs">View all</a></div>
      ${recentRuns(latest)}</section>` :
      `<section class="panel empty-state"><h2>Connect a server to get started</h2>
        <p>Add a local stdio process, Streamable HTTP endpoint, or legacy SSE endpoint. Test the connection before saving your profile.</p>
        <div class="row"><button class="btn primary" id="e-add-empty">Add your first server</button>
        ${state.meta?.demo_server ? `<button class="btn" id="e-demo">Add optional sample server</button>` : ""}</div>
        <p class="note">Sample servers are opt-in and clearly marked. Your server profiles and test history stay on this computer.</p></section>`}`;
  $("#e-add").onclick = () => openServerDialog();
  $("#e-add-empty") && ($("#e-add-empty").onclick = () => openServerDialog());
  $("#e-demo") && ($("#e-demo").onclick = addDemo);
  $("#main").querySelectorAll("[data-run]").forEach((row) => {
    row.onclick = () => { location.hash = `#/run/${row.dataset.run}`; };
  });
}

function recentRuns(runs) {
  if (!runs.length) return `<p class="empty-inline">No test runs yet. Open a server and choose Run tests.</p>`;
  return `<div class="tablewrap"><table><thead><tr><th>Server</th><th>Started</th><th>Status</th><th class="num">Score</th></tr></thead><tbody>
    ${runs.map((run) => {
      const server = state.servers.find((item) => item.id === run.server_id);
      return `<tr class="click" data-run="${run.id}"><td>${esc(server?.name || "Server removed")}</td>
        <td>${esc(fmtDate(run.started_at))}</td><td>${esc(run.status === "done" ? VERDICT[run.summary?.verdict] || run.summary?.verdict : run.status)}</td>
        <td class="num">${run.summary?.score ?? "—"}</td></tr>`;
    }).join("")}</tbody></table></div>`;
}

function viewServers() {
    state.currentServer = null;
    $("#main").innerHTML = `<div class="head"><div style="flex:1"><h1>Servers</h1><p class="note">Your configured MCP endpoints. Sample servers are marked.</p></div>
      <div class="row"><button class="btn" id="e-import">Import configs</button><button class="btn primary" id="e-add">Add server</button></div></div>
      ${state.servers.length ? `<label class="field search">Search servers<input id="server-search" type="search" placeholder="Filter by name or transport"></label>
        <div class="server-grid" id="server-grid"></div>` :
        `<section class="panel empty-state"><h2>No servers configured</h2><p>Add an MCP server connection to begin testing.</p>
          <div class="row"><button class="btn primary" id="e-add-empty">Add your first server</button><button class="btn" id="e-import-empty">Import configs</button></div>
          ${state.meta?.demo_server ? `<button class="btn" id="e-demo">Add optional sample server</button>` : ""}</section>`}`;
    $("#e-add").onclick = () => openServerDialog();
    $("#e-import").onclick = viewImportConfigs;
    $("#e-add-empty") && ($("#e-add-empty").onclick = () => openServerDialog());
    $("#e-import-empty") && ($("#e-import-empty").onclick = viewImportConfigs);
    $("#e-demo") && ($("#e-demo").onclick = addDemo);
    const search = $("#server-search");
    if (search) {
      const render = () => {
        const query = search.value.trim().toLowerCase();
        const filtered = state.servers.filter((s) => `${s.name} ${s.transport}`.toLowerCase().includes(query));
        $("#server-grid").innerHTML = filtered.map((s) => `<a class="server-card" href="#/server/${s.id}">
          <span class="dot ${esc(s.last_run?.summary?.verdict || (s.last_run?.status === "running" ? "running" : ""))}"></span>
          <span><b>${esc(s.name)}</b>${s.sample ? ' <span class="tag">Sample</span>' : ""}
            <small>${esc(TRANSPORTS[s.transport] || s.transport)} · ${s.run_count} runs</small></span>
          <span class="server-result">${s.last_run?.summary ? `${s.last_run.summary.score}/100` : s.last_run?.status || "Not tested"}</span>
        </a>`).join("") || `<p class="empty-inline">No matching servers.</p>`;
      };
      search.addEventListener("input", render);
      render();
    }
}

function viewImportConfigs() {
  state.currentServer = null;
  state.importPreview = [];
  $("#main").innerHTML = `<div class="head"><div style="flex:1"><h1>Import MCP server configs</h1>
    <p class="note">Find local Claude Desktop, Cursor, and VS Code configs, or upload a JSON config. Nothing is saved until you review and confirm.</p></div>
    <a class="btn" href="#/servers">Back to servers</a></div>
    <section class="panel">
      <div class="row"><button class="btn primary" id="import-detect">Find local config files</button>
        <span class="note">Only standard config locations are checked; no files are uploaded to an external service.</span></div>
      <label class="field" style="max-width:420px;margin-top:16px">Client format for manual upload
        <select id="import-client"><option value="auto">Auto-detect</option><option value="claude">Claude Desktop</option>
          <option value="cursor">Cursor</option><option value="vscode">VS Code</option></select></label>
      <label class="field" style="max-width:420px">Upload a JSON config file
        <input id="import-file" type="file" accept=".json,application/json"></label>
      <p class="note">Maximum file size: 2 MB. Secret values are hidden in the preview and are stored locally only after import.</p>
      <p id="import-status" class="form-error" role="status"></p>
    </section>
    <div id="import-preview"></div>`;
  $("#import-detect").onclick = async () => {
    const button = $("#import-detect");
    const status = $("#import-status");
    button.disabled = true;
    status.textContent = "Checking standard local config paths…";
    try {
      const response = await api("/api/import-configs/detect");
      renderImportPreview(response.files || []);
      status.textContent = response.files?.length ? "" : "No supported config files found in standard locations.";
    } catch (error) {
      status.textContent = error.message;
    } finally {
      button.disabled = false;
    }
  };
  $("#import-file").onchange = async (event) => {
    const file = event.target.files?.[0];
    if (!file) return;
    const status = $("#import-status");
    if (file.size > 2 * 1024 * 1024) {
      status.textContent = "Config file exceeds the 2 MB limit.";
      return;
    }
    status.textContent = "Reading config for preview…";
    try {
      const document = JSON.parse((await file.text()).replace(/^\uFEFF/, ""));
      const response = await api("/api/import-configs/preview", {
        method: "POST",
        body: JSON.stringify({ client: $("#import-client").value, document, source: file.name }),
      });
      renderImportPreview([response]);
      status.textContent = "";
    } catch (error) {
      status.textContent = error.message;
    }
  };
}

function renderImportPreview(files) {
  state.importPreview = files.flatMap((file) => (file.servers || []).map((server) => ({
    source: file.source || "Uploaded file",
    client: file.client || "unknown",
    server,
  })));
  const issues = files.flatMap((file) => (file.issues || []).map((issue) =>
    `<li><b>${esc(file.source || file.client || "Config")}</b> · ${esc(issue.name)}: ${esc(issue.message)}</li>`
  ));
  const entries = state.importPreview.map((entry, index) => {
    const server = entry.server;
    const envCount = Object.keys(server.env || {}).length;
    const headerCount = Object.keys(server.headers || {}).length;
    return `<label class="import-entry"><input type="checkbox" data-import-entry="${index}" checked>
      <span><b>${esc(server.name)}</b><small>${esc(entry.client)} · ${esc(TRANSPORTS[server.transport] || server.transport)}
      · ${envCount} environment variable${envCount === 1 ? "" : "s"} · ${headerCount} custom header${headerCount === 1 ? "" : "s"}; values hidden</small>
      <small>Source: ${esc(entry.source)}</small></span></label>`;
  }).join("");
  $("#import-preview").innerHTML = `${issues.length ? `<section class="panel import-issues"><h2>Skipped entries</h2><ul>${issues.join("")}</ul></section>` : ""}
    ${entries ? `<section class="panel"><div class="ph"><h2>Preview (${state.importPreview.length})</h2>
      <button class="btn primary" id="import-save">Import selected</button></div>
      <div class="import-entries">${entries}</div></section>` : (issues.length ? "" : `<section class="panel"><p class="note">No server entries found in the selected config.</p></section>`)}`;
  const saveButton = $("#import-save");
  if (saveButton) saveButton.onclick = saveImportedConfigs;
}

async function saveImportedConfigs() {
  const selected = [...$("#import-preview").querySelectorAll("[data-import-entry]:checked")]
    .map((checkbox) => state.importPreview[Number(checkbox.dataset.importEntry)]?.server)
    .filter(Boolean);
  const status = $("#import-status");
  if (!selected.length) {
    status.textContent = "Select at least one server to import.";
    return;
  }
  const button = $("#import-save");
  button.disabled = true;
  status.textContent = "Importing selected server profiles…";
  try {
    const response = await api("/api/import-configs/import", {
      method: "POST",
      body: JSON.stringify({ servers: selected }),
    });
    await loadServers();
    state.importPreview = [];
    $("#import-preview").innerHTML = `<section class="panel"><p class="note">${response.servers.length} server profile${response.servers.length === 1 ? "" : "s"} imported. Open Servers to review or edit them.</p></section>`;
    status.textContent = "";
  } catch (error) {
    status.textContent = error.message;
  } finally {
    const currentButton = $("#import-save");
    if (currentButton) currentButton.disabled = false;
  }
}

function viewRunList(reportsOnly) {
    state.currentServer = null;
    const runs = reportsOnly ? state.runs.filter((run) => run.status === "done") : state.runs;
    const title = reportsOnly ? "Reports" : "Test Runs";
    const reportFilters = reportsOnly ? `<div class="report-filters">
        <label class="field">Server<select id="report-server"><option value="">All servers</option>
          ${state.servers.map((server) => `<option value="${esc(server.id)}">${esc(server.name)}</option>`).join("")}</select></label>
        <label class="field">Verdict<select id="report-status"><option value="">All verdicts</option>
          <option value="passed">All checks passed</option><option value="passed_with_warnings">Passed with warnings</option>
          <option value="issues">Failures found</option><option value="failed">Could not complete testing</option></select></label>
        <label class="field">From date<input id="report-from" type="date"></label>
        <label class="field">To date<input id="report-to" type="date"></label>
      </div>` : "";
    $("#main").innerHTML = `<div class="head"><div style="flex:1"><h1>${title}</h1><p class="note">${reportsOnly ? "Completed reports from the latest 100 runs. Filter by server, verdict, or date." : "Latest 100 stored test runs; results are actual executions."}</p></div></div>
      ${runs.length ? `${reportFilters}<label class="field search">Search ${reportsOnly ? "reports" : "runs"}<input id="run-search" type="search" placeholder="Filter by server or status"></label>
        <section class="panel flush"><div class="tablewrap"><table><thead><tr><th>Server</th><th>Started</th><th>Status</th><th class="num">Score</th><th class="num">Passed</th><th class="num">Failed</th><th class="num">Warnings</th>${reportsOnly ? "<th>Downloads</th>" : ""}</tr></thead><tbody id="run-rows"></tbody></table></div></section>` :
        `<section class="panel empty-state"><h2>${reportsOnly ? "No reports yet" : "No test runs yet"}</h2><p>${reportsOnly ? "Completed test runs will appear here with HTML and JSON downloads." : "Run tests from a configured server to build your history."}</p>
          <a class="btn" href="#/servers">View servers</a></section>`}`;
    const search = $("#run-search");
    if (!search) return;
    const render = () => {
      const query = search.value.trim().toLowerCase();
      const selectedServer = reportsOnly ? $("#report-server").value : "";
      const selectedVerdict = reportsOnly ? $("#report-status").value : "";
      const fromDate = reportsOnly ? $("#report-from").value : "";
      const toDate = reportsOnly ? $("#report-to").value : "";
      const filtered = runs.filter((run) => {
        const server = state.servers.find((item) => item.id === run.server_id);
        const verdict = run.status === "done" ? run.summary?.verdict || "" : run.status;
        const runDate = String(run.started_at || "").slice(0, 10);
        return (!selectedServer || run.server_id === selectedServer)
          && (!selectedVerdict || verdict === selectedVerdict)
          && (!fromDate || runDate >= fromDate)
          && (!toDate || runDate <= toDate)
          && `${server?.name || ""} ${run.status} ${VERDICT[verdict] || verdict}`.toLowerCase().includes(query);
      });
      $("#run-rows").innerHTML = filtered.map((run) => {
        const server = state.servers.find((item) => item.id === run.server_id);
        const summary = run.summary || {};
        return `<tr class="click" data-run="${run.id}"><td>${esc(server?.name || "Server removed")}</td><td>${esc(fmtDate(run.started_at))}</td>
          <td>${esc(run.status === "done" ? VERDICT[summary.verdict] || summary.verdict : run.status)}</td><td class="num">${summary.score ?? "—"}</td>
          <td class="num">${summary.passed ?? "—"}</td><td class="num">${summary.failed ?? "—"}</td><td class="num">${summary.warnings ?? "—"}</td>
          ${reportsOnly ? `<td><a href="/api/runs/${run.id}/report.html" download>HTML</a> · <a href="/api/runs/${run.id}/report.json" download>JSON</a></td>` : ""}</tr>`;
      }).join("") || `<tr><td colspan="${reportsOnly ? 8 : 7}" class="empty-inline">No matching runs.</td></tr>`;
      $("#run-rows").querySelectorAll("[data-run]").forEach((row) => {
        row.onclick = (event) => {
          if (event.target.closest("a")) return;
          location.hash = `#/run/${row.dataset.run}`;
        };
      });
    };
    search.addEventListener("input", render);
    if (reportsOnly) {
      ["#report-server", "#report-status", "#report-from", "#report-to"].forEach((selector) => {
        $(selector).addEventListener("change", render);
      });
    }
    render();
}

function viewSettings() {
    state.currentServer = null;
    const meta = state.meta || {};
    $("#main").innerHTML = `<div class="head"><div><h1>Settings</h1><p class="note">Local application and runtime information.</p></div></div>
      <section class="panel"><h2>Application</h2><dl class="details-list">
        <dt>ToolMesh version</dt><dd>${esc(meta.version || "Unavailable")}</dd>
        <dt>MCP Python SDK</dt><dd>${esc(meta.mcp_sdk || "Unavailable")}</dd>
        <dt>Python runtime</dt><dd>${esc(meta.python || "Unavailable")}</dd>
        <dt>Platform</dt><dd>${esc(meta.platform || "Unavailable")}</dd>
        <dt>Local data directory</dt><dd class="mono">${esc(meta.data_dir || "Unavailable")}</dd>
        <dt>Dashboard binding</dt><dd>Loopback only (127.0.0.1)</dd>
      </dl></section>
      <section class="panel"><h2>Supported connection transports</h2><p>Local stdio processes, Streamable HTTP, and legacy HTTP+SSE are supported. OAuth flows must be completed externally; supply a bearer token or API key.</p>
        <p class="note">Credentials are stored in the local SQLite database. They are masked in ordinary API responses and reports, but are not encrypted at rest. Do not expose this application or its data directory to other users.</p></section>`;
}

function viewHelp() {
    state.currentServer = null;
    $("#main").innerHTML = `<div class="head"><div><h1>Documentation / Help</h1><p class="note">Practical setup and safety guidance for local MCP testing.</p></div></div>
      <section class="panel"><h2>Connect a server</h2><ol>
        <li>Select <b>Add server</b> and choose stdio, Streamable HTTP, or legacy SSE.</li>
        <li>Use <b>Servers → Import configs</b> to preview local Claude Desktop, Cursor, or VS Code server entries before importing.</li>
        <li>For stdio, provide the executable, one argument per line, optional working directory, and only the environment variables the server needs.</li>
        <li>For HTTP or legacy SSE, provide the MCP endpoint URL, optional authentication, and any required headers. Prefer HTTPS for remote hosts.</li>
        <li>Save the profile, open it from the server list, and start with <b>Discovery only</b> if you do not want any tools called.</li>
      </ol><a class="btn primary" href="#/servers">View servers</a></section>
      <section class="panel"><h2>Execution safety</h2><p>Tool execution is opt-in. Read-only mode calls only tools annotated as read-only. Safe mode also skips tools with destructive-looking names or destructive annotations. Unsafe tools require All tools mode, safe mode turned off, and a separate acknowledgement. Annotations are supplied by the server and are not a security guarantee.</p>
        <p><b>ToolMesh does not sandbox server processes.</b> A stdio server runs with your user permissions. Only connect trusted servers or use a separate VM for untrusted code.</p>
        <p>HTTP and SSE profiles can contact any address reachable from this computer; ToolMesh does not enforce an outbound network allowlist. Verify the endpoint before connecting.</p></section>
      <section class="panel"><h2>Coverage and limitations</h2><p>ToolMesh tests using its reference client and supported MCP Python SDK. It does not certify third-party clients such as Claude Desktop, Cursor, or VS Code.</p>
        <p>Supported transports: stdio, Streamable HTTP, and legacy SSE. Interactive OAuth flows, stateless 2026-07-28 behavior, sampling, and elicitation round-trips are not covered.</p>
        <p>Missing, malformed, and unexpected-argument probes and repeated execution are off by default. They require All tools mode, an exact tool-name allowlist, the normal execution consent, and a separate acknowledgement because they can trigger side effects. Run them only against isolated test servers.</p>
        <p>Scores use applicable checks only; skipped checks are excluded from the denominator. The run summary reports coverage separately and suggests flags that can enable optional checks.</p></section>`;
}
async function addDemo() {
  const s = await api("/api/servers/demo", { method: "POST" });
  await loadServers(); location.hash = `#/server/${s.id}`;
}

/* ------------------------------------------------------------------ server view */
async function viewServer(id, tab) {
  state.currentServer = id;
  const [s, runs] = await Promise.all([api(`/api/servers/${id}`), api(`/api/servers/${id}/runs`)]);
  const latest = runs[0];
  $("#main").innerHTML = `
    <div class="head">
      <div style="min-width:0;flex:1">
        <h1>${esc(s.name)} <span class="tag">${esc(TRANSPORTS[s.transport] || s.transport)}</span>${s.sample ? ' <span class="tag">Optional sample</span>' : ""}</h1>
        <div class="target mono">${esc(targetOf(s))}</div>
        <div class="note">${esc(latestTestLabel(latest))}</div>
      </div>
      <div class="row"><a class="btn" href="/api/servers/${id}/badge.svg" download>Badge SVG</a><button class="btn" id="b-edit">Edit</button><button class="btn danger" id="b-del">Delete</button></div>
    </div>
    ${runPanel(s)}
    <div class="tabs"><a href="#/server/${id}" class="${tab === "latest" ? "on" : ""}">Latest run</a><a href="#/server/${id}/history" class="${tab === "history" ? "on" : ""}">History (${runs.length})</a></div>
    <div id="tabbody"></div>`;
  $("#b-edit").onclick = () => openServerDialog(s);
  $("#b-del").onclick = async () => {
    if (!confirm(`Delete "${s.name}" and all ${runs.length} test runs?`)) return;
    await api(`/api/servers/${id}`, { method: "DELETE" }); await loadServers(); location.hash = "#/";
  };
  wireRunPanel(s);
  if (tab === "history") renderHistory(runs, $("#tabbody"));
  else if (latest) await renderRunInto(latest.id, $("#tabbody"));
  else $("#tabbody").innerHTML = `<div class="panel"><p class="note" style="margin:0">No runs yet. Choose what to test above and select Run tests.</p></div>`;
}

function runPanel(s) {
  let saved = {};
  try { saved = JSON.parse(localStorageGet(`tm.opts.${s.id}`) || "{}") || {}; } catch { saved = {}; }
  if (typeof saved !== "object" || Array.isArray(saved)) saved = {};
  if ("tool_args" in saved || "tool_args_text" in saved) {
    delete saved.tool_args;
    delete saved.tool_args_text;
    localStorageSet(`tm.opts.${s.id}`, JSON.stringify(saved));
  }
  const mode = saved.execute_mode || "read_only";
  const toolSelection = Array.isArray(saved.tool_selection)
    ? saved.tool_selection.filter((name) => typeof name === "string").join("\n")
    : "";
  const advanced = saved.negative_tests === true || saved.repeat_tests === true;
  const safeMode = saved.safe_mode !== false;
  return `<section class="panel" aria-labelledby="rt">
    <div class="runbox">
      <div>
        <h2 id="rt">Run tests</h2>
        <div class="modes" role="radiogroup" aria-label="Tool execution">
          ${MODES.map(([v, t, d]) => `<label class="mode"><input type="radio" name="mode" value="${v}" ${v === mode ? "checked" : ""}><div><b>${t}</b><span>${d}</span></div></label>`).join("")}
        </div>
      </div>
      <div>
        <label class="field">Custom tool arguments <small>JSON, optional. Unlisted tools get arguments generated from their schema.</small>
          <textarea id="tool-args" rows="4" placeholder='{"lookup_customer": {"customer_id": "cus_123"}}'>${esc(saved.tool_args_text || "")}</textarea></label>
        <div class="probe-options">
          <strong>Tool safety</strong>
          <label class="check-line"><input type="checkbox" id="safe-mode" ${safeMode ? "checked" : ""}> Safe mode · skip destructive-looking tool names and destructive annotations</label>
          <label class="consent" id="unsafe-tool-consent-box" ${safeMode || mode !== "all" ? "hidden" : ""}><input type="checkbox" id="unsafe-tool-consent" ${saved.unsafe_tool_consent === true ? "checked" : ""}>
            <span>I accept that unsafe tools may delete, send, or change data. I am testing against an isolated server.</span></label>
          <p class="note">Unsafe tools run only with All tools mode, safe mode off, and this separate acknowledgement. ToolMesh does not sandbox server processes.</p>
        </div>
        <div class="probe-options">
          <strong>Advanced probes · off by default</strong>
          <label class="check-line"><input type="checkbox" id="negative-tests" ${saved.negative_tests === true ? "checked" : ""}> Test missing, malformed, and schema-forbidden arguments</label>
          <label class="check-line"><input type="checkbox" id="repeat-tests" ${saved.repeat_tests === true ? "checked" : ""}> Repeat selected tool calls once and compare response shape</label>
          <div id="probe-options" ${advanced ? "" : "hidden"}>
            <label class="field">Exact tool names to probe <small>one name per line; required when either advanced probe is enabled</small>
              <textarea id="probe-tools" rows="3" placeholder="lookup_customer">${esc(toolSelection)}</textarea></label>
            <label class="consent" id="unsafe-probe-box"><input type="checkbox" id="unsafe-probe-consent" ${saved.unsafe_probe_consent === true ? "checked" : ""}>
              <span>I accept that malformed calls or repeats can cause side effects or modify external data. I will use an isolated test server and only the named tools.</span></label>
          </div>
          <p class="note">These probes require All tools mode and a separate acknowledgement. Tool annotations do not guarantee safety.</p>
        </div>
        <div class="row">
          <label class="field" style="flex:1">Call timeout (s)<input type="number" id="call-timeout" min="1" max="300" value="${saved.call_timeout || s.call_timeout || 15}"></label>
          <label class="field" style="flex:1">Handshake timeout (s)<input type="number" id="init-timeout" min="1" max="300" value="${saved.init_timeout || s.connect_timeout || 10}"></label>
        </div>
        <label class="check-line"><input type="checkbox" id="vm" ${saved.version_matrix === false ? "" : "checked"}> Test every protocol revision (opens one extra connection per revision)</label>
      </div>
    </div>
    <label class="consent" id="consent-box"><input type="checkbox" id="consent"><span>I understand selected tools will <b>really run</b> on this computer with my user permissions, against whatever systems the server is configured for. ToolMesh does not sandbox the server process.</span></label>
    <div class="row end" style="margin-top:14px"><span class="note" id="run-msg"></span><button class="btn primary" id="b-run">Run tests</button></div>
  </section>`;
}
function localStorageGet(k) { try { return localStorage.getItem(k); } catch { return null; } }
function localStorageSet(k, v) { try { localStorage.setItem(k, v); } catch { /* ignore */ } }

function wireRunPanel(s) {
  const sync = () => {
    const mode = document.querySelector("input[name=mode]:checked").value;
    if (mode !== "all") $("#safe-mode").checked = true;
    if ($("#safe-mode").checked || mode !== "all") $("#unsafe-tool-consent").checked = false;
    $("#consent-box").hidden = mode === "none";
    $("#unsafe-tool-consent-box").hidden = $("#safe-mode").checked || mode !== "all";
    $("#probe-options").hidden = !$("#negative-tests").checked && !$("#repeat-tests").checked;
  };
  document.querySelectorAll("input[name=mode]").forEach((r) => (r.onchange = sync)); sync();
  $("#safe-mode").onchange = sync;
  $("#negative-tests").onchange = sync;
  $("#repeat-tests").onchange = sync;
  $("#b-run").onclick = async () => {
    const mode = document.querySelector("input[name=mode]:checked").value;
    const safeMode = $("#safe-mode").checked;
    const unsafeToolConsent = $("#unsafe-tool-consent").checked;
    const txt = $("#tool-args").value.trim();
    let toolArgs = {};
    if (txt) { try { toolArgs = JSON.parse(txt); } catch (e) { $("#run-msg").textContent = `Custom tool arguments are not valid JSON: ${e.message}`; return; } }
    if (mode !== "none" && !$("#consent").checked) { $("#run-msg").textContent = "Confirm the tool execution notice, or choose Discovery only."; $("#consent").focus(); return; }
    if (!safeMode && mode !== "all") { $("#run-msg").textContent = "Safe mode can only be disabled in All tools mode."; return; }
    if (!safeMode && !unsafeToolConsent) { $("#run-msg").textContent = "Confirm the unsafe tool notice, or turn safe mode back on."; $("#unsafe-tool-consent").focus(); return; }
    const negativeTests = $("#negative-tests").checked;
    const repeatTests = $("#repeat-tests").checked;
    const selectedTools = (negativeTests || repeatTests)
      ? $("#probe-tools").value.split(/\r?\n/).map((name) => name.trim()).filter(Boolean)
      : [];
    if ((negativeTests || repeatTests) && mode !== "all") {
      $("#run-msg").textContent = "Advanced probes require All tools mode. Use only a test server.";
      return;
    }
    if ((negativeTests || repeatTests) && !selectedTools.length) {
      $("#run-msg").textContent = "Enter the exact tool names to probe, one per line.";
      $("#probe-tools").focus();
      return;
    }
    if ((negativeTests || repeatTests) && !$("#unsafe-probe-consent").checked) {
      $("#run-msg").textContent = "Confirm the advanced probe safety notice, or turn the probes off.";
      $("#unsafe-probe-consent").focus();
      return;
    }
    if (new Set(selectedTools).size !== selectedTools.length) {
      $("#run-msg").textContent = "Tool names must be unique.";
      $("#probe-tools").focus();
      return;
    }
    const body = { execute_mode: mode, consent: mode !== "none", tool_args: toolArgs,
      tool_selection: selectedTools.length ? selectedTools : null,
      negative_tests: negativeTests, repeat_tests: repeatTests,
      unsafe_probe_consent: $("#unsafe-probe-consent").checked,
      safe_mode: safeMode,
      unsafe_tool_consent: unsafeToolConsent,
      version_matrix: $("#vm").checked,
      call_timeout: +$("#call-timeout").value || s.call_timeout || 15,
      connect_timeout: s.connect_timeout || 10,
      init_timeout: +$("#init-timeout").value || s.connect_timeout || 10 };
    localStorageSet(`tm.opts.${s.id}`, JSON.stringify({
      execute_mode: mode, tool_selection: selectedTools, negative_tests: negativeTests,
      repeat_tests: repeatTests, unsafe_probe_consent: body.unsafe_probe_consent,
      safe_mode: safeMode, unsafe_tool_consent: unsafeToolConsent,
      version_matrix: body.version_matrix, call_timeout: body.call_timeout,
      connect_timeout: body.connect_timeout, init_timeout: body.init_timeout,
    }));
    $("#b-run").disabled = true; $("#run-msg").textContent = "Starting…";
    try {
      const r = await api(`/api/servers/${s.id}/runs`, { method: "POST", body: JSON.stringify(body) });
      await loadServers();
      if (location.hash !== `#/server/${s.id}`) location.hash = `#/server/${s.id}`; else await route();
    } catch (e) { $("#run-msg").textContent = e.message; $("#b-run").disabled = false; }
  };
}

function renderHistory(runs, el) {
  if (!runs.length) { el.innerHTML = `<div class="panel"><p class="note" style="margin:0">No runs yet.</p></div>`; return; }
  el.innerHTML = `<section class="panel flush"><div class="ph"><h2>Run history</h2><span class="spacer"></span>
      <button class="btn" id="b-cmp" disabled>Compare selected</button></div>
    <div class="tablewrap"><table><thead><tr><th style="width:36px"><span class="sr">Select</span></th><th>Started</th><th>Result</th><th class="num">Score</th><th class="num">Passed</th><th class="num">Failed</th><th class="num">Warnings</th><th>Tool execution</th></tr></thead><tbody>
    ${runs.map((r) => { const s = r.summary || {}; const v = r.status === "done" ? s.verdict : r.status === "error" ? "failed" : "running";
      return `<tr class="click" data-id="${r.id}"><td><input type="checkbox" class="pick" value="${r.id}" aria-label="Select run"></td>
      <td>${esc(fmtDate(r.started_at))}</td><td><span class="dot ${esc(v)}" style="display:inline-block;margin-right:6px"></span>${esc(r.status === "done" ? VERDICT[v] : r.status === "error" ? "Internal error" : "Running")}</td>
      <td class="num"><b>${s.score ?? ""}</b></td><td class="num">${s.passed ?? ""}</td><td class="num">${s.failed ?? ""}</td><td class="num">${s.warnings ?? ""}</td>
      <td>${esc(MODES.find((m) => m[0] === r.options?.execute_mode)?.[1] || "")}</td></tr>`; }).join("")}
    </tbody></table></div></section><div id="cmp-out"></div>`;
  el.querySelectorAll("tr.click").forEach((tr) => tr.addEventListener("click", (ev) => { if (ev.target.classList.contains("pick")) return; location.hash = `#/run/${tr.dataset.id}`; }));
  const picks = () => [...el.querySelectorAll(".pick:checked")].map((x) => x.value);
  el.querySelectorAll(".pick").forEach((p) => (p.onchange = () => ($("#b-cmp").disabled = picks().length !== 2)));
  $("#b-cmp").onclick = async () => {
    const [newer, older] = picks(); // table is newest first
    try {
      const c = await api(`/api/compare?base=${older}&head=${newer}`);
      $("#cmp-out").innerHTML = comparisonPanel(c, "Comparison of selected runs");
    } catch (e) { toast(e.message); }
  };
}

/* ------------------------------------------------------------------ run view */
async function viewRun(id) {
  const run = await api(`/api/runs/${id}`);
  state.currentServer = run.server_id;
  const s = state.servers.find((x) => x.id === run.server_id);
  $("#main").innerHTML = `<div class="head"><div style="flex:1"><h1>${esc(s?.name || "Run")}</h1><div class="target">Run ${esc(id)} · ${esc(fmtDate(run.started_at))}</div></div>
    <a class="btn" href="#/server/${run.server_id}/history">All runs</a></div><div id="tabbody"></div>`;
  await renderRunInto(id, $("#tabbody"), run);
}

async function renderRunInto(id, el, run) {
  run = run || await api(`/api/runs/${id}`);
  if (run.status === "queued" || run.status === "running") {
    el.innerHTML = `<section class="panel"><div class="row"><span class="dot running"></span><h2 style="margin:0">Testing in progress</h2></div>
      <pre class="log" id="live-log" aria-live="polite">${esc(run.log || "Starting…")}</pre></section>`;
    clearInterval(state.poll);
    state.poll = setInterval(async () => {
      const r = await api(`/api/runs/${id}`).catch(() => null);
      if (!r) return;
      const log = $("#live-log"); if (log) { log.textContent = r.log || ""; log.scrollTop = log.scrollHeight; }
      if (r.status !== "queued" && r.status !== "running") { clearInterval(state.poll); await loadServers(); route(); }
    }, 700);
    return;
  }
  if (run.status === "error") {
    el.innerHTML = `<section class="panel"><h2>The test run stopped with an internal error</h2><pre class="log">${esc(run.log)}</pre></section>`;
    return;
  }
  const r = run.result, s = r.summary;
  const checks = r.checks.map((c, i) => ({ ...c, anchor: `c${i}` }));
  const fails = checks.filter((c) => c.status === "fail"), warns = checks.filter((c) => c.status === "warn");
  const si = r.server_info || {};
  const coverageKnown = typeof s.coverage_percent === "number";
  el.innerHTML = `
    <section class="panel">
      <div class="score">
        <div class="big">${s.score}<small>/100</small></div>
        <div><div class="verdict ${esc(s.verdict)}">${esc(VERDICT[s.verdict])}</div>
          <div class="counts"><span><b>${s.passed}</b> passed</span><span><b>${s.failed}</b> failed</span><span><b>${s.warnings}</b> warnings</span><span><b>${s.skipped}</b> skipped</span><span>${(r.duration_ms / 1000).toFixed(1)} s</span></div>
          ${coverageKnown ? `<div class="note"><b>Coverage:</b> ${esc(s.coverage_percent)}% of checks ran (${esc(s.checks_run)}/${esc(s.checks_total)}).</div>` : `<div class="note">Coverage was not recorded for this run.</div>`}
          ${s.coverage_hint ? `<div class="note">Coverage hint: ${esc(s.coverage_hint)}</div>` : ""}
          <div class="note">Score: ${esc(s.score_formula)}${coverageKnown ? ". Skipped checks are excluded from the denominator." : ""}</div>
          ${scoreBreakdown(s.score_breakdown)}
          ${s.verdict === "failed" ? `<div class="note">The MCP session could not be completed. Use the categorized failure and fix hint below, then run the test again.</div>` : ""}
          <div class="counts">${si.name ? `<span>${esc(si.name)} ${esc(si.version || "")}</span>` : ""}${r.protocol_version ? `<span>Protocol ${esc(r.protocol_version)}</span>` : ""}<span>${r.tools.length} tools</span>${r.startup_time_ms != null ? `<span>Startup ${esc(r.startup_time_ms)} ms</span>` : ""}${r.latency_summary?.count ? `<span>Tool latency p50 ${esc(r.latency_summary.p50_ms)} ms · p95 ${esc(r.latency_summary.p95_ms)} ms</span>` : ""}</div>
        </div>
        <div class="row"><a class="btn primary" href="/api/runs/${run.id}/report.html" download>Download report</a><a class="btn" href="/api/runs/${run.id}/report.json" download>JSON</a></div>
      </div>
      <div class="strip" aria-label="Every check in run order">${checks.map((c) => `<a class="${c.status}" href="#${c.anchor}" title="${esc(c.status.toUpperCase() + " · " + c.name + (c.target ? " · " + c.target : ""))}" data-jump="${c.anchor}"></a>`).join("")}</div>
      <p class="statement">${esc(r.compatibility_statement)}</p>
    </section>
    ${fails.length || warns.length ? `<section class="panel flush"><div class="ph"><h2>Findings</h2><span class="note">${fails.length} failures, ${warns.length} warnings</span></div>
      ${[...fails, ...warns].map(findingRow).join("")}</section>` : ""}
    ${run.comparison ? comparisonPanel(run.comparison, "Changes since previous run") : ""}
    ${toolsPanel(r)}
    ${resourcesPanel(r)}
    ${promptsPanel(r)}
    ${r.version_matrix?.length ? matrixPanel(r.version_matrix) : ""}
    ${checksPanel(checks)}
    <section class="panel"><h2>Server stderr</h2><p class="note" style="margin:0">Last 8 KB written by the server process. Secrets you configured are redacted.</p><pre class="log">${esc(r.stderr_tail || "(nothing captured)")}</pre></section>`;
  el.querySelectorAll("[data-jump]").forEach((a) => a.addEventListener("click", (ev) => {
    ev.preventDefault(); const t = document.getElementById(a.dataset.jump); if (!t) return;
    const d = t.closest("details"); if (d) d.open = true;
    t.scrollIntoView({ block: "center" }); t.classList.add("flash"); history.replaceState(null, "", location.hash);
  }));
  el.querySelectorAll("tr[data-tool]").forEach((tr) => tr.addEventListener("click", () => {
    const x = tr.nextElementSibling; x.hidden = !x.hidden; tr.setAttribute("aria-expanded", String(!x.hidden));
  }));
}

function findingRow(c) {
  return `<div class="finding ${c.status}" id="f-${c.anchor}"><span class="st ${c.status}">${c.status.toUpperCase()}</span><div>
    <div class="ttl">${esc(c.name)}${c.target ? ` <code>${esc(c.target)}</code>` : ""}<span class="cls">${esc(c.severity || "medium")} · weight ${esc(c.weight ?? 1)}</span>${c.diagnostic_category ? `<span class="cls">${esc(FAILURE_CATEGORY[c.diagnostic_category] || c.diagnostic_category)}</span>` : c.failure_class ? `<span class="cls">${esc(c.failure_class)}</span>` : ""} <small>${esc(c.id)}</small></div>
    <div class="msg">${esc(c.message)}</div>${c.hint ? `<div class="hint"><b>How to fix:</b> ${esc(c.hint)}</div>` : ""}
    <details class="stderr-evidence"><summary>Raw stderr excerpt</summary><pre>${esc(c.stderr_excerpt || "(no stderr output was captured)")}</pre></details></div></div>`;
}

function scoreBreakdown(breakdown) {
  const categories = breakdown?.categories || [];
  if (!categories.length) return "";
  return `<details class="score-breakdown"><summary>Weighted score breakdown</summary><div class="tablewrap"><table>
    <thead><tr><th>Category</th><th>Score</th><th>Earned weight</th><th>Available weight</th></tr></thead><tbody>
      ${categories.map((c) => `<tr><td>${esc(c.category)}</td><td>${c.score == null ? "—" : `${esc(c.score)}%`}</td><td>${esc(c.earned_weight)}</td><td>${esc(c.available_weight)}</td></tr>`).join("")}
    </tbody></table></div></details>`;
}

function toolsPanel(r) {
  if (!r.tools.length) return "";
  const ex = Object.fromEntries((r.tool_executions || []).map((x) => [x.tool, x]));
  return `<section class="panel flush"><div class="ph"><h2>Tools</h2><span class="note">Select a row for arguments, output and server log</span></div><div class="tablewrap"><table>
    <thead><tr><th>Tool</th><th>Parameters</th><th>Hints</th><th>Execution</th><th class="num">Latency</th></tr></thead><tbody>
    ${r.tools.map((t) => { const x = ex[t.name] || {}; const ann = t.annotations || {};
      const hints = Object.entries(ann).filter(([k, v]) => v === true && k.endsWith("Hint")).map(([k]) => k.replace("Hint", "")).join(", ");
      const params = Object.keys(t.inputSchema?.properties || {}); const req = t.inputSchema?.required || [];
      return `<tr class="click" data-tool="${esc(t.name)}" tabindex="0" aria-expanded="false"><td><code>${esc(t.name)}</code><div class="note">${esc((t.description || "").slice(0, 120))}</div></td>
        <td>${params.map((p) => `<code>${esc(p)}${req.includes(p) ? "*" : ""}</code>`).join(" ") || '<span class="note">none</span>'}</td>
        <td>${esc(hints) || '<span class="note">none</span>'}</td>
        <td><span class="st ${esc(x.status || "skip")}">${esc((x.status || "skip").toUpperCase())}</span>${x.skipped_reason ? `<div class="note">${esc(x.skipped_reason)}</div>` : ""}</td>
        <td class="num">${x.latency_ms != null ? x.latency_ms + " ms" : ""}</td></tr>
        <tr hidden><td colspan="5" class="toolx">
          ${x.args !== undefined ? `<h4>Arguments (${esc(x.args_source)})</h4><pre>${esc(JSON.stringify(x.args, null, 2))}</pre>` : ""}
          ${x.arg_warnings?.length ? `<h4>Argument warnings</h4><pre>${esc(x.arg_warnings.join("\n"))}</pre>` : ""}
          ${x.output_preview !== undefined ? `<h4>Output${x.is_error ? " (isError=true)" : ""}</h4><pre>${esc(x.output_preview || "(empty)")}</pre>` : ""}
          ${x.validation_errors?.length ? `<h4>Validation errors</h4><pre>${esc(x.validation_errors.join("\n"))}</pre>` : ""}
          ${x.error ? `<h4>Error</h4><pre>${esc(x.error)}</pre>` : ""}
          ${x.note ? `<p class="note">${esc(x.note)}</p>` : ""}
          ${x.server_log ? `<h4>Server log during this call</h4><pre>${esc(x.server_log)}</pre>` : ""}
          <h4>Input schema</h4><pre>${esc(JSON.stringify(t.inputSchema, null, 2))}</pre>
          ${t.outputSchema ? `<h4>Output schema</h4><pre>${esc(JSON.stringify(t.outputSchema, null, 2))}</pre>` : ""}
        </td></tr>`; }).join("")}
    </tbody></table></div></section>`;
}

function resourcesPanel(r) {
    if (!r.resources?.length) return "";
    return `<section class="panel flush"><div class="ph"><h2>Resources</h2><span class="note">${r.resources.length} discovered</span></div>
      <div class="tablewrap"><table><thead><tr><th>Name</th><th>URI</th><th>MIME type</th><th>Description</th></tr></thead><tbody>
        ${r.resources.map((resource) => `<tr><td>${esc(resource.name || "")}</td><td><code>${esc(resource.uri || "")}</code></td>
          <td>${esc(resource.mimeType || "")}</td><td>${esc(resource.description || "")}</td></tr>`).join("")}
      </tbody></table></div></section>`;
}

function promptsPanel(r) {
    if (!r.prompts?.length) return "";
    return `<section class="panel flush"><div class="ph"><h2>Prompts</h2><span class="note">${r.prompts.length} discovered</span></div>
      <div class="tablewrap"><table><thead><tr><th>Name</th><th>Description</th><th>Arguments</th></tr></thead><tbody>
        ${r.prompts.map((prompt) => `<tr><td><code>${esc(prompt.name || "")}</code></td><td>${esc(prompt.description || "")}</td>
          <td>${(prompt.arguments || []).map((arg) => `<div><code>${esc(arg.name || "")}${arg.required ? "*" : ""}</code>${arg.description ? ` · ${esc(arg.description)}` : ""}</div>`).join("") || '<span class="note">none</span>'}</td></tr>`).join("")}
      </tbody></table></div></section>`;
}

function matrixPanel(rows) {
  return `<section class="panel flush"><div class="ph"><h2>Protocol revisions</h2><span class="note">One fresh connection per revision the client offers</span></div><div class="tablewrap"><table>
    <thead><tr><th>Client offered</th><th>Server answered</th><th>Result</th></tr></thead><tbody>
    ${rows.map((v) => `<tr><td class="mono">${esc(v.offered)}</td><td class="mono">${esc(v.server_version || "")}</td>
      <td><span class="st ${v.status === "accepted" ? "pass" : v.status === "counter-offer" ? "warn" : "fail"}">${esc(v.status === "counter-offer" ? "OTHER" : v.status === "accepted" ? "OK" : "FAIL")}</span> ${esc(v.status === "counter-offer" ? "Server proposed another revision (allowed by the spec)" : v.error || "")}</td></tr>`).join("")}
    </tbody></table></div></section>`;
}

function checksPanel(checks) {
  const groups = {};
  checks.forEach((c) => (groups[c.category] ||= []).push(c));
  return `<section class="panel flush"><div class="ph"><h2>All checks</h2><span class="note">${checks.length} total</span></div>
    ${Object.entries(groups).map(([g, cs]) => { const n = (st) => cs.filter((c) => c.status === st).length;
      const open = cs.some((c) => c.status === "fail");
      return `<details class="grp" ${open ? "open" : ""}><summary>${esc(g)}<span class="mini">${n("pass")} pass${n("fail") ? ` · <span style="color:var(--fail)">${n("fail")} fail</span>` : ""}${n("warn") ? ` · ${n("warn")} warn` : ""}${n("skip") ? ` · ${n("skip")} skip` : ""}</span></summary>
      ${cs.map((c) => `<div class="chk" id="${c.anchor}"><span class="st ${c.status}">${c.status.toUpperCase()}</span><span>${esc(c.name)}${c.target ? ` <code>${esc(c.target)}</code>` : ""}<small class="severity">${esc(c.severity || "medium")} · weight ${esc(c.weight ?? 1)}</small></span><span class="m">${esc(c.message || "")}${c.duration_ms != null ? ` <small>(${c.duration_ms} ms)</small>` : ""}${c.hint && c.status !== "pass" ? `<br><small>${esc(c.hint)}</small>` : ""}${c.evidence != null ? `<details><summary>Evidence</summary><pre>${esc(JSON.stringify(c.evidence, null, 2))}</pre></details>` : ""}</span></div>`).join("")}
      </details>`; }).join("")}
  </section>`;
}

function comparisonPanel(c, title) {
  const d = (c.score_after ?? 0) - (c.score_before ?? 0);
  const rows = (arr, f) => arr.length ? `<ul class="plain">${arr.map(f).join("")}</ul>` : `<p class="note" style="margin:4px 0">None</p>`;
  const checkChanges = [
    ...(c.changed || []).map((x) => `Changed <b>${esc(x.name)}</b> ${x.target ? `<code>${esc(x.target)}</code>` : ""}: ${esc(x.before)} → ${esc(x.after)}`),
    ...(c.new_checks || []).map((x) => `Added <b>${esc(x.name)}</b> ${x.target ? `<code>${esc(x.target)}</code>` : ""}: ${esc(x.after)}`),
    ...(c.removed_checks || []).map((x) => `Removed <b>${esc(x.name)}</b> ${x.target ? `<code>${esc(x.target)}</code>` : ""}: was ${esc(x.before)}`),
  ];
  return `<section class="panel"><div class="row"><h2 style="margin:0">${esc(title)}</h2><span class="spacer"></span>
      ${c.has_regressions ? `<span class="st fail" style="width:auto;padding:2px 8px">REGRESSIONS</span>` : `<span class="st pass" style="width:auto;padding:2px 8px">NO REGRESSIONS</span>`}</div>
    <p class="note">Compared with run from ${esc(fmtDate(c.base_started_at))}. Score ${esc(c.score_before)} → ${esc(c.score_after)}
      <span class="delta ${d > 0 ? "up" : d < 0 ? "down" : ""}">(${d > 0 ? "+" : ""}${d})</span>${c.server_version_before !== c.server_version_after ? ` · server version ${esc(c.server_version_before)} → ${esc(c.server_version_after)}` : ""}${c.protocol_before !== c.protocol_after ? ` · protocol ${esc(c.protocol_before)} → ${esc(c.protocol_after)}` : ""}</p>
    <div class="cmpgrid">
      <div><h3>Regressions (${c.regressions.length})</h3>${rows(c.regressions, (x) => `<li><b>${esc(x.name)}</b> ${x.target ? `<code>${esc(x.target)}</code>` : ""} ${esc(x.before)} → <b style="color:var(--fail)">${esc(x.after)}</b><div class="note">${esc(x.message)}</div></li>`)}</div>
      <div><h3>Fixed (${c.fixes.length})</h3>${rows(c.fixes, (x) => `<li><b>${esc(x.name)}</b> ${x.target ? `<code>${esc(x.target)}</code>` : ""} ${esc(x.before)} → <b style="color:var(--pass)">${esc(x.after)}</b></li>`)}</div>
      <div><h3>Check coverage and status</h3>${rows(checkChanges, (x) => `<li>${x}</li>`)}</div>
      <div><h3>Tool surface</h3>
        ${rows([...c.tools_added.map((t) => `Added <code>${esc(t)}</code>`), ...c.tools_removed.map((t) => `<b style="color:var(--fail)">Removed</b> <code>${esc(t)}</code>`),
          ...(c.tools_changed || []).map((t) => `<code>${esc(t.tool)}</code> ${[
            t.description_changed ? "description changed" : "",
            t.annotations_changed ? "annotations changed" : "",
            t.output_schema_changed ? "output schema changed" : "",
          ].filter(Boolean).join(", ")}`),
          ...c.schema_changed.map((s) => `Schema of <code>${esc(s.tool)}</code> changed${s.breaking ? ' <b style="color:var(--fail)">(breaking)</b>' : ""}${s.params_added.length ? `, added ${esc(s.params_added.join(", "))}` : ""}${s.params_removed.length ? `, removed ${esc(s.params_removed.join(", "))}` : ""}${s.newly_required.length ? `, now required ${esc(s.newly_required.join(", "))}` : ""}${s.changed_parameters?.length ? `, changed ${esc(s.changed_parameters.join(", "))}` : ""}${s.input_root_changed ? ", input constraints changed" : ""}${s.output_schema_changed ? ", output contract changed" : ""}`)], (x) => `<li>${x}</li>`)}
        ${c.latency_changes.length ? `<h3 style="margin-top:10px">Latency</h3>${rows(c.latency_changes, (l) => `<li><code>${esc(l.tool)}</code> ${l.before_ms} → <b style="color:${l.slower ? "var(--fail)" : "var(--pass)"}">${l.after_ms} ms</b></li>`)}` : ""}
      </div>
    </div></section>`;
}

/* ------------------------------------------------------------------ server dialog */
function openServerDialog(s = null) {
  state.editing = s;
  const f = $("#server-form"); f.reset(); $("#form-error").textContent = "";
  $("#test-connection-result").textContent = "";
  $("#dlg-title").textContent = s ? "Edit server" : "Add MCP server";
  $("#dlg-save").textContent = s ? "Save changes" : "Save server";
  if (s) {
    f.name.value = s.name; f.transport.value = s.transport; f.command.value = s.command || "";
    f.args.value = (s.args || []).join("\n"); f.cwd.value = s.cwd || ""; f.url.value = s.url || "";
    f.env.value = Object.entries(s.env || {}).map(([k, v]) => `${k}=${v}`).join("\n");
    f.headers.value = Object.entries(s.headers || {}).map(([k, v]) => `${k}: ${v}`).join("\n");
    f.auth_type.value = s.auth_type || "none";
    f.auth_token.value = s.auth_token || "";
    f.auth_header.value = s.auth_header || "X-API-Key";
    f.connect_timeout.value = s.connect_timeout || 10;
    f.call_timeout.value = s.call_timeout || 15;
  } else if (state.meta?.python) {
    f.command.placeholder = `python  (this machine: ${state.meta.python})`;
  }
  syncTransport(); $("#server-dialog").showModal(); f.name.focus();
}
function syncTransport() {
  const t = $("#server-form").transport.value;
  document.querySelectorAll("[data-for]").forEach((el) => (el.hidden = !el.dataset.for.split(/\s+/).includes(t)));
}
function parseLines(txt, sep) {
  const out = {};
  for (const line of txt.split(/\r?\n/)) {
    if (!line.trim()) continue;
    const i = line.indexOf(sep);
    if (i < 1) throw new Error(`Line "${line.slice(0, 40)}" must look like NAME${sep}value`);
    const key = line.slice(0, i).trim();
    if (!key) throw new Error(`Line "${line.slice(0, 40)}" has an empty name`);
    out[key] = line.slice(i + 1).trim();
  }
  return out;
}
function serverFormPayload() {
  const f = $("#server-form");
  return {
    ...(state.editing ? { server_id: state.editing.id } : {}),
    name: f.name.value, transport: f.transport.value, command: f.command.value,
    args: f.args.value.split(/\r?\n/).map((x) => x.trim()).filter(Boolean), cwd: f.cwd.value, url: f.url.value,
    env: parseLines(f.env.value, "="), headers: parseLines(f.headers.value, ":"),
    auth_type: f.auth_type.value, auth_token: f.auth_token.value, auth_header: f.auth_header.value,
    connect_timeout: +f.connect_timeout.value, call_timeout: +f.call_timeout.value,
  };
}
async function saveServer(ev) {
  ev.preventDefault();
  try {
    const body = serverFormPayload();
    delete body.server_id;
    const s = state.editing
      ? await api(`/api/servers/${state.editing.id}`, { method: "PUT", body: JSON.stringify(body) })
      : await api("/api/servers", { method: "POST", body: JSON.stringify(body) });
    $("#server-dialog").close(); await loadServers();
    toast(state.editing ? "Server saved" : "Server added");
    if (location.hash === `#/server/${s.id}`) route(); else location.hash = `#/server/${s.id}`;
  } catch (e) { $("#form-error").textContent = e.message; }
}
async function testServerConnection() {
  const button = $("#dlg-test-connection");
  const result = $("#test-connection-result");
  button.disabled = true;
  result.textContent = "Connecting without calling tools…";
  try {
    const response = await api("/api/test-connection", {
      method: "POST",
      body: JSON.stringify(serverFormPayload()),
    });
    result.textContent = response.ok
      ? `Connection and MCP handshake succeeded${response.server_info?.name ? `: ${response.server_info.name}` : ""}.`
      : (response.failures || []).map((failure) =>
        `${FAILURE_CATEGORY[failure.diagnostic_category] || "Connection failed"}: ${failure.message}${failure.hint ? ` How to fix: ${failure.hint}` : ""}${failure.stderr_excerpt ? ` Stderr: ${failure.stderr_excerpt}` : ""}`
      ).join(" · ") || "Connection or MCP handshake failed; review the saved test result.";
  } catch (e) {
    result.textContent = e.message;
  } finally {
    button.disabled = false;
  }
}

/* ------------------------------------------------------------------ boot */
document.addEventListener("DOMContentLoaded", async () => {
  $("#btn-add").onclick = () => openServerDialog();
  $("#nav-add").onclick = () => openServerDialog();
  $("#dlg-cancel").onclick = () => $("#server-dialog").close();
  $("#dlg-test-connection").onclick = testServerConnection;
  $("#server-form").addEventListener("submit", saveServer);
  document.querySelectorAll("input[name=transport]").forEach((r) => (r.onchange = syncTransport));
  try { state.meta = await api("/api/meta"); } catch { /* ignore */ }
  await loadServers();
  window.addEventListener("hashchange", route);
  route();
});
