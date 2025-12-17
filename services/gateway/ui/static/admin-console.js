const TOKEN_KEY = "svarokAdminToken";

const state = {
    token: null,
    actors: [],
    users: [],
    audit: [],
    trace: null,
    domains: [],
    dataAccess: [],
};

const elements = {
    loginCard: document.getElementById("admin-login-card"),
    tokenForm: document.getElementById("admin-token-form"),
    tokenInput: document.getElementById("admin-token-input"),
    tokenError: document.getElementById("admin-token-error"),
    logoutBtn: document.getElementById("admin-logout"),
    content: document.getElementById("admin-content"),
    actorForm: document.getElementById("admin-actor-form"),
    actorsList: document.getElementById("admin-actors-list"),
    userForm: document.getElementById("admin-user-form"),
    userActorSelect: document.getElementById("admin-user-actor"),
    usersList: document.getElementById("admin-users-list"),
    dataAccessForm: document.getElementById("admin-data-access-form"),
    dataAccessActorSelect: document.getElementById("admin-data-access-actor"),
    dataAccessDomainSelect: document.getElementById("admin-data-access-domain"),
    dataAccessList: document.getElementById("admin-data-access-list"),
    auditList: document.getElementById("admin-audit-list"),
    auditRefresh: document.getElementById("admin-audit-refresh"),
    traceForm: document.getElementById("admin-trace-form"),
    traceInput: document.getElementById("admin-trace-input"),
    traceResult: document.getElementById("admin-trace-result"),
    alerts: document.getElementById("admin-alerts"),
};

function getFormFromEvent(event) {
    const form = event?.currentTarget;
    if (!(form instanceof HTMLFormElement)) {
        console.warn("Admin console: submit handler invoked without a form context", event);
        return null;
    }
    return form;
}

function init() {
    state.token = localStorage.getItem(TOKEN_KEY);
    bindEvents();
    if (state.token) {
        showConsole();
        refreshAll();
    } else {
        showLogin();
    }
}

function bindEvents() {
    elements.tokenForm?.addEventListener("submit", handleTokenSubmit);
    elements.logoutBtn?.addEventListener("click", handleLogout);
    elements.actorForm?.addEventListener("submit", handleActorCreate);
    elements.userForm?.addEventListener("submit", handleUserCreate);
    elements.dataAccessForm?.addEventListener("submit", handleDataAccessGrant);
    elements.auditRefresh?.addEventListener("click", () => loadAuditLog());
    elements.traceForm?.addEventListener("submit", handleTraceLookup);
}

function handleTokenSubmit(event) {
    event.preventDefault();
    hideError(elements.tokenError);
    const form = getFormFromEvent(event);
    if (!form) {
        return;
    }
    const formData = new FormData(form);
    const token = (formData.get("admin_token") || "").toString().trim();
    if (!token) {
        return showError(elements.tokenError, "Введите X-Admin-Token");
    }
    state.token = token;
    localStorage.setItem(TOKEN_KEY, token);
    form.reset();
    showConsole();
    refreshAll();
    pushAlert("success", "Токен сохранён");
}

function handleLogout() {
    state.token = null;
    localStorage.removeItem(TOKEN_KEY);
    state.actors = [];
    state.users = [];
    state.audit = [];
    state.trace = null;
    state.domains = [];
    state.dataAccess = [];
    renderActors();
    renderUsers();
    renderAudit();
    renderDataAccess();
    renderActorSelect();
    renderDataAccessActorSelect();
    renderDataAccessDomainSelect();
    renderTrace(null);
    showLogin();
}

function showConsole() {
    elements.loginCard?.classList.add("hidden");
    elements.content?.classList.remove("hidden");
    elements.logoutBtn?.classList.remove("hidden");
}

function showLogin() {
    elements.loginCard?.classList.remove("hidden");
    elements.content?.classList.add("hidden");
    elements.logoutBtn?.classList.add("hidden");
}

function refreshAll() {
    Promise.all([loadActors(), loadUsers(), loadDomains(), loadDataAccess(), loadAuditLog()]).catch((error) => {
        pushAlert("error", error.message || "Не удалось загрузить данные");
    });
}

