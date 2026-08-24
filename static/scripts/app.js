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
        const selected = ($("sessionSelect")?.value || "").trim();
        if (selected) {
            const runningHere = d.status === "running" && selected === d.session_id;
            await loadThread(selected, runningHere);
        }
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

// ── Conversation thread ───────────────────────────────────────────────────
async function loadThread(sessionId, running) {
    try {
        const r = await fetch("/sessions/" + encodeURIComponent(sessionId));
        if (!r.ok) { renderThread([], running); return; }
        const d = await r.json();
        const session = d.session || {};
        _setThreadTitle(session.title || session.task || "Чат");
        renderThread(session.messages || [], running);
    } catch (_) {
        renderThread([], running);
    }
}

let _threadMessages = [];

function _setCopyChatEnabled(on) {
    const btn = $("copyChatBtn");
    if (btn) btn.disabled = !on;
}

function formatChatText(messages) {
    const title = ($("threadMeta")?.textContent || "Чат").trim();
    const blocks = [`# ${title}`, ""];
    for (const m of messages || []) {
        const who = m.role === "user" ? "Вы" : "Artemis";
        blocks.push(`${who}:`);
        blocks.push((m.content || "").replace(/\s+$/, ""));
        const files = (m.files_written || []).filter(Boolean);
        if (files.length) {
            blocks.push("");
            blocks.push("Файлы: " + files.join(", "));
        }
        blocks.push("");
    }
    return blocks.join("\n").trim() + "\n";
}

async function _writeClipboard(text) {
    try {
        if (navigator.clipboard && window.isSecureContext) {
            await navigator.clipboard.writeText(text);
            return;
        }
    } catch (_) { /* fall through to execCommand */ }
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.setAttribute("readonly", "");
    ta.style.position = "fixed";
    ta.style.left = "-9999px";
    document.body.appendChild(ta);
    ta.focus();
    ta.select();
    const ok = document.execCommand("copy");
    ta.remove();
    if (!ok) throw new Error("clipboard unavailable");
}

async function copyChat() {
    if (!_threadMessages.length) {
        showMsg("runMsg", "danger", "Чат пуст");
        return;
    }
    const text = formatChatText(_threadMessages);
    try {
        await _writeClipboard(text);
        const btn = $("copyChatBtn");
        if (btn) {
            const original = btn.innerHTML;
            btn.innerHTML = '<i class="fas fa-check"></i> Скопировано';
            setTimeout(() => { if (btn.innerHTML.includes("Скопировано")) btn.innerHTML = original; }, 1500);
        }
        showMsg("runMsg", "success", "Чат скопирован");
    } catch (e) {
        showMsg("runMsg", "danger", "Не удалось скопировать: " + e.message);
    }
}

function renderThread(messages, running) {
    const list = $("threadList");
    if (!list) return;
    _threadMessages = Array.isArray(messages) ? messages : [];
    _setCopyChatEnabled(_threadMessages.length > 0);
    if (!_threadMessages.length && !running) {
        list.innerHTML = `<div class="chat-empty">
            <div class="chat-empty-title">Новый чат</div>
            <div class="text-muted">Напишите задачу внизу — ответы этой сессии останутся здесь.</div>
        </div>`;
        return;
    }
    const parts = _threadMessages.map(m => {
        const who = m.role === "user" ? "Вы" : "Artemis";
        const side = m.role === "user" ? "user" : "assistant";
        const files = (m.files_written || []).filter(Boolean);
        const filesHtml = files.length
            ? `<ul class="chat-files">${files.map(f => `<li>${escHtml(f)}</li>`).join("")}</ul>`
            : "";
        return `<div class="chat-row ${side}">
            <div class="chat-bubble ${side}">
                <div class="chat-who">${who}</div>
                <div class="chat-text">${escHtml(m.content || "")}</div>
                ${filesHtml}
            </div>
        </div>`;
    });
    if (running) {
        parts.push(`<div class="chat-row assistant">
            <div class="chat-bubble assistant typing">
                <div class="chat-who">Artemis</div>
                <div class="chat-text text-muted"><i class="fas fa-spinner fa-spin me-1"></i>Думаю…</div>
            </div>
        </div>`);
    }
    list.innerHTML = parts.join("");
    list.scrollTop = list.scrollHeight;
}

function _sessionStorageKey() {
    return "artemis.session." + (($("rootInput")?.value || "").trim());
}

let _sessionsCache = [];

function _setThreadTitle(text) {
    const meta = $("threadMeta");
    if (meta) meta.textContent = text || "Новый чат";
}

function highlightSession(id) {
    document.querySelectorAll(".session-item").forEach(el => {
        el.classList.toggle("active", !!id && el.dataset.id === id);
    });
}

