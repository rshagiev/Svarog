const TOKEN_KEY = "svarokAdminToken";
const SENSITIVE_DOMAINS = new Set(["accounting", "hr", "security"]);
const DATA_ACCESS_SORT_DEFAULT = "name";

function createEmptyIndices() {
    return {
        usersByActorId: new Map(),
        actorsById: new Map(),
        domainById: new Map(),
        bindingByActorId: new Map(),
        bindingByActorAndDomain: new Map(),
        roomCountsByActorId: new Map(),
    };
}

const ICONS = {
    trash: `
        <svg class="icon" viewBox="0 0 20 20" aria-hidden="true" focusable="false">
            <path d="M7 2a2 2 0 0 0-2 2H3.5a.5.5 0 0 0 0 1h13a.5.5 0 1 0 0-1H15a2 2 0 0 0-2-2H7zm7.5 4h-9l.57 10.12A2 2 0 0 0 8.07 18h3.86a2 2 0 0 0 2-1.88L14.5 6zm-6.25 2a.5.5 0 0 1 .5.5v6a.5.5 0 0 1-1 0v-6a.5.5 0 0 1 .5-.5zm3.5 0a.5.5 0 0 1 .5.5v6a.5.5 0 0 1-1 0v-6a.5.5 0 0 1 .5-.5z" fill="currentColor"/>
        </svg>
    `,
    key: `
        <svg class="icon" viewBox="0 0 24 24" fill="none" aria-hidden="true" focusable="false">
            <circle cx="7.5" cy="12" r="3.25" stroke="currentColor" stroke-width="1.8"/>
            <circle cx="7.5" cy="12" r="0.9" fill="currentColor"/>
            <path stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" d="M10.75 12H20.5M17 12v3M19.5 12v2"/>
        </svg>
    `,
};

const state = {
    token: null,
    actors: [],
    users: [],
    audit: [],
    trace: null,
    domains: [],
    dataAccess: [],
    selection: {
        actorId: null,
        search: "",
        sort: DATA_ACCESS_SORT_DEFAULT,
    },
    advancedFilters: {
        isOpen: false,
        actorId: "",
        domainId: "",
        search: "",
    },
    indices: createEmptyIndices(),
    pendingDomainOps: new Set(),
    pendingBindingIds: new Set(),
    pendingBulkAction: null,
    loading: {
        actors: false,
        users: false,
        domains: false,
        dataAccess: false,
    },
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
    auditList: document.getElementById("admin-audit-list"),
    auditRefresh: document.getElementById("admin-audit-refresh"),
    traceForm: document.getElementById("admin-trace-form"),
    traceInput: document.getElementById("admin-trace-input"),
    traceResult: document.getElementById("admin-trace-result"),
    alerts: document.getElementById("admin-alerts"),
    dataAccessActorList: document.getElementById("data-access-actor-list"),
    dataAccessDetails: document.getElementById("data-access-details"),
    dataAccessSearch: document.getElementById("data-access-search"),
    dataAccessSortGroup: document.getElementById("data-access-sort"),
    dataAccessAdvancedToggle: document.getElementById("data-access-advanced-toggle"),
    dataAccessAdvancedFilters: document.getElementById("data-access-advanced-filters"),
    dataAccessAdvancedBody: document.getElementById("data-access-advanced-body"),
    dataAccessAdvancedSearch: document.getElementById("data-access-advanced-search"),
    dataAccessAdvancedActor: document.getElementById("data-access-advanced-actor"),
    dataAccessAdvancedDomain: document.getElementById("data-access-advanced-domain"),
    dataAccessAdvancedReset: document.getElementById("data-access-advanced-reset"),
    dataAccessAdvancedTable: document.getElementById("data-access-advanced-table"),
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
    renderDataAccessWorkspace();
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
    elements.auditRefresh?.addEventListener("click", () => loadAuditLog());
    elements.traceForm?.addEventListener("submit", handleTraceLookup);
    elements.dataAccessSearch?.addEventListener("input", handleActorSearchInput);
    elements.dataAccessSortGroup?.addEventListener("click", handleSortGroupClick);
    elements.dataAccessAdvancedToggle?.addEventListener("click", handleAdvancedToggle);
    elements.dataAccessAdvancedFilters?.addEventListener("submit", (event) => event.preventDefault());
    elements.dataAccessAdvancedSearch?.addEventListener("input", handleAdvancedSearchInput);
    elements.dataAccessAdvancedActor?.addEventListener("change", handleAdvancedActorFilterChange);
    elements.dataAccessAdvancedDomain?.addEventListener("change", handleAdvancedDomainFilterChange);
    elements.dataAccessAdvancedReset?.addEventListener("click", handleAdvancedReset);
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
    resetDataAccessUIState();
    renderActors();
    renderUsers();
    renderAudit();
    renderActorSelect();
    renderTrace(null);
    renderDataAccessWorkspace();
    showLogin();
}

