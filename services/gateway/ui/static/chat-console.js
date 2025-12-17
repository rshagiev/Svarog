import { marked } from "./vendor/marked.esm.js";
import DOMPurify from "./vendor/purify.es.js";
import { normalizeDomainKey, selectPersonaDomain } from "./chat-domain-helper.mjs";

const TOKEN_KEY = "svarokChatToken";
const DEFAULT_PERSONA_KEY = "default";
const HISTORY_POLL_INTERVAL_MS = 4000;

marked.setOptions({
    gfm: true,
    breaks: true,
    headerIds: false,
    mangle: false,
});

const MARKDOWN_ALLOWED_TAGS = [
    "a",
    "p",
    "br",
    "strong",
    "em",
    "del",
    "code",
    "pre",
    "ol",
    "ul",
    "li",
    "blockquote",
    "hr",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "table",
    "thead",
    "tbody",
    "tfoot",
    "tr",
    "th",
    "td",
    "span",
];

const MARKDOWN_ALLOWED_ATTR = {
    a: ["href", "title", "target", "rel"],
    code: ["class"],
    pre: ["class"],
    th: ["colspan", "rowspan"],
    td: ["colspan", "rowspan"],
};

const markdownCache = new Map();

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
    historyPollTimer: null,
    historyPollInFlight: false,
    personaDomainHints: new Set(),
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
    activeDomainIndicator: document.getElementById("active-domain-indicator"),
    domainFallbackBanner: document.getElementById("domain-fallback-banner"),
    uploadError: document.getElementById("chat-upload-error"),
};

const icons = {
    pencil: `
        <svg viewBox="0 0 20 20" aria-hidden="true" focusable="false">
            <path
                d="M13.586 2.586a2 2 0 0 1 2.828 0l1 1a2 2 0 0 1 0 2.828l-9.5 9.5a2 2 0 0 1-.878.512l-4 1a1 1 0 0 1-1.213-1.213l1-4a2 2 0 0 1 .512-.878l9.5-9.5zM4.414 12.414 3.5 15.5l3.086-.914 8.793-8.793-2.172-2.172z"
            ></path>
        </svg>
    `,
    trash: `
        <svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">
            <path
                d="M9 3.5h6a1 1 0 0 1 .993.883L16 4.5h4a1 1 0 0 1 .117 1.993L20 6.5h-.75l-.794 12.129A2.5 2.5 0 0 1 16.964 21H7.036a2.5 2.5 0 0 1-2.492-2.371L3.75 6.5H3a1 1 0 0 1-.117-1.993L3 4.5h4l.007-.117A1 1 0 0 1 8 3.5zm7 3H8l-.75 11.455a.5.5 0 0 0 .492.545h9.516a.5.5 0 0 0 .492-.545zm-4 2a1 1 0 0 1 .993.883L13 9.5v6a1 1 0 0 1-1.993.117L11 15.5v-6a1 1 0 0 1 1-1zm-3 0a1 1 0 0 1 .993.883L10 9.5v6a1 1 0 0 1-1.993.117L8 15.5v-6a1 1 0 0 1 1-1zm6 0a1 1 0 0 1 .993.883L16 9.5v6a1 1 0 0 1-1.993.117L14 15.5v-6a1 1 0 0 1 1-1zM12 5.5H9.5l-.001.01L9.5 5.5a.5.5 0 0 0-.5.5h5a.5.5 0 0 0-.5-.5z"
            ></path>
        </svg>
    `,
    file: `
        <svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">
            <path
                d="M14 2H7a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V7l-5-5zm0 2.5L17.5 8H14V4.5zM8 12h8a1 1 0 1 1 0 2H8a1 1 0 1 1 0-2zm0 4h8a1 1 0 1 1 0 2H8a1 1 0 1 1 0-2z"
                fill="currentColor"
            ></path>
        </svg>
    `,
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
    bindDragAndDrop();
}

