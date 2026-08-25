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
        change_plan:  ["fa-list-check",       "Формирую план изменений для одобрения…"],
        change_plan_retry: ["fa-rotate",      "План был только чтением — запрашиваю предложение правок…"],
        final:        ["fa-pen-to-square",    "Готовлю итоговый отчёт…"],
        classify:     ["fa-crosshairs",       "Определяю сложность задачи…"],
        compress:     ["fa-compress",         "Сжимаю лог выполнения…"],
    };

    function render(kind, data) {
        switch (kind) {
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

            case "ERROR": {
                const text = `Ошибка: ${data.message || ""}`;
                addLine("fa-triangle-exclamation", "feed-error", escHtml(text), text);
                break;
            }

            case "RUN_CANCELLED": {
                const text = "Остановлено пользователем";
                addLine("fa-hand", "feed-cancelled", escHtml(text), text);
                break;
            }

            case "RUN_REJECTED": {
                const text = "Отклонено пользователем";
                addLine("fa-hand", "feed-cancelled", escHtml(text), text);
                break;
            }

            case "ERROR_RECOVERY_ATTEMPT": {
                const text = `Ошибка при выполнении (${data.path || data.action || ""}): ${data.reason || ""} — ` +
                    `прошу модель предложить восстановление (попытка ${data.attempt}/${data.max_attempts})`;
                addLine("fa-life-ring", "feed-error", escHtml(text), text);
                break;
            }

            case "APPROVAL_REQUESTED": {
                const label = data.kind === "plan" ? "план" : `шаг ${data.action || ""} ${data.path || ""}`;
                const text = `Жду подтверждения: ${label}`;
                addLine("fa-hand-point-up", "feed-llm", escHtml(text), text);
                break;
            }

            case "PERMISSION_REQUEST": {
                const text = `Нужно разрешение: ${data.action || ""} ${data.target || ""}`.trim();
                addLine("fa-shield-halved", "feed-llm", escHtml(text), text);
                if (typeof pollStatus === "function") pollStatus();
                break;
            }

            default:
                break; // steps, file reads, SESSION_END — conversation thread is the user-facing history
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