function resetDataAccessUIState() {
    state.selection = { actorId: null, search: "", sort: DATA_ACCESS_SORT_DEFAULT };
    state.advancedFilters = { isOpen: false, actorId: "", domainId: "", search: "" };
    state.indices = createEmptyIndices();
    state.pendingDomainOps = new Set();
    state.pendingBindingIds = new Set();
    state.pendingBulkAction = null;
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
    setLoadingFlag("actors", true);
    try {
        const payload = await apiRequest("/admin/actors?limit=200");
        state.actors = payload.items || [];
        renderActors();
        renderActorSelect();
        recomputeDerivedState();
    } finally {
        setLoadingFlag("actors", false);
    }
}

async function loadUsers() {
    setLoadingFlag("users", true);
    try {
        const payload = await apiRequest("/admin/users?limit=200");
        state.users = payload.items || [];
        renderUsers();
        recomputeDerivedState();
    } finally {
        setLoadingFlag("users", false);
    }
}

async function loadDomains() {
    setLoadingFlag("domains", true);
    try {
        const payload = await apiRequest("/admin/data-domains");
        state.domains = payload.items || [];
        recomputeDerivedState();
    } finally {
        setLoadingFlag("domains", false);
    }
}

async function loadDataAccess() {
    setLoadingFlag("dataAccess", true);
    try {
        const payload = await apiRequest("/admin/data-access?limit=200");
        state.dataAccess = payload.items || [];
        recomputeDerivedState();
    } finally {
        setLoadingFlag("dataAccess", false);
    }
}