async function loadActors() {
    const payload = await apiRequest("/admin/actors?limit=200");
    state.actors = payload.items || [];
    renderActors();
    renderActorSelect();
    renderDataAccessActorSelect();
}

async function loadUsers() {
    const payload = await apiRequest("/admin/users?limit=200");
    state.users = payload.items || [];
    renderUsers();
}

async function loadDomains() {
    const payload = await apiRequest("/admin/data-domains");
    state.domains = payload.items || [];
    renderDataAccessDomainSelect();
}

async function loadDataAccess() {
    const payload = await apiRequest("/admin/data-access?limit=200");
    state.dataAccess = payload.items || [];
    renderDataAccess();
}

async function refreshUsersWithAlert(context) {
    try {
        await loadUsers();
    } catch (error) {
        console.error("Admin console: failed to refresh users", error);
        const prefix = context || "Не удалось обновить список пользователей";
        pushAlert("error", `${prefix}: ${error.message || "request_failed"}`);
    }
}

async function refreshActorsWithAlert(context) {
    try {
        await loadActors();
    } catch (error) {
        console.error("Admin console: failed to refresh actors", error);
        const prefix = context || "Не удалось обновить список акторов";
        pushAlert("error", `${prefix}: ${error.message || "request_failed"}`);
    }
}

async function refreshDataAccessWithAlert(context) {
    try {
        await loadDataAccess();
    } catch (error) {
        console.error("Admin console: failed to refresh data access", error);
        const prefix = context || "Не удалось обновить список назначений";
        pushAlert("error", `${prefix}: ${error.message || "request_failed"}`);
    }
}

async function loadAuditLog() {
    const payload = await apiRequest("/admin/audit-log?limit=50");
    state.audit = payload.items || [];
    renderAudit();
}

async function handleActorCreate(event) {
    event.preventDefault();
    if (!state.token) {
        return pushAlert("error", "Укажите admin token");
    }
    const form = getFormFromEvent(event);
    if (!form) {
        return;
    }
    const formData = new FormData(form);
    const actorType = (formData.get("actor_type") || "").toString().trim();
    if (!actorType) {
        pushAlert("error", "Выберите тип актора");
        return;
    }
    const displayName = (formData.get("display_name") || "").toString().trim();
    const body = {
        actor_type: actorType,
        display_name: displayName || null,
    };
    let createdActor = null;
    try {
        const payload = await apiRequest("/admin/actors", { method: "POST", body });
        createdActor = payload.actor || null;
    } catch (error) {
        pushAlert("error", error.message || "Не удалось создать актора");
        return;
    }
    form.reset();
    pushAlert("success", "Актор создан");
    if (createdActor) {
        state.actors.unshift(createdActor);
        renderActors();
        renderActorSelect();
        renderDataAccessActorSelect();
    }
    await refreshActorsWithAlert("Не удалось обновить список акторов после создания");
}

async function handleActorDelete(actor) {
    if (!actor?.actor_id) {
        pushAlert("error", "Неизвестный актор");
        return;
    }
    const label = actor.display_name || actor.actor_id;
    if (!confirm(`Удалить актора ${label}?`)) {
        return;
    }
    try {
        await apiRequest(`/admin/actors/${actor.actor_id}`, { method: "DELETE" });
        removeActorFromState(actor.actor_id);
        pushAlert("info", `Актор ${label} удалён`);
    } catch (error) {
        pushAlert("error", error.message || "Не удалось удалить актора");
        return;
    }
    await refreshActorsWithAlert("Не удалось обновить список акторов после удаления");
}

