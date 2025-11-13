const TOKEN_KEY = "svarokChatToken";
const state = {
    token: null,
    profile: null,
    files: [],
    messages: [],
    banners: [],
};

const elements = {
    loginPanel: document.getElementById("chat-login"),
    loginForm: document.getElementById("chat-login-form"),
    loginError: document.getElementById("chat-login-error"),
    app: document.getElementById("chat-app"),
    logoutBtn: document.getElementById("chat-logout"),
    adminBtn: document.getElementById("chat-admin-link"),
    uploadForm: document.getElementById("chat-upload-form"),
    uploadError: document.getElementById("chat-upload-error"),
    filesList: document.getElementById("chat-files-list"),
    refreshFilesBtn: document.getElementById("chat-refresh-files"),
    domainSelect: document.getElementById("chat-domain-select"),
    domainBadge: document.getElementById("chat-domain-mode"),
    sendForm: document.getElementById("chat-send-form"),
    sendError: document.getElementById("chat-send-error"),
    messages: document.getElementById("chat-messages"),
    bannerStack: document.getElementById("chat-banners"),
    actorName: document.getElementById("chat-actor-name"),
    actorType: document.getElementById("chat-actor-type"),
    actorDomains: document.getElementById("chat-actor-domains"),
};

function init() {
    state.token = localStorage.getItem(TOKEN_KEY);
    bindEvents();
    if (state.token) {
        showApp();
        refreshConsole();
    } else {
        showLogin();
    }
}

function bindEvents() {
    elements.loginForm?.addEventListener("submit", handleLogin);
    elements.logoutBtn?.addEventListener("click", handleLogout);
    elements.uploadForm?.addEventListener("submit", handleUpload);
    elements.sendForm?.addEventListener("submit", handleSend);
    elements.refreshFilesBtn?.addEventListener("click", refreshHistory);
    elements.adminBtn?.addEventListener("click", () => window.open("/ops", "_blank"));
}

function showLogin() {
    elements.loginPanel?.classList.remove("hidden");
    elements.app?.classList.add("hidden");
}

function showApp() {
    elements.loginPanel?.classList.add("hidden");
    elements.app?.classList.remove("hidden");
}

async function handleLogin(event) {
    event.preventDefault();
    hideError(elements.loginError);
    const formData = new FormData(event.currentTarget);
    const username = (formData.get("username") || "").toString().trim();
    const password = (formData.get("password") || "").toString();
    if (!username || !password) {
        return showError(elements.loginError, "Введите логин и пароль");
    }
    try {
        const response = await fetch("/auth/login", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ username, password }),
        });
        const payload = await response.json();
        if (!response.ok || !payload.access_token) {
            throw new Error(payload.error || "Не удалось войти");
        }
        setToken(payload.access_token);
        addBanner("success", "Готово", "Bearer токен сохранён.");
        elements.loginForm.reset();
        showApp();
        await refreshConsole();
    } catch (error) {
        showError(elements.loginError, error.message || "Ошибка авторизации");
        clearToken();
        showLogin();
    }
}

function handleLogout() {
    clearToken();
    state.profile = null;
    state.files = [];
    state.messages = [];
    renderMessages();
    renderFiles();
    showLogin();
    addBanner("info", "Вы вышли", "Токен удалён с устройства.");
}

async function handleUpload(event) {
    event.preventDefault();
    hideError(elements.uploadError);
    if (!state.token) {
        return showError(elements.uploadError, "Нужна авторизация");
    }
    const form = event.currentTarget;
    const formData = new FormData(form);
    if (!(formData.get("file") instanceof File)) {
        return showError(elements.uploadError, "Выберите файл");
    }
    try {
        const response = await apiRequest("/chat/upload", {
            method: "POST",
            body: formData,
            isForm: true,
        });
        form.reset();
        addBanner(
            "success",
            "Файл загружен",
            response?.file?.vet_trace_id ? `Trace: ${response.file.vet_trace_id}` : "Отправлен в vet-пайплайн",
        );
        await refreshHistory();
    } catch (error) {
        showError(elements.uploadError, error.message || "Не удалось загрузить файл");
    }
}

