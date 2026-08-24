// ============================================================================
// LOG PANEL — WebSocket /ws/logs, фильтры, ресайз (ts_piot pattern)
// ============================================================================
(function () {
    const logBox       = document.getElementById("logBox");
    const logContainer = document.getElementById("logContainer");
    const logResizer   = document.getElementById("logResizer");
    const clearLogBtn  = document.getElementById("clearLogBtn");
    const showLogBtn   = document.getElementById("showLogBtn");
    const hideLogBtn   = document.getElementById("hideLogBtn");

    if (!logBox || !logContainer) return;

    let activeLogLevels = new Set(["DEBUG","INFO","SUCCESS","WARNING","ERROR","CRITICAL","COMPLETE"]);
    let LOG_BUFFER = [];

    // ── WebSocket ────────────────────────────────────────────────────────
    function connectLogWS() {
        const proto = location.protocol === "https:" ? "wss:" : "ws:";
        const ws = new WebSocket(`${proto}//${location.host}/ws/logs`);

        ws.onopen = () => {
            const dot = document.getElementById("wsDot");
            if (dot) { dot.className = "ws-dot connected"; }
            const lbl = document.getElementById("wsLabel");
            if (lbl) lbl.textContent = "подключено";
        };

        ws.onmessage = (event) => {
            const raw = event.data;
            LOG_BUFFER.push(raw);
            addLogLine(raw);
        };

        ws.onclose = ws.onerror = () => {
            const dot = document.getElementById("wsDot");
            if (dot) { dot.className = "ws-dot"; }
            const lbl = document.getElementById("wsLabel");
            if (lbl) lbl.textContent = "переподключение...";
            setTimeout(connectLogWS, 1500);
        };
    }

    connectLogWS();

    // ── Rendering ────────────────────────────────────────────────────────
    function isAtBottom() {
        return logBox.scrollTop + logBox.clientHeight >= logBox.scrollHeight - 5;
    }

    function addLogLine(raw) {
        const shouldScroll = isAtBottom();
        const match = raw.match(/\|\s*(\w+)\s*\|/);
        const level = match ? match[1] : "INFO";
        if (!activeLogLevels.has(level)) return;

        const div = document.createElement("div");
        div.className = `log-line log-${level}`;
        div.textContent = raw;
        logBox.appendChild(div);
        if (shouldScroll) logBox.scrollTop = logBox.scrollHeight;
    }

    function rebuildLogBox() {
        logBox.innerHTML = "";
        LOG_BUFFER.forEach(addLogLine);
    }

    // ── Filters ──────────────────────────────────────────────────────────
    document.querySelectorAll(".log-filter").forEach(cb => {
        cb.addEventListener("change", () => {
            if (cb.checked) activeLogLevels.add(cb.value);
            else activeLogLevels.delete(cb.value);
            rebuildLogBox();
        });
    });

    // ── Toolbar buttons ──────────────────────────────────────────────────
    if (clearLogBtn) {
        clearLogBtn.onclick = async () => {
            await fetch("/clear_logs", { method: "POST" });
            LOG_BUFFER = [];
            logBox.innerHTML = "";
        };
    }

    if (showLogBtn) {
        showLogBtn.onclick = () => {
            logContainer.style.display = "flex";
            showLogBtn.style.display = "none";
            document.body.classList.add("log-open");
        };
    }

    if (hideLogBtn) {
        hideLogBtn.onclick = () => {
            logContainer.style.display = "none";
            if (showLogBtn) showLogBtn.style.display = "block";
            document.body.classList.remove("log-open");
        };
    }

    // ── Resize ───────────────────────────────────────────────────────────
    if (!logResizer) return;
    let resizing = false, startY = 0, startH = 0;

    logResizer.addEventListener("mousedown", e => {
        resizing = true;
        startY = e.clientY;
        startH = logContainer.offsetHeight;
        document.body.style.cursor = "ns-resize";
        e.preventDefault();
    });

    document.addEventListener("mousemove", e => {
        if (!resizing) return;
        const dy = startY - e.clientY;
        logContainer.style.height = Math.max(120, startH + dy) + "px";
    });

    document.addEventListener("mouseup", () => {
        resizing = false;
        document.body.style.cursor = "default";
    });
})();