async function handleUserCreate(event) {
    event.preventDefault();
    if (!state.token) {
        return pushAlert("error", "Укажите admin token");
    }
    const form = getFormFromEvent(event);
    if (!form) {
        return;
    }
    const formData = new FormData(form);
    const username = (formData.get("username") || "").toString().trim();
    if (!username) {
        pushAlert("error", "Укажите username");
        return;
    }
    const password = (formData.get("password") || "").toString();
    if (!password) {
        pushAlert("error", "Пароль обязателен");
        return;
    }
    const actorId = (formData.get("actor_id") || "").toString();
    if (!actorId) {
        pushAlert("error", "Выберите актор");
        return;
    }
    const body = {
        username,
        password,
        actor_id: actorId,
    };
    let createdUser = null;
    try {
        const payload = await apiRequest("/admin/users", { method: "POST", body });
        createdUser = payload.user || null;
    } catch (error) {
        pushAlert("error", error.message || "Не удалось создать пользователя");
        return;
    }
    form.reset();
    if (createdUser) {
        upsertUser(createdUser);
    }
    pushAlert("success", "Пользователь создан");
    await refreshUsersWithAlert("Не удалось обновить список пользователей после создания");
}

async function handleUserDelete(user) {
    const username = user?.username || "пользователь";
    if (!user?.id) {
        pushAlert("error", "Неизвестный пользователь");
        return;
    }
    if (!confirm(`Удалить пользователя ${username}?`)) {
        return;
    }
    try {
        await apiRequest(`/admin/users/${user.id}`, { method: "DELETE" });
        removeUserFromState(user.id);
        pushAlert("info", `Пользователь ${username} удалён`);
    } catch (error) {
        pushAlert("error", error.message || "Не удалось удалить пользователя");
        return;
    }
    await refreshUsersWithAlert("Не удалось обновить список пользователей после удаления");
}

async function handleUserPasswordReset(user) {
    if (!user?.id) {
        pushAlert("error", "Неизвестный пользователь");
        return;
    }
    const username = user.username || "пользователь";
    const nextPassword = prompt(`Введите новый пароль для ${username}`);
    if (nextPassword === null) {
        return; // пользователь отменил ввод
    }
    const password = nextPassword.trim();
    if (!password) {
        pushAlert("error", "Пароль не может быть пустым");
        return;
    }
    try {
        const payload = await apiRequest(`/admin/users/${user.id}`, {
            method: "PATCH",
            body: { password },
        });
        const updatedUser = payload.user?.username || username;
        pushAlert("success", `Пароль обновлён для ${updatedUser}`);
    } catch (error) {
        pushAlert("error", error.message || "Не удалось обновить пароль");
        return;
    }
    await refreshUsersWithAlert("Не удалось обновить список пользователей после обновления пароля");
}

async function handleDataAccessGrant(event) {
    event.preventDefault();
    if (!state.token) {
        return pushAlert("error", "Укажите admin token");
    }
    const form = getFormFromEvent(event);
    if (!form) {
        return;
    }
    const formData = new FormData(form);
    const actorId = (formData.get("actor_id") || "").toString();
    const domainId = (formData.get("data_domain_id") || "").toString();
    if (!actorId || !domainId) {
        pushAlert("error", "Выберите актор и комнату");
        return;
    }
    try {
        await apiRequest("/admin/data-access", {
            method: "POST",
            body: { actor_id: actorId, data_domain_id: domainId, effect: "allow" },
        });
        form.reset();
        renderDataAccessActorSelect();
        pushAlert("success", "Доступ выдан");
    } catch (error) {
        pushAlert("error", error.message || "Не удалось выдать доступ");
        return;
    }
    await refreshDataAccessWithAlert("Не удалось обновить список назначений после выдачи доступа");
}

async function handleDataAccessRevoke(binding) {
    if (!binding?.id) {
        pushAlert("error", "Неизвестное назначение");
        return;
    }
    if (!confirm("Отозвать доступ?")) {
        return;
    }
    try {
        await apiRequest(`/admin/data-access/${binding.id}`, { method: "DELETE" });
        pushAlert("info", "Доступ отозван");
    } catch (error) {
        pushAlert("error", error.message || "Не удалось отозвать доступ");
        return;
    }
    await refreshDataAccessWithAlert("Не удалось обновить список назначений после отзыва");
}