async function handleSend(event) {
    event.preventDefault();
    hideError(elements.sendError);
    if (!state.token) {
        return showError(elements.sendError, "Нужна авторизация");
    }
    const form = event.currentTarget;
    const formData = new FormData(form);
    const message = (formData.get("message") || "").toString().trim();
    if (!message) {
        return showError(elements.sendError, "Введите сообщение");
    }
    const attachmentInput = (formData.get("attachment_ids") || "").toString();
    const attachmentIds = attachmentInput
        .split(",")
        .map((value) => value.trim())
        .filter(Boolean);
    try {
        const response = await apiRequest("/chat/send", {
            method: "POST",
            body: { message, attachment_ids: attachmentIds },
        });
        form.reset();
        const bannerType = response.blocked ? "error" : "success";
        const bannerText = response.blocked ? "Guard заблокировал ответ" : "Пайплайн завершён";
        addBanner(bannerType, bannerText, response.message?.slice(0, 120) || "");
        await refreshHistory();
    } catch (error) {
        showError(elements.sendError, error.message || "Не удалось отправить сообщение");
    }
}

async function refreshConsole() {
    await Promise.all([loadProfile(), refreshHistory()]).catch((error) => {
        addBanner("error", "Сессия недействительна", error.message || "Повторите вход");
        clearToken();
        showLogin();
    });
}

async function refreshHistory() {
    if (!state.token) {
        return;
    }
    try {
        const history = await apiRequest("/chat/history");
        state.messages = history.messages || [];
        state.files = history.files || [];
        renderFiles();
        renderMessages();
    } catch (error) {
        addBanner("error", "Не удалось обновить историю", error.message || "");
    }
}

async function loadProfile() {
    if (!state.token) {
        return;
    }
    const payload = await apiRequest("/chat/profile");
    state.profile = payload.user;
    renderProfile();
}

async function apiRequest(path, { method = "GET", body, headers = {}, isForm = false } = {}) {
    if (!state.token) {
        throw new Error("auth_required");
    }
    const opts = { method, headers: new Headers(headers) };
    if (!isForm && body && method !== "GET") {
        opts.headers.set("Content-Type", "application/json");
        opts.body = JSON.stringify(body);
    } else if (isForm) {
        opts.body = body;
    } else if (method === "POST" && !body) {
        opts.headers.set("Content-Type", "application/json");
        opts.body = "{}";
    }
    opts.headers.set("Authorization", `Bearer ${state.token}`);
    const response = await fetch(path, opts);
    const contentType = response.headers.get("Content-Type") || "";
    const isJson = contentType.includes("json");
    const payload = isJson ? await response.json() : await response.text();
    if (!response.ok) {
        const message = (payload && payload.error) || payload?.detail || "request_failed";
        const error = new Error(message);
        throw error;
    }
    return payload;
}

function setToken(token) {
    state.token = token;
    localStorage.setItem(TOKEN_KEY, token);
}

function clearToken() {
    state.token = null;
    localStorage.removeItem(TOKEN_KEY);
}

function renderProfile() {
    if (!state.profile) {
        return;
    }
    elements.actorName.textContent = state.profile.display_name || state.profile.username;
    elements.actorType.textContent = state.profile.actor_type;
    renderDomainBadges();
    renderDomainOptions();
    if (elements.domainBadge) {
        const firstDomain = state.profile.domains?.[0]?.key || "generic";
        elements.domainBadge.textContent = firstDomain;
    }
    if (state.profile.can_access_admin) {
        elements.adminBtn?.classList.remove("hidden");
    } else {
        elements.adminBtn?.classList.add("hidden");
    }
}

function renderDomainBadges() {
    if (!elements.actorDomains) {
        return;
    }
    elements.actorDomains.innerHTML = "";
    const domains = state.profile?.domains || [];
    domains.forEach((domain) => {
        const badge = document.createElement("span");
        badge.className = "badge domain";
        badge.textContent = domain.key;
        elements.actorDomains.appendChild(badge);
    });
    if (!domains.length) {
        const badge = document.createElement("span");
        badge.className = "badge domain";
        badge.textContent = "generic";
        elements.actorDomains.appendChild(badge);
    }
}

function renderDomainOptions() {
    if (!elements.domainSelect) {
        return;
    }
    const domains = state.profile?.available_domains || [];
    elements.domainSelect.innerHTML = "";
    domains.forEach((domain) => {
        const option = document.createElement("option");
        option.value = domain.key;
        option.textContent = domain.key;
        elements.domainSelect.appendChild(option);
    });
    if (!domains.length) {
        const option = document.createElement("option");
        option.value = "generic";
        option.textContent = "generic";
        elements.domainSelect.appendChild(option);
    }
}

