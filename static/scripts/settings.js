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
    } catch (e) {
        console.error("loadAllForms:", e);
    }
}

// ── Save a section ────────────────────────────────────────────────────────
async function saveSection(section, formId) {
    // Map form id "form-server" → api section "api"
    const sectionMap = { "form-server": "api" };
    const apiSection = sectionMap[formId] || section;

    const data = getFormData(formId);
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
        const current = sel.dataset.current || d.default || "";

        sel.innerHTML = "";
        if (!models.length) {
            sel.innerHTML = '<option value="">— LM Studio недоступен —</option>';
        } else {
            models.forEach(m => {
                const opt = document.createElement("option");
                opt.value = m;
                opt.textContent = m;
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
(async () => {
    await loadAllForms();
    // After forms are filled, update model select with current value from form
    const modelInput = $("modelSelectSettings");
    const form = $("form-llm");
    if (modelInput && form) {
        const hidden = form.querySelector("[name='model']");
        if (hidden) modelInput.dataset.current = hidden.value || "";
    }
    await loadModelsSettings();
})();