async function handleTraceLookup(event) {
    event.preventDefault();
    const form = getFormFromEvent(event);
    if (!form) {
        return;
    }
    const formData = new FormData(form);
    const traceId = (formData.get("trace_id") || "").toString().trim();
    if (!traceId) {
        pushAlert("error", "Введите trace_id");
        return;
    }
    try {
        const payload = await apiRequest(`/admin/replay/${traceId}`);
        state.trace = { traceId, ...payload };
        renderTrace(state.trace);
    } catch (error) {
        state.trace = null;
        renderTrace(null, error.message);
        pushAlert("error", error.message || "Trace не найден");
    }
}

function renderActors() {
    if (!elements.actorsList) return;
    if (!state.actors.length) {
        elements.actorsList.innerHTML = '<p class="placeholder">Ещё нет акторов.</p>';
        return;
    }
    const table = document.createElement("table");
    table.className = "admin-table";
    table.innerHTML = `
        <thead>
            <tr><th>Actor ID</th><th>Тип</th><th>Имя</th><th>Создан</th><th>Действия</th></tr>
        </thead>
    `;
    const tbody = document.createElement("tbody");
    state.actors.forEach((actor) => {
        const row = document.createElement("tr");
        row.innerHTML = `
            <td class="mono">${actor.actor_id}</td>
            <td>${actor.actor_type}</td>
            <td>${actor.display_name || "—"}</td>
            <td>${formatTimestamp(actor.created_at)}</td>
        `;
        const actionsCell = document.createElement("td");
        actionsCell.className = "admin-actions-cell";
        const deleteBtn = document.createElement("button");
        deleteBtn.type = "button";
        deleteBtn.className = "btn ghost small";
        deleteBtn.textContent = "Удалить";
        deleteBtn.addEventListener("click", () => handleActorDelete(actor));
        actionsCell.appendChild(deleteBtn);
        row.appendChild(actionsCell);
        tbody.appendChild(row);
    });
    table.appendChild(tbody);
    elements.actorsList.innerHTML = "";
    elements.actorsList.appendChild(table);
}

function renderActorSelect() {
    if (!elements.userActorSelect) return;
    const placeholder = document.createElement("option");
    placeholder.value = "";
    placeholder.textContent = "Выберите актор";
    const fragment = document.createDocumentFragment();
    fragment.appendChild(placeholder);
    state.actors.forEach((actor) => {
        const option = document.createElement("option");
        option.value = actor.actor_id;
        option.textContent = `${actor.display_name || actor.actor_id} · ${actor.actor_type}`;
        fragment.appendChild(option);
    });
    elements.userActorSelect.innerHTML = "";
    elements.userActorSelect.appendChild(fragment);
}

function renderDataAccessActorSelect() {
    if (!elements.dataAccessActorSelect) return;
    const fragment = document.createDocumentFragment();
    const placeholder = document.createElement("option");
    placeholder.value = "";
    placeholder.textContent = "Выберите актор";
    fragment.appendChild(placeholder);
    state.actors.forEach((actor) => {
        const option = document.createElement("option");
        option.value = actor.actor_id;
        option.textContent = `${actor.display_name || actor.actor_id} · ${actor.actor_type}`;
        fragment.appendChild(option);
    });
    elements.dataAccessActorSelect.innerHTML = "";
    elements.dataAccessActorSelect.appendChild(fragment);
}

function renderDataAccessDomainSelect() {
    if (!elements.dataAccessDomainSelect) return;
    const fragment = document.createDocumentFragment();
    const placeholder = document.createElement("option");
    placeholder.value = "";
    placeholder.textContent = "Выберите комнату";
    fragment.appendChild(placeholder);
    state.domains.forEach((domain) => {
        const option = document.createElement("option");
        option.value = domain.id;
        option.textContent = formatDomainLabel(domain.key, domain.description, domain.id);
        fragment.appendChild(option);
    });
    elements.dataAccessDomainSelect.innerHTML = "";
    elements.dataAccessDomainSelect.appendChild(fragment);
}

function formatDomainLabel(key, description, fallback) {
    if (key && description) {
        return `${key} · ${description}`;
    }
    if (key) {
        return key;
    }
    if (description) {
        return description;
    }
    return fallback || "—";
}

