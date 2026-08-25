// ============================================================================
// Settings page — load config into form fields, save sections
// ============================================================================

// ── Helpers ──────────────────────────────────────────────────────────────
const $ = id => document.getElementById(id);

function showMsg(section, type, text) {
    const el = $(`msg-${section}`);
    if (!el) return;
    el.className = `alert-sm${type ? " alert-" + type : ""}`;
    el.textContent = text;
    if (type === "success") setTimeout(() => { el.textContent = ""; el.className = "alert-sm"; }, 3000);
}

function getFormData(formId) {
    const form = $(formId);
    if (!form) return {};
    const data = {};
    form.querySelectorAll("[name]").forEach(el => {
        const name = el.name;
        let val = el.value;
        // Type coercion
        if (el.type === "number")    val = val === "" ? null : Number(val);
        else if (val === "true")     val = true;
        else if (val === "false")    val = false;
        data[name] = val;
    });
    return data;
}

function fillForm(formId, values) {
    const form = $(formId);
    if (!form || !values) return;
    form.querySelectorAll("[name]").forEach(el => {
        const key = el.name;
        if (!(key in values)) return;
        const v = values[key];
        if (el.tagName === "SELECT") {
            el.value = String(v);
        } else {
            el.value = (v === null || v === undefined) ? "" : v;
        }
    });
}

// ── Load config into all forms ────────────────────────────────────────────
async function loadAllForms() {
    try {
        const r = await fetch("/config");
        const cfg = await r.json();
        fillForm("form-llm",     cfg.llm    || {});
        fillForm("form-context", cfg.context || {});
        fillForm("form-agent",   cfg.agent   || {});
        fillForm("form-server",  cfg.api     || {});
        loadPromptsForm(cfg.prompts || {});
        loadRoutingForm(cfg.routing || {});
        loadMcpForm(cfg.mcp || {});
        loadContextLayersForm(cfg.context_layers || {});
    } catch (e) {
        console.error("loadAllForms:", e);
    }
}

// ── Prompts ───────────────────────────────────────────────────────────────
let _promptsPresets = {};

function loadPromptsForm(prompts) {
    _promptsPresets = prompts.presets || {};
    const sel = $("presetSelect");
    if (sel) sel.value = String(prompts.active_preset || "default");
    const enabledSel = document.querySelector("[name='enabled']");
    if (enabledSel) enabledSel.value = String(prompts.enabled !== false);
    onPresetChange();
}

function onPresetChange() {
    const sel = $("presetSelect");
    const group = $("customPromptGroup");
    const area  = $("customPromptText");
    if (!sel) return;
    const preset = sel.value;
    if (preset === "custom") {
        if (group) group.style.display = "";
        if (area && !area.value) area.value = _promptsPresets["custom"] || "";
    } else {
        if (group) group.style.display = "none";
    }
}

async function savePrompts() {
    const sel = $("presetSelect");
    const enabled = document.querySelector("[name='enabled']");
    const area    = $("customPromptText");
    const preset  = sel ? sel.value : "default";

    const presets = { ..._promptsPresets };
    if (preset === "custom" && area) {
        presets["custom"] = area.value;
    }

    const data = {
        enabled:       enabled ? enabled.value !== "false" : true,
        active_preset: preset,
        presets,
    };

    showMsg("prompts", "muted", "Сохранение...");
    try {
        const r = await fetch("/save_settings", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ section: "prompts", data }),
        });
        const d = await r.json();
        if (r.ok) showMsg("prompts", "success", d.message || "Сохранено");
        else      showMsg("prompts", "danger",  d.detail  || `Ошибка ${r.status}`);
    } catch (e) {
        showMsg("prompts", "danger", "Ошибка: " + e.message);
    }
}

// ── Routing ───────────────────────────────────────────────────────────────
let _routingCurrent = {};

function loadRoutingForm(routing) {
    _routingCurrent = routing;
    const mode = $("routingMode");
    if (mode) mode.value = routing.mode || "manual";
    onRoutingModeChange();
    // Models will be set after loadRoutingModels() populates the selects
    loadRoutingModels();
}