function _paintSessionList(sessions) {
    const list = $("sessionList");
    if (!list) return;
    if (!sessions.length) {
        list.innerHTML = '<div class="sidebar-sessions-empty">Пока нет чатов</div>';
        return;
    }
        list.innerHTML = sessions.map(s => {
        const label = (s.title || s.task || s.id).slice(0, 60);
        const status = s.status && s.status !== "succeeded"
            ? `<span class="session-status">${escHtml(s.status)}</span>`
            : "";
        return `<div class="session-item" role="button" tabindex="0" data-id="${escHtml(s.id)}">
            <div class="session-item-text">
                <div class="session-item-title">${escHtml(label)}</div>
                ${status}
            </div>
            <div class="session-item-actions">
                <button type="button" data-rename title="Переименовать"><i class="fas fa-pen"></i></button>
                <button type="button" class="danger" data-delete title="Удалить"><i class="fas fa-trash"></i></button>
            </div>
        </div>`;
    }).join("");
    list.querySelectorAll(".session-item").forEach(el => {
        el.addEventListener("click", () => openSession(el.dataset.id));
        el.addEventListener("keydown", e => {
            if (e.key === "Enter" || e.key === " ") {
                e.preventDefault();
                openSession(el.dataset.id);
            }
        });
        el.querySelector("[data-rename]")?.addEventListener("click", e => {
            e.stopPropagation();
            renameSession(el.dataset.id);
        });
        el.querySelector("[data-delete]")?.addEventListener("click", e => {
            e.stopPropagation();
            deleteSession(el.dataset.id);
        });
    });
}

function newChat() {
    const sel = $("sessionSelect");
    if (sel) sel.value = "";
    localStorage.removeItem(_sessionStorageKey());
    highlightSession("");
    _setThreadTitle("Новый чат");
    renderThread([], false);
    $("taskInput")?.focus();
}

function openSession(id) {
    const sel = $("sessionSelect");
    if (sel) sel.value = id || "";
    if (id) localStorage.setItem(_sessionStorageKey(), id);
    highlightSession(id);
    if (id) loadThread(id, false);
    else newChat();
}

async function loadSessions(selectId) {
    const sel = $("sessionSelect");
    const list = $("sessionList");
    if (!sel && !list) return;
    const root = ($("rootInput")?.value || "").trim();
    if (!root) {
        if (sel) sel.value = "";
        if (list) list.innerHTML = '<div class="sidebar-sessions-empty">Укажите корень проекта</div>';
        _setThreadTitle("Новый чат");
        renderThread([], false);
        return;
    }
    try {
        const r = await fetch("/sessions?project_root=" + encodeURIComponent(root));
        const d = await r.json();
        const sessions = d.sessions || [];
        _sessionsCache = sessions;
        _paintSessionList(sessions);

        const preferred = arguments.length > 0
            ? (selectId || "")
            : (localStorage.getItem(_sessionStorageKey()) || "");

        if (preferred && sessions.some(s => s.id === preferred)) {
            if (sel) sel.value = preferred;
            localStorage.setItem(_sessionStorageKey(), preferred);
            highlightSession(preferred);
            await onSessionSelected();
        } else {
            if (sel) sel.value = "";
            highlightSession("");
            _setThreadTitle("Новый чат");
            renderThread([], false);
        }
    } catch (_) {
        if (sel) sel.value = "";
        if (list) list.innerHTML = '<div class="sidebar-sessions-empty">Не удалось загрузить чаты</div>';
        renderThread([], false);
    }
}

async function onSessionSelected() {
    const sid = ($("sessionSelect")?.value || "").trim();
    if (sid) localStorage.setItem(_sessionStorageKey(), sid);
    if (!sid) {
        _setThreadTitle("Новый чат");
        renderThread([], false);
        return;
    }
    await loadThread(sid, false);
}

async function renameSession(sid) {
    sid = sid || ($("sessionSelect")?.value || "").trim();
    if (!sid) { showMsg("runMsg", "danger", "Выберите чат"); return; }
    const current = _sessionsCache.find(s => s.id === sid);
    const title = prompt("Новое имя чата:", (current && (current.title || current.task)) || "");
    if (title == null) return;
    const trimmed = title.trim();
    if (!trimmed) return;
    try {
        const r = await fetch("/sessions/" + encodeURIComponent(sid), {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ title: trimmed }),
        });
        if (!r.ok) {
            const d = await r.json().catch(() => ({}));
            showMsg("runMsg", "danger", d.detail || `Ошибка ${r.status}`);
            return;
        }
        await loadSessions(sid);
    } catch (e) {
        showMsg("runMsg", "danger", "Ошибка запроса: " + e.message);
    }
}

async function deleteSession(sid) {
    sid = sid || ($("sessionSelect")?.value || "").trim();
    if (!sid) { showMsg("runMsg", "danger", "Выберите чат"); return; }
    if (!confirm("Удалить этот чат и его историю?")) return;
    try {
        const r = await fetch("/sessions/" + encodeURIComponent(sid), { method: "DELETE" });
        if (!r.ok) {
            const d = await r.json().catch(() => ({}));
            showMsg("runMsg", "danger", d.detail || `Ошибка ${r.status}`);
            return;
        }
        localStorage.removeItem(_sessionStorageKey());
        await loadSessions("");
    } catch (e) {
        showMsg("runMsg", "danger", "Ошибка запроса: " + e.message);
    }
}