function renderDataAccess() {
    if (!elements.dataAccessList) return;
    if (!state.dataAccess.length) {
        elements.dataAccessList.innerHTML = '<p class="placeholder">Назначения отсутствуют.</p>';
        return;
    }
    const table = document.createElement("table");
    table.className = "admin-table";
    table.innerHTML = `
        <thead>
            <tr><th>Actor</th><th>Domain</th><th>Effect</th><th>Создан</th><th>Действия</th></tr>
        </thead>
    `;
    const tbody = document.createElement("tbody");
    state.dataAccess.forEach((item) => {
        const row = document.createElement("tr");
        row.innerHTML = `
            <td>${item.actor_display_name || item.actor_username || item.actor_id}</td>
            <td>${formatDomainLabel(item.data_domain_key, item.data_domain_description, item.data_domain_id)}</td>
            <td>${item.effect}</td>
            <td>${formatTimestamp(item.created_at)}</td>
        `;
        const actionsCell = document.createElement("td");
        actionsCell.className = "admin-actions-cell";
        const revokeBtn = document.createElement("button");
        revokeBtn.type = "button";
        revokeBtn.className = "btn ghost small";
        revokeBtn.textContent = "Revoke";
        revokeBtn.addEventListener("click", () => handleDataAccessRevoke(item));
        actionsCell.appendChild(revokeBtn);
        row.appendChild(actionsCell);
        tbody.appendChild(row);
    });
    table.appendChild(tbody);
    elements.dataAccessList.innerHTML = "";
    elements.dataAccessList.appendChild(table);
}

function removeActorFromState(actorId) {
    if (!actorId) {
        return;
    }
    const nextActors = state.actors.filter((actor) => actor.actor_id !== actorId);
    if (nextActors.length !== state.actors.length) {
        state.actors = nextActors;
        renderActors();
        renderActorSelect();
        renderDataAccessActorSelect();
    }
}

function upsertUser(user) {
    if (!user?.id) {
        return;
    }
    const existingIndex = state.users.findIndex((item) => item.id === user.id);
    if (existingIndex >= 0) {
        state.users[existingIndex] = user;
    } else {
        state.users = [user, ...state.users];
    }
    renderUsers();
}

function removeUserFromState(userId) {
    if (!userId) {
        return;
    }
    const nextUsers = state.users.filter((user) => user.id !== userId);
    if (nextUsers.length !== state.users.length) {
        state.users = nextUsers;
        renderUsers();
    }
}

function renderUsers() {
    if (!elements.usersList) return;
    if (!state.users.length) {
        elements.usersList.innerHTML = '<p class="placeholder">Список пуст.</p>';
        return;
    }
    const table = document.createElement("table");
    table.className = "admin-table";
    table.innerHTML = `
        <thead>
            <tr><th>Username</th><th>Actor</th><th>Создан</th><th>Действия</th></tr>
        </thead>
    `;
    const tbody = document.createElement("tbody");
    state.users.forEach((user) => {
        const row = document.createElement("tr");
        row.innerHTML = `
            <td class="mono">${user.username}</td>
            <td class="mono">${user.actor_id || "—"}</td>
            <td>${formatTimestamp(user.created_at)}</td>
        `;
        const actionsCell = document.createElement("td");
        actionsCell.className = "admin-actions-cell";
        const resetBtn = document.createElement("button");
        resetBtn.type = "button";
        resetBtn.className = "btn ghost small";
        resetBtn.textContent = "Сменить пароль";
        resetBtn.addEventListener("click", () => handleUserPasswordReset(user));
        const deleteBtn = document.createElement("button");
        deleteBtn.type = "button";
        deleteBtn.className = "btn ghost small";
        deleteBtn.textContent = "Удалить";
        deleteBtn.addEventListener("click", () => handleUserDelete(user));
        actionsCell.appendChild(resetBtn);
        actionsCell.appendChild(deleteBtn);
        row.appendChild(actionsCell);
        tbody.appendChild(row);
    });
    table.appendChild(tbody);
    elements.usersList.innerHTML = "";
    elements.usersList.appendChild(table);
}