async function loadRoutingModels() {
    const selects = document.querySelectorAll(".routing-model-select");
    selects.forEach(s => { s.disabled = true; });

    let models = [];
    let details = [];
    try {
        const r = await fetch("/api/models");
        const d = await r.json();
        models  = d.models  || [];
        details = d.details || [];
    } catch (_) {}

    // Build label map: id → display label with context info
    const labelMap = {};
    details.forEach(d => {
        if (!d.id) return;
        const parts = [];
        if (d.parameter_count) parts.push(d.parameter_count);
        if (d.quantization)    parts.push(d.quantization);
        const ctx = d.loaded_context_length || d.max_context_length;
        if (ctx) parts.push(`${(ctx / 1024).toFixed(0)}k ctx`);
        labelMap[d.id] = parts.length ? `${d.id}  [${parts.join(" · ")}]` : d.id;
    });

    const routing = _routingCurrent;
    const currentVals = {
        model_easy:        (routing.models || {}).easy   || "",
        model_medium:      (routing.models || {}).medium || "",
        model_hard:        (routing.models || {}).hard   || "",
        classifier_model:  routing.classifier_model      || "",
    };

    selects.forEach(sel => {
        const cur = currentVals[sel.name] || "";
        sel.innerHTML = '<option value="">— по умолчанию (llm.model) —</option>';
        models.forEach(m => {
            const opt = document.createElement("option");
            opt.value = m;
            opt.textContent = labelMap[m] || m;
            sel.appendChild(opt);
        });
        if (cur) {
            if (!models.includes(cur)) {
                const opt = document.createElement("option");
                opt.value = cur;
                opt.textContent = (labelMap[cur] || cur) + " (сохранено)";
                sel.appendChild(opt);
            }
            sel.value = cur;
        }
        sel.disabled = false;
    });
}

function onRoutingModeChange() {
    const mode  = $("routingMode");
    const group = $("classifierGroup");
    if (!mode || !group) return;
    group.style.display = mode.value === "auto" ? "" : "none";
}

function routingFormData() {
    const form = $("form-routing");
    if (!form) return {};
    return {
        mode: $("routingMode")?.value || "manual",
        models: {
            easy:   form.querySelector("[name='model_easy']")  ?.value || "",
            medium: form.querySelector("[name='model_medium']")?.value || "",
            hard:   form.querySelector("[name='model_hard']")  ?.value || "",
        },
        classifier_model: form.querySelector("[name='classifier_model']")?.value || "",
    };
}

// ── MCP Servers ───────────────────────────────────────────────────────────
let _mcpServers = [];

function loadMcpForm(mcp) {
    _mcpServers = (mcp.servers || []).map(s => ({ ...s }));
    renderMcpServers();
}

function renderMcpServers() {
    const container = $("mcpServersList");
    if (!container) return;
    if (!_mcpServers.length) {
        container.innerHTML = '<p class="text-muted">Серверы не настроены. Нажмите «Добавить».</p>';
        return;
    }
    container.innerHTML = _mcpServers.map((s, i) => `
        <div class="page-card mb-3" style="background:var(--surface-2)">
            <div class="page-card-body">
                <div class="d-flex justify-content-between align-items-center mb-2">
                    <strong>Сервер #${i + 1}</strong>
                    <div class="d-flex gap-2">
                        <label class="form-check-label me-2">
                            <input type="checkbox" class="form-check-input me-1"
                                   ${s.enabled !== false ? "checked" : ""}
                                   onchange="_mcpServers[${i}].enabled = this.checked">
                            Включён
                        </label>
                        <button class="btn btn-outline-danger btn-sm" onclick="removeMcpServer(${i})">
                            <i class="fas fa-trash"></i>
                        </button>
                    </div>
                </div>
                <div class="mb-2">
                    <label class="form-label">Имя</label>
                    <input class="form-control form-control-sm" type="text" value="${escHtml(s.name || '')}"
                           oninput="_mcpServers[${i}].name = this.value">
                </div>
                <div class="mb-2">
                    <label class="form-label">Команда (массив, напр. ["npx", "-y", "@mcp/server"])</label>
                    <input class="form-control form-control-sm" type="text"
                           value="${escHtml(JSON.stringify(s.command || []))}"
                           oninput="try { _mcpServers[${i}].command = JSON.parse(this.value) } catch(_) {}">
                </div>
            </div>
        </div>
    `).join("");
}

function addMcpServer() {
    _mcpServers.push({ name: "", command: [], env: {}, enabled: true });
    renderMcpServers();
}

function removeMcpServer(i) {
    _mcpServers.splice(i, 1);
    renderMcpServers();
}

async function saveMcp() {
    showMsg("mcp", "muted", "Сохранение...");
    try {
        const r = await fetch("/save_settings", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ section: "mcp", data: { servers: _mcpServers } }),
        });
        const d = await r.json();
        if (r.ok) showMsg("mcp", "success", d.message || "Сохранено");
        else      showMsg("mcp", "danger",  d.detail  || `Ошибка ${r.status}`);
    } catch (e) {
        showMsg("mcp", "danger", "Ошибка: " + e.message);
    }
}

