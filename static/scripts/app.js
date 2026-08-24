// ============================================================================
// Artemis — Run panel + Config panel + Status polling
// ============================================================================

const $ = id => document.getElementById(id);

// ── Status polling ────────────────────────────────────────────────────────
let _pollTimer = null;

function setStatus(s) {
    const badge = $("statusBadge");
    if (!badge) return;
    badge.className = `status-badge ${s}`;
    const labels = {
        idle: "Ожидание", running: "Выполняется", succeeded: "Готово",
        failed: "Ошибка", cancelled: "Отменено",
    };
    badge.innerHTML = `<span class="status-dot"></span>${labels[s] || s}`;
}

async function pollStatus() {
    try {
        const r = await fetch("/status");
        const d = await r.json();
        setStatus(d.status);
        const runBtn    = $("runBtn");
        const cancelBtn = $("cancelBtn");
        if (d.status === "running") {
            if (runBtn) runBtn.disabled = true;
            if (cancelBtn) cancelBtn.style.display = "";
            if (!_pollTimer) _pollTimer = setInterval(pollStatus, 2000);
        } else {
            if (runBtn) runBtn.disabled = false;
            if (cancelBtn) cancelBtn.style.display = "none";
            if (_pollTimer) { clearInterval(_pollTimer); _pollTimer = null; }
        }
        renderResults(d);
        await pollSteps();
    } catch (_) {}
}

async function cancelAgent() {
    const cancelBtn = $("cancelBtn");
    if (cancelBtn) cancelBtn.disabled = true;
    try {
        const r = await fetch("/run", { method: "DELETE" });
        if (r.ok) {
            showMsg("runMsg", "", "Останавливается после текущего шага…");
        } else {
            const d = await r.json().catch(() => ({}));
            showMsg("runMsg", "danger", d.detail || `Ошибка ${r.status}`);
        }
    } catch (e) {
        showMsg("runMsg", "danger", "Ошибка запроса: " + e.message);
    } finally {
        if (cancelBtn) cancelBtn.disabled = false;
    }
}

// ── Results card ──────────────────────────────────────────────────────────
function renderResults(d) {
    const section = $("resultsSection");
    if (!section) return;

    const terminal = d.status === "succeeded" || d.status === "failed";
    if (!terminal || !d.summary) {
        section.style.setProperty("display", "none", "important");
        return;
    }
    section.style.removeProperty("display");

    const badge    = $("resultsBadge");
    const summary  = $("resultsSummary");
    const filesDiv = $("resultsFiles");
    const noFiles  = $("resultsNoFiles");
    const fileList = $("resultsFileList");
    const card     = $("resultsCard");

    // Status colour
    if (badge) {
        badge.className = `status-badge ${d.status}`;
        badge.innerHTML = `<span class="status-dot"></span>${d.status === "succeeded" ? "Успешно" : "Ошибка"}`;
    }
    if (card) {
        card.style.borderLeft = d.status === "succeeded"
            ? "3px solid var(--green, #22c55e)"
            : "3px solid var(--red, #ef4444)";
    }

    if (summary) summary.textContent = d.summary || "";

    const files = d.files_written || [];
    if (filesDiv && noFiles && fileList) {
        if (files.length) {
            filesDiv.style.display = "";
            noFiles.style.display  = "none";
            fileList.innerHTML = files.map(f => `<li>${escHtml(f)}</li>`).join("");
        } else {
            filesDiv.style.display = "none";
            noFiles.style.display  = "";
        }
    }
}

// ── Steps ─────────────────────────────────────────────────────────────────
const ACTION_ICONS = { READ: "fa-file-lines", WRITE: "fa-pen", VALIDATE: "fa-check-circle", MCP: "fa-plug" };
const STATUS_CLASSES = { running: "text-primary", ok: "text-success", failed: "text-danger", pending: "text-muted" };
const STATUS_ICONS   = { running: "fa-spinner fa-spin", ok: "fa-check", failed: "fa-times", pending: "fa-clock" };

async function pollSteps() {
    try {
        const r = await fetch("/steps");
        const d = await r.json();
        renderSteps(d.steps || []);
    } catch (_) {}
}