function escHtml(t) {
    return String(t).replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;").replace(/"/g,"&quot;");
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
        loadSessions();
    }
}

// ── Run ───────────────────────────────────────────────────────────────────
async function runAgent(taskOverride) {
    const task = (typeof taskOverride === "string" ? taskOverride : ($("taskInput")?.value || "")).trim();
    if (!task) { showMsg("runMsg", "danger", "Введите задачу"); return false; }

    const body = { task };
    const root = ($("rootInput")?.value || "").trim();
    if (root) body.project_root = root;
    const routing = ($("routingMode")?.value || "").trim();
    if (routing) body.routing_mode = routing;
    const sessionId = ($("sessionSelect")?.value || "").trim();
    if (sessionId) body.session_id = sessionId;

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
            const taskEl = $("taskInput");
            if (taskEl) taskEl.value = "";
            $("runBtn").disabled = true;
            _pollTimer = setInterval(pollStatus, 2000);
            if (d.session_id) await loadSessions(d.session_id);
            await pollStatus();
            return true;
        } else {
            showMsg("runMsg", "danger", d.detail || `Ошибка ${r.status}`);
            return false;
        }
    } catch (e) {
        showMsg("runMsg", "danger", "Ошибка запроса: " + e.message);
        return false;
    }
}

async function _waitUntilIdle(timeoutMs) {
    const started = Date.now();
    while (Date.now() - started < timeoutMs) {
        await pollStatus();
        try {
            const r = await fetch("/status");
            const d = await r.json();
            if (d.status !== "running") return d;
        } catch (_) {}
        await new Promise(res => setTimeout(res, 1500));
    }
    throw new Error("таймаут ожидания агента");
}

function _rulesRefreshSummary(detected) {
    const canon  = detected.canon_files  || [];
    const skills = detected.skills_dirs || [];
    if (!canon.length && !skills.length) {
        return "Другие агенты не найдены — импорт слоёв пуст, остаётся профиль Artemis.";
    }
    return `Правила обновлены: канон ${canon.length}, skills ${skills.length}.`;
}

async function refreshAgentRules() {
    const btn = $("refreshRulesBtn");
    if (btn) btn.disabled = true;
    showMsg("runMsg", "", "Ищу правила других агентов…");
    try {
        const r = await fetch("/context_layers/rescan", { method: "POST" });
        const d = await r.json();
        if (!r.ok) {
            const err = r.status === 409
                ? "Сейчас идёт запуск агента — дождитесь конца и нажмите ещё раз"
                : (d.detail || `Ошибка ${r.status}`);
            showMsg("runMsg", "danger", err);
            return;
        }
        showMsg("runMsg", "success", _rulesRefreshSummary(d.detected || {}));
    } catch (e) {
        showMsg("runMsg", "danger", "Ошибка: " + e.message);
    } finally {
        if (btn) btn.disabled = false;
    }
}

async function runBattleTest() {
    const btn = $("battleBtn");
    if (btn) btn.disabled = true;
    try {
        const prepRes = await fetch("/battle/prepare", { method: "POST" });
        const prep = await prepRes.json();
        if (!prepRes.ok) {
            showMsg("runMsg", "danger", prep.detail || `Ошибка ${prepRes.status}`);
            return;
        }
        const apiUrl = location.origin + "/battle/api";
        const prompts = (prep.prompts || []).map(p => p.replaceAll("{api_url}", apiUrl));
        if (prep.project_root && $("rootInput")) {
            $("rootInput").value = prep.project_root;
        }
        newChat();
        showMsg("runMsg", "", "Боевой тест: новый чат, 4 промпта подряд…");
        for (let i = 0; i < prompts.length; i++) {
            showMsg("runMsg", "", `Боевой тест ${i + 1}/${prompts.length}: ${prompts[i].slice(0, 80)}`);
            const ok = await runAgent(prompts[i]);
            if (!ok) return;
            await _waitUntilIdle(15 * 60 * 1000);
        }
        showMsg("runMsg", "success", "Боевой тест: все 4 промпта отправлены. Смотри диалог и output/battle/notes.txt");
    } catch (e) {
        showMsg("runMsg", "danger", "Боевой тест: " + e.message);
    } finally {
        if (btn) btn.disabled = false;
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
    const params = new URLSearchParams(location.search);
    if (params.get("new")) {
        history.replaceState({}, "", "/");
        localStorage.removeItem(_sessionStorageKey());
        await loadSessions("");
    } else {
        await loadSessions();
    }
    $("taskInput")?.addEventListener("keydown", e => {
        if (e.key === "Enter" && !e.shiftKey) {
            e.preventDefault();
            runAgent();
        }
    });
    await pollStatus();
})();