async function loadAuditLog() {
    const payload = await apiRequest("/admin/audit-log?limit=50");
    state.audit = payload.items || [];
    renderAudit();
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
        recomputeDerivedState();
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
        return;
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
        actionsCell.className = "admin-actions-td";
        const actionsWrap = document.createElement("div");
        actionsWrap.className = "admin-actions-cell";
        const deleteBtn = document.createElement("button");
        deleteBtn.type = "button";
        deleteBtn.className = "btn ghost small";
        deleteBtn.textContent = "Удалить";
        deleteBtn.addEventListener("click", () => handleActorDelete(actor));
        actionsWrap.appendChild(deleteBtn);
        actionsCell.appendChild(actionsWrap);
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

function removeActorFromState(actorId) {
    if (!actorId) {
        return;
    }
    const nextActors = state.actors.filter((actor) => actor.actor_id !== actorId);
    if (nextActors.length !== state.actors.length) {
        state.actors = nextActors;
        if (state.selection.actorId === actorId) {
            state.selection.actorId = null;
        }
        renderActors();
        renderActorSelect();
        recomputeDerivedState();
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
    recomputeDerivedState();
}

function removeUserFromState(userId) {
    if (!userId) {
        return;
    }
    const nextUsers = state.users.filter((user) => user.id !== userId);
    if (nextUsers.length !== state.users.length) {
        state.users = nextUsers;
        renderUsers();
        recomputeDerivedState();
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
        actionsCell.className = "admin-actions-td";
        const actionsWrap = document.createElement("div");
        actionsWrap.className = "admin-actions-cell";
        const resetBtn = document.createElement("button");
        resetBtn.type = "button";
        resetBtn.className = "icon-btn primary";
        resetBtn.setAttribute("aria-label", `Сменить пароль пользователя ${user.username}`);
        resetBtn.setAttribute("title", "Сменить пароль");
        resetBtn.innerHTML = ICONS.key;
        resetBtn.addEventListener("click", () => handleUserPasswordReset(user));
        const deleteBtn = document.createElement("button");
        deleteBtn.type = "button";
        deleteBtn.className = "icon-btn danger";
        deleteBtn.setAttribute("aria-label", `Удалить пользователя ${user.username}`);
        deleteBtn.setAttribute("title", "Удалить пользователя");
        deleteBtn.innerHTML = ICONS.trash;
        deleteBtn.addEventListener("click", () => handleUserDelete(user));
        actionsWrap.appendChild(resetBtn);
        actionsWrap.appendChild(deleteBtn);
        actionsCell.appendChild(actionsWrap);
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

function renderDataAccessWorkspace() {
    renderDataAccessSidebar();
    renderDataAccessDetails();
    renderAdvancedSection();
}

function renderDataAccessSidebar() {
    const listEl = elements.dataAccessActorList;
    if (!listEl) {
        return;
    }
    if (elements.dataAccessSearch && elements.dataAccessSearch.value !== state.selection.search) {
        elements.dataAccessSearch.value = state.selection.search;
    }
    if (elements.dataAccessSortGroup) {
        const buttons = elements.dataAccessSortGroup.querySelectorAll("[data-sort-option]");
        buttons.forEach((button) => {
            const sort = button.getAttribute("data-sort-option");
            if (sort === state.selection.sort) {
                button.classList.add("active");
            } else {
                button.classList.remove("active");
            }
        });
    }
    const isLoading = state.loading.actors && !state.actors.length;
    if (isLoading) {
        listEl.innerHTML = '<p class="placeholder">Загружаем акторов...</p>';
        return;
    }
    if (!state.actors.length) {
        listEl.innerHTML = '<p class="placeholder">Ещё нет акторов.</p>';
        return;
    }
    const search = state.selection.search.trim().toLowerCase();
    const filtered = state.actors
        .filter((actor) => {
            if (!search) {
                return true;
            }
            const usernames = (state.indices.usersByActorId.get(actor.actor_id) || []).join(" ");
            const haystack = `${actor.display_name || ""} ${actor.actor_id} ${actor.actor_type} ${usernames}`.toLowerCase();
            return haystack.includes(search);
        })
        .sort((a, b) => {
            if (state.selection.sort === "rooms") {
                const countA = state.indices.roomCountsByActorId.get(a.actor_id) || 0;
                const countB = state.indices.roomCountsByActorId.get(b.actor_id) || 0;
                if (countA !== countB) {
                    return countB - countA;
                }
            }
            const labelA = (a.display_name || a.actor_id || "").toLowerCase();
            const labelB = (b.display_name || b.actor_id || "").toLowerCase();
            return labelA.localeCompare(labelB);
        });
    if (!filtered.length) {
        const empty = document.createElement("div");
        empty.className = "placeholder";
        const message = document.createElement("p");
        message.className = "placeholder";
        message.textContent = "Нет акторов по заданному запросу.";
        empty.appendChild(message);
        if (state.selection.search) {
            const clearBtn = document.createElement("button");
            clearBtn.type = "button";
            clearBtn.className = "btn ghost small";
            clearBtn.textContent = "Очистить поиск";
            clearBtn.addEventListener("click", () => {
                state.selection.search = "";
                renderDataAccessSidebar();
            });
            empty.appendChild(clearBtn);
        }
        listEl.innerHTML = "";
        listEl.appendChild(empty);
        return;
    }
    const fragment = document.createDocumentFragment();
    filtered.forEach((actor) => {
        const button = document.createElement("button");
        button.type = "button";
        button.className = "data-access-actor";
        if (state.selection.actorId === actor.actor_id) {
            button.classList.add("is-selected");
        }
        const title = document.createElement("div");
        title.className = "data-access-actor-title";
        const label = document.createElement("span");
        label.textContent = actor.display_name || actor.actor_id;
        const badge = document.createElement("span");
        badge.className = "data-access-actor-type";
        badge.textContent = actor.actor_type;
        title.appendChild(label);
        title.appendChild(badge);
        const meta = document.createElement("div");
        meta.className = "data-access-actor-meta";
        const usernames = state.indices.usersByActorId.get(actor.actor_id) || [];
        const roomsCount = state.indices.roomCountsByActorId.get(actor.actor_id) || 0;

        const usersRow = document.createElement("div");
        usersRow.className = "data-access-actor-meta-row";
        const usersLabel = document.createElement("span");
        usersLabel.className = "muted small";
        usersLabel.textContent = "Linked users";
        const usersPreview = document.createElement("span");
        usersPreview.className = "data-access-actor-users";
        if (usernames.length) {
            const preview = usernames.slice(0, 2).join(", ");
            const more = usernames.length > 2 ? ` +${usernames.length - 2}` : "";
            usersPreview.textContent = `${preview}${more}`;
        } else {
            usersPreview.textContent = "нет логинов";
            usersPreview.classList.add("empty");
        }
        usersRow.appendChild(usersLabel);
        usersRow.appendChild(usersPreview);

        const roomsRow = document.createElement("div");
        roomsRow.className = "data-access-actor-meta-row";
        const roomsLabel = document.createElement("span");
        roomsLabel.className = "muted small";
        roomsLabel.textContent = "Rooms";
        const roomsValue = document.createElement("span");
        roomsValue.className = "data-access-actor-rooms";
        roomsValue.textContent = roomsCount.toString();
        roomsRow.appendChild(roomsLabel);
        roomsRow.appendChild(roomsValue);

        meta.appendChild(usersRow);
        meta.appendChild(roomsRow);
        button.appendChild(title);
        button.appendChild(meta);
        button.addEventListener("click", () => selectActor(actor.actor_id));
        fragment.appendChild(button);
    });
    listEl.innerHTML = "";
    listEl.appendChild(fragment);
}

function renderDataAccessDetails() {
    const container = elements.dataAccessDetails;
    if (!container) {
        return;
    }
    container.innerHTML = "";
    if (!state.selection.actorId) {
        container.innerHTML = `
            <div class="data-access-empty">
                <h4>Выберите актора</h4>
                <p class="muted">Найдите актора слева, чтобы увидеть его комнаты и связанные логины.</p>
                <p class="muted small">Доступ назначается актору; users наследуют через <code>user.actor_id</code>.</p>
            </div>
        `;
        return;
    }
    const actor = state.indices.actorsById.get(state.selection.actorId);
    if (!actor) {
        container.innerHTML = '<div class="data-access-empty"><p>Актор не найден.</p></div>';
        return;
    }
    const header = document.createElement("div");
    header.className = "data-access-actor-header";
    const headerLeft = document.createElement("div");
    const title = document.createElement("h4");
    title.textContent = actor.display_name || actor.actor_id;
    const subtitle = document.createElement("p");
    subtitle.className = "muted";
    subtitle.textContent = `${actor.actor_type || "—"}`;
    headerLeft.appendChild(title);
    headerLeft.appendChild(subtitle);
    const meta = document.createElement("div");
    meta.className = "data-access-actor-meta-block";
    const idLabel = document.createElement("span");
    idLabel.className = "muted small";
    idLabel.textContent = "Actor ID";
    const idValue = document.createElement("code");
    idValue.className = "mono";
    idValue.textContent = actor.actor_id;
    const copyBtn = document.createElement("button");
    copyBtn.type = "button";
    copyBtn.className = "btn ghost small";
    copyBtn.textContent = "Copy";
    copyBtn.addEventListener("click", () => copyActorId(actor.actor_id));
    meta.appendChild(idLabel);
    meta.appendChild(idValue);
    meta.appendChild(copyBtn);
    header.appendChild(headerLeft);
    header.appendChild(meta);
    container.appendChild(header);

    const linkedTitle = document.createElement("p");
    linkedTitle.className = "muted small";
    linkedTitle.textContent = "Linked users";
    container.appendChild(linkedTitle);
    const linkedUsers = document.createElement("div");
    linkedUsers.className = "data-access-linked-users";
    const usernames = state.indices.usersByActorId.get(actor.actor_id) || [];
    if (state.loading.users && !usernames.length) {
        const chip = document.createElement("span");
        chip.className = "data-access-chip";
        chip.textContent = "Загружаем пользователей...";
        linkedUsers.appendChild(chip);
    } else if (!usernames.length) {
        const chip = document.createElement("span");
        chip.className = "data-access-chip empty";
        chip.textContent = "no login users linked";
        linkedUsers.appendChild(chip);
    } else {
        usernames.forEach((username) => {
            const chip = document.createElement("span");
            chip.className = "data-access-chip";
            chip.textContent = username;
            linkedUsers.appendChild(chip);
        });
    }
    container.appendChild(linkedUsers);

    const actions = document.createElement("div");
    actions.className = "data-access-actions";
    const grantRecommended = document.createElement("button");
    grantRecommended.type = "button";
    grantRecommended.className = "btn ghost small";
    grantRecommended.disabled = true;
    grantRecommended.title = "Нет рекомендованного набора комнат";
    grantRecommended.textContent = "Grant all recommended";
    const revokeAllBtn = document.createElement("button");
    revokeAllBtn.type = "button";
    revokeAllBtn.className = "btn ghost small";
    const domainCount = (state.indices.bindingByActorId.get(actor.actor_id) || []).filter((binding) => {
        const domain = state.indices.domainById.get(binding.data_domain_id);
        return (domain?.key || "").toLowerCase() !== "generic";
    }).length;
    revokeAllBtn.textContent = "Revoke all (кроме generic)";
    revokeAllBtn.disabled = !domainCount || state.pendingBulkAction === actor.actor_id;
    revokeAllBtn.addEventListener("click", () => handleRevokeAll(actor));
    actions.appendChild(grantRecommended);
    actions.appendChild(revokeAllBtn);
    container.appendChild(actions);

    if (!state.domains.length) {
        const message = document.createElement("p");
        message.className = "data-access-note";
        message.textContent = state.loading.domains ? "Загружаем список комнат..." : "Комнаты не найдены.";
        container.appendChild(message);
        return;
    }

    const roomsGrid = document.createElement("div");
    roomsGrid.className = "data-access-rooms";
    const orderedDomains = getOrderedDomains();
    orderedDomains.forEach((domain) => {
        const card = document.createElement("div");
        card.className = "data-access-room-card";
        if ((domain.key || "").toLowerCase() === "generic") {
            card.classList.add("data-access-room-card--generic");
        }
        const headerRow = document.createElement("div");
        headerRow.className = "data-access-room-header";
        const keyLabel = document.createElement("span");
        keyLabel.textContent = domain.key || domain.id;
        const toggle = document.createElement("button");
        toggle.type = "button";
        toggle.className = "room-toggle";
        const binding = getBindingForDomain(actor.actor_id, domain.id);
        const isAllowed = Boolean(binding);
        const isPending = isDomainActionPending(actor.actor_id, domain.id) || state.pendingBulkAction === actor.actor_id;
        if (isAllowed) {
            toggle.classList.add("is-on");
        }
        if (isPending) {
            toggle.classList.add("is-loading");
            toggle.disabled = true;
        }
        toggle.setAttribute("aria-pressed", isAllowed ? "true" : "false");
        const dot = document.createElement("span");
        dot.className = "room-toggle-dot";
        const text = document.createElement("span");
        text.textContent = isPending ? "Saving..." : isAllowed ? "ON" : "OFF";
        toggle.appendChild(dot);
        toggle.appendChild(text);
        toggle.addEventListener("click", () => handleRoomToggle(actor, domain, isAllowed));
        headerRow.appendChild(keyLabel);
        headerRow.appendChild(toggle);
        const description = document.createElement("p");
        description.className = "data-access-room-description";
        description.textContent = formatDomainLabel(domain.key, domain.description, domain.id);
        card.appendChild(headerRow);
        card.appendChild(description);
        roomsGrid.appendChild(card);
    });
    container.appendChild(roomsGrid);
}

function renderAdvancedSection() {
    const body = elements.dataAccessAdvancedBody;
    if (!body) {
        return;
    }
    body.classList.toggle("collapsed", !state.advancedFilters.isOpen);
    if (elements.dataAccessAdvancedToggle) {
        elements.dataAccessAdvancedToggle.textContent = state.advancedFilters.isOpen ? "Скрыть таблицу" : "Показать таблицу";
    }
    renderAdvancedFilters();
    renderAdvancedTable();
}

function renderAdvancedFilters() {
    if (elements.dataAccessAdvancedSearch && elements.dataAccessAdvancedSearch.value !== state.advancedFilters.search) {
        elements.dataAccessAdvancedSearch.value = state.advancedFilters.search;
    }
    if (elements.dataAccessAdvancedActor) {
        const select = elements.dataAccessAdvancedActor;
        select.innerHTML = "";
        const placeholder = document.createElement("option");
        placeholder.value = "";
        placeholder.textContent = "Все акторы";
        select.appendChild(placeholder);
        const sortedActors = [...state.actors].sort((a, b) => (a.display_name || a.actor_id || "").localeCompare(b.display_name || b.actor_id || ""));
        sortedActors.forEach((actor) => {
            const option = document.createElement("option");
            option.value = actor.actor_id;
            option.textContent = actor.display_name || actor.actor_id;
            select.appendChild(option);
        });
        if (!state.actors.some((actor) => actor.actor_id === state.advancedFilters.actorId)) {
            state.advancedFilters.actorId = "";
        }
        select.value = state.advancedFilters.actorId;
    }
    if (elements.dataAccessAdvancedDomain) {
        const select = elements.dataAccessAdvancedDomain;
        select.innerHTML = "";
        const placeholder = document.createElement("option");
        placeholder.value = "";
        placeholder.textContent = "Все комнаты";
        select.appendChild(placeholder);
        getOrderedDomains().forEach((domain) => {
            const option = document.createElement("option");
            option.value = domain.id;
            option.textContent = formatDomainLabel(domain.key, domain.description, domain.id);
            select.appendChild(option);
        });
        if (!state.domains.some((domain) => domain.id === state.advancedFilters.domainId)) {
            state.advancedFilters.domainId = "";
        }
        select.value = state.advancedFilters.domainId;
    }
}

function renderAdvancedTable() {
    const container = elements.dataAccessAdvancedTable;
    if (!container) {
        return;
    }
    if (!state.advancedFilters.isOpen) {
        container.innerHTML = '<p class="placeholder">Таблица скрыта.</p>';
        return;
    }
    if (state.loading.dataAccess && !state.dataAccess.length) {
        container.innerHTML = '<p class="placeholder">Загружаем назначения...</p>';
        return;
    }
    if (!state.dataAccess.length) {
        container.innerHTML = '<p class="placeholder">Назначения отсутствуют.</p>';
        return;
    }
    const search = state.advancedFilters.search.trim().toLowerCase();
    const actorFilter = state.advancedFilters.actorId;
    const domainFilter = state.advancedFilters.domainId;
    const filtered = state.dataAccess.filter((binding) => {
        if (actorFilter && binding.actor_id !== actorFilter) {
            return false;
        }
        if (domainFilter && binding.data_domain_id !== domainFilter) {
            return false;
        }
        if (!search) {
            return true;
        }
        const actor = state.indices.actorsById.get(binding.actor_id);
        const domain = state.indices.domainById.get(binding.data_domain_id);
        const usernames = state.indices.usersByActorId.get(binding.actor_id) || [];
        const haystack = [
            actor?.display_name,
            actor?.actor_id,
            actor?.actor_type,
            domain?.key,
            domain?.description,
            binding.effect,
            ...usernames,
        ]
            .filter(Boolean)
            .join(" ")
            .toLowerCase();
        return haystack.includes(search);
    });
    if (!filtered.length) {
        container.innerHTML = '<p class="placeholder">Нет совпадающих назначений.</p>';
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
    filtered.forEach((binding) => {
        const row = document.createElement("tr");
        const actorCell = document.createElement("td");
        const actor = state.indices.actorsById.get(binding.actor_id);
        actorCell.innerHTML = `
            <div>${actor?.display_name || actor?.actor_id || binding.actor_id}</div>
            <div class="muted small mono">${binding.actor_id}</div>
        `;
        const domainCell = document.createElement("td");
        const domain = state.indices.domainById.get(binding.data_domain_id);
        domainCell.innerHTML = `
            <div>${formatDomainLabel(domain?.key, domain?.description, binding.data_domain_id)}</div>
            <div class="muted small">${domain?.key || "—"}</div>
        `;
        const effectCell = document.createElement("td");
        effectCell.textContent = binding.effect;
        const createdCell = document.createElement("td");
        createdCell.textContent = formatTimestamp(binding.created_at);
        const actionsCell = document.createElement("td");
        actionsCell.className = "admin-actions-td";
        const actionsWrap = document.createElement("div");
        actionsWrap.className = "admin-actions-cell";
        const revokeBtn = document.createElement("button");
        revokeBtn.type = "button";
        revokeBtn.className = "btn ghost small";
        revokeBtn.textContent = "Revoke";
        const pending = state.pendingBindingIds.has(binding.id);
        revokeBtn.disabled = pending;
        revokeBtn.addEventListener("click", () => handleBindingRevoke(binding));
        actionsWrap.appendChild(revokeBtn);
        actionsCell.appendChild(actionsWrap);
        row.appendChild(actorCell);
        row.appendChild(domainCell);
        row.appendChild(effectCell);
        row.appendChild(createdCell);
        row.appendChild(actionsCell);
        tbody.appendChild(row);
    });
    table.appendChild(tbody);
    container.innerHTML = "";
    container.appendChild(table);
}

function handleActorSearchInput(event) {
    state.selection.search = event.target.value || "";
    renderDataAccessSidebar();
}

function handleSortGroupClick(event) {
    const button = event.target.closest("[data-sort-option]");
    if (!button) {
        return;
    }
    const sort = button.getAttribute("data-sort-option");
    if (sort && sort !== state.selection.sort) {
        state.selection.sort = sort;
        renderDataAccessSidebar();
    }
}

function selectActor(actorId) {
    if (state.selection.actorId === actorId) {
        return;
    }
    state.selection.actorId = actorId;
    renderDataAccessDetails();
}

function handleAdvancedToggle() {
    state.advancedFilters.isOpen = !state.advancedFilters.isOpen;
    renderAdvancedSection();
}

function handleAdvancedSearchInput(event) {
    state.advancedFilters.search = event.target.value || "";
    renderAdvancedTable();
}

function handleAdvancedActorFilterChange(event) {
    state.advancedFilters.actorId = event.target.value || "";
    renderAdvancedTable();
}

function handleAdvancedDomainFilterChange(event) {
    state.advancedFilters.domainId = event.target.value || "";
    renderAdvancedTable();
}

function handleAdvancedReset() {
    state.advancedFilters = { ...state.advancedFilters, actorId: "", domainId: "", search: "" };
    renderAdvancedSection();
}

function getOrderedDomains() {
    if (!state.domains.length) {
        return [];
    }
    const generic = state.domains.filter((domain) => (domain.key || "").toLowerCase() === "generic");
    const others = state.domains
        .filter((domain) => (domain.key || "").toLowerCase() !== "generic")
        .sort((a, b) => (a.key || a.id || "").localeCompare(b.key || b.id || ""));
    return [...generic, ...others];
}

function recomputeDerivedState() {
    const usersByActorId = new Map();
    state.users.forEach((user) => {
        if (!user.actor_id) {
            return;
        }
        const list = usersByActorId.get(user.actor_id) || [];
        list.push(user.username);
        usersByActorId.set(user.actor_id, list);
    });
    const actorsById = new Map(state.actors.map((actor) => [actor.actor_id, actor]));
    const domainById = new Map(state.domains.map((domain) => [domain.id, domain]));
    const bindingByActorId = new Map();
    const bindingByActorAndDomain = new Map();
    const roomCountsByActorId = new Map();
    state.dataAccess.forEach((binding) => {
        if (!binding.actor_id || !binding.data_domain_id) {
            return;
        }
        if (binding.effect !== "allow") {
            return;
        }
        const list = bindingByActorId.get(binding.actor_id) || [];
        list.push(binding);
        bindingByActorId.set(binding.actor_id, list);
        let domainMap = bindingByActorAndDomain.get(binding.actor_id);
        if (!domainMap) {
            domainMap = new Map();
            bindingByActorAndDomain.set(binding.actor_id, domainMap);
        }
        domainMap.set(binding.data_domain_id, binding);
    });
    bindingByActorId.forEach((list, actorId) => {
        roomCountsByActorId.set(actorId, list.length);
    });
    state.indices = {
        usersByActorId,
        actorsById,
        domainById,
        bindingByActorId,
        bindingByActorAndDomain,
        roomCountsByActorId,
    };
    if (state.selection.actorId && !actorsById.has(state.selection.actorId)) {
        state.selection.actorId = null;
    }
    renderDataAccessWorkspace();
}

function getBindingForDomain(actorId, domainId) {
    return state.indices.bindingByActorAndDomain.get(actorId)?.get(domainId) || null;
}

function handleRoomToggle(actor, domain, isAllowed) {
    if (isAllowed) {
        const binding = getBindingForDomain(actor.actor_id, domain.id);
        if (!binding) {
            pushAlert("error", "Назначение не найдено");
            return;
        }
        if (!confirmRevokeDomain(domain)) {
            return;
        }
        handleBindingRevoke(binding, { actorId: actor.actor_id, domainId: domain.id, skipConfirm: true });
    } else {
        handleGrantDomain(actor.actor_id, domain);
    }
}

async function handleGrantDomain(actorId, domain) {
    setDomainOpPending(actorId, domain.id, true);
    try {
        await apiRequest("/admin/data-access", {
            method: "POST",
            body: { actor_id: actorId, data_domain_id: domain.id, effect: "allow" },
        });
        pushAlert("success", `Доступ ${domain.key || domain.id} выдан`);
        await refreshDataAccessWithAlert("Не удалось обновить список назначений после выдачи доступа");
    } catch (error) {
        pushAlert("error", error.message || "Не удалось выдать доступ");
    } finally {
        setDomainOpPending(actorId, domain.id, false);
    }
}

async function handleBindingRevoke(binding, options = {}) {
    const { actorId, domainId, skipConfirm } = options;
    const domain = state.indices.domainById.get(binding.data_domain_id);
    if (!skipConfirm && !confirmRevokeDomain(domain)) {
        return;
    }
    setBindingPending(binding.id, true);
    if (actorId && domainId) {
        setDomainOpPending(actorId, domainId, true);
    }
    try {
        await apiRequest(`/admin/data-access/${binding.id}`, { method: "DELETE" });
        pushAlert("info", "Доступ отозван");
        await refreshDataAccessWithAlert("Не удалось обновить список назначений после отзыва");
    } catch (error) {
        pushAlert("error", error.message || "Не удалось отозвать доступ");
    } finally {
        setBindingPending(binding.id, false);
        if (actorId && domainId) {
            setDomainOpPending(actorId, domainId, false);
        }
    }
}

async function handleRevokeAll(actor) {
    const domainMap = state.indices.bindingByActorAndDomain.get(actor.actor_id);
    if (!domainMap || !domainMap.size) {
        pushAlert("info", "Нет назначений для отзыва");
        return;
    }
    const bindings = [];
    domainMap.forEach((binding, domainId) => {
        const domain = state.indices.domainById.get(domainId);
        if ((domain?.key || "").toLowerCase() === "generic") {
            return;
        }
        bindings.push(binding);
    });
    if (!bindings.length) {
        pushAlert("info", "У актора остался только generic");
        return;
    }
    if (
        !confirm(
            `Отозвать ${bindings.length} доступ(а) у ${actor.display_name || actor.actor_id}? generic останется.`
        )
    ) {
        return;
    }
    state.pendingBulkAction = actor.actor_id;
    renderDataAccessDetails();
    try {
        for (const binding of bindings) {
            await apiRequest(`/admin/data-access/${binding.id}`, { method: "DELETE" });
        }
        pushAlert("info", "Доступы отозваны");
        await refreshDataAccessWithAlert("Не удалось обновить список назначений после массового отзыва");
    } catch (error) {
        pushAlert("error", error.message || "Не удалось отозвать доступы");
    } finally {
        state.pendingBulkAction = null;
        renderDataAccessDetails();
    }
}

function confirmRevokeDomain(domain) {
    if (!domain) {
        return confirm("Отозвать доступ?");
    }
    if (!requiresSensitiveConfirmation(domain.key)) {
        return true;
    }
    return confirm(`Отозвать доступ к комнате ${domain.key}?`);
}

function requiresSensitiveConfirmation(domainKey) {
    if (!domainKey) {
        return false;
    }
    return SENSITIVE_DOMAINS.has(domainKey.toLowerCase());
}

function setDomainOpPending(actorId, domainId, isPending) {
    const key = domainOpKey(actorId, domainId);
    if (isPending) {
        state.pendingDomainOps.add(key);
    } else {
        state.pendingDomainOps.delete(key);
    }
    renderDataAccessDetails();
}

function setBindingPending(bindingId, isPending) {
    if (isPending) {
        state.pendingBindingIds.add(bindingId);
    } else {
        state.pendingBindingIds.delete(bindingId);
    }
    renderAdvancedTable();
}

function isDomainActionPending(actorId, domainId) {
    return state.pendingDomainOps.has(domainOpKey(actorId, domainId));
}

function domainOpKey(actorId, domainId) {
    return `${actorId}:${domainId}`;
}

async function copyActorId(actorId) {
    try {
        await copyToClipboard(actorId);
        pushAlert("success", "Actor ID скопирован");
    } catch (error) {
        pushAlert("error", error.message || "Не удалось скопировать actor_id");
    }
}

async function copyToClipboard(text) {
    if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(text);
        return;
    }
    const textarea = document.createElement("textarea");
    textarea.value = text;
    textarea.style.position = "fixed";
    textarea.style.opacity = "0";
    document.body.appendChild(textarea);
    textarea.select();
    document.execCommand("copy");
    textarea.remove();
}

function setLoadingFlag(key, value) {
    state.loading[key] = value;
    renderDataAccessWorkspace();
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