function bindDragAndDrop() {
    if (!elements.app || !elements.sendForm) {
        return;
    }
    let dragDepth = 0;

    const hasFiles = (event) => {
        const types = event?.dataTransfer?.types;
        if (!types) {
            return false;
        }
        return Array.from(types).includes("Files");
    };

    const highlight = () => {
        elements.sendForm?.classList.add("is-drop-target");
    };

    const reset = () => {
        dragDepth = 0;
        elements.sendForm?.classList.remove("is-drop-target");
    };

    const handleDragEnter = (event) => {
        if (!hasFiles(event)) {
            return;
        }
        dragDepth += 1;
        highlight();
        event.preventDefault();
    };

    const handleDragOver = (event) => {
        if (!hasFiles(event)) {
            return;
        }
        event.preventDefault();
        event.dataTransfer.dropEffect = state.token ? "copy" : "none";
    };

    const handleDragLeave = (event) => {
        if (!hasFiles(event)) {
            return;
        }
        dragDepth = Math.max(0, dragDepth - 1);
        if (!dragDepth) {
            reset();
        }
    };

    const handleDrop = (event) => {
        if (!hasFiles(event)) {
            return;
        }
        event.preventDefault();
        const files = Array.from(event?.dataTransfer?.files || []);
        reset();
        processAttachmentFiles(files);
    };

    document.addEventListener("dragenter", handleDragEnter, true);
    document.addEventListener("dragover", handleDragOver);
    document.addEventListener("dragleave", handleDragLeave, true);
    document.addEventListener("drop", handleDrop);
    window.addEventListener("dragend", reset);
}

function showLogin() {
    elements.loginCard?.classList.remove("hidden");
    elements.sessionsPanel?.classList.add("hidden");
    elements.logoutBtn?.classList.add("hidden");
    elements.personaSelect?.classList.add("hidden");
    renderEmptyState();
    updateDomainTransparencyUI();
}