function renderSteps(steps) {
    const section = $("stepsSection");
    const tbody   = $("stepsBody");
    const summary = $("stepsSummary");
    if (!section || !tbody) return;

    if (!steps.length) {
        section.style.setProperty("display", "none", "important");
        return;
    }
    section.style.removeProperty("display");

    const ok     = steps.filter(s => s.status === "ok").length;
    const failed = steps.filter(s => s.status === "failed").length;
    summary.textContent = `${ok}/${steps.length} завершено${failed ? `, ${failed} ошибок` : ""}`;

    tbody.innerHTML = steps.map(s => {
        const aIcon = ACTION_ICONS[s.action] || "fa-cog";
        const sClass = STATUS_CLASSES[s.status] || "";
        const sIcon  = STATUS_ICONS[s.status]  || "fa-circle";
        const errCell = s.result
            ? `<span class="text-danger" style="font-size:12px;font-family:Consolas,monospace">${escHtml(s.result)}</span>`
            : "";
        return `<tr>
            <td class="text-muted">${s.index + 1}</td>
            <td><i class="fas ${aIcon} me-1"></i>${s.action}</td>
            <td style="font-family:Consolas,monospace;font-size:12px;word-break:break-all">${escHtml(s.path)}</td>
            <td class="${sClass}"><i class="fas ${sIcon} me-1"></i>${s.status}</td>
            <td>${errCell}</td>
        </tr>`;
    }).join("");
}

function escHtml(t) {
    return t.replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;");
}

// ── Directory picker ──────────────────────────────────────────────────────
function browseDir() {
    const picker = $("dirPicker");
    if (picker) picker.click();
}

function onDirPicked(input) {
    if (!input.files || !input.files.length) return;
    // Extract directory path from the first file's path
    const firstFile = input.files[0];
    // webkitRelativePath gives "dirname/file.txt" — extract root folder name
    const rel = firstFile.webkitRelativePath || "";
    const topDir = rel.split("/")[0];
    // Try to reconstruct absolute path: browsers don't expose it, but name gives the folder name
    // Best we can do is fill with the folder name and let user correct if needed
    const rootInput = $("rootInput");
    if (rootInput && topDir) {
        // Use the folder name as a hint (user may need to type full path manually on Windows)
        rootInput.value = topDir;
    }
}

// ── Run ───────────────────────────────────────────────────────────────────
async function runAgent() {
    const task = ($("taskInput")?.value || "").trim();
    if (!task) { showMsg("runMsg", "danger", "Введите задачу"); return; }

    const body = { task };
    const root = ($("rootInput")?.value || "").trim();
    if (root) body.project_root = root;
    const routing = ($("routingMode")?.value || "").trim();
    if (routing) body.routing_mode = routing;

    try {
        const r = await fetch("/run", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(body),
        });
        const d = await r.json();
        if (r.ok) {
            showMsg("runMsg", "", "");
            setStatus("running");
            window.ArtemisFeed?.reset();
            $("runBtn").disabled = true;
            _pollTimer = setInterval(pollStatus, 2000);
        } else {
            showMsg("runMsg", "danger", d.detail || `Ошибка ${r.status}`);
        }
    } catch (e) {
        showMsg("runMsg", "danger", "Ошибка запроса: " + e.message);
    }
}

// ── Config (load work_dir + routing mode defaults) ────────────────────────
async function loadConfig() {
    try {
        const r = await fetch("/config");
        const d = await r.json();
        const rootInput = $("rootInput");
        if (rootInput && !rootInput.value && d.work_dir) {
            rootInput.value = d.work_dir;
        }
        const routingMode = $("routingMode");
        if (routingMode && d.routing?.mode) {
            routingMode.value = d.routing.mode;
        }
    } catch (_) {}
}

// ── Helpers ───────────────────────────────────────────────────────────────
function showMsg(elId, type, text) {
    const el = $(elId);
    if (!el) return;
    el.className = `alert-sm${type ? " alert-" + type : ""}`;
    el.textContent = text;
}

// ── Init ──────────────────────────────────────────────────────────────────
(async () => {
    await loadConfig();
    await pollStatus();
})();
