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
        failed: "Ошибка", cancelled: "Отменено", rejected: "Отклонено",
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
        renderApproval(d.awaiting_approval ? d.pending_approval : null);
        renderPermission(d.awaiting_permission ? d.pending_permission : null);
        const selected = ($("sessionSelect")?.value || "").trim();
        if (selected) {
            const runningHere = d.status === "running" && selected === d.session_id;
            await loadThread(selected, runningHere);
        }
    } catch (_) {}
}

// ── Approval (execution_mode: "plan" / "manual") ────────────────────────────
function _approvalText(pending) {
    if (!pending) return "";
    if (pending.kind === "plan") {
        const steps = pending.steps || [];
        const files = pending.affected_files || [];
        const summary = (pending.summary || "").trim();
        if (pending.raw) return "Не удалось разобрать план — проверьте вручную.";
        const parts = [];
        if (summary) parts.push(summary);
        if (steps.length) {
            const lines = steps.map(s => `${s.action} ${s.path || s.tool || s.command || ""}`.trim());
            parts.push(`Шаги (${steps.length}):\n${lines.join("\n")}`);
        }
        if (files.length) parts.push("Затронутые файлы: " + files.join(", "));
        if (!parts.length) return "План пуст — шагов нет.";
        return parts.join("\n\n");
    }
    const preview = (pending.content || "").slice(0, 300);
    const previewLine = preview ? `\n${preview}${(pending.content || "").length > 300 ? "…" : ""}` : "";
    return `Шаг ${pending.action || ""} ${pending.path || ""}`.trim() + previewLine;
}

function renderApproval(pending) {
    const card = $("approvalCard");
    const text = $("approvalText");
    if (!card) return;
    if (!pending) {
        card.style.display = "none";
        return;
    }
    if (text) text.textContent = _approvalText(pending);
    card.style.display = "";
}

async function _decideRun(endpoint, busyText) {
    showMsg("runMsg", "", busyText);
    try {
        const r = await fetch(endpoint, { method: "POST" });
        if (!r.ok) {
            const d = await r.json().catch(() => ({}));
            showMsg("runMsg", "danger", d.detail || `Ошибка ${r.status}`);
            return;
        }
        showMsg("runMsg", "", "");
    } catch (e) {
        showMsg("runMsg", "danger", "Ошибка запроса: " + e.message);
    } finally {
        await pollStatus();
    }
}

async function approveRun() {
    await _decideRun("/run/approve", "Одобряю…");
}

async function rejectRun() {
    await _decideRun("/run/reject", "Отклоняю…");
}

// ── Permission (MCP / RUN / sandbox escape) ────────────────────────────────
let _pendingPermissionId = null;

function _permissionText(pending) {
    if (!pending) return "";
    const action = pending.action || "";
    const target = pending.target || "";
    const reason = pending.reason || "";
    const detail = pending.detail || "";
    let text = `${action} ${target}`.trim();
    if (reason) text += `\n${reason}`;
    if (detail) text += `\n${detail}`;
    return text;
}

function renderPermission(pending) {
    const card = $("permissionCard");
    const text = $("permissionText");
    if (!card) return;
    _pendingPermissionId = pending ? pending.request_id : null;
    if (!pending) {
        card.style.display = "none";
        return;
    }
    if (text) text.textContent = _permissionText(pending);
    card.style.display = "";
}

async function decidePermission(decision) {
    const id = _pendingPermissionId;
    if (!id) return;
    showMsg("runMsg", "", "Отправляю решение…");
    try {
        const r = await fetch(`/permission/${id}`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ decision }),
        });
        if (!r.ok) {
            const d = await r.json().catch(() => ({}));
            showMsg("runMsg", "danger", d.detail || `Ошибка ${r.status}`);
            return;
        }
        showMsg("runMsg", "", "");
    } catch (e) {
        showMsg("runMsg", "danger", "Ошибка запроса: " + e.message);
    } finally {
        await pollStatus();
    }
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

const PROJECT_KEY = "artemis.project_root";

function _sessionStorageKey() {
    return "artemis.session." + (($("rootInput")?.value || "").trim());
}

function _rootKey(p) {
    return String(p || "").replace(/\\/g, "/").replace(/\/+$/, "").toLowerCase();
}

function _projectName(root) {
    const parts = String(root || "").replace(/[\\/]+$/, "").split(/[\\/]/).filter(Boolean);
    return parts[parts.length - 1] || root || "";
}

function _rememberProject(root) {
    root = (root || "").trim();
    if (root) localStorage.setItem(PROJECT_KEY, root);
    else localStorage.removeItem(PROJECT_KEY);
}