function escHtml(t) {
    return String(t).replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;").replace(/"/g,"&quot;");
}

// ── Context layers (canon + skills + memory) ─────────────────────────────
function loadContextLayersForm(layers) {
    const form = $("form-context_layers");
    if (form) {
        const enabledSel = form.querySelector("[name='enabled']");
        if (enabledSel) enabledSel.value = String(layers.enabled !== false);
        const maxCanon = form.querySelector("[name='max_canon_bytes']");
        if (maxCanon) maxCanon.value = layers.max_canon_bytes ?? 4000;
        const maxSkills = form.querySelector("[name='max_skills_injected']");
        if (maxSkills) maxSkills.value = layers.max_skills_injected ?? 3;
        const maxSkillBytes = form.querySelector("[name='max_skill_bytes']");
        if (maxSkillBytes) maxSkillBytes.value = layers.max_skill_bytes ?? 2000;
        const vaultPath = form.querySelector("[name='vault_path']");
        if (vaultPath) vaultPath.value = layers.vault_path || "~/.artemis/vault";
        const maxIndex = form.querySelector("[name='max_index_bytes']");
        if (maxIndex) maxIndex.value = layers.max_index_bytes ?? 2000;
    }
    const imp = layers.import || {};
    const canonEl  = $("layersCanonFiles");
    const skillsEl = $("layersSkillsDirs");
    if (canonEl)  canonEl.value  = (imp.canon_files || []).join("\n");
    if (skillsEl) skillsEl.value = (imp.skills_dirs || []).join("\n");
    renderLayersDetected(imp);
}

function renderLayersDetected(imp) {
    const el = $("layersDetectedText");
    if (!el) return;
    const canon  = imp.canon_files  || [];
    const skills = imp.skills_dirs || [];
    if (!canon.length && !skills.length) {
        el.textContent = "Импорт пуст — канон, skills и vault из ~/.artemis (шаблоны в репозитории .artemis/).";
        return;
    }
    const parts = [];
    if (canon.length)  parts.push(`канон: ${canon.join(", ")}`);
    if (skills.length) parts.push(`skills: ${skills.join(", ")}`);
    el.textContent = parts.join(" · ");
}

function _linesToList(text) {
    return text.split("\n").map(s => s.trim()).filter(Boolean);
}

async function saveContextLayers() {
    const form = $("form-context_layers");
    const enabled = form?.querySelector("[name='enabled']")?.value !== "false";
    const data = {
        enabled,
        max_canon_bytes:     Number(form?.querySelector("[name='max_canon_bytes']")?.value || 4000),
        max_skills_injected: Number(form?.querySelector("[name='max_skills_injected']")?.value || 3),
        max_skill_bytes:     Number(form?.querySelector("[name='max_skill_bytes']")?.value || 2000),
        vault_path:          form?.querySelector("[name='vault_path']")?.value || "~/.artemis/vault",
        max_index_bytes:     Number(form?.querySelector("[name='max_index_bytes']")?.value || 2000),
        import: {
            canon_files: _linesToList($("layersCanonFiles")?.value || ""),
            skills_dirs: _linesToList($("layersSkillsDirs")?.value || ""),
        },
    };

    showMsg("context_layers", "muted", "Сохранение...");
    try {
        const r = await fetch("/save_settings", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ section: "context_layers", data }),
        });
        const d = await r.json();
        if (r.ok) {
            showMsg("context_layers", "success", d.message || "Сохранено");
            renderLayersDetected(data.import);
        } else {
            showMsg("context_layers", "danger", d.detail || `Ошибка ${r.status}`);
        }
    } catch (e) {
        showMsg("context_layers", "danger", "Ошибка: " + e.message);
    }
}

async function rescanContextLayers() {
    showMsg("context_layers", "muted", "Проверяю шаблоны...");
    try {
        const r = await fetch("/context_layers/rescan", { method: "POST" });
        const d = await r.json();
        if (r.ok) {
            const copied = (d.detected && d.detected.copied) || [];
            const msg = copied.length
                ? `Добавлено в профиль: ${copied.length} файл(ов)`
                : "Недостающих файлов нет — существующие не тронуты";
            showMsg("context_layers", "success", msg);
        } else {
            const err = r.status === 409
                ? "Сейчас идёт запуск агента — дождитесь конца и нажмите ещё раз"
                : (d.detail || `Ошибка ${r.status}`);
            showMsg("context_layers", "danger", err);
        }
    } catch (e) {
        showMsg("context_layers", "danger", "Ошибка: " + e.message);
    }
}