function showApp() {
    elements.loginCard?.classList.add("hidden");
    elements.sessionsPanel?.classList.remove("hidden");
    elements.logoutBtn?.classList.remove("hidden");
    renderPersonaSelect();
    renderEmptyState();
    updateDomainTransparencyUI();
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

async function handleSessionRename(session) {
    if (!state.token || !state.sessionsEnabled || !session?.id) {
        return;
    }
    const currentTitle = session.title || "Без названия";
    const nextTitleRaw = prompt("Новое название чата", currentTitle);
    if (nextTitleRaw === null) {
        return;
    }
    const nextTitle = nextTitleRaw.trim();
    if (!nextTitle || nextTitle === currentTitle.trim()) {
        if (!nextTitle) {
            addBanner("warning", "Название пустое", "Введите хотя бы один символ");
        }
        return;
    }
    try {
        const response = await apiRequest(`/chat/sessions/${session.id}`, {
            method: "PATCH",
            body: { title: nextTitle },
        });
        const updated = normalizeSession(response.session);
        if (updated?.id) {
            state.sessions = state.sessions.map((item) => (item.id === updated.id ? updated : item));
            renderSessions();
            addBanner("success", "Чат переименован", updated.title || "");
        }
    } catch (error) {
        addBanner("error", "Не удалось переименовать чат", error.message || "");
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
    const attachmentIds = getReadyAttachmentIds();
    const hasMessage = Boolean(message);
    const hasAttachments = attachmentIds.length > 0;
    if (!hasMessage && !hasAttachments) {
        const isUploading = state.attachments.some((attachment) => attachment.status === "uploading");
        if (isUploading) {
            return showError(elements.sendError, "Дождитесь завершения загрузки файла");
        }
        return showError(elements.sendError, "Введите сообщение или прикрепите файл");
    }
    try {
        let sessionId = null;
        if (state.sessionsEnabled) {
            sessionId = await ensureActiveSession();
        }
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
        const hint = describeDataDomainHint(error);
        const message = hint || error?.message || "Не удалось отправить сообщение";
        showError(elements.sendError, message);
        if (hint) {
            addBanner("warning", "Нет доступа к домену", hint);
        }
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
    const files = Array.from(input.files || []);
    input.value = "";
    processAttachmentFiles(files);
}

function processAttachmentFiles(fileList) {
    if (!fileList?.length) {
        return;
    }
    if (!state.token) {
        addBanner("error", "Нужна авторизация", "Войдите, чтобы прикрепить файл");
        return;
    }
    hideError(elements.uploadError);
    fileList.forEach((file) => {
        if (file) {
            queueAttachmentUpload(file);
        }
    });
}

async function queueAttachmentUpload(file) {
    const domainStatus = resolveUploadDomainStatus();
    const placeholderId = addAttachmentPlaceholder(file, domainStatus);
    try {
        await uploadAttachment(file, placeholderId, domainStatus);
    } catch (error) {
        updateAttachment(placeholderId, { status: "error", error: error.message || "upload_failed" });
        showError(elements.uploadError, error.message || "Не удалось загрузить файл");
    }
}

async function uploadAttachment(file, attachmentId, domainStatus) {
    if (!state.token) {
        throw new Error("Нужна авторизация");
    }
    let sessionId = null;
    if (state.sessionsEnabled) {
        sessionId = await ensureActiveSession();
    }
    const formData = new FormData();
    formData.append("file", file);
    formData.append("data_domain_key", domainStatus?.selectedDomainKey || resolveDefaultDomainKey());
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
    const persona = getPersonaByKey(state.currentPersonaKey);
    const accessible = getAccessibleDomainKeys();
    const selection = selectPersonaDomain(accessible, persona?.recommended_data_domain_key);
    return selection.domainKey;
}

function resolveUploadDomainStatus() {
    const persona = getPersonaByKey(state.currentPersonaKey);
    const accessible = getAccessibleDomainKeys();
    const recommendedDomainKey = normalizeDomainKey(persona?.recommended_data_domain_key);
    const selection = selectPersonaDomain(accessible, persona?.recommended_data_domain_key);
    const selectedDomainKey = selection.domainKey || resolveFallbackDomainKey();
    const isFallback =
        Boolean(selection.showBanner) && Boolean(recommendedDomainKey) && normalizeDomainKey(selectedDomainKey) !== recommendedDomainKey;
    const personaLabel = persona?.label || resolvePersonaLabel(state.currentPersonaKey) || "персона";
    const bannerText = isFallback
        ? `Персона «${personaLabel}» рекомендует домен «${recommendedDomainKey}», но у этого актора нет доступа. Файлы будут загружаться в «${selectedDomainKey}». Выдайте доступ в Admin → Data access bindings.`
        : "";
    return {
        selectedDomainKey,
        recommendedDomainKey,
        isFallback,
        bannerText,
    };
}

function updateDomainTransparencyUI() {
    const indicator = elements.activeDomainIndicator;
    const banner = elements.domainFallbackBanner;
    if (!indicator && !banner) {
        return;
    }
    if (!state.token) {
        if (indicator) {
            indicator.textContent = "";
            indicator.title = "";
            indicator.classList.add("hidden");
        }
        if (banner) {
            banner.textContent = "";
            banner.classList.add("hidden");
        }
        return;
    }
    const status = resolveUploadDomainStatus();
    if (indicator) {
        const suffix = status.isFallback ? ` (fallback from ${status.recommendedDomainKey})` : "";
        indicator.textContent = `Active domain: ${status.selectedDomainKey}${suffix}`;
        indicator.title = status.isFallback
            ? `Persona recommends ${status.recommendedDomainKey}, but your actor has no access. Grant in Admin → Data access bindings.`
            : "";
        indicator.classList.remove("hidden");
    }
    if (banner) {
        if (status.isFallback) {
            banner.textContent = status.bannerText;
            banner.classList.remove("hidden");
        } else {
            banner.textContent = "";
            banner.classList.add("hidden");
        }
    }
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
    updateDomainTransparencyUI();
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
    updateDomainTransparencyUI();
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

function getPersonaByKey(key) {
    if (!key) {
        return null;
    }
    return state.personas.find((entry) => entry.key === key) || null;
}

function resolvePersonaLabel(key) {
    const persona = getPersonaByKey(key);
    if (persona) {
        return persona.label;
    }
    switch (key) {
        case "accounting_assistant":
            return "Бухгалтерия";
        case "hr_assistant":
            return "HR-ассистент";
        case "security_analyst":
            return "Безопасность";
        default:
            return "Ассистент";
    }
}

function getAccessibleDomains() {
    const domains = Array.isArray(state.profile?.domains) ? state.profile.domains : [];
    return domains.filter((domain) => domain && domain.key);
}

function getAccessibleDomainKeys() {
    return getAccessibleDomains()
        .map((domain) => normalizeDomainKey(domain.key))
        .filter(Boolean);
}

function hasDomainAccess(domainKey) {
    if (!domainKey) {
        return false;
    }
    const normalized = normalizeDomainKey(domainKey);
    return getAccessibleDomainKeys().includes(normalized);
}

function resolveFallbackDomainKey() {
    const accessible = getAccessibleDomainKeys();
    if (accessible.length > 0) {
        return accessible[0];
    }
    return "generic";
}

function maybeWarnAboutPersonaDomain(personaKey) {
    if (!personaKey || !state.profile || !state.personaDomainHints) {
        return;
    }
    if (state.personaDomainHints.has(personaKey)) {
        return;
    }
    const persona = getPersonaByKey(personaKey);
    if (!persona) {
        return;
    }
    const accessible = getAccessibleDomainKeys();
    const selection = selectPersonaDomain(accessible, persona.recommended_data_domain_key);
    if (!selection.showBanner) {
        return;
    }
    state.personaDomainHints.add(personaKey);
    const fallback = selection.domainKey || resolveFallbackDomainKey();
    const personaLabel = persona.label || "персона";
    const missingKey = selection.missingKey || persona.recommended_data_domain_key || "указанному домену";
    addBanner(
        "info",
        "Домен недоступен",
        `Персона «${personaLabel}» рекомендует домен «${missingKey}», но доступ выдаётся актору через Admin → Data access bindings. Используем «${fallback}».`
    );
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
        updateHistoryPolling();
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
    const row = document.createElement("div");
    row.className = "chat-session-row";
    if (session.id === state.currentSessionId) {
        row.classList.add("is-active");
    }
    row.tabIndex = 0;
    row.setAttribute("role", "button");
    row.addEventListener("click", () => selectSession(session.id));
    row.addEventListener("keydown", (event) => {
        if (event.key === "Enter" || event.key === " ") {
            event.preventDefault();
            selectSession(session.id);
        }
    });

    const info = document.createElement("div");
    info.className = "chat-session-info";
    const title = document.createElement("p");
    title.className = "chat-session-title";
    title.textContent = session.title || "Без названия";
    info.appendChild(title);
    if (session.preview) {
        const preview = document.createElement("p");
        preview.className = "chat-session-preview";
        preview.textContent = truncate(session.preview, 80);
        info.appendChild(preview);
    }
    const meta = document.createElement("div");
    meta.className = "chat-session-meta";
    const time = document.createElement("span");
    time.className = "chat-session-time";
    time.textContent = session.last_message_at ? formatDate(session.last_message_at) : "Нет сообщений";
    meta.appendChild(time);
    const persona = document.createElement("span");
    persona.className = "chat-session-persona";
    const personaLabel = session.persona_label || resolvePersonaLabel(session.persona_key);
    setPersonaBadgeLabel(persona, personaLabel);
    meta.appendChild(persona);
    info.appendChild(meta);
    row.appendChild(info);

    if (state.sessionsEnabled) {
        const actions = document.createElement("div");
        actions.className = "chat-session-actions";

        const renameBtn = document.createElement("button");
        renameBtn.type = "button";
        renameBtn.className = "chat-session-action chat-session-rename";
        renameBtn.setAttribute("aria-label", `Переименовать чат ${session.title || session.id}`);
        renameBtn.innerHTML = icons.pencil;
        renameBtn.addEventListener("click", (event) => {
            event.stopPropagation();
            handleSessionRename(session);
        });
        actions.appendChild(renameBtn);

        const deleteBtn = document.createElement("button");
        deleteBtn.type = "button";
        deleteBtn.className = "chat-session-action chat-session-delete";
        deleteBtn.setAttribute("aria-label", `Удалить чат ${session.title || session.id}`);
        deleteBtn.innerHTML = icons.trash;
        deleteBtn.addEventListener("click", (event) => {
            event.stopPropagation();
            handleSessionDelete(session);
        });
        actions.appendChild(deleteBtn);

        row.appendChild(actions);
    }

    return row;
}

function setPersonaBadgeLabel(element, label) {
    const normalized = (label || "").trim();
    if (!normalized) {
        element.textContent = "";
        return;
    }
    const parts = normalized.split(/\s+/);
    // Keep accountant persona badge split into two lines for better readability.
    if (parts.length >= 3 && parts[0].toLowerCase() === "ассистент" && parts[1].toLowerCase() === "по") {
        const firstLine = `${parts[0]} ${parts[1]}`;
        const secondLine = parts.slice(2).join(" ");
        element.textContent = "";
        element.append(firstLine, document.createElement("br"), secondLine);
        return;
    }
    element.textContent = normalized;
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
    scrollMessagesToBottom();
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

    const body = document.createElement("div");
    body.className = "msg-text";
    const messageContent = resolveMessageText(message);
    if (messageContent.trim()) {
        const html = renderMarkdownToHtml(messageContent);
        if (html.trim()) {
            body.innerHTML = html;
            enhanceRenderedLinks(body);
        } else {
            body.textContent = messageContent;
        }
    } else {
        body.textContent = "—";
    }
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

function shouldPollHistory() {
    if (!state.token || !state.currentSessionId) {
        return false;
    }
    return state.messages.some((message) => {
        if (!message) {
            return false;
        }
        if (message.banner === "vet_pending" || message.reason === "vet_pending") {
            return true;
        }
        if (Array.isArray(message.files) && message.files.some((file) => (file?.vet_status || "uploaded") === "uploaded")) {
            return true;
        }
        return false;
    });
}

function updateHistoryPolling() {
    if (!state.token || !state.currentSessionId) {
        stopHistoryPolling();
        return;
    }
    if (shouldPollHistory()) {
        startHistoryPolling();
        return;
    }
    stopHistoryPolling();
}

function startHistoryPolling() {
    if (state.historyPollTimer) {
        return;
    }
    const tick = async () => {
        if (state.historyPollInFlight || !state.currentSessionId || !state.token) {
            return;
        }
        state.historyPollInFlight = true;
        try {
            await refreshHistory({ sessionId: state.currentSessionId });
        } finally {
            state.historyPollInFlight = false;
        }
    };
    state.historyPollTimer = window.setInterval(tick, HISTORY_POLL_INTERVAL_MS);
}

function stopHistoryPolling() {
    if (state.historyPollTimer) {
        window.clearInterval(state.historyPollTimer);
        state.historyPollTimer = null;
    }
    state.historyPollInFlight = false;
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

function addAttachmentPlaceholder(file, domainStatus) {
    const domainKey = domainStatus?.selectedDomainKey || resolveDefaultDomainKey();
    const recommendedDomainKey = domainStatus?.recommendedDomainKey || "";
    const isFallback = Boolean(domainStatus?.isFallback);
    const attachment = {
        id: `${Date.now()}-${Math.random().toString(16).slice(2)}`,
        name: file.name || file.filename || "file",
        mimeType: file.type || "",
        sizeBytes: Number.isFinite(file.size) ? file.size : 0,
        status: "uploading",
        domainKey,
        recommendedDomainKey,
        isFallback,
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
        const chip = document.createElement("div");
        chip.className = "attachment-chip";
        if (attachment.status === "uploading") {
            chip.classList.add("is-uploading");
        }
        if (attachment.status === "error") {
            chip.classList.add("is-error");
        }
        const icon = document.createElement("div");
        icon.className = "attachment-file-icon";
        icon.innerHTML = icons.file;
        chip.appendChild(icon);

        const meta = document.createElement("div");
        meta.className = "attachment-meta";

        const name = document.createElement("div");
        name.className = "attachment-name";
        name.textContent = attachment.name || "file";
        meta.appendChild(name);

        const subtitle = document.createElement("div");
        subtitle.className = "attachment-subtitle";
        subtitle.textContent = `${describeAttachmentType(attachment)} · ${describeAttachmentStatus(attachment)}`;
        meta.appendChild(subtitle);

        const badges = document.createElement("div");
        badges.className = "attachment-badges";

        const domainBadge = document.createElement("span");
        domainBadge.className = "attachment-domain-badge";
        domainBadge.textContent = `domain: ${attachment.domainKey || "—"}`;
        badges.appendChild(domainBadge);

        if (attachment.isFallback) {
            const fallbackBadge = document.createElement("span");
            fallbackBadge.className = "attachment-fallback-badge";
            fallbackBadge.textContent = "fallback";
            fallbackBadge.title = attachment.recommendedDomainKey ? `fallback from ${attachment.recommendedDomainKey}` : "fallback";
            badges.appendChild(fallbackBadge);
        }

        meta.appendChild(badges);
        chip.appendChild(meta);

        if (attachment.status !== "uploading") {
            const removeBtn = document.createElement("button");
            removeBtn.type = "button";
            removeBtn.className = "attachment-remove";
            removeBtn.textContent = "×";
            removeBtn.setAttribute("aria-label", "Удалить файл");
            removeBtn.addEventListener("click", () => removeAttachment(attachment.id));
            chip.appendChild(removeBtn);
        }
        elements.attachments.appendChild(chip);
    });
}

function describeAttachmentType(attachment) {
    const mime = (attachment?.mimeType || "").toString().toLowerCase();
    const name = (attachment?.name || "").toString().toLowerCase();
    const ext = name.includes(".") ? name.split(".").pop() : "";
    if (mime.includes("pdf") || ext === "pdf") {
        return "PDF document";
    }
    if (mime.includes("msword") || ext === "doc") {
        return "Word document";
    }
    if (mime.includes("officedocument.wordprocessingml") || ext === "docx") {
        return "Word document";
    }
    if (mime.includes("text/") || ext === "txt" || ext === "md") {
        return "Text document";
    }
    return "File";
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

function resolveMessageText(message = {}) {
    const candidates = [message.rich_text, message.text, message.response, message.message];
    for (const candidate of candidates) {
        if (typeof candidate === "string" && candidate.length) {
            return candidate;
        }
    }
    return "";
}

function renderMarkdownToHtml(text) {
    const content = (text ?? "").toString();
    if (!content.trim()) {
        return "";
    }
    if (markdownCache.has(content)) {
        return markdownCache.get(content);
    }
    const rendered = marked.parse(content);
    const sanitized = DOMPurify.sanitize(rendered, {
        ALLOWED_TAGS: MARKDOWN_ALLOWED_TAGS,
        ALLOWED_ATTR: MARKDOWN_ALLOWED_ATTR,
        ALLOW_DATA_ATTR: false,
    });
    markdownCache.set(content, sanitized);
    if (markdownCache.size > 500) {
        const oldestKey = markdownCache.keys().next().value;
        markdownCache.delete(oldestKey);
    }
    return sanitized;
}

function enhanceRenderedLinks(root) {
    if (!root) {
        return;
    }
    const links = root.querySelectorAll("a[href]");
    links.forEach((link) => {
        link.setAttribute("target", "_blank");
        link.setAttribute("rel", "noopener noreferrer nofollow");
    });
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
    stopHistoryPolling();
}

function openReplay(traceId) {
    window.open(`/replay/${traceId}`, "_blank");
}

function describeDataDomainHint(error) {
    const payload = error?.payload;
    if (!payload) {
        return null;
    }
    const reason = payload.reason || payload.error;
    if (reason !== "data_access_denied") {
        return null;
    }
    const domains = Array.isArray(payload.domains) ? payload.domains.filter(Boolean) : [];
    const domainLabel = domains.length ? domains.join(", ") : "указанному домену";
    const hint = `Доступ к домену ${domainLabel} не выдан этому actor. Выдайте в Admin → Data access bindings.`;
    if (error?.message && error.message !== reason) {
        return `${error.message}. ${hint}`;
    }
    return hint;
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

function scrollMessagesToBottom() {
    if (!elements.messages || !elements.messages.children.length) {
        return;
    }
    const scrollTarget = elements.messages.lastElementChild;
    const performScroll = () => {
        if (scrollTarget?.scrollIntoView) {
            scrollTarget.scrollIntoView({ block: "end", behavior: "instant" });
        } else {
            elements.messages.scrollTop = elements.messages.scrollHeight;
        }
    };
    if (typeof window !== "undefined" && typeof window.requestAnimationFrame === "function") {
        window.requestAnimationFrame(performScroll);
    } else {
        performScroll();
    }
}

init();
