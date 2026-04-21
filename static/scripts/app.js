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
    const labels = { idle: "Ожидание", running: "Выполняется", succeeded: "Готово", failed: "Ошибка" };
    badge.innerHTML = `<span class="status-dot"></span>${labels[s] || s}`;
}

async function pollStatus() {
    try {
        const r = await fetch("/status");
        const d = await r.json();
        setStatus(d.status);
        const runBtn = $("runBtn");
        if (d.status === "running") {
            if (runBtn) runBtn.disabled = true;
            if (!_pollTimer) _pollTimer = setInterval(pollStatus, 2000);
        } else {
            if (runBtn) runBtn.disabled = false;
            if (_pollTimer) { clearInterval(_pollTimer); _pollTimer = null; }
        }
        await pollSteps();
    } catch (_) {}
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
        return `<tr>
            <td class="text-muted">${s.index + 1}</td>
            <td><i class="fas ${aIcon} me-1"></i>${s.action}</td>
            <td style="font-family:Consolas,monospace;font-size:12px;word-break:break-all">${escHtml(s.path)}</td>
            <td class="${sClass}"><i class="fas ${sIcon} me-1"></i>${s.status}</td>
        </tr>`;
    }).join("");
}

function escHtml(t) {
    return t.replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;");
}

// ── Models combobox ───────────────────────────────────────────────────────
async function loadModels() {
    const sel = $("modelSelect");
    if (!sel) return;

    sel.innerHTML = '<option value="">— загрузка... —</option>';
    sel.disabled = true;

    try {
        const r = await fetch("/api/models");
        const d = await r.json();
        const models  = d.models  || [];
        const current = d.default || "";

        sel.innerHTML = '<option value="">— по умолчанию (из настроек) —</option>';
        models.forEach(m => {
            const opt = document.createElement("option");
            opt.value = m;
            opt.textContent = m;
            if (m === current) opt.selected = true;
            sel.appendChild(opt);
        });
        if (!models.length) {
            sel.innerHTML = '<option value="">— LM Studio недоступен —</option>';
        }
    } catch (_) {
        sel.innerHTML = '<option value="">— ошибка загрузки —</option>';
    } finally {
        sel.disabled = false;
    }
}

// ── Run ───────────────────────────────────────────────────────────────────
async function runAgent() {
    const task = ($("taskInput")?.value || "").trim();
    if (!task) { showMsg("runMsg", "danger", "Введите задачу"); return; }

    const body = { task };
    const root = ($("rootInput")?.value || "").trim();
    if (root) body.project_root = root;
    const model = ($("modelSelect")?.value || "").trim();
    if (model) body.model = model;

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
            $("runBtn").disabled = true;
            _pollTimer = setInterval(pollStatus, 2000);
        } else {
            showMsg("runMsg", "danger", d.detail || `Ошибка ${r.status}`);
        }
    } catch (e) {
        showMsg("runMsg", "danger", "Ошибка запроса: " + e.message);
    }
}

// ── Config ────────────────────────────────────────────────────────────────
async function loadConfig() {
    try {
        const r = await fetch("/config");
        const d = await r.json();
        const area = $("configArea");
        if (area) area.value = JSON.stringify(d, null, 2);
        const rootInput = $("rootInput");
        if (rootInput && !rootInput.value && d.work_dir) {
            rootInput.placeholder = `По умолчанию: ${d.work_dir}`;
        }
        showMsg("cfgMsg", "", "");
    } catch (e) {
        showMsg("cfgMsg", "danger", "Не удалось загрузить конфиг");
    }
}

async function saveConfig() {
    const area = $("configArea");
    if (!area) return;
    let data;
    try { data = JSON.parse(area.value); }
    catch (e) { showMsg("cfgMsg", "danger", "Невалидный JSON"); return; }

    try {
        const r = await fetch("/config", {
            method: "PUT",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(data),
        });
        const d = await r.json();
        if (r.ok) {
            showMsg("cfgMsg", "success", "Сохранено");
        } else {
            showMsg("cfgMsg", "danger", d.detail || `Ошибка ${r.status}`);
        }
    } catch (e) {
        showMsg("cfgMsg", "danger", "Ошибка запроса: " + e.message);
    }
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
    await loadModels();
})();