function _paintProjectSelect(projects) {
    const sel = $("projectSelect");
    if (!sel) return;
    const current = ($("rootInput")?.value || "").trim();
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
    sel.innerHTML = list.map(p => {
        const name = _projectName(p.project_root);
        const label = nameCount[name] > 1 ? `${name} — ${p.project_root}` : name;
        const count = p.session_count ? ` (${p.session_count})` : "";
        return `<option value="${escHtml(p.project_root)}">${escHtml(label + count)}</option>`;
    }).join("");
    const match = list.find(p => _rootKey(p.project_root) === _rootKey(current));
    sel.value = match ? match.project_root : list[0].project_root;
    sel.title = sel.value || "Переключение между репозиториями";
}

async function loadProjects() {
    const sel = $("projectSelect");
    if (!sel) return;
    try {
        const r = await fetch("/projects");
        const d = await r.json();
        _paintProjectSelect(d.projects || []);
    } catch (_) {
        _paintProjectSelect([]);
    }
}

async function onProjectSelected() {
    const root = ($("projectSelect")?.value || "").trim();
    const rootInput = $("rootInput");
    if (rootInput) rootInput.value = root;
    _rememberProject(root);
    await loadSessions();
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
    _rememberProject(root);
    if (!root) {
        if (sel) sel.value = "";
        if (list) list.innerHTML = '<div class="sidebar-sessions-empty">Выберите проект или укажите путь</div>';
        _setThreadTitle("Новый чат");
        renderThread([], false);
        await loadProjects();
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
    } finally {
        await loadProjects();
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
function _looksAbsolute(p) {
    return /^[a-zA-Z]:[\\/]/.test(p) || p.startsWith("\\\\") || p.startsWith("/");
}

async function _applyProjectRoot(path) {
    const rootInput = $("rootInput");
    if (rootInput) rootInput.value = path;
    _rememberProject(path);
    await loadSessions();
}

async function _resolveRootHint(hint) {
    const r = await fetch("/resolve-dir", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ hint }),
    });
    const d = await r.json().catch(() => ({}));
    if (r.ok && d.path) return d.path;
    return "";
}

async function onRootChanged() {
    const raw = ($("rootInput")?.value || "").trim();
    if (raw && !_looksAbsolute(raw)) {
        try {
            const resolved = await _resolveRootHint(raw);
            if (resolved && $("rootInput")) $("rootInput").value = resolved;
        } catch (_) {}
    }
    await loadSessions();
}

async function browseDir() {
    const btn = $("browseDirBtn");
    if (btn) btn.disabled = true;
    const initial = ($("rootInput")?.value || "").trim();
    try {
        const r = await fetch("/browse-dir", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ initial }),
        });
        const d = await r.json().catch(() => ({}));
        if (r.status === 501) {
            showMsg("runMsg", "danger", "Системный выбор папки недоступен — укажите полный путь вручную, например C:\\dev\\dsinvent");
            return;
        }
        if (!r.ok) {
            showMsg("runMsg", "danger", d.detail || "Не удалось открыть выбор папки");
            return;
        }
        if (d.cancelled || !d.path) return;
        await _applyProjectRoot(d.path);
    } catch (e) {
        showMsg("runMsg", "danger", "Ошибка выбора папки: " + e.message);
    } finally {
        if (btn) btn.disabled = false;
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
    const executionMode = ($("executionMode")?.value || "").trim();
    if (executionMode) body.execution_mode = executionMode;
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
    const copied = detected.copied || [];
    if (!copied.length) {
        return "Профиль ~/.artemis уже на месте — ничего не перезаписано.";
    }
    return `Добавлено в ~/.artemis: ${copied.length} файл(ов).`;
}

async function refreshAgentRules() {
    const btn = $("refreshRulesBtn");
    if (btn) btn.disabled = true;
    showMsg("runMsg", "", "Проверяю шаблоны ~/.artemis…");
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
        const apiUrl = prep.api_url || "https://api.thecatapi.com/v1/images/search";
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
        const executionMode = $("executionMode");
        if (executionMode && d.agent?.execution_mode) {
            executionMode.value = d.agent.execution_mode;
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
    const saved = localStorage.getItem(PROJECT_KEY);
    if (saved && $("rootInput")) $("rootInput").value = saved;
    const raw = ($("rootInput")?.value || "").trim();
    if (raw && !_looksAbsolute(raw)) {
        try {
            const resolved = await _resolveRootHint(raw);
            if (resolved && $("rootInput")) $("rootInput").value = resolved;
        } catch (_) {}
    }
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
