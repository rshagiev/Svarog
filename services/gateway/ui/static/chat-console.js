const TOKEN_KEY = "svarokChatToken";
const DEFAULT_PERSONA_KEY = "default";

const state = {
    token: null,
    profile: null,
    sessions: [],
    currentSessionId: null,
    messages: [],
    attachments: [],
    banners: [],
    personas: [],
    sessionsEnabled: true,
    currentPersonaKey: DEFAULT_PERSONA_KEY,
};

const elements = {
    app: document.getElementById("chat-app"),
    loginCard: document.getElementById("chat-login"),
    loginForm: document.getElementById("chat-login-form"),
    loginError: document.getElementById("chat-login-error"),
    sessionsPanel: document.getElementById("chat-sessions-panel"),
    sessionsList: document.getElementById("chat-sessions"),
    newSessionBtn: document.getElementById("chat-new-session-btn"),
    personaSelect: document.getElementById("chat-persona-select"),
    actorName: document.getElementById("chat-actor-name"),
    logoutBtn: document.getElementById("chat-logout"),
    emptyState: document.getElementById("chat-empty-state"),
    thread: document.getElementById("chat-thread"),
    messages: document.getElementById("chat-messages"),
    bannerStack: document.getElementById("chat-banners"),
    sendForm: document.getElementById("chat-send-form"),
    sendError: document.getElementById("chat-send-error"),
    attachments: document.getElementById("chat-attachments"),
    fileInput: document.getElementById("chat-file-input"),
    attachBtn: document.getElementById("chat-attach-btn"),
    uploadError: document.getElementById("chat-upload-error"),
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
    elements.newSessionBtn?.addEventListener("click", handleNewSession);
    elements.personaSelect?.addEventListener("change", handlePersonaChange);
    elements.sendForm?.addEventListener("submit", handleSend);
    elements.attachBtn?.addEventListener("click", triggerFilePicker);
    elements.fileInput?.addEventListener("change", handleAttachmentSelect);
}

function showLogin() {
    elements.loginCard?.classList.remove("hidden");
    elements.sessionsPanel?.classList.add("hidden");
    elements.logoutBtn?.classList.add("hidden");
    elements.personaSelect?.classList.add("hidden");
    renderEmptyState();
}

function showApp() {
    elements.loginCard?.classList.add("hidden");
    elements.sessionsPanel?.classList.remove("hidden");
    elements.logoutBtn?.classList.remove("hidden");
    renderPersonaSelect();
    renderEmptyState();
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
        elements.loginForm?.reset();
        showApp();
        await refreshConsole();
        addBanner("success", "Готово", "Вы в системе");
    } catch (error) {
        showError(elements.loginError, error.message || "Ошибка авторизации");
        clearToken();
        showLogin();
    }
}

function handleLogout() {
    clearToken();
    state.profile = null;
    state.sessions = [];
    state.messages = [];
    state.attachments = [];
    state.personas = [];
    state.currentPersonaKey = DEFAULT_PERSONA_KEY;
    renderSessions();
    renderMessages();
    renderAttachments();
    renderPersonaSelect();
    showLogin();
    addBanner("info", "Вы вышли", "Токен удалён");
}

async function handleNewSession() {
    if (!state.token) {
        return addBanner("error", "Нужна авторизация", "Войдите, чтобы создать чат");
    }
    if (!state.sessionsEnabled) {
        return addBanner("warning", "Списки недоступны", "Работаем в одиночном режиме");
    }
    try {
        if (elements.newSessionBtn) {
            elements.newSessionBtn.disabled = true;
        }
        const session = await createSessionRequest("Новый чат", state.currentPersonaKey);
        if (!session?.id) {
            throw new Error("chat_session_create_failed");
        }
        state.sessions = [session, ...state.sessions.filter((item) => item.id !== session.id)];
        renderSessions();
        await selectSession(session.id);
    } catch (error) {
        addBanner("error", "Не удалось создать чат", error.message || "");
    } finally {
        if (elements.newSessionBtn) {
            elements.newSessionBtn.disabled = !state.sessionsEnabled;
        }
    }
}