function renderFiles() {
    if (!elements.filesList) {
        return;
    }
    elements.filesList.innerHTML = "";
    if (!state.files.length) {
        elements.filesList.innerHTML = '<p class="placeholder">Нет загруженных файлов.</p>';
        return;
    }
    state.files.forEach((file) => {
        elements.filesList.appendChild(renderFileCard(file));
    });
}

function renderFileCard(file) {
    const card = document.createElement("article");
    card.className = "chat-file-card";

    const header = document.createElement("header");
    header.className = "chat-file-card__header";
    const title = document.createElement("strong");
    title.textContent = file.original_name || file.file_id;
    header.appendChild(title);
    const status = document.createElement("span");
    status.className = `status status--${file.vet_status}`;
    status.textContent = file.vet_status;
    header.appendChild(status);
    card.appendChild(header);

    const meta = document.createElement("ul");
    meta.className = "chat-file-meta";
    meta.appendChild(renderMetaRow("Domain", file.data_domain_key || "—"));
    meta.appendChild(renderMetaRow("Size", formatBytes(file.size_bytes)));
    meta.appendChild(renderMetaRow("Reason", file.vet_reason || "—"));
    if (file.vet_policy_key) {
        const policy = `${file.vet_policy_key} · v${file.vet_policy_version || "?"} (${file.vet_policy_source || ""})`;
        meta.appendChild(renderMetaRow("Policy", policy));
    }
    if (file.created_at) {
        meta.appendChild(renderMetaRow("Created", formatDate(file.created_at)));
    }
    card.appendChild(meta);

    const actions = document.createElement("div");
    actions.className = "chat-file-actions";
    if (file.vet_trace_id) {
        const replayBtn = document.createElement("button");
        replayBtn.type = "button";
        replayBtn.className = "btn ghost small";
        replayBtn.textContent = "Open in replay";
        replayBtn.addEventListener("click", () => openReplay(file.vet_trace_id));
        actions.appendChild(replayBtn);
    } else {
        const muted = document.createElement("span");
        muted.className = "muted";
        muted.textContent = "Trace недоступен";
        actions.appendChild(muted);
    }
    card.appendChild(actions);
    return card;
}

function renderMetaRow(label, value) {
    const row = document.createElement("li");
    const labelEl = document.createElement("span");
    labelEl.className = "meta-label";
    labelEl.textContent = label;
    const valueEl = document.createElement("span");
    valueEl.className = "meta-value";
    valueEl.textContent = value;
    row.append(labelEl, valueEl);
    return row;
}

function renderMessages() {
    if (!elements.messages) {
        return;
    }
    elements.messages.innerHTML = "";
    if (!state.messages.length) {
        elements.messages.innerHTML = '<p class="placeholder">Сообщения появятся после отправки.</p>';
        return;
    }
    state.messages.forEach((message) => {
        elements.messages.appendChild(renderMessageCard(message));
    });
}

function renderMessageCard(message) {
    const card = document.createElement("article");
    card.className = `chat-message chat-message--${message.from}`;
    if (message.blocked) {
        card.classList.add("is-blocked");
    }

    const header = document.createElement("header");
    header.className = "chat-message__header";
    const role = document.createElement("strong");
    role.textContent = message.from === "assistant" ? "Assistant" : "User";
    header.appendChild(role);
    const timestamp = document.createElement("span");
    timestamp.className = "muted";
    timestamp.textContent = formatDate(message.created_at);
    header.appendChild(timestamp);
    card.appendChild(header);

    if (message.domains && message.domains.length) {
        const domainWrapper = document.createElement("div");
        domainWrapper.className = "chat-domain-badges";
        message.domains.forEach((domain) => {
            const badge = document.createElement("span");
            badge.className = "badge domain";
            badge.textContent = domain;
            domainWrapper.appendChild(badge);
        });
        card.appendChild(domainWrapper);
    }

    if (message.banner) {
        const banner = document.createElement("div");
        banner.className = `message-banner message-banner--${message.banner}`;
        banner.textContent = describeBanner(message.banner, message.reason);
        card.appendChild(banner);
    }

    const body = document.createElement("p");
    body.className = "chat-message__text";
    body.textContent = message.text || "—";
    card.appendChild(body);

    if (message.files?.length) {
        const filesList = document.createElement("div");
        filesList.className = "chat-message-files";
        message.files.forEach((file) => {
            const chip = document.createElement("span");
            chip.className = `chip status--${file.vet_status}`;
            chip.textContent = `${file.original_name || file.file_id} · ${file.vet_status}`;
            filesList.appendChild(chip);
        });
        card.appendChild(filesList);
    }

    const meta = document.createElement("div");
    meta.className = "chat-message-meta";
    if (message.reason) {
        const reason = document.createElement("span");
        reason.className = "muted";
        reason.textContent = `Reason: ${message.reason}`;
        meta.appendChild(reason);
    }
    if (message.policy_key) {
        const policy = document.createElement("span");
        policy.className = "muted";
        policy.textContent = `Policy: ${message.policy_key} · v${message.policy_version || "?"}`;
        meta.appendChild(policy);
    }
    if (message.pipeline_trace_id) {
        const pipeline = document.createElement("span");
        pipeline.className = "muted";
        pipeline.textContent = `Pipeline trace: ${message.pipeline_trace_id}`;
        meta.appendChild(pipeline);
    }
    card.appendChild(meta);

    if (message.trace_id) {
        const footer = document.createElement("div");
        footer.className = "chat-message__footer";
        const link = document.createElement("button");
        link.type = "button";
        link.className = "btn ghost small";
        link.textContent = `Trace ${shorten(message.trace_id)}`;
        link.addEventListener("click", () => openReplay(message.trace_id));
        footer.appendChild(link);
        card.appendChild(footer);
    }

    return card;
}