// ── Save a section ────────────────────────────────────────────────────────
async function saveSection(section, formId, dataFn) {
    // Map form id "form-server" → api section "api"
    const sectionMap = { "form-server": "api" };
    const apiSection = sectionMap[formId] || section;

    const data = dataFn ? dataFn() : getFormData(formId);
    showMsg(section, "muted", "Сохранение...");

    try {
        const r = await fetch("/save_settings", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ section: apiSection, data }),
        });
        const d = await r.json();
        if (r.ok) {
            showMsg(section, "success", d.message || "Сохранено");
        } else {
            showMsg(section, "danger", d.detail || `Ошибка ${r.status}`);
        }
    } catch (e) {
        showMsg(section, "danger", "Ошибка запроса: " + e.message);
    }
}

// ── Models combobox on settings page ─────────────────────────────────────
async function loadModelsSettings() {
    const sel = $("modelSelectSettings");
    if (!sel) return;

    sel.innerHTML = '<option value="">— загрузка... —</option>';
    sel.disabled = true;

    try {
        const r = await fetch("/api/models");
        const d = await r.json();
        const models  = d.models  || [];
        const details = d.details || [];
        const current = sel.dataset.current || d.default || "";

        // Build label map
        const labelMap = {};
        details.forEach(info => {
            if (!info.id) return;
            const parts = [];
            if (info.parameter_count) parts.push(info.parameter_count);
            if (info.quantization)    parts.push(info.quantization);
            const ctx = info.loaded_context_length || info.max_context_length;
            if (ctx) parts.push(`${(ctx / 1024).toFixed(0)}k ctx`);
            labelMap[info.id] = parts.length ? `${info.id}  [${parts.join(" · ")}]` : info.id;
        });

        sel.innerHTML = "";
        if (!models.length) {
            sel.innerHTML = '<option value="">— LM Studio недоступен —</option>';
        } else {
            models.forEach(m => {
                const opt = document.createElement("option");
                opt.value = m;
                opt.textContent = labelMap[m] || m;
                if (m === current) opt.selected = true;
                sel.appendChild(opt);
            });
        }
    } catch (e) {
        sel.innerHTML = '<option value="">— ошибка загрузки —</option>';
    } finally {
        sel.disabled = false;
    }
}

function _apiDetail(d) {
    if (!d) return "";
    if (typeof d.detail === "string") return d.detail;
    if (Array.isArray(d.detail)) {
        return d.detail.map(x => x.msg || JSON.stringify(x)).join("; ");
    }
    return d.detail ? JSON.stringify(d.detail) : "";
}

function _renderBenchResult(box, data) {
    const q = data.quantization ? ` · ${data.quantization}` : "";
    box.className = "bench-result";
    box.hidden = false;
    box.innerHTML =
        `<div class="bench-speed">${data.tokens_per_sec_gen} ток/с${q}</div>` +
        `<div class="bench-meta">${data.model}</div>` +
        `<div class="bench-meta">Первый токен: ${data.time_to_first_token_s} с · ` +
        `${data.completion_tokens} токенов за ${data.total_wall_s} с ` +
        `(средняя с задержкой: ${data.tokens_per_sec_wall} ток/с)</div>`;
}

async function benchmarkSelectedModel(selectEl, resultId) {
    const box = $(resultId);
    const sel = typeof selectEl === "string" ? $(selectEl) : selectEl;
    let model = (sel && sel.value || "").trim();
    if (!model) {
        model = ($("modelSelectSettings")?.value || "").trim();
    }
    if (!model) {
        if (box) {
            box.hidden = false;
            box.className = "bench-result bench-error";
            box.textContent = "Сначала выберите модель.";
        }
        return;
    }
    const buttons = document.querySelectorAll("[data-bench-btn]");
    buttons.forEach(b => { b.disabled = true; });
    if (box) {
        box.hidden = false;
        box.className = "bench-result";
        box.textContent = "Замер… генерирую ~256 токенов (обычно 5–15 с).";
    }
    try {
        const r = await fetch("/api/models/benchmark", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ model, max_tokens: 256 }),
        });
        const d = await r.json().catch(() => ({}));
        if (!r.ok) {
            if (box) {
                box.className = "bench-result bench-error";
                box.textContent = _apiDetail(d) || `Ошибка ${r.status}`;
            }
            return;
        }
        if (box) _renderBenchResult(box, d);
    } catch (e) {
        if (box) {
            box.className = "bench-result bench-error";
            box.textContent = "Ошибка запроса: " + e.message;
        }
    } finally {
        buttons.forEach(b => { b.disabled = false; });
    }
}

