// ============================================================================
// LIVE ACTION FEED — WebSocket /ws/events → human-readable action list
// Presentation-only: backend events stay generic {kind, data}, all the
// Russian-language mapping to icons/text lives here.
// ============================================================================
(function () {
    const feedList     = document.getElementById("feedList");
    const feedStatus    = document.getElementById("feedStatus");
    const currentAction = document.getElementById("currentAction");
    if (!feedList) return;

    let hasContent = false;

    function escHtml(t) {
        return String(t).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
    }

    function path(p) {
        return `<span class="feed-path">${escHtml(p || "")}</span>`;
    }

    function setConnLabel(text) {
        if (feedStatus) feedStatus.textContent = text;
    }

    function isAtBottom() {
        return feedList.scrollTop + feedList.clientHeight >= feedList.scrollHeight - 8;
    }

    function addLine(iconClass, cls, html, plainText) {
        if (!hasContent) {
            feedList.innerHTML = "";
            hasContent = true;
        }
        const shouldScroll = isAtBottom();
        const row = document.createElement("div");
        row.className = `feed-line${cls ? " " + cls : ""}`;
        row.innerHTML = `<i class="fas ${iconClass}"></i><span class="feed-text">${html}</span>`;
        feedList.appendChild(row);
        if (shouldScroll) feedList.scrollTop = feedList.scrollHeight;
        if (currentAction) currentAction.textContent = plainText;
    }

    const PHASE_LABELS = {
        file_request: ["fa-magnifying-glass", "Подбираю файлы для контекста…"],
        plan:         ["fa-comment-dots",     "Генерирую план…"],
        plan_retry:   ["fa-rotate",           "Повторная попытка плана (контекст был слишком большим)…"],
        final:        ["fa-pen-to-square",    "Готовлю итоговый отчёт…"],
        classify:     ["fa-crosshairs",       "Определяю сложность задачи…"],
        compress:     ["fa-compress",         "Сжимаю лог выполнения…"],
    };

    function render(kind, data) {
        switch (kind) {
            case "TOOL_CALL":
                if (data.tool === "read_file") {
                    addLine("fa-file-lines", "", `Читаю ${path(data.path)}`, `Читаю ${data.path}`);
                } else if (data.tool === "write_file") {
                    addLine("fa-pen", "", `Пишу ${path(data.path)}`, `Пишу ${data.path}`);
                } else if (data.tool === "compile_check") {
                    addLine("fa-check-circle", "", `Проверяю синтаксис: ${path(data.path)}`, `Проверяю синтаксис: ${data.path}`);
                } else if (data.tool === "use_mcp_tool") {
                    addLine("fa-plug", "", `MCP: ${escHtml(data.path)} @ ${escHtml(data.server)}`,
                        `MCP: ${data.path} @ ${data.server}`);
                }
                break;

            case "LLM_CALL_START": {
                const entry = PHASE_LABELS[data.phase];
                if (entry) addLine(entry[0], "feed-llm", entry[1], entry[1]);
                break;
            }

            case "LLM_CALL_END":
                if (!data.ok) {
                    const text = `Ошибка LLM (попытка ${data.attempt}/${data.max_attempts || "?"}): ${data.error || ""}`;
                    addLine("fa-triangle-exclamation", "feed-error", escHtml(text), text);
                }
                break;

            case "EXEC_STEP_FAILED": {
                const text = `Ошибка на шаге ${data.action} ${data.path} — ${data.reason || ""}`;
                addLine("fa-triangle-exclamation", "feed-error",
                    `Ошибка на шаге ${escHtml(data.action)} ${path(data.path)} — ${escHtml(data.reason || "")}`, text);
                break;
            }

            case "CONTEXT_TRUNCATED":
                addLine("fa-scissors", "", `Файл ${path(data.path)} обрезан по лимиту контекста`,
                    `Файл ${data.path} обрезан по лимиту контекста`);
                break;

            case "COMPILE_CHECK_DONE": {
                const results = data.results || [];
                if (data.all_ok) {
                    const text = `Проверка синтаксиса: ${results.length} файл(ов) OK`;
                    addLine("fa-check-circle", "feed-success", escHtml(text), text);
                } else {
                    const bad = results.filter(r => !r.ok).map(r => r.path).join(", ");
                    const text = `Проверка синтаксиса не пройдена: ${bad}`;
                    addLine("fa-triangle-exclamation", "feed-error", escHtml(text), text);
                }
                break;
            }

            case "ERROR": {
                const text = `Ошибка: ${data.message || ""}`;
                addLine("fa-triangle-exclamation", "feed-error", escHtml(text), text);
                break;
            }

            case "SESSION_END": {
                const text = `Готово — ${data.summary || ""}`;
                addLine("fa-flag-checkered", "feed-success", escHtml(text), text);
                break;
            }

            case "REPAIR_ATTEMPT": {
                const text = `Повтор (${data.response_type}) ${data.attempt}/${data.max_attempts} — ${data.reason || ""}`;
                addLine("fa-rotate", "feed-cancelled", escHtml(text), text);
                break;
            }

            case "RUN_CANCELLED": {
                const text = "Остановлено пользователем";
                addLine("fa-hand", "feed-cancelled", escHtml(text), text);
                break;
            }

            case "CONTEXT_ENV_DETECTED": {
                const n = (data.found || []).length;
                const text = n
                    ? `Обнаружено окружение агентов: ${data.found.join(", ")}`
                    : "Окружение других агентов не обнаружено — использую собственный профиль ~/.artemis";
                addLine("fa-magnifying-glass-chart", "", escHtml(text), text);
                break;
            }

            case "CONTEXT_LAYERS_LOADED": {
                if (!data.canon_sources?.length && !data.skills_selected?.length) break;
                const parts = [];
                if (data.canon_sources?.length) parts.push(`канон: ${data.canon_sources.join(" + ")}`);
                if (data.skills_selected?.length) parts.push(`skills: ${data.skills_selected.join(", ")}`);
                const text = `Контекст загружен — ${parts.join(" · ")}`;
                addLine("fa-book-open", "", escHtml(text), text);
                break;
            }

            default:
                break; // STEP_START/STEP_DONE/TOOL_RESULT/REASONING_SUMMARY — full detail stays in the log panel
        }
    }

    function reset() {
        feedList.innerHTML = `<div class="feed-empty text-muted">Пока нет действий — запустите задачу.</div>`;
        hasContent = false;
        if (currentAction) currentAction.textContent = "";
    }

    function connect() {
        const proto = location.protocol === "https:" ? "wss:" : "ws:";
        const ws = new WebSocket(`${proto}//${location.host}/ws/events`);

        ws.onopen = () => setConnLabel("подключено");
        ws.onmessage = (event) => {
            try {
                const msg = JSON.parse(event.data);
                render(msg.kind, msg.data || {});
            } catch (_) { /* ignore malformed frames */ }
        };
        ws.onclose = ws.onerror = () => {
            setConnLabel("переподключение...");
            setTimeout(connect, 1500);
        };
    }

    connect();
    window.ArtemisFeed = { reset };
})();