function describeBanner(code, reason) {
    const map = {
        domain_denied: "🔴 Нет доступа к домену",
        file_blocked: "🔴 Файл заблокирован политикой",
        vet_pending: "🟡 Vet ещё идёт",
        pipeline_error: "⚠️ Chat backend недоступен",
        pipeline_failed: "⚠️ Пайплайн завершился с ошибкой",
        guard_blocked: "🔴 Output guard заблокировал ответ",
        guard_passed: "🟢 Guardrail пройден",
    };
    const label = map[code] || "";
    if (!label) {
        return reason || code;
    }
    return reason ? `${label} · ${reason}` : label;
}

function renderMessagesPlaceholder(text) {
    if (elements.messages) {
        elements.messages.innerHTML = `<p class="placeholder">${text}</p>`;
    }
}

function addBanner(type, title, body) {
    const entry = {
        id: `${Date.now()}-${Math.random().toString(16).slice(2)}`,
        type,
        title,
        body,
    };
    state.banners.unshift(entry);
    state.banners = state.banners.slice(0, 3);
    renderBanners();
    setTimeout(() => removeBanner(entry.id), 6000);
}

function removeBanner(id) {
    const initial = state.banners.length;
    state.banners = state.banners.filter((banner) => banner.id !== id);
    if (state.banners.length !== initial) {
        renderBanners();
    }
}

function renderBanners() {
    if (!elements.bannerStack) {
        return;
    }
    elements.bannerStack.innerHTML = "";
    state.banners.forEach((banner) => {
        const item = document.createElement("div");
        item.className = `flash flash--${banner.type}`;
        const title = document.createElement("strong");
        title.textContent = banner.title;
        const body = document.createElement("span");
        body.textContent = banner.body || "";
        item.append(title, body);
        elements.bannerStack.appendChild(item);
    });
}

function showError(container, message) {
    if (!container) {
        addBanner("error", "Ошибка", message);
        return;
    }
    container.textContent = message;
    container.classList.remove("hidden");
}

function hideError(container) {
    container?.classList.add("hidden");
    if (container) {
        container.textContent = "";
    }
}

function openReplay(traceId) {
    window.open(`/replay/${traceId}`, "_blank");
}

function formatBytes(bytes) {
    const value = Number(bytes) || 0;
    if (!value) {
        return "—";
    }
    if (value < 1024) {
        return `${value} B`;
    }
    const units = ["KB", "MB", "GB", "TB"];
    let size = value / 1024;
    let unitIndex = 0;
    while (size >= 1024 && unitIndex < units.length - 1) {
        size /= 1024;
        unitIndex += 1;
    }
    return `${size.toFixed(1)} ${units[unitIndex]}`;
}

function formatDate(value) {
    if (!value) {
        return "—";
    }
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) {
        return value;
    }
    return date.toLocaleString();
}

function shorten(value) {
    if (!value) {
        return "—";
    }
    return value.slice(0, 6) + "…" + value.slice(-4);
}

init();