function renderAudit() {
    if (!elements.auditList) return;
    if (!state.audit.length) {
        elements.auditList.innerHTML = '<p class="placeholder">События отсутствуют.</p>';
        return;
    }
    const list = document.createElement("ul");
    list.className = "admin-log-list";
    state.audit.forEach((entry) => {
        const item = document.createElement("li");
        item.innerHTML = `
            <div class="admin-log-item">
                <div>
                    <strong>${entry.action}</strong>
                    <span class="muted">${entry.actor}</span>
                </div>
                <div class="admin-log-meta">
                    <span>${entry.obj_type}</span>
                    <span class="mono">${entry.obj_id}</span>
                    <span>${formatTimestamp(entry.created_at)}</span>
                </div>
                <pre>${JSON.stringify(entry.data || {}, null, 2)}</pre>
            </div>
        `;
        list.appendChild(item);
    });
    elements.auditList.innerHTML = "";
    elements.auditList.appendChild(list);
}

function renderTrace(tracePayload, errorMessage) {
    if (!elements.traceResult) return;
    if (errorMessage) {
        elements.traceResult.innerHTML = `<p class="error">${errorMessage}</p>`;
        return;
    }
    if (!tracePayload) {
        elements.traceResult.innerHTML = '<p class="placeholder">Введите trace_id для просмотра событий.</p>';
        return;
    }
    const traceId = tracePayload.traceId;
    const docPayload = tracePayload.document;
    const events = tracePayload.events || [];
    const wrapper = document.createElement("div");
    wrapper.className = "admin-trace-card";
    const docBlock = docPayload
        ? `
            <div class="admin-trace-meta">
                <p><strong>Документ:</strong> ${docPayload.id || traceId}</p>
                <p>Статус: ${docPayload.status || "—"} · Reason: ${docPayload.reason_code || "—"}</p>
            </div>
        `
        : `<p class="muted">Документ не найден</p>`;
    const eventsBlock = events.length
        ? events
              .map(
                  (event) => `
            <div class="admin-trace-event">
                <div>
                    <strong>${event.action}</strong>
                    <span class="muted">${event.created_at}</span>
                </div>
                <pre>${JSON.stringify(event.data || {}, null, 2)}</pre>
            </div>`
              )
              .join("")
        : "<p class=\"muted\">Нет событий</p>";
    wrapper.innerHTML = docBlock + eventsBlock;
    elements.traceResult.innerHTML = "";
    elements.traceResult.appendChild(wrapper);
}

async function apiRequest(path, { method = "GET", body, headers = {} } = {}) {
    if (!state.token) {
        throw new Error("Admin token отсутствует");
    }
    const opts = { method, headers: new Headers(headers) };
    if (body && method !== "GET") {
        opts.headers.set("Content-Type", "application/json");
        opts.body = JSON.stringify(body);
    }
    opts.headers.set("X-Admin-Token", state.token);
    const response = await fetch(path, opts);
    const rawText = await response.text();
    let payload = {};
    if (rawText) {
        try {
            payload = JSON.parse(rawText);
        } catch {
            payload = { detail: rawText };
        }
    }
    if (!response.ok) {
        const message =
            payload.detail ||
            payload.error ||
            payload.reason ||
            payload.message ||
            response.statusText ||
            "request_failed";
        const error = new Error(typeof message === "string" ? message : JSON.stringify(message));
        error.payload = payload;
        error.status = response.status;
        throw error;
    }
    return payload;
}

function pushAlert(type, text) {
    if (!elements.alerts) {
        return;
    }
    const item = document.createElement("div");
    item.className = `chat-banner chat-banner-${type}`;
    item.textContent = text;
    elements.alerts.appendChild(item);
    setTimeout(() => item.remove(), 4000);
}

function showError(container, message) {
    container.textContent = message;
    container.classList.remove("hidden");
}

function hideError(container) {
    container?.classList.add("hidden");
    if (container) {
        container.textContent = "";
    }
}

function formatTimestamp(value) {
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