async function handleSessionDelete(session) {
    if (!state.token || !state.sessionsEnabled || !session?.id) {
        return;
    }
    const title = session.title || "чат";
    if (!confirm(`Удалить чат "${title}"?`)) {
        return;
    }
    const wasActive = state.currentSessionId === session.id;
    try {
        await apiRequest(`/chat/sessions/${session.id}`, { method: "DELETE" });
        if (wasActive) {
            state.currentSessionId = null;
            state.messages = [];
            renderMessages();
            renderEmptyState();
        }
        await loadSessions();
        if (!state.currentSessionId) {
            await ensureActiveSession();
        }
        addBanner("info", "Чат удалён", title);
    } catch (error) {
        addBanner("error", "Не удалось удалить чат", error.message || "");
    }
}

async function handlePersonaChange(event) {
    const select = event.currentTarget;
    const desiredKey = resolvePersonaKey(select?.value);
    if (!state.token) {
        select.value = state.currentPersonaKey;
        return;
    }
    if (!state.currentSessionId) {
        setCurrentPersonaKey(desiredKey);
        return;
    }
    if (desiredKey === state.currentPersonaKey) {
        return;
    }
    select.disabled = true;
    try {
        const response = await apiRequest(`/chat/sessions/${state.currentSessionId}`, {
            method: "PATCH",
            body: { persona_key: desiredKey },
        });
        const updated = normalizeSession(response.session);
        if (updated?.id) {
            state.sessions = state.sessions.map((session) => (session.id === updated.id ? updated : session));
        }
        setCurrentPersonaKey(updated?.persona_key || desiredKey);
        renderSessions();
        addBanner("success", "Персона обновлена", resolvePersonaLabel(state.currentPersonaKey));
    } catch (error) {
        addBanner("error", "Не удалось сменить персону", error.message || "");
        select.value = state.currentPersonaKey;
    } finally {
        select.disabled = !state.currentSessionId;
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
    try {
        let sessionId = null;
        if (state.sessionsEnabled) {
            sessionId = await ensureActiveSession();
        }
        const attachmentIds = getReadyAttachmentIds();
        const payload = { message, attachment_ids: attachmentIds };
        if (sessionId) {
            payload.session_id = sessionId;
        }
        const response = await apiRequest("/chat/send", {
            method: "POST",
            body: payload,
        });
        form.reset();
        state.attachments = [];
        renderAttachments();
        const bannerType = response.blocked ? "warning" : "success";
        const bannerText = response.blocked ? "Guard заблокировал ответ" : "Сообщение отправлено";
        addBanner(bannerType, bannerText, response.reason || "");
        await refreshHistory({ sessionId: sessionId || state.currentSessionId, allowFallback: !sessionId });
        if (state.sessionsEnabled) {
            loadSessions().catch(() => {
                /* ignore background errors */
            });
        }
    } catch (error) {
        showError(elements.sendError, error.message || "Не удалось отправить сообщение");
    }
}

function triggerFilePicker() {
    if (!state.token) {
        addBanner("error", "Нужна авторизация", "Войдите, чтобы прикрепить файл");
        return;
    }
    elements.fileInput?.click();
}

async function handleAttachmentSelect(event) {
    hideError(elements.uploadError);
    const input = event.currentTarget;
    const file = input.files?.[0];
    if (!file) {
        return;
    }
    input.value = "";
    const placeholderId = addAttachmentPlaceholder(file);
    try {
        await uploadAttachment(file, placeholderId);
    } catch (error) {
        updateAttachment(placeholderId, { status: "error", error: error.message || "upload_failed" });
        showError(elements.uploadError, error.message || "Не удалось загрузить файл");
    }
}

async function uploadAttachment(file, attachmentId) {
    if (!state.token) {
        throw new Error("Нужна авторизация");
    }
    let sessionId = null;
    if (state.sessionsEnabled) {
        sessionId = await ensureActiveSession();
    }
    const formData = new FormData();
    formData.append("file", file);
    formData.append("data_domain_key", resolveDefaultDomainKey());
    if (sessionId) {
        formData.append("session_id", sessionId);
    }
    const response = await apiRequest("/chat/upload", {
        method: "POST",
        body: formData,
        isForm: true,
    });
    updateAttachment(attachmentId, {
        status: "ready",
        fileId: response.file_id,
        vetStatus: response.vet_status || response.file?.vet_status,
    });
    hideError(elements.uploadError);
    addBanner("info", "Файл загружен", file.name);
}

function resolveDefaultDomainKey() {
    const primaryDomain = state.profile?.domains?.[0]?.key;
    return primaryDomain || "generic";
}

async function refreshConsole() {
    try {
        await loadProfile();
        await initializeSessions();
    } catch (error) {
        addBanner("error", "Сессия недействительна", error.message || "Повторите вход");
        clearToken();
        showLogin();
    }
}

async function loadProfile() {
    if (!state.token) {
        return;
    }
    const payload = await apiRequest("/chat/profile");
    state.profile = payload.user;
    state.personas = Array.isArray(payload.personas) ? payload.personas : [];
    state.profile.default_persona = payload.default_persona || DEFAULT_PERSONA_KEY;
    setCurrentPersonaKey(state.profile.default_persona);
    renderProfile();
}

function renderProfile() {
    if (!elements.actorName) {
        return;
    }
    if (!state.profile) {
        elements.actorName.classList.add("hidden");
        return;
    }
    elements.actorName.textContent = state.profile.display_name || state.profile.username;
    elements.actorName.classList.remove("hidden");
    renderPersonaSelect();
}

function renderPersonaSelect() {
    if (!elements.personaSelect) {
        return;
    }
    const personas = state.personas.length ? state.personas : [{ key: DEFAULT_PERSONA_KEY, label: "Обычный ассистент" }];
    elements.personaSelect.innerHTML = personas
        .map((persona) => `<option value="${persona.key}">${persona.label}</option>`)
        .join("");
    elements.personaSelect.value = state.currentPersonaKey;
    const shouldShow = Boolean(state.token && personas.length);
    elements.personaSelect.classList.toggle("hidden", !shouldShow);
    elements.personaSelect.disabled = !state.currentSessionId;
}

function setCurrentPersonaKey(value) {
    state.currentPersonaKey = resolvePersonaKey(value || state.profile?.default_persona);
    renderPersonaSelect();
}

function resolvePersonaKey(value) {
    if (!value) {
        return DEFAULT_PERSONA_KEY;
    }
    const desired = value.toString();
    const available = state.personas.map((persona) => persona.key);
    if (available.includes(desired)) {
        return desired;
    }
    return DEFAULT_PERSONA_KEY;
}

function resolvePersonaLabel(key) {
    const persona = state.personas.find((entry) => entry.key === key);
    if (persona) {
        return persona.label;
    }
    switch (key) {
        case "accounting_assistant":
            return "Бухгалтерия";
        case "security_analyst":
            return "Безопасность";
        default:
            return "Ассистент";
    }
}

async function initializeSessions() {
    if (!state.token) {
        return;
    }
    if (!state.sessionsEnabled) {
        await refreshHistory({ allowFallback: true });
        return;
    }
    try {
        const sessions = await loadSessions();
        if (sessions.length) {
            const existing = sessions.some((session) => session.id === state.currentSessionId);
            const targetId = existing ? state.currentSessionId : sessions[0].id;
            if (targetId) {
                await selectSession(targetId);
            }
            return;
        }
        const created = await createSessionRequest("Новый чат", state.currentPersonaKey);
        if (created?.id) {
            state.sessions = [created];
            renderSessions();
            await selectSession(created.id);
            return;
        }
        renderEmptyState();
    } catch (error) {
        if (error?.status === 401) {
            throw error;
        }
        const downgraded = disableSessionsFeature();
        if (downgraded) {
            addBanner("warning", "Списки недоступны", error?.message || "Работаем без колонок чатов");
        }
        await refreshHistory({ allowFallback: true });
    }
}

async function loadSessions() {
    if (!state.token || !state.sessionsEnabled) {
        return [];
    }
    const payload = await apiRequest("/chat/sessions");
    const sessions = Array.isArray(payload.sessions) ? payload.sessions : [];
    state.sessions = sessions
        .filter((session) => session && typeof session === "object" && session.id)
        .map((session) => normalizeSession(session));
    renderSessions();
    return state.sessions;
}

function normalizeSession(session) {
    if (!session) {
        return null;
    }
    const normalizedId = session.id ? session.id.toString() : null;
    const personaKey = resolvePersonaKey(session.persona_key || session.personaKey);
    return {
        ...session,
        id: normalizedId,
        persona_key: personaKey,
        persona_label: session.persona_label || resolvePersonaLabel(personaKey),
        preview: session.preview || "",
    };
}

async function ensureActiveSession() {
    if (!state.token || !state.sessionsEnabled) {
        return null;
    }
    if (state.currentSessionId) {
        return state.currentSessionId;
    }
    try {
        const sessions = state.sessions.length ? state.sessions : await loadSessions();
        if (sessions.length) {
            await selectSession(sessions[0].id);
            return state.currentSessionId;
        }
        const created = await createSessionRequest("Новый чат", state.currentPersonaKey);
        if (created?.id) {
            state.sessions = [created, ...state.sessions.filter((session) => session.id !== created.id)];
            renderSessions();
            await selectSession(created.id);
            return state.currentSessionId;
        }
    } catch (error) {
        if (error?.status === 401) {
            throw error;
        }
        const downgraded = disableSessionsFeature();
        if (downgraded) {
            addBanner("warning", "Списки недоступны", error?.message || "Работаем без колонок чатов");
        }
    }
    return null;
}

function disableSessionsFeature() {
    const wasEnabled = state.sessionsEnabled;
    state.sessionsEnabled = false;
    state.sessions = [];
    state.currentSessionId = null;
    renderSessions();
    renderPersonaSelect();
    renderEmptyState();
    return wasEnabled;
}

async function createSessionRequest(title = "Новый чат", personaKey = state.currentPersonaKey || DEFAULT_PERSONA_KEY) {
    if (!state.token) {
        throw new Error("auth_required");
    }
    const payload = await apiRequest("/chat/sessions", {
        method: "POST",
        body: { title, persona_key: personaKey },
    });
    return normalizeSession(payload.session);
}

async function selectSession(sessionId) {
    if (!state.token || !state.sessionsEnabled || !sessionId) {
        return;
    }
    const normalizedId = sessionId.toString();
    if (state.currentSessionId === normalizedId) {
        await refreshHistory({ sessionId: normalizedId });
        return;
    }
    state.currentSessionId = normalizedId;
    const activeSession = state.sessions.find((session) => session.id === normalizedId);
    if (activeSession) {
        setCurrentPersonaKey(activeSession.persona_key);
    }
    renderSessions();
    renderEmptyState();
    renderMessagesPlaceholder("Загружаем историю…");
    await refreshHistory({ sessionId: normalizedId });
}

async function refreshHistory({ sessionId, allowFallback = false } = {}) {
    if (!state.token) {
        return;
    }
    const activeSession = sessionId || state.currentSessionId;
    const canFallback = allowFallback || !state.sessionsEnabled;
    if (!activeSession && !canFallback) {
        renderEmptyState();
        return;
    }
    const query = activeSession ? `?session_id=${encodeURIComponent(activeSession)}` : "";
    try {
        const history = await apiRequest(`/chat/history${query}`);
        state.messages = history.messages || [];
        renderMessages();
        renderEmptyState();
    } catch (error) {
        addBanner("error", "Не удалось обновить историю", error.message || "");
    }
}

function renderSessions() {
    if (!elements.sessionsList) {
        return;
    }
    elements.sessionsList.innerHTML = "";
    if (!state.token) {
        elements.sessionsList.innerHTML = '<p class="placeholder">Войдите, чтобы увидеть чаты.</p>';
        return;
    }
    if (!state.sessions.length) {
        const text = state.sessionsEnabled ? "Создайте новый чат" : "История доступна без колонки";
        elements.sessionsList.innerHTML = `<p class="placeholder">${text}</p>`;
        return;
    }
    state.sessions.forEach((session) => {
        const item = renderSessionItem(session);
        elements.sessionsList.appendChild(item);
    });
    renderEmptyState();
}

function renderSessionItem(session) {
    const wrapper = document.createElement("div");
    wrapper.className = "chat-session-row";
    const button = document.createElement("button");
    button.type = "button";
    button.className = "chat-session-item";
    if (session.id === state.currentSessionId) {
        button.classList.add("is-active");
    }
    const title = document.createElement("p");
    title.className = "chat-session-title";
    title.textContent = session.title || "Без названия";
    button.appendChild(title);
    if (session.preview) {
        const preview = document.createElement("p");
        preview.className = "chat-session-preview";
        preview.textContent = truncate(session.preview, 90);
        button.appendChild(preview);
    }
    const meta = document.createElement("div");
    meta.className = "chat-session-meta";
    const time = document.createElement("span");
    time.textContent = session.last_message_at ? formatDate(session.last_message_at) : "Нет сообщений";
    meta.appendChild(time);
    const persona = document.createElement("span");
    persona.textContent = session.persona_label || resolvePersonaLabel(session.persona_key);
    meta.appendChild(persona);
    button.appendChild(meta);
    button.addEventListener("click", () => selectSession(session.id));
    wrapper.appendChild(button);
    if (state.sessionsEnabled) {
        const deleteBtn = document.createElement("button");
        deleteBtn.type = "button";
        deleteBtn.className = "chat-session-delete";
        deleteBtn.setAttribute("aria-label", `Удалить чат ${session.title || session.id}`);
        deleteBtn.textContent = "×";
        deleteBtn.addEventListener("click", (event) => {
            event.stopPropagation();
            handleSessionDelete(session);
        });
        wrapper.appendChild(deleteBtn);
    }
    return wrapper;
}

function renderMessages() {
    if (!elements.messages) {
        return;
    }
    elements.messages.innerHTML = "";
    if (!state.messages.length) {
        elements.messages.innerHTML = '<p class="placeholder">Сообщения ещё не отправлялись.</p>';
        return;
    }
    state.messages.forEach((message) => {
        elements.messages.appendChild(renderMessageBubble(message));
    });
    elements.messages.scrollTop = elements.messages.scrollHeight;
}

function renderMessageBubble(message) {
    const bubble = document.createElement("article");
    const role = message.from === "assistant" ? "assistant" : "user";
    bubble.className = `msg-bubble msg-${role}`;
    if (message.blocked) {
        bubble.classList.add("is-blocked");
    }
    const header = document.createElement("div");
    header.className = "msg-header";
    const label = document.createElement("strong");
    label.textContent = role === "assistant" ? "Ассистент" : "Вы";
    header.appendChild(label);
    const timestamp = document.createElement("span");
    timestamp.textContent = formatDate(message.created_at);
    header.appendChild(timestamp);
    bubble.appendChild(header);

    if (message.banner || message.blocked || message.reason) {
        const flag = document.createElement("span");
        flag.className = "msg-flag";
        if (message.blocked) {
            flag.classList.add("is-error");
        }
        flag.textContent = describeBanner(message.banner, message.reason) || message.reason || "";
        bubble.appendChild(flag);
    }

    const body = document.createElement("p");
    body.className = "msg-text";
    body.textContent = message.text || message.response || message.message || "—";
    bubble.appendChild(body);

    if (message.files?.length) {
        const filesWrapper = document.createElement("div");
        filesWrapper.className = "msg-files";
        message.files.forEach((file) => {
            const chip = document.createElement("span");
            chip.className = "msg-file-chip";
            const status = file.vet_status || "uploaded";
            chip.textContent = `${file.original_name || file.file_id} · ${status}`;
            filesWrapper.appendChild(chip);
        });
        bubble.appendChild(filesWrapper);
    }

    if (message.trace_id) {
        const debugBtn = document.createElement("button");
        debugBtn.type = "button";
        debugBtn.className = "msg-debug-link";
        debugBtn.textContent = "Audit";
        debugBtn.addEventListener("click", () => openReplay(message.trace_id));
        bubble.appendChild(debugBtn);
    }

    return bubble;
}

function renderMessagesPlaceholder(text) {
    if (elements.messages) {
        elements.messages.innerHTML = `<p class="placeholder">${text}</p>`;
    }
}

function renderEmptyState() {
    if (!elements.emptyState || !elements.thread) {
        return;
    }
    let shouldShow = false;
    let title = "";
    let body = "";
    if (!state.token) {
        shouldShow = true;
        title = "Войдите, чтобы начать";
        body = "Форма авторизации находится в левой колонке.";
    } else if (state.sessionsEnabled) {
        if (!state.sessions.length) {
            shouldShow = true;
            title = "Создайте новый чат";
            body = "Нажмите «Новый чат» в сайдбаре.";
        } else if (!state.currentSessionId) {
            shouldShow = true;
            title = "Выберите чат";
            body = "История откроется после выбора сессии.";
        }
    }
    if (shouldShow) {
        elements.emptyState.innerHTML = `<h3>${title}</h3><p>${body}</p>`;
        elements.emptyState.classList.remove("hidden");
        elements.thread.classList.add("hidden");
    } else {
        elements.emptyState.classList.add("hidden");
        elements.thread.classList.remove("hidden");
    }
}

function addAttachmentPlaceholder(file) {
    const attachment = {
        id: `${Date.now()}-${Math.random().toString(16).slice(2)}`,
        name: file.name || file.filename || "file",
        status: "uploading",
    };
    state.attachments = [attachment, ...state.attachments];
    renderAttachments();
    return attachment.id;
}

function updateAttachment(id, data) {
    state.attachments = state.attachments.map((attachment) => (attachment.id === id ? { ...attachment, ...data } : attachment));
    renderAttachments();
}

function removeAttachment(id) {
    state.attachments = state.attachments.filter((attachment) => attachment.id !== id);
    renderAttachments();
}

function renderAttachments() {
    if (!elements.attachments) {
        return;
    }
    elements.attachments.innerHTML = "";
    state.attachments.forEach((attachment) => {
        const chip = document.createElement("span");
        chip.className = "attachment-chip";
        if (attachment.status === "uploading") {
            chip.classList.add("is-uploading");
        }
        if (attachment.status === "error") {
            chip.classList.add("is-error");
        }
        const label = document.createElement("span");
        label.textContent = `${attachment.name} · ${describeAttachmentStatus(attachment)}`;
        chip.appendChild(label);
        if (attachment.status !== "uploading") {
            const removeBtn = document.createElement("button");
            removeBtn.type = "button";
            removeBtn.textContent = "×";
            removeBtn.setAttribute("aria-label", "Удалить файл");
            removeBtn.addEventListener("click", () => removeAttachment(attachment.id));
            chip.appendChild(removeBtn);
        }
        elements.attachments.appendChild(chip);
    });
}

function describeAttachmentStatus(attachment) {
    if (attachment.status === "uploading") {
        return "загрузка…";
    }
    if (attachment.status === "error") {
        return attachment.error || "ошибка";
    }
    return attachment.vetStatus || "готов";
}

function getReadyAttachmentIds() {
    return state.attachments.filter((attachment) => attachment.status === "ready" && attachment.fileId).map((attachment) => attachment.fileId);
}

function truncate(value, limit = 90) {
    if (!value) {
        return "";
    }
    const text = value.toString();
    if (text.length <= limit) {
        return text;
    }
    return `${text.slice(0, limit - 1)}…`;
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
    if (initial !== state.banners.length) {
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
        item.className = `chat-banner chat-banner-${banner.type}`;
        const title = document.createElement("strong");
        title.textContent = banner.title;
        item.appendChild(title);
        if (banner.body) {
            const text = document.createElement("span");
            text.textContent = ` ${banner.body}`;
            item.appendChild(text);
        }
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

function extractErrorMessage(payload) {
    if (!payload) {
        return "request_failed";
    }
    if (typeof payload === "string") {
        return payload || "request_failed";
    }
    if (payload.error) {
        return payload.error;
    }
    const detail = payload.detail;
    if (typeof detail === "string") {
        return detail;
    }
    if (Array.isArray(detail)) {
        const combined = detail
            .map((entry) => (entry && (entry.msg || entry.type)) || "")
            .filter(Boolean)
            .join("; ");
        if (combined) {
            return combined;
        }
    } else if (detail && typeof detail === "object") {
        if (detail.msg || detail.type) {
            return detail.msg || detail.type;
        }
    }
    if (payload.message) {
        return payload.message;
    }
    if (payload.reason) {
        return payload.reason;
    }
    return "request_failed";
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
        const message = extractErrorMessage(payload);
        const error = new Error(message);
        error.status = response.status;
        error.payload = payload;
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
    state.sessionsEnabled = true;
    state.currentSessionId = null;
}

function openReplay(traceId) {
    window.open(`/replay/${traceId}`, "_blank");
}

function describeBanner(code, reason) {
    const map = {
        domain_denied: "Нет доступа к домену",
        file_blocked: "Файл заблокирован",
        vet_pending: "Vet ещё идёт",
        pipeline_error: "Пайплайн недоступен",
        pipeline_failed: "Пайплайн завершился с ошибкой",
        guard_blocked: "Guard заблокировал ответ",
        guard_passed: "Guard пройден",
    };
    const label = map[code] || "";
    if (!label) {
        return reason || code || "";
    }
    return reason ? `${label} · ${reason}` : label;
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

init();