// ── Restore active tab from sessionStorage ────────────────────────────────
(function restoreTab() {
    try {
        const tabId = sessionStorage.getItem("settingsActiveTab");
        if (tabId) {
            sessionStorage.removeItem("settingsActiveTab");
            const btn = document.querySelector(`[data-bs-target="${tabId}"]`);
            if (btn) btn.click();
        }
    } catch (_) {}
})();

// Save active tab before save (so we can restore after reload)
document.querySelectorAll("[data-bs-toggle='tab']").forEach(btn => {
    btn.addEventListener("shown.bs.tab", () => {
        try { sessionStorage.setItem("settingsActiveTab", btn.dataset.bsTarget); } catch (_) {}
    });
});

// ── Init ──────────────────────────────────────────────────────────────────
const PROJECT_KEY = "artemis.project_root";

function _rootKey(p) {
    return String(p || "").replace(/\\/g, "/").replace(/\/+$/, "").toLowerCase();
}

function _projectName(root) {
    const parts = String(root || "").replace(/[\\/]+$/, "").split(/[\\/]/).filter(Boolean);
    return parts[parts.length - 1] || root || "";
}

function _paintProjectSelect(projects, current) {
    const sel = $("projectSelect");
    if (!sel) return;
    const list = Array.isArray(projects) ? projects.slice() : [];
    if (current && !list.some(p => _rootKey(p.project_root) === _rootKey(current))) {
        list.unshift({ project_root: current, session_count: 0 });
    }
    const nameCount = {};
    for (const p of list) {
        const n = _projectName(p.project_root);
        nameCount[n] = (nameCount[n] || 0) + 1;
    }
    if (!list.length) {
        sel.innerHTML = '<option value="">Нет проектов</option>';
        return;
    }
    const esc = t => String(t).replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;");
    sel.innerHTML = list.map(p => {
        const name = _projectName(p.project_root);
        const label = nameCount[name] > 1 ? `${name} — ${p.project_root}` : name;
        const count = p.session_count ? ` (${p.session_count})` : "";
        return `<option value="${esc(p.project_root)}">${esc(label + count)}</option>`;
    }).join("");
    const match = list.find(p => _rootKey(p.project_root) === _rootKey(current));
    sel.value = match ? match.project_root : list[0].project_root;
}

async function onProjectSelected() {
    const root = ($("projectSelect")?.value || "").trim();
    if (root) localStorage.setItem(PROJECT_KEY, root);
    else localStorage.removeItem(PROJECT_KEY);
    await loadSidebarSessions();
}

async function loadSidebarSessions() {
    const list = $("sessionList");
    if (!list) return;
    try {
        const pr = await fetch("/projects");
        const pd = await pr.json();
        const projects = pd.projects || [];
        const saved = (localStorage.getItem(PROJECT_KEY) || "").trim();
        const root = saved
            || (projects[0] && projects[0].project_root)
            || "";
        _paintProjectSelect(projects, root);
        if (!root) {
            list.innerHTML = '<div class="sidebar-sessions-empty">Нет проектов</div>';
            return;
        }
        if (root) localStorage.setItem(PROJECT_KEY, root);
        const r = await fetch("/sessions?project_root=" + encodeURIComponent(root));
        const d = await r.json();
        const sessions = d.sessions || [];
        if (!sessions.length) {
            list.innerHTML = '<div class="sidebar-sessions-empty">Пока нет чатов</div>';
            return;
        }
        const esc = t => String(t).replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;");
        list.innerHTML = sessions.map(s => {
            const label = (s.title || s.task || s.id).slice(0, 60);
            return `<div class="session-item" role="button" tabindex="0" data-id="${esc(s.id)}">
                <div class="session-item-text">
                    <div class="session-item-title">${esc(label)}</div>
                </div>
            </div>`;
        }).join("");
        list.querySelectorAll(".session-item").forEach(el => {
            el.addEventListener("click", () => {
                localStorage.setItem("artemis.session." + root, el.dataset.id);
                localStorage.setItem(PROJECT_KEY, root);
                location.href = "/";
            });
        });
    } catch (_) {
        list.innerHTML = '<div class="sidebar-sessions-empty">Не удалось загрузить чаты</div>';
    }
}

(async () => {
    await loadAllForms();
    // After forms are filled, update model select with current value from form
    const modelInput = $("modelSelectSettings");
    const form = $("form-llm");
    if (modelInput && form) {
        const hidden = form.querySelector("[name='model']");
        if (hidden) modelInput.dataset.current = hidden.value || "";
    }
    loadSidebarSessions();
    await loadModelsSettings();
})();
