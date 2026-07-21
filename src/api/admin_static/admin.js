const state = {
  view: "dashboard",
  panels: [],
  contacts: [],
  objectPanelId: null,
  permissionPanelId: null,
  rulePanelId: null,
  contactPermissionSummary: {},
  runtimeConfig: null,
};

let lastFocusedElement = null;
let generatedFieldId = 0;

const $ = (selector) => document.querySelector(selector);

function notice(message, ok = true) {
  $("#notice").innerHTML = message ? `<div class="${ok ? "notice-ok" : "notice-error"}">${escapeHtml(message)}</div>` : "";
  if (message) {
    const toast = document.createElement("div");
    toast.className = `toast${ok ? "" : " error"}`;
    toast.textContent = message;
    $("#toast-region")?.appendChild(toast);
    window.setTimeout(() => toast.remove(), 4500);
  }
}

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

async function api(path, options = {}) {
  const response = await fetch(path, {
    credentials: "same-origin",
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  if (response.status === 401) {
    showLogin();
    throw new Error("Sessão expirada");
  }
  const text = await response.text();
  const data = text ? JSON.parse(text) : null;
  if (!response.ok) {
    const error = new Error(formatApiError(data?.detail));
    error.status = response.status;
    error.detail = data?.detail;
    throw error;
  }
  return data;
}

function formatApiError(detail) {
  if (Array.isArray(detail)) {
    return detail.map((item) => item.msg || item.message || JSON.stringify(item)).join(" ");
  }
  if (typeof detail === "object" && detail) {
    return detail.msg || detail.message || JSON.stringify(detail);
  }
  return detail || "Erro na requisição";
}

function showLogin() {
  $("#login").classList.remove("hidden");
  $("#app").classList.add("hidden");
  enhanceAccessibility($("#login"));
  document.title = "Acesso administrativo | Qlik Monitor | TRF5";
  window.setTimeout(() => $("#login-username")?.focus(), 0);
}

function showApp(user) {
  $("#login").classList.add("hidden");
  $("#app").classList.remove("hidden");
  $("#admin-user").textContent = user?.username || "";
  $(".user-avatar").textContent = String(user?.username || "A").trim().charAt(0).toUpperCase() || "A";
}

function formData(form) {
  return Object.fromEntries(new FormData(form).entries());
}

function boolValue(value) {
  return value === true || value === "true" || value === "on";
}

function numberOrNull(value) {
  if (value === "" || value === null || value === undefined) return null;
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : null;
}

function jsonOrNull(value) {
  if (!String(value || "").trim()) return null;
  return JSON.parse(value);
}

function jsonForTextarea(value) {
  if (!value) return "";
  return escapeHtml(JSON.stringify(value, null, 2));
}

function permissionLabel(value) {
  return {
    admin: "Administrador",
    nivel1: "Gestor",
    nivel2: "Observador",
    nivel3: "Tecnico",
  }[value] || value || "-";
}

function summaryLabel(value) {
  return { full: "Completo", short: "Resumido" }[value] || value || "-";
}

function yesNo(value) {
  return value ? "Sim" : "Nao";
}

function permissionWeight(value) {
  return { nivel3: 1, nivel2: 2, nivel1: 3, admin: 4 }[value] || 0;
}

function bestPermissionLabel(rows) {
  const active = rows.filter((item) => item.is_active);
  if (!active.length) return "Sem painel";
  const best = active.reduce((winner, item) => (permissionWeight(item.permission_level) > permissionWeight(winner.permission_level) ? item : winner), active[0]);
  return `${active.length} painel${active.length === 1 ? "" : "eis"} - maior nivel ${permissionLabel(best.permission_level)}`;
}

function setView(view, options = {}) {
  Object.assign(state, options);
  state.view = view;
  return render();
}

function panelOptions(selected) {
  return state.panels
    .map((panel) => `<option value="${panel.id}" ${String(panel.id) === String(selected || "") ? "selected" : ""}>${escapeHtml(panel.name)}</option>`)
    .join("");
}

function contactOptions(selected) {
  return state.contacts
    .map((contact) => {
      const label = contact.name || contact.email || contact.phone_e164 || `Contato ${contact.id}`;
      return `<option value="${contact.id}" ${String(contact.id) === String(selected || "") ? "selected" : ""}>${escapeHtml(label)}</option>`;
    })
    .join("");
}

async function loadLookups() {
  state.panels = await api("/admin/api/panels");
  state.contacts = await api("/admin/api/contacts");
}

async function loadRuntimeConfig() {
  if (!state.runtimeConfig) state.runtimeConfig = await api("/admin/api/system/status");
  return state.runtimeConfig;
}

function cronLocalEstimate(expression, timezone) {
  const parts = String(expression || "").trim().split(/\s+/);
  if (parts.length !== 5 || !/^\d+$/.test(parts[0]) || !/^\d+$/.test(parts[1])) return "";
  const minute = Number(parts[0]);
  const hour = Number(parts[1]);
  if (minute > 59 || hour > 23) return "";
  try {
    const now = new Date();
    const utcExample = new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate(), hour, minute));
    return new Intl.DateTimeFormat("pt-BR", {
      timeZone: timezone,
      hour: "2-digit",
      minute: "2-digit",
      hour12: false,
    }).format(utcExample);
  } catch (_error) {
    return "";
  }
}

function cronHelp(expression, runtime = state.runtimeConfig) {
  const timezone = runtime?.app_timezone || "America/Recife";
  const estimate = cronLocalEstimate(expression, timezone);
  return `Horário salvo e executado em UTC. Fuso local configurado: ${timezone}.${estimate ? ` Horário local estimado hoje: ${estimate} ${timezone}.` : ""}`;
}

function cronTableDisplay(expression) {
  if (!expression) return "-";
  const timezone = state.runtimeConfig?.app_timezone || "America/Recife";
  const estimate = cronLocalEstimate(expression, timezone);
  return `${escapeHtml(expression)} <small>UTC${estimate ? `<br>${escapeHtml(estimate)} ${escapeHtml(timezone)}` : ""}</small>`;
}

async function loadContactPermissionSummary() {
  const summary = {};
  state.contacts.forEach((contact) => {
    summary[contact.id] = [];
  });
  const permissionGroups = await Promise.all(
    state.panels.map((panel) => api(`/admin/api/panels/${panel.id}/permissions`).catch(() => []))
  );
  permissionGroups.flat().forEach((permission) => {
    if (!summary[permission.contact_id]) summary[permission.contact_id] = [];
    summary[permission.contact_id].push(permission);
  });
  return summary;
}

async function render() {
  notice("");
  document.querySelectorAll(".sidebar nav button").forEach((button) => {
    const isActive = button.dataset.view === state.view;
    button.classList.toggle("active", isActive);
    if (isActive) button.setAttribute("aria-current", "page");
    else button.removeAttribute("aria-current");
  });
  const titles = {
    dashboard: "Visão geral",
    panels: "Painéis",
    objects: "Objetos monitorados",
    contacts: "Contatos",
    permissions: "Recebimento",
    rules: "Regras de notificação",
    history: "Histórico",
    status: "Status do sistema",
  };
  const subtitles = {
    dashboard: "Visão geral da operação e dos envios.",
    panels: "Configure apps Qlik, filtros e segurança de envio.",
    objects: "Escolha e valide os indicadores monitorados.",
    contacts: "Gerencie destinatários e canais de comunicação.",
    permissions: "Defina quem recebe cada painel e com qual nível.",
    rules: "Controle frequência, canal e próximos disparos.",
    history: "Audite quem recebeu o quê, quando e por qual processo.",
    status: "Acompanhe serviços e configurações essenciais.",
  };
  const currentTitle = titles[state.view] || "Administração";
  $("#view-title").textContent = currentTitle;
  $("#breadcrumb-current").textContent = currentTitle;
  $("#view-subtitle").textContent = subtitles[state.view] || "";
  document.title = `${currentTitle} | Qlik Monitor | TRF5`;
  $("#refresh").disabled = true;
  $("#view").setAttribute("aria-busy", "true");
  try {
    if (state.view !== "dashboard" && state.view !== "status") {
      await loadLookups();
    }
    await views[state.view]();
    improveCurrentLabels();
    enhanceAccessibility();
    await refreshServiceIndicators();
  } catch (error) {
    notice(error.message, false);
  } finally {
    $("#refresh").disabled = false;
    $("#view").setAttribute("aria-busy", "false");
    const updatedAt = new Date();
    $("#last-updated").dateTime = updatedAt.toISOString();
    $("#last-updated").textContent = new Intl.DateTimeFormat("pt-BR", {
      hour: "2-digit",
      minute: "2-digit",
    }).format(updatedAt);
  }
}

async function refreshServiceIndicators() {
  try {
    const [status, control] = await Promise.all([
      api("/admin/api/system/status"),
      api("/admin/api/notification-control"),
    ]);
    const runs = status.runs || [];
    const scheduler = runs.find((item) => item.process_name === "scheduler");
    const watcher = runs.find((item) => item.process_name === "watcher");
    $("#service-indicators").innerHTML = `
      <span class="service-chip ${runIsFresh(scheduler) ? "ok" : "warning"}">Scheduler</span>
      <span class="service-chip ${runIsFresh(watcher) ? "ok" : "warning"}">Watcher</span>
      <span class="service-chip ${control.notifications_paused ? "warning" : "ok"}">${control.notifications_paused ? "Modo configuração" : "Envios ativos"}</span>`;
  } catch (_error) {
    $("#service-indicators").innerHTML = '<span class="service-chip warning">Status indisponível</span>';
  }
}

function formatDate(value) {
  if (!value) return "-";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return escapeHtml(value);
  return new Intl.DateTimeFormat("pt-BR", { dateStyle: "short", timeStyle: "short" }).format(date);
}

function runIsFresh(run) {
  const timestamp = new Date(run?.finished_at || run?.started_at || 0).getTime();
  return run?.status === "success" && Number.isFinite(timestamp) && Date.now() - timestamp < 5 * 60 * 1000;
}

function improveCurrentLabels() {
  setLabelPrefix('input[name="file_name"]', "Nome técnico interno");
  setLabelPrefix('input[name="qlik_app_id"]', "ID do aplicativo no Qlik");
  setLabelPrefix('select[name="min_permission_level"]', "Nível mínimo de acesso");
  setLabelPrefix('select[name="schedule_preset"]', "Frequência de verificação/envio");
  setLabelPrefix('textarea[name="filter_config"]', "Filtros avançados JSON (opcional)");
}

function setLabelPrefix(selector, text) {
  const field = document.querySelector(selector);
  const label = field?.closest("label");
  if (!label) return;
  const node = Array.from(label.childNodes).find((item) => item.nodeType === Node.TEXT_NODE);
  if (node) node.textContent = text;
  if (selector.includes("qlik_app_id") && !label.querySelector("small")) {
    label.appendChild(helpText("Copie o ID do app no Qlik."));
  }
  if (selector.includes("min_permission_level") && !label.querySelector("small")) {
    label.appendChild(helpText("Administrador > Gestor > Observador > Técnico."));
  }
  if (selector.includes("filter_config") && !label.querySelector("small")) {
    label.appendChild(helpText("Opcional. Use tokens dinâmicos para manter mês e ano atualizados automaticamente."));
  }
}

function enhanceAccessibility(root = document) {
  root.querySelectorAll("input, select, textarea").forEach((field) => {
    if (!field.id) field.id = `admin-field-${++generatedFieldId}`;
    const label = field.closest("label") || root.querySelector(`label[for="${CSS.escape(field.id)}"]`);
    if (label && !label.htmlFor) label.htmlFor = field.id;
    if (field.required) {
      field.setAttribute("aria-required", "true");
      label?.classList.add("required-field");
    }
    const help = label?.querySelector(":scope > small");
    if (help) {
      if (!help.id) help.id = `${field.id}-help`;
      const describedBy = new Set((field.getAttribute("aria-describedby") || "").split(/\s+/).filter(Boolean));
      describedBy.add(help.id);
      field.setAttribute("aria-describedby", Array.from(describedBy).join(" "));
    }
  });
  root.querySelectorAll("table").forEach((table) => {
    if (!table.getAttribute("aria-label")) {
      table.setAttribute("aria-label", $("#view-title")?.textContent || "Dados administrativos");
    }
    table.querySelectorAll("thead th").forEach((header) => header.setAttribute("scope", "col"));
  });
  root.querySelectorAll(".actions").forEach((group) => {
    group.setAttribute("role", "group");
    group.setAttribute("aria-label", "Ações disponíveis");
  });
}

function helpText(text) {
  const small = document.createElement("small");
  small.textContent = text;
  return small;
}

function filterDiagnosticsMarkup(panelId = "", includePanelSelect = false) {
  return `
    <section class="filter-diagnostics wide" data-panel-id="${escapeHtml(panelId)}">
      <div class="filter-diagnostics-title">
        <strong>Diagnóstico de filtros no Qlik</strong>
        <small>Consulte os nomes e valores exatamente como existem no aplicativo.</small>
      </div>
      <div class="filter-diagnostics-controls">
        ${includePanelSelect ? `<label>Painel para consulta<select data-filter-panel>${panelOptions(panelId)}</select></label>` : ""}
        <label>Campo<select data-filter-field><option value="">Liste os campos primeiro</option></select></label>
        <label>Buscar dentro dos valores<input data-filter-search placeholder="Ex.: Contorno"></label>
      </div>
      <div class="actions">
        <button type="button" class="secondary" data-list-filter-fields>Listar campos</button>
        <button type="button" class="secondary" data-search-filter-values>Buscar valores</button>
        <button type="button" data-test-panel-filters>Validar filtros</button>
      </div>
      <div class="filter-diagnostics-result" data-filter-result>
        <small>Os resultados aparecerão aqui sem alterar o cadastro.</small>
      </div>
    </section>`;
}

function filterTokenToolbar() {
  return `<div class="token-toolbar wide" aria-label="Inserir token dinâmico">
    <button type="button" class="secondary" data-insert-filter-token="**CURRENT_YEAR**">Ano atual</button>
    <button type="button" class="secondary" data-insert-filter-token="**CURRENT_MONTH_SHORT**">Mês atual</button>
    <button type="button" class="secondary" data-insert-filter-token="**PREVIOUS_YEAR**">Ano anterior</button>
    <button type="button" class="secondary" data-insert-filter-token="**PREVIOUS_MONTH_SHORT**">Mês anterior</button>
  </div>`;
}

const DYNAMIC_FILTER_VALUES = [
  { token: "**CURRENT_YEAR**", label: "Ano atual", help: "Resolvido automaticamente para o ano corrente." },
  { token: "**CURRENT_MONTH_SHORT**", label: "Mês atual", help: "Usa o padrão abreviado do Qlik, como Jul, Ago ou Set." },
  { token: "**PREVIOUS_YEAR**", label: "Ano anterior", help: "Resolvido automaticamente para o ano anterior." },
  { token: "**PREVIOUS_MONTH_SHORT**", label: "Mês anterior", help: "Usa o mês abreviado imediatamente anterior." },
];
const DYNAMIC_FILTER_TOKENS = new Set(DYNAMIC_FILTER_VALUES.map((item) => item.token));

function visualFilterBuilderMarkup(panelId, filterConfig) {
  return `
    <section class="filter-builder wide" data-filter-builder data-panel-id="${escapeHtml(panelId)}">
      <div class="filter-builder-heading">
        <div>
          <strong>Filtros do relatório</strong>
          <small>Escolha campos e valores reais do Qlik. O JSON será montado automaticamente.</small>
        </div>
        <div class="actions">
          <button type="button" class="secondary" data-builder-load-fields>Carregar campos</button>
          <button type="button" data-builder-add-filter>Adicionar filtro</button>
        </div>
      </div>
      <div data-builder-warning></div>
      <div class="filter-builder-rows" data-builder-rows></div>
      <div class="filter-builder-actions">
        <button type="button" data-builder-validate>Validar filtros</button>
        <button type="button" class="secondary" data-builder-preview>Pré-visualizar relatório</button>
        <button type="button" class="secondary" data-builder-toggle-json>Mostrar JSON avançado</button>
      </div>
      <div class="advanced-filter-json hidden" data-builder-json-panel>
        <label>JSON avançado
          <textarea name="filter_config" spellcheck="false" placeholder='{"selections":[],"scenarios":[]}'>${jsonForTextarea(filterConfig || { selections: [], scenarios: [] })}</textarea>
          <small>O sistema continua salvando este conteúdo em <code>filter_config</code>. Edições manuais precisam ser aplicadas ao modo visual.</small>
        </label>
        ${filterTokenToolbar()}
        <button type="button" class="secondary" data-builder-apply-json>Aplicar JSON ao modo visual</button>
      </div>
      <div class="filter-diagnostics-result" data-filter-result>
        <small>Valide os filtros ou abra a prévia antes de salvar.</small>
      </div>
    </section>`;
}

function parseVisualFilterConfig(filterConfig) {
  const config = filterConfig || { selections: [], scenarios: [] };
  if (!config || typeof config !== "object" || Array.isArray(config)) {
    return { compatible: false, reason: "A configuração não é um objeto JSON válido para edição visual.", filters: [] };
  }
  const allowedRootKeys = new Set(["selections", "scenarios"]);
  const hasAdvancedRoot = Object.keys(config).some((key) => !allowedRootKeys.has(key));
  const scenarios = config.scenarios || [];
  const selections = config.selections || [];
  const compatibleSelections = Array.isArray(selections) && selections.every((selection) => {
    if (!selection || typeof selection !== "object" || Array.isArray(selection)) return false;
    const keys = Object.keys(selection);
    return keys.every((key) => key === "field" || key === "values")
      && typeof selection.field === "string"
      && Array.isArray(selection.values)
      && selection.values.every((value) => ["string", "number"].includes(typeof value));
  });
  if (hasAdvancedRoot || !Array.isArray(scenarios) || scenarios.length || !compatibleSelections) {
    return {
      compatible: false,
      reason: "Este JSON possui configuração avançada que não pode ser editada visualmente.",
      filters: [],
    };
  }
  return {
    compatible: true,
    filters: selections.map((selection) => {
      const values = [...selection.values];
      const dynamic = values.length === 1 && DYNAMIC_FILTER_TOKENS.has(String(values[0]));
      return {
        field: selection.field,
        mode: dynamic ? "dynamic" : "fixed",
        values,
        results: [],
        search: "",
      };
    }),
  };
}

function initializeFilterBuilder(builder, filterConfig) {
  const parsed = parseVisualFilterConfig(filterConfig);
  builder._filterBuilderState = {
    compatible: parsed.compatible,
    reason: parsed.reason || "",
    fields: parsed.filters.map((filter) => ({
      name: filter.field,
      technical_name: filter.field,
      display_name: filter.field,
    })),
    filters: parsed.filters,
  };
  renderVisualFilterBuilder(builder, { syncJson: false });
}

function builderState(builder) {
  if (!builder?._filterBuilderState) throw new Error("O construtor de filtros não foi inicializado.");
  return builder._filterBuilderState;
}

function builderFieldOptions(state, selected = "") {
  const fields = [...state.fields];
  if (selected && !fields.some((field) => (field.technical_name || field.name) === selected)) {
    fields.unshift({ name: selected, technical_name: selected, display_name: selected });
  }
  return `<option value="">Selecione um campo</option>${fields.map((field) => {
    const technical = field.technical_name || field.name;
    const display = field.display_name || technical;
    const suffix = display === technical ? "" : ` — ${technical}`;
    return `<option value="${escapeHtml(technical)}" ${technical === selected ? "selected" : ""}>${escapeHtml(display + suffix)}</option>`;
  }).join("")}`;
}

function dynamicFilterOptions(selected) {
  return DYNAMIC_FILTER_VALUES.map((item) => `
    <option value="${item.token}" ${selected === item.token ? "selected" : ""}>${item.label}</option>
  `).join("");
}

function renderBuilderSelectedValues(filter, filterIndex) {
  if (!filter.values.length) return '<p class="helper">Nenhum valor selecionado.</p>';
  return `<div class="selected-filter-values">${filter.values.map((value, valueIndex) => `
    <span class="filter-value-chip"><span>${escapeHtml(value)}</span><button type="button" title="Remover valor" aria-label="Remover ${escapeHtml(value)}" data-builder-remove-value data-filter-index="${filterIndex}" data-value-index="${valueIndex}">×</button></span>
  `).join("")}</div>`;
}

function renderBuilderSearchResults(filter, filterIndex) {
  if (!filter.results.length) return "";
  return `<div class="builder-value-results" aria-label="Valores encontrados">${filter.results.map((item, resultIndex) => {
    const checked = filter.values.includes(item.text);
    return `<label><input type="checkbox" data-builder-result-value data-filter-index="${filterIndex}" data-result-index="${resultIndex}" ${checked ? "checked" : ""}><span>${escapeHtml(item.text)}</span></label>`;
  }).join("")}</div>`;
}

function renderVisualFilterBuilder(builder, { syncJson = true } = {}) {
  const state = builderState(builder);
  const rows = builder.querySelector("[data-builder-rows]");
  const warning = builder.querySelector("[data-builder-warning]");
  const addButton = builder.querySelector("[data-builder-add-filter]");
  addButton.disabled = !state.compatible;
  warning.innerHTML = state.compatible ? "" : `
    <div class="notice-warning"><strong>Modo avançado ativo.</strong> ${escapeHtml(state.reason)}
      <button type="button" class="secondary" data-builder-reset>Substituir por filtros visuais</button>
    </div>`;
  if (!state.compatible) {
    rows.innerHTML = '<div class="builder-empty"><strong>Configuração preservada</strong>Abra o JSON avançado para revisar ou substitua por uma configuração visual.</div>';
    return;
  }
  rows.innerHTML = state.filters.length ? state.filters.map((filter, index) => {
    const dynamicToken = filter.mode === "dynamic" ? String(filter.values[0] || DYNAMIC_FILTER_VALUES[0].token) : "";
    const dynamicInfo = DYNAMIC_FILTER_VALUES.find((item) => item.token === dynamicToken) || DYNAMIC_FILTER_VALUES[0];
    return `
      <div class="filter-builder-row" data-filter-index="${index}">
        <div class="filter-row-heading"><strong>Filtro ${index + 1}</strong><button type="button" class="secondary" data-builder-remove-filter data-filter-index="${index}">Remover</button></div>
        <div class="filter-row-controls">
          <label>Campo do Qlik<select data-builder-field data-filter-index="${index}">${builderFieldOptions(state, filter.field)}</select><small>O nome técnico exibido após o traço será salvo.</small></label>
          <label>Tipo de valor<select data-builder-mode data-filter-index="${index}"><option value="fixed" ${filter.mode === "fixed" ? "selected" : ""}>Valor fixo</option><option value="dynamic" ${filter.mode === "dynamic" ? "selected" : ""}>Valor dinâmico</option></select></label>
        </div>
        ${filter.mode === "dynamic" ? `
          <div class="dynamic-filter-control">
            <label>Período automático<select data-builder-dynamic data-filter-index="${index}">${dynamicFilterOptions(dynamicToken)}</select><small>${escapeHtml(dynamicInfo.help)}</small></label>
            <span class="tag info">Dinâmico</span>
          </div>` : `
          <div class="fixed-filter-control">
            <div class="value-search-row">
              <label>Buscar valores reais<input data-builder-search-input data-filter-index="${index}" value="${escapeHtml(filter.search || "")}" placeholder="Ex.: Contorno"></label>
              <button type="button" class="secondary" data-builder-search-values data-filter-index="${index}" ${filter.field ? "" : "disabled"}>Buscar no Qlik</button>
            </div>
            ${renderBuilderSelectedValues(filter, index)}
            ${renderBuilderSearchResults(filter, index)}
          </div>`}
      </div>`;
  }).join("") : `
    <div class="builder-empty"><strong>Nenhum filtro configurado</strong>Clique em “Adicionar filtro” e carregue os campos do aplicativo Qlik.</div>`;
  if (syncJson) syncBuilderJson(builder);
}

function syncBuilderJson(builder) {
  const state = builderState(builder);
  if (!state.compatible) return;
  const textarea = builder.querySelector('textarea[name="filter_config"]');
  const config = {
    selections: state.filters
      .filter((filter) => filter.field && filter.values.length)
      .map((filter) => ({ field: filter.field, values: [...filter.values] })),
    scenarios: [],
  };
  textarea.value = JSON.stringify(config, null, 2);
}

async function loadBuilderFields(builder) {
  const panelId = builder.dataset.panelId;
  const resultArea = builder.querySelector("[data-filter-result]");
  resultArea.innerHTML = "<small>Consultando os campos disponíveis no Qlik...</small>";
  const result = await api(`/admin/api/panels/${panelId}/fields`);
  const state = builderState(builder);
  state.fields = result.fields || [];
  renderVisualFilterBuilder(builder);
  resultArea.innerHTML = `<div class="notice-ok"><strong>${state.fields.length} campo(s) carregado(s).</strong> Escolha o nome amigável; o campo técnico será salvo automaticamente.</div>`;
}

async function searchBuilderFieldValues(builder, filterIndex) {
  const state = builderState(builder);
  const filter = state.filters[filterIndex];
  if (!filter?.field) throw new Error("Escolha um campo antes de buscar valores.");
  const input = builder.querySelector(`[data-builder-search-input][data-filter-index="${filterIndex}"]`);
  filter.search = input?.value || "";
  const resultArea = builder.querySelector("[data-filter-result]");
  resultArea.innerHTML = `<small>Buscando valores reais em ${escapeHtml(filter.field)}...</small>`;
  const params = new URLSearchParams({ limit: "200", search: filter.search });
  const result = await api(`/admin/api/panels/${builder.dataset.panelId}/fields/${encodeURIComponent(filter.field)}/values?${params}`);
  filter.results = result.values || [];
  renderVisualFilterBuilder(builder);
  resultArea.innerHTML = filter.results.length
    ? `<div class="notice-info"><strong>${filter.results.length} valor(es) encontrado(s).</strong> Marque um ou mais valores para incluir no filtro.</div>`
    : '<div class="notice-warning"><strong>Nenhum valor encontrado.</strong> Tente uma parte menor do texto.</div>';
}

function builderFilterConfig(builder) {
  syncBuilderJson(builder);
  try {
    return jsonOrNull(builder.querySelector('textarea[name="filter_config"]')?.value) || { selections: [], scenarios: [] };
  } catch (_error) {
    throw new Error("O JSON dos filtros está inválido. Revise vírgulas, chaves e aspas.");
  }
}

async function validateVisualFilters(builder) {
  const resultArea = builder.querySelector("[data-filter-result]");
  resultArea.innerHTML = "<small>Validando campos, valores e objetos no Qlik...</small>";
  const result = await api(`/admin/api/panels/${builder.dataset.panelId}/filters/test`, {
    method: "POST",
    body: JSON.stringify(builderFilterConfig(builder)),
  });
  renderFilterTestResult(builder, result);
  return result;
}

function previewCell(value) {
  if (value === null || value === undefined) return "-";
  if (typeof value !== "object") return String(value);
  if (value.qText !== undefined && value.qText !== null) return String(value.qText);
  if (value.qNum !== undefined && value.qNum !== null) return String(value.qNum);
  return JSON.stringify(value);
}

function reportPreviewObject(name, item) {
  if (item.type === "kpi" || item.type === "expression") {
    return `<tr><td>${escapeHtml(name)}</td><td>${escapeHtml(previewCell(item.value))}</td></tr>`;
  }
  const rows = (item.rows || []).slice(0, 3);
  const value = rows.length
    ? rows.map((row) => Array.isArray(row) ? row.map(previewCell).join(" | ") : previewCell(row)).join("\n")
    : "Sem linhas para exibir";
  return `<tr><td>${escapeHtml(item.title || name)}</td><td class="preview-multiline">${escapeHtml(value)}</td></tr>`;
}

function renderReportPreview(builder, result) {
  const panel = state.panels.find((item) => String(item.id) === String(builder.dataset.panelId));
  const samples = result.sample || {};
  const rows = Object.values(samples).flatMap((context) => Object.entries(context || {}));
  const resolved = (result.resolved_filters?.selections || [])
    .map((selection) => `${selection.field}: ${(selection.values || []).join(", ")}`);
  builder.querySelector("[data-filter-result]").innerHTML = `
    <div class="report-preview">
      <div class="report-preview-heading"><span>Prévia, nenhum envio será realizado</span><h3>${escapeHtml(panel?.name || "Relatório do painel")}</h3><p>Indicadores atualizados conforme os filtros configurados.</p></div>
      <div class="preview-filter-line"><strong>Filtros aplicados:</strong> ${escapeHtml(resolved.join(" | ") || "Nenhum filtro")}</div>
      ${rows.length ? `<div class="table-wrap"><table><thead><tr><th>Indicador</th><th>Valor / amostra</th></tr></thead><tbody>${rows.map(([name, item]) => reportPreviewObject(name, item)).join("")}</tbody></table></div>` : `
        <div class="notice-warning"><strong>Prévia sem dados.</strong> ${escapeHtml(result.message || "Os objetos monitorados não retornaram valores.")}</div>`}
      ${(result.objects_empty || []).length ? `<p class="helper">Objetos sem dados: ${escapeHtml(objectNames(result.objects_empty).join(", "))}</p>` : ""}
    </div>`;
}

function diagnosticsPanelId(container) {
  return container.dataset.panelId || container.querySelector("[data-filter-panel]")?.value || "";
}

function renderFieldsResult(container, fields) {
  const fieldSelect = container.querySelector("[data-filter-field]");
  fieldSelect.innerHTML = fields.length
    ? fields.map((field) => {
      const technical = field.technical_name || field.name;
      const display = field.display_name || technical;
      return `<option value="${escapeHtml(technical)}">${escapeHtml(display === technical ? display : `${display} — ${technical}`)}</option>`;
    }).join("")
    : '<option value="">Nenhum campo encontrado</option>';
  container.querySelector("[data-filter-result]").innerHTML = `
    <p><strong>${fields.length} campo(s) encontrado(s).</strong></p>
    <div class="diagnostics-table-wrap"><table><thead><tr><th>Nome amigável</th><th>Campo técnico</th><th>Valores distintos</th><th>Tipo/tags</th></tr></thead><tbody>
      ${fields.map((field) => `<tr><td>${escapeHtml(field.display_name || field.name)}</td><td><code>${escapeHtml(field.technical_name || field.name)}</code></td><td>${escapeHtml(field.distinct_count ?? "Não informado pelo Qlik")}</td><td>${escapeHtml(field.type || (field.tags || []).join(", ") || "-")}</td></tr>`).join("") || emptyRow(4)}
    </tbody></table></div>`;
}

function renderFieldValues(container, result) {
  container._qlikFieldValues = result.values || [];
  container.querySelector("[data-filter-result]").innerHTML = `
    <p><strong>${container._qlikFieldValues.length} valor(es) encontrado(s) em ${escapeHtml(result.field)}.</strong>
      ${result.total_distinct ? `<small>Total distinto no campo: ${escapeHtml(result.total_distinct)}.</small>` : ""}</p>
    <div class="filter-value-list">
      ${container._qlikFieldValues.map((item, index) => `
        <div><code>${escapeHtml(item.text)}</code><button type="button" class="secondary" data-add-filter-value="${index}">Adicionar ao JSON</button></div>
      `).join("") || "<p>Nenhum valor corresponde à busca. Tente uma parte menor do nome.</p>"}
    </div>
    ${result.truncated ? "<small>A busca atingiu o limite de leitura. Refine o texto pesquisado.</small>" : ""}`;
}

function objectNames(items) {
  return (items || []).map((item) => item.name || item.id).filter(Boolean);
}

function renderFilterTestResult(container, result) {
  const missingValues = (result.values_not_found || []).map((item) => {
    const suggestions = (item.suggestions || []).length ? ` Sugestões: ${(item.suggestions || []).join("; ")}` : "";
    return `${item.field}: ${item.requested}.${suggestions}`;
  });
  const foundValues = (result.values_found || []).map((item) => `${item.field}: ${item.actual}`);
  const hasData = objectNames(result.objects_with_data);
  const empty = objectNames(result.objects_empty);
  const activeSelections = (result.final_active_selections || []).map((selection) => {
    const values = (selection.selected_values || []).map((item) => `${item.text ?? item.num} (${item.state})`);
    return `${selection.field}: ${values.join(", ") || "não ficou ativo"}`;
  });
  const ignoredFilters = (result.ignored_filters || []).map((selection) => `${selection.field}: ${(selection.values || []).join(", ")}`);
  container.querySelector("[data-filter-result]").innerHTML = `
    <div class="diagnostic-summary ${result.status === "ok" ? "ok" : result.status === "invalid" ? "error" : "warning"}">
      <strong>${escapeHtml(result.message)}</strong>
    </div>
    <dl class="diagnostic-list">
      <dt>Campos solicitados</dt><dd>${escapeHtml((result.fields_requested || []).join(", ") || "Nenhum")}</dd>
      <dt>Campos encontrados</dt><dd>${escapeHtml((result.fields_found || []).map((item) => item.actual).join(", ") || "Nenhum")}</dd>
      <dt>Campos não encontrados</dt><dd>${escapeHtml((result.fields_not_found || []).join(", ") || "Nenhum")}</dd>
      <dt>Valores encontrados</dt><dd>${escapeHtml(foundValues.join("; ") || "Nenhum")}</dd>
      <dt>Valores não encontrados</dt><dd>${escapeHtml(missingValues.join("; ") || "Nenhum")}</dd>
      <dt>Seleções ativas finais</dt><dd>${escapeHtml(activeSelections.join("; ") || "Nenhuma")}</dd>
      <dt>Filtros ignorados</dt><dd>${escapeHtml(ignoredFilters.join("; ") || "Nenhum")}</dd>
      <dt>Objetos com dados</dt><dd>${escapeHtml(hasData.join(", ") || "Nenhum")}</dd>
      <dt>Objetos vazios</dt><dd>${escapeHtml(empty.join(", ") || "Nenhum")}</dd>
    </dl>
    ${Object.keys(result.sample || {}).length ? `<details><summary>Amostra do resultado</summary><pre>${escapeHtml(JSON.stringify(result.sample, null, 2))}</pre></details>` : ""}`;
}

function addFieldValueToJson(container, item) {
  const form = container.closest("form");
  const textarea = form?.querySelector('textarea[name="filter_config"]');
  const field = container.querySelector("[data-filter-field]")?.value;
  if (!textarea || !field) throw new Error("Selecione um campo antes de adicionar o valor.");
  const config = jsonOrNull(textarea.value) || { selections: [], scenarios: [] };
  if (!Array.isArray(config.selections)) config.selections = [];
  if (!Array.isArray(config.scenarios)) config.scenarios = [];
  let selection = config.selections.find((entry) => String(entry.field || "").toLocaleLowerCase() === field.toLocaleLowerCase());
  if (!selection) {
    selection = { field, values: [] };
    config.selections.push(selection);
  }
  if (!Array.isArray(selection.values)) selection.values = [];
  if (!selection.values.includes(item.text)) selection.values.push(item.text);
  textarea.value = JSON.stringify(config, null, 2);
}

const views = {
  async dashboard() {
    const data = await api("/admin/api/dashboard");
    const globallyPaused = Boolean(data.notification_control?.notifications_paused);
    const scheduler = (data.latest_runs || []).find((item) => item.process_name === "scheduler");
    const watcher = (data.latest_runs || []).find((item) => item.process_name === "watcher");
    $("#view").innerHTML = `
      <div class="notice-warning">
        <strong>${globallyPaused ? "Modo configuração ativo: envios automáticos estão pausados." : "Operação automática ativa."}</strong>
        ${globallyPaused ? "Você pode alterar painéis, contatos e regras com segurança." : "Ative o modo configuração antes de mudanças em lote."}
        <button data-toggle-global-notifications data-paused="${globallyPaused}">${globallyPaused ? "Ativar notificações" : "Entrar no modo configuração"}</button>
      </div>
      <div class="grid cards">
        ${metric("Painéis ativos", data.counts.panels_active, `${data.counts.panels} cadastrados`)}
        ${metric("Objetos monitorados", data.counts.objects_active, `${data.counts.objects} cadastrados`)}
        ${metric("Contatos ativos", data.counts.contacts_active, `${data.counts.contacts} cadastrados`)}
        ${metric("Envios hoje", data.counts.deliveries_today, `${data.counts.deliveries} no histórico`)}
      </div>
      <div class="dashboard-grid">
        <div class="stack">
          <section class="panel"><div class="section-heading"><div><h2>Últimos envios</h2><p>Atividade mais recente dos canais configurados.</p></div><button class="secondary" data-open-view="history">Ver histórico</button></div>${deliveriesTable(data.recent_deliveries)}</section>
          <section class="panel"><div class="section-heading"><div><h2>Próximas regras</h2><p>Regras ativas ordenadas pelo próximo processamento.</p></div></div>${rulesSummaryTable(data.upcoming_rules || [])}</section>
        </div>
        <div class="stack">
          <section class="panel"><div class="section-heading"><div><h2>Serviços</h2><p>Últimas verificações registradas.</p></div></div>
            <div class="detail-grid">
              ${serviceSummary("Scheduler", scheduler)}
              ${serviceSummary("Watcher", watcher)}
            </div>
          </section>
          <section class="panel"><div class="section-heading"><div><h2>Alertas recentes</h2><p>Falhas que exigem atenção.</p></div></div>${deliveriesTable(data.recent_errors)}</section>
        </div>
      </div>`;
  },

  async panels() {
    const [panels, control, runtime] = await Promise.all([
      api("/admin/api/panels"),
      api("/admin/api/notification-control"),
      loadRuntimeConfig(),
    ]);
    state.panels = panels;
    $("#view").innerHTML = `
      <div class="${control.notifications_paused ? "notice-ok" : "notice-warning"}"><strong>${control.notifications_paused ? "Modo configuração ativo." : "Atenção:"}</strong> ${control.notifications_paused ? "Envios automáticos pausados enquanto você configura os painéis." : "Scheduler e watcher podem processar regras ativas. Pause o painel antes de alterar objetos e destinatários."}</div>
      <section class="panel">
        <h2>Novo painel</h2>
        <form id="panel-form" class="form-grid">
          <label>Nome<input name="name" required></label>
          <label>Arquivo/Nome técnico<input name="file_name" required placeholder="Painel.qvf"></label>
          <label>Qlik app id<input name="qlik_app_id"></label>
          <label>Nível mínimo<select name="min_permission_level"><option value="nivel3">Técnico</option><option value="nivel2">Observador</option><option value="nivel1">Gestor</option><option value="admin">Administrador</option></select></label>
          <label>Cron<select name="schedule_preset"><option value="">Sem cron</option><option value="0 8 * * *">Diário 08h UTC</option><option value="0 12 * * 1">Segunda 12h UTC</option></select><small data-cron-help>${escapeHtml(cronHelp("", runtime))}</small></label>
          <label>Ativo<select name="is_active"><option value="true">Sim</option><option value="false">Não</option></select></label>
          <label>Notificações automáticas<select name="notifications_paused"><option value="true">Pausadas durante configuração</option><option value="false">Ativas</option></select></label>
          <label class="wide">Descrição<textarea name="description"></textarea></label>
          <label class="wide">Filtros avançados JSON (opcional)<textarea name="filter_config" placeholder='{"selections":[{"field":"Ano Reportado","values":["**CURRENT_YEAR**"]},{"field":"Mês Reportado","values":["**CURRENT_MONTH_SHORT**"]}],"scenarios":[]}'></textarea><small>Opcional e avançado. Os tokens atualizam o período automaticamente a cada execução.</small></label>
          ${filterTokenToolbar()}
          ${filterDiagnosticsMarkup(state.panels[0]?.id || "", true)}
          <button type="submit">Cadastrar painel</button>
        </form>
      </section>
      <section class="panel" style="margin-top:14px">
        <h2>Painéis cadastrados</h2>
        ${enhancedPanelsTable(state.panels)}
      </section>`;
    const schedulePreset = $("#panel-form [name='schedule_preset']");
    schedulePreset.addEventListener("change", () => {
      $("#panel-form [data-cron-help]").textContent = cronHelp(schedulePreset.value, runtime);
    });
    $("#panel-form").addEventListener("submit", async (event) => {
      event.preventDefault();
      const data = formData(event.currentTarget);
      await api("/admin/api/panels", {
        method: "POST",
        body: JSON.stringify({
          name: data.name,
          file_name: data.file_name,
          qlik_app_id: data.qlik_app_id || null,
          min_permission_level: data.min_permission_level || null,
          schedule_cron: data.schedule_preset || null,
          description: data.description || null,
          is_active: boolValue(data.is_active),
          notifications_paused: boolValue(data.notifications_paused),
          filter_config: jsonOrNull(data.filter_config),
        }),
      });
      notice("Painel cadastrado.");
      await render();
    });
  },

  async objects() {
    await loadLookups();
    const panelId = state.objectPanelId || $("#object-panel-select")?.value || state.panels[0]?.id;
    state.objectPanelId = panelId || null;
    const objects = panelId ? await api(`/admin/api/panels/${panelId}/objects`) : [];
    $("#view").innerHTML = `
      <div class="toolbar">
        <label>Painel<select id="object-panel-select">${panelOptions(panelId)}</select></label>
        <button id="discover-objects" ${panelId ? "" : "disabled"}>Buscar no Qlik</button>
      </div>
      <section class="panel">
        <h2>Novo objeto</h2>
        <form id="object-form" class="form-grid">
          <label>Object ID<input name="object_id" required></label>
          <label>Tipo<select name="object_type"><option value="kpi">KPI</option><option value="hypercube">Hypercube/Tabela</option><option value="pivot-table">Pivot</option></select></label>
          <label>Nome amigável<input name="name"></label>
          <label>Posição<input name="position" type="number"></label>
          <button type="submit">Adicionar objeto</button>
        </form>
      </section>
      <section class="panel" style="margin-top:14px">
        <h2>Objetos do painel</h2>
        ${objectsTable(objects)}
        <div id="discovered"></div>
      </section>`;
    $("#object-panel-select")?.addEventListener("change", (event) => {
      state.objectPanelId = event.currentTarget.value;
      render();
    });
    $("#object-form")?.addEventListener("submit", async (event) => {
      event.preventDefault();
      const data = formData(event.currentTarget);
      await api(`/admin/api/panels/${$("#object-panel-select").value}/objects`, {
        method: "POST",
        body: JSON.stringify({
          object_id: data.object_id,
          object_type: data.object_type,
          name: data.name || null,
          position: numberOrNull(data.position),
        }),
      });
      notice("Objeto cadastrado.");
      await render();
    });
    $("#discover-objects")?.addEventListener("click", async () => {
      const result = await api(`/admin/api/panels/${$("#object-panel-select").value}/objects/discover`, { method: "POST" });
      $("#discovered").innerHTML = `<h2>Objetos encontrados no Qlik</h2>${discoveredTable(result.objects || [])}`;
      document.querySelectorAll("[data-import-object]").forEach((button) => {
        button.addEventListener("click", async () => {
          const obj = JSON.parse(button.dataset.importObject);
          await api(`/admin/api/panels/${$("#object-panel-select").value}/objects`, {
            method: "POST",
            body: JSON.stringify({
              object_id: obj.id,
              object_type: obj.type,
              name: obj.title || obj.id,
            }),
          });
          notice("Objeto importado.");
          await render();
        });
      });
    });
  },

  async contacts() {
    await loadLookups();
    state.contactPermissionSummary = await loadContactPermissionSummary();
    $("#view").innerHTML = `
      <section class="panel">
        <h2>Novo contato</h2>
        <form id="contact-form" class="form-grid">
          <label>Nome<input name="name"></label>
          <label>Telefone E.164<input name="phone_e164" placeholder="+5581999990012"></label>
          <label>E-mail<input name="email" type="email"></label>
          <label>Cargo<input name="role"></label>
          <label>Setor<input name="department"></label>
          <label>Canal<select name="preferred_channel"><option value="both">WhatsApp e e-mail</option><option value="whatsapp">WhatsApp</option><option value="email">E-mail</option></select></label>
          <button type="submit">Cadastrar contato</button>
        </form>
      </section>
      <section class="panel" style="margin-top:14px"><h2>Contatos</h2>${enhancedContactsTable(state.contacts)}</section>`;
    $("#contact-form").addEventListener("submit", async (event) => {
      event.preventDefault();
      const data = formData(event.currentTarget);
      await api("/admin/api/contacts", {
        method: "POST",
        body: JSON.stringify({
          name: data.name || null,
          phone_e164: data.phone_e164 || null,
          email: data.email || null,
          role: data.role || null,
          department: data.department || null,
          preferred_channel: data.preferred_channel,
        }),
      });
      await render();
      notice("Contato cadastrado. Use o botao Painéis e horários para escolher o que ele recebe.");
    });
  },

  async permissions() {
    await loadLookups();
    const panelId = state.permissionPanelId || $("#permission-panel-select")?.value || state.panels[0]?.id;
    state.permissionPanelId = panelId || null;
    const permissions = panelId ? await api(`/admin/api/panels/${panelId}/permissions`) : [];
    const contactFilter = state.permissionContactFilter || "";
    const statusFilter = state.permissionStatusFilter || "";
    const visiblePermissions = permissions.filter((item) =>
      (!contactFilter || String(item.contact_id) === String(contactFilter)) &&
      (!statusFilter || String(item.is_active) === statusFilter)
    );
    $("#view").innerHTML = `
      <div class="toolbar"><label>Painel<select id="permission-panel-select">${panelOptions(panelId)}</select></label><label>Contato<select id="permission-contact-filter"><option value="">Todos</option>${contactOptions(contactFilter)}</select></label><label>Status<select id="permission-status-filter"><option value="">Todos</option><option value="true" ${statusFilter === "true" ? "selected" : ""}>Ativos</option><option value="false" ${statusFilter === "false" ? "selected" : ""}>Inativos</option></select></label></div>
      <section class="panel">
        <h2>Novo recebimento</h2>
        <form id="permission-form" class="form-grid">
          <label>Contato<select name="contact_id">${contactOptions()}</select></label>
          <label>Nível<select name="permission_level"><option value="admin">Administrador</option><option value="nivel1">Gestor</option><option value="nivel2">Observador</option><option value="nivel3">Técnico</option></select></label>
          <label>Resumo<select name="summary_mode"><option value="full">Completo</option><option value="short">Resumido</option></select></label>
          <label>Status<select name="is_active"><option value="true">Ativo</option><option value="false">Pausado</option></select></label>
          <button type="submit">Salvar recebimento</button>
        </form>
      </section>
      <section class="panel" style="margin-top:14px"><h2>Recebimentos do painel</h2>${permissionsTable(visiblePermissions)}</section>`;
    $("#permission-panel-select")?.addEventListener("change", (event) => {
      state.permissionPanelId = event.currentTarget.value;
      render();
    });
    $("#permission-contact-filter")?.addEventListener("change", (event) => { state.permissionContactFilter = event.currentTarget.value; render(); });
    $("#permission-status-filter")?.addEventListener("change", (event) => { state.permissionStatusFilter = event.currentTarget.value; render(); });
    $("#permission-form")?.addEventListener("submit", async (event) => {
      event.preventDefault();
      const data = formData(event.currentTarget);
      await api(`/admin/api/panels/${$("#permission-panel-select").value}/permissions`, {
        method: "POST",
        body: JSON.stringify({
          contact_id: Number(data.contact_id),
          permission_level: data.permission_level,
          summary_mode: data.summary_mode,
          is_active: boolValue(data.is_active),
        }),
      });
      notice("Recebimento salvo.");
      await render();
    });
  },

  async rules() {
    await loadLookups();
    const [rules, runtime] = await Promise.all([api("/admin/api/notification-rules"), loadRuntimeConfig()]);
    $("#view").innerHTML = `
      <div class="notice-warning"><strong>Fuso dos agendamentos cron: UTC.</strong> ${escapeHtml(cronHelp("0 8 * * *", runtime))} Configure o cron na edição do painel; as frequências abaixo são calculadas pelo serviço.</div>
      <section class="panel">
        <h2>Regra por painel</h2>
        <form id="rule-form" class="form-grid">
          <label>Painel<select name="panel_id">${panelOptions(state.rulePanelId)}</select></label>
          <label>Frequência<select name="frequency"><option value="daily">Diária</option><option value="weekly">Semanal</option><option value="monthly">Mensal</option><option value="on_change_only">Somente mudança</option><option value="interval">A cada intervalo</option></select></label>
          <label>Intervalo em segundos<input name="interval_seconds" type="number"></label>
          <label>Object ID opcional<input name="object_id" placeholder="Use quando a regra for para um objeto específico"></label>
          <label>Canal<select name="channel"><option value="both">WhatsApp e e-mail</option><option value="whatsapp">WhatsApp</option><option value="email">E-mail</option></select></label>
          <label>Enviar sem mudança<select name="send_if_no_change"><option value="false">Não</option><option value="true">Sim</option></select></label>
          <label>Notificações automáticas<select name="notifications_paused"><option value="true">Pausadas durante configuração</option><option value="false">Ativas</option></select></label>
          <button type="submit">Salvar regra</button>
        </form>
      </section>
      <section class="panel" style="margin-top:14px"><h2>Regras cadastradas</h2>${rulesTable(rules)}</section>`;
    $("#rule-form").addEventListener("submit", async (event) => {
      event.preventDefault();
      const data = formData(event.currentTarget);
      await api("/admin/api/notification-rules", {
        method: "POST",
        body: JSON.stringify({
          panel_id: Number(data.panel_id),
          frequency: data.frequency,
          interval_seconds: numberOrNull(data.interval_seconds),
          object_id: data.object_id || null,
          channel: data.channel,
          send_if_no_change: boolValue(data.send_if_no_change),
          notifications_paused: boolValue(data.notifications_paused),
        }),
      });
      notice("Regra salva.");
      await render();
    });
  },

  async history() {
    await loadLookups();
    const panelId = state.historyPanelId || $("#history-panel")?.value || "";
    state.historyPanelId = null;
    const contactId = $("#history-contact")?.value || "";
    const status = $("#history-status")?.value || "";
    const channel = $("#history-channel")?.value || "";
    const dateFrom = $("#history-from")?.value || "";
    const dateTo = $("#history-to")?.value || "";
    const triggerType = $("#history-trigger")?.value || "";
    const query = new URLSearchParams();
    if (panelId) query.set("panel_id", panelId);
    if (contactId) query.set("contact_id", contactId);
    if (status) query.set("status", status);
    if (channel) query.set("channel", channel);
    if (dateFrom) query.set("date_from", dateFrom);
    if (dateTo) query.set("date_to", dateTo);
    if (triggerType) query.set("trigger_type", triggerType);
    const deliveries = await api(`/admin/api/notifications?${query.toString()}`);
    $("#view").innerHTML = `
      <div class="toolbar">
        <label>Painel<select id="history-panel"><option value="">Todos</option>${panelOptions(panelId)}</select></label>
        <label>Contato<select id="history-contact"><option value="">Todos</option>${contactOptions(contactId)}</select></label>
        <label>Canal<select id="history-channel"><option value="">Todos</option><option value="whatsapp">WhatsApp</option><option value="email">E-mail</option></select></label>
        <label>Status<select id="history-status"><option value="">Todos</option><option value="sent">Enviado</option><option value="error">Erro</option><option value="pending">Pendente</option><option value="skipped">Ignorado</option><option value="deduplicated">Deduplicado</option></select></label>
        <label>Origem<select id="history-trigger"><option value="">Todas</option><option value="manual">Manual</option><option value="test">Teste</option><option value="scheduled">Scheduler</option><option value="watcher">Watcher</option></select></label>
        <label>De<input id="history-from" type="date" value="${escapeHtml(dateFrom)}"></label>
        <label>Até<input id="history-to" type="date" value="${escapeHtml(dateTo)}"></label>
      </div>
      ${deliveriesTable(deliveries, true)}`;
    $("#history-panel").addEventListener("change", render);
    $("#history-contact").addEventListener("change", render);
    $("#history-channel").value = channel;
    $("#history-channel").addEventListener("change", render);
    $("#history-status").value = status;
    $("#history-status").addEventListener("change", render);
    $("#history-trigger").value = triggerType;
    $("#history-trigger").addEventListener("change", render);
    $("#history-from").addEventListener("change", render);
    $("#history-to").addEventListener("change", render);
  },

  async status() {
    const [data, control] = await Promise.all([api("/admin/api/system/status"), api("/admin/api/notification-control")]);
    $("#view").innerHTML = `
      <div class="grid cards">
        ${statusCard("Web/API", data.webhook === "online", "Serviço disponível")}
        ${statusCard("Banco de dados", data.database === "online", "Conexão operacional")}
        ${statusCard("Qlik Engine", data.qlik_configured, data.qlik_configured ? "Configuração presente" : "Não configurado")}
        ${statusCard("SMTP", data.smtp_configured, data.smtp_configured ? "Configuração presente" : "Não configurado")}
        ${statusCard("WhatsApp", data.whatsapp_configured, data.whatsapp_configured ? "Configuração presente" : "Não configurado")}
        ${statusCard("Gemini", data.gemini_configured, data.gemini_configured ? "Configuração presente" : "Não configurado")}
        ${statusCard("Envios automáticos", !control.notifications_paused, control.notifications_paused ? "Modo configuração ativo" : "Operação ativa")}
      </div>
      <section class="panel" style="margin-top:14px">
        <h2>Variáveis obrigatórias</h2>
        ${envTable(data.required_env)}
      </section>
      <section class="panel" style="margin-top:14px">
        <h2>Execuções</h2>${runsTable(data.runs)}
      </section>`;
  },
};

function metric(label, value, helper = "") {
  return `<div class="card metric"><span class="metric-accent"></span><strong>${value}</strong><span>${escapeHtml(label)}</span><small>${escapeHtml(helper)}</small></div>`;
}

function serviceSummary(label, run) {
  const ok = runIsFresh(run);
  return `<div class="detail-item"><strong>${escapeHtml(label)}</strong>${tag(ok ? "Operacional" : "Atenção", ok ? "ok" : "warning")}<br><small>${formatDate(run?.finished_at || run?.started_at)}</small></div>`;
}

function rulesSummaryTable(items) {
  const rows = items.map((item) => {
    const panel = state.panels.find((entry) => String(entry.id) === String(item.panel_id));
    return `<tr><td>${escapeHtml(item.panel_name || panel?.name || item.panel_id)}</td><td>${frequencyLabel(item)}</td><td>${item.recipient_count || 0}</td><td>${formatDate(item.next_run_at)}</td></tr>`;
  }).join("");
  return tableWrap(`<table><thead><tr><th>Painel</th><th>Frequência</th><th>Destinatários</th><th>Próximo envio</th></tr></thead><tbody>${rows || emptyRow(4)}</tbody></table>`);
}

function statusCard(label, ok, helper = "") {
  return `<div class="card metric"><strong>${tag(ok ? "OK" : "Atenção", ok ? "ok" : "warning")}</strong><span>${escapeHtml(label)}</span><small>${escapeHtml(helper)}</small></div>`;
}

function panelsTable(items) {
  return `<table><thead><tr><th>Nome</th><th>Qlik App</th><th>Status</th><th>Cron</th><th>Ações</th></tr></thead><tbody>${items.map((item) => `
    <tr><td>${escapeHtml(item.name)}<br><small>${escapeHtml(item.file_name)}</small></td><td>${escapeHtml(item.qlik_app_id || "-")}</td><td>${tag(item.is_active ? "Ativo" : "Inativo", item.is_active)}</td><td>${escapeHtml(item.schedule_cron || "-")}</td><td class="actions"><button data-test-panel="${item.id}">Testar Qlik</button><button class="secondary" data-toggle-panel="${item.id}" data-active="${item.is_active}">${item.is_active ? "Desativar" : "Ativar"}</button></td></tr>
  `).join("") || emptyRow(5)}</tbody></table>`;
}

function enhancedPanelsTable(items) {
  return tableWrap(`<table><thead><tr><th>Nome</th><th>Qlik App</th><th>Status</th><th>Notificações</th><th>Cron</th><th>Ações</th></tr></thead><tbody>${items.map((item) => `
    <tr>
      <td>${escapeHtml(item.name)}<br><small>${escapeHtml(item.file_name)}</small></td>
      <td>${escapeHtml(item.qlik_app_id || "-")}</td>
      <td>${tag(item.is_active ? "Ativo" : "Inativo", item.is_active)}</td>
      <td>${tag(item.notifications_paused ? "Pausadas" : "Ativas", !item.notifications_paused)}</td>
      <td>${cronTableDisplay(item.schedule_cron)}</td>
      <td class="actions">
        <button data-edit-panel="${item.id}">Editar</button>
        <button data-send-panel-email="${item.id}">Enviar e-mail</button>
        <button class="secondary" data-panel-objects="${item.id}">Objetos</button>
        <button class="secondary" data-panel-permissions="${item.id}">Recebimentos</button>
        <button class="secondary" data-panel-rules="${item.id}">Regras</button>
        <button class="secondary" data-edit-panel="${item.id}">Configurar filtros</button>
        <button data-test-panel="${item.id}">Testar Qlik</button>
        <button class="secondary" data-toggle-panel-notifications="${item.id}" data-paused="${item.notifications_paused}">${item.notifications_paused ? "Ativar notificações" : "Pausar notificações"}</button>
        <button class="secondary" data-toggle-panel="${item.id}" data-active="${item.is_active}">${item.is_active ? "Desativar" : "Ativar"}</button>
      </td>
    </tr>
  `).join("") || emptyRow(6)}</tbody></table>`);
}

function enhancedContactsTable(items) {
  const table = `<table><thead><tr><th>Nome</th><th>Contato</th><th>Painéis e nível</th><th>Canal</th><th>Status</th><th>Ações</th></tr></thead><tbody>${items.map((item) => {
    const permissions = state.contactPermissionSummary[item.id] || [];
    return `
    <tr>
      <td>${escapeHtml(item.name || "-")}<br><small>${escapeHtml(item.role || "")} ${escapeHtml(item.department || "")}</small></td>
      <td>${escapeHtml(item.phone_e164 || "-")}<br>${escapeHtml(item.email || "-")}</td>
      <td>${escapeHtml(bestPermissionLabel(permissions))}</td>
      <td>${displayChannel(item.preferred_channel)}</td>
      <td>${tag(item.is_active ? "Ativo" : "Inativo", item.is_active)}</td>
      <td class="actions">
        <button data-edit-contact="${item.id}">Editar</button>
        <button class="secondary" data-contact-panel-settings="${item.id}">Paineis e horarios</button>
        <button data-test-contact="${item.id}">Teste</button>
        <button class="secondary" data-toggle-contact="${item.id}" data-active="${item.is_active}">${item.is_active ? "Desativar" : "Ativar"}</button>
      </td>
    </tr>
  `;
  }).join("") || emptyRow(6)}</tbody></table>`;
  return tableWrap(table);
}

function objectsTable(items) {
  return tableWrap(`<table><thead><tr><th>Objeto</th><th>Tipo</th><th>Último valor</th><th>Status</th><th>Última leitura</th><th>Ações</th></tr></thead><tbody>${items.map((item) => `
    <tr><td>${escapeHtml(item.name || item.object_id)}<br><small>${escapeHtml(item.object_id)}</small></td><td>${escapeHtml(item.object_type || "-")}</td><td><small>${escapeHtml(shortJson(item.last_value))}</small></td><td>${tag(item.is_active ? "Ativo" : "Inativo", item.is_active)}</td><td>${formatDate(item.last_read_at)}</td><td class="actions"><button data-edit-object="${item.id}">Editar</button><button data-test-object="${item.id}">Testar leitura</button><button class="secondary" data-object-sample="${item.id}">Ver amostra</button><button class="secondary" data-toggle-object="${item.id}" data-active="${item.is_active}">${item.is_active ? "Desativar" : "Ativar"}</button></td></tr>
  `).join("") || emptyRow(6)}</tbody></table>`);
}

function shortJson(value) {
  if (!value) return "Sem leitura";
  const text = JSON.stringify(value);
  return text.length > 90 ? `${text.slice(0, 87)}...` : text;
}

async function openObjectEditor(objectPk) {
  const panelId = $("#object-panel-select")?.value || state.objectPanelId;
  const objects = await api(`/admin/api/panels/${panelId}/objects`);
  const item = objects.find((entry) => String(entry.id) === String(objectPk));
  if (!item) throw new Error("Objeto não encontrado.");
  openModal("Editar objeto monitorado", `<form id="edit-object-form" class="form-grid">
    <label>ID técnico<input value="${escapeHtml(item.object_id)}" disabled></label>
    <label>Nome amigável<input name="name" value="${escapeHtml(item.name || "")}"></label>
    <label>Tipo<input name="object_type" value="${escapeHtml(item.object_type || "")}"></label>
    <label>Posição<input name="position" type="number" value="${escapeHtml(item.position ?? "")}"></label>
    <label>Status<select name="is_active"><option value="true" ${item.is_active ? "selected" : ""}>Ativo</option><option value="false" ${!item.is_active ? "selected" : ""}>Inativo</option></select></label>
    <div class="form-actions"><button type="button" class="secondary" data-close-modal>Cancelar</button><button type="submit">Salvar objeto</button></div>
  </form>`);
  $("#edit-object-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const data = formData(event.currentTarget);
    await api(`/admin/api/panels/${panelId}/objects/${objectPk}`, { method: "PATCH", body: JSON.stringify({
      name: data.name || null,
      object_type: data.object_type || null,
      position: numberOrNull(data.position),
      is_active: boolValue(data.is_active),
    }) });
    closeModal();
    await render();
    notice("Objeto atualizado.");
  });
}

function discoveredTable(items) {
  return `<table><thead><tr><th>Objeto</th><th>Tipo</th><th>Ação</th></tr></thead><tbody>${items.map((item) => `
    <tr><td>${escapeHtml(item.title || item.id)}<br><small>${escapeHtml(item.id)}</small></td><td>${escapeHtml(item.type || "-")}</td><td><button data-import-object='${escapeHtml(JSON.stringify(item))}'>Importar</button></td></tr>
  `).join("") || emptyRow(3)}</tbody></table>`;
}

function contactsTable(items) {
  return `<table><thead><tr><th>Nome</th><th>Contato</th><th>Canal</th><th>Status</th><th>Ações</th></tr></thead><tbody>${items.map((item) => `
    <tr><td>${escapeHtml(item.name || "-")}<br><small>${escapeHtml(item.role || "")} ${escapeHtml(item.department || "")}</small></td><td>${escapeHtml(item.phone_e164 || "-")}<br>${escapeHtml(item.email || "-")}</td><td>${escapeHtml(item.preferred_channel)}</td><td>${tag(item.is_active ? "Ativo" : "Inativo", item.is_active)}</td><td class="actions"><button data-test-contact="${item.id}">Teste</button><button class="secondary" data-toggle-contact="${item.id}" data-active="${item.is_active}">${item.is_active ? "Desativar" : "Ativar"}</button></td></tr>
  `).join("") || emptyRow(5)}</tbody></table>`;
}

function permissionsTable(items) {
  return tableWrap(`<table><thead><tr><th>Contato</th><th>Nível</th><th>Resumo</th><th>Canal</th><th>Status</th><th>Ações</th></tr></thead><tbody>${items.map((item) => `
    <tr><td>${escapeHtml(item.contact?.name || item.contact?.email || item.contact?.phone_e164 || item.contact_id)}</td><td>${permissionLabel(item.permission_level)}</td><td>${summaryLabel(item.summary_mode)}</td><td>${displayChannel(item.contact?.preferred_channel)}</td><td>${tag(item.is_active ? "Ativo" : "Pausado", item.is_active ? "ok" : "warning")}</td><td class="actions"><button class="secondary" data-fill-permission="${item.id}" data-contact-id="${item.contact_id}" data-level="${item.permission_level}" data-summary="${item.summary_mode}" data-active="${item.is_active}">Editar</button><button class="secondary" data-toggle-permission="${item.id}" data-active="${item.is_active}">${item.is_active ? "Pausar" : "Reativar"}</button></td></tr>
  `).join("") || emptyRow(6)}</tbody></table>`);
}

function rulesTable(items) {
  const table = `<table><thead><tr><th>Painel e regra</th><th>Canal</th><th>Destinatários</th><th>Status</th><th>Última verificação</th><th>Último envio</th><th>Próximo envio</th><th>Ações</th></tr></thead><tbody>${items.map((item) => {
    const panel = state.panels.find((candidate) => String(candidate.id) === String(item.panel_id));
    const statusLabel = !item.is_active ? "Inativa" : item.notifications_paused ? "Pausada" : "Ativa";
    const statusOk = item.is_active && !item.notifications_paused;
    const dedup = item.last_deduplicated_at ? `<br>${tag("Deduplicação recente", "warning")}` : "";
    return `<tr><td><strong>${escapeHtml(panel?.name || item.panel_name || item.panel_id)}</strong><br><small>${frequencySentence(item, panel?.name)}</small>${dedup}</td><td>${displayChannel(item.channel)}</td><td>${item.recipient_count || 0}</td><td>${tag(statusLabel, statusOk ? "ok" : item.is_active ? "warning" : "error")}</td><td>${formatDate(item.last_checked_at)}</td><td>${formatDate(item.last_sent_at)}</td><td>${formatDate(item.next_run_at)}</td><td class="actions"><button data-edit-rule="${item.panel_id}">Editar</button><button data-test-rule="${item.panel_id}">Testar</button><button class="secondary" data-rule-history="${item.panel_id}">Histórico</button><button class="secondary" data-toggle-rule-notifications="${item.panel_id}" data-paused="${item.notifications_paused}">${item.notifications_paused ? "Reativar" : "Pausar"}</button><button class="secondary" data-toggle-rule="${item.panel_id}" data-active="${item.is_active}">${item.is_active ? "Desativar" : "Ativar"}</button></td></tr>`;
  }).join("") || emptyRow(8)}</tbody></table>`;
  return `<div class="notice-info"><strong>Uma regra por painel nesta versão.</strong> Salvar novamente atualiza a regra existente.</div>${tableWrap(table)}`;
}

function frequencyLabel(rule) {
  const labels = { daily: "Diária", weekly: "Semanal", monthly: "Mensal", on_change_only: "Quando houver mudança", interval: "Por intervalo" };
  if (rule.frequency === "interval" && rule.interval_seconds) return `A cada ${rule.interval_seconds} segundos`;
  return labels[rule.frequency] || rule.frequency || "-";
}

function frequencySentence(rule, panelName = "Este painel") {
  return `${panelName || "Este painel"} será enviado ${frequencyLabel(rule).toLowerCase()} para ${rule.recipient_count || 0} destinatário(s) por ${displayChannel(rule.channel).toLowerCase()}.`;
}

async function openRuleEditor(panelId) {
  await loadLookups();
  const rules = await api("/admin/api/notification-rules");
  const rule = rules.find((item) => String(item.panel_id) === String(panelId));
  if (!rule) throw new Error("Regra não encontrada.");
  const panel = state.panels.find((item) => String(item.id) === String(panelId));
  openModal("Editar regra", `<form id="edit-rule-form" class="form-grid">
    <div class="notice-info wide">${escapeHtml(frequencySentence(rule, panel?.name))}</div>
    <label>Painel<input value="${escapeHtml(panel?.name || panelId)}" disabled></label>
    <label>Frequência<select name="frequency">${frequencyOptions(rule.frequency)}</select></label>
    <label>Intervalo em segundos<input name="interval_seconds" type="number" value="${escapeHtml(rule.interval_seconds || "")}"></label>
    <label>Objeto específico<input name="object_id" value="${escapeHtml(rule.object_id || "")}"></label>
    <label>Canal<select name="channel">${channelOptions(rule.channel)}</select><small>O canal da regra tem prioridade sobre o contato.</small></label>
    <label>Enviar sem mudança<select name="send_if_no_change"><option value="false" ${!rule.send_if_no_change ? "selected" : ""}>Não</option><option value="true" ${rule.send_if_no_change ? "selected" : ""}>Sim</option></select></label>
    <label>Status<select name="is_active"><option value="true" ${rule.is_active ? "selected" : ""}>Ativa</option><option value="false" ${!rule.is_active ? "selected" : ""}>Inativa</option></select></label>
    <label>Notificações<select name="notifications_paused"><option value="true" ${rule.notifications_paused ? "selected" : ""}>Pausadas</option><option value="false" ${!rule.notifications_paused ? "selected" : ""}>Ativas</option></select></label>
    <div class="form-actions"><button type="button" class="secondary" data-close-modal>Cancelar</button><button type="submit">Salvar regra</button></div>
  </form>`);
  $("#edit-rule-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const data = formData(event.currentTarget);
    await api(`/admin/api/notification-rules/${panelId}`, { method: "PATCH", body: JSON.stringify({
      frequency: data.frequency,
      interval_seconds: numberOrNull(data.interval_seconds),
      object_id: data.object_id || null,
      channel: data.channel,
      send_if_no_change: boolValue(data.send_if_no_change),
      is_active: boolValue(data.is_active),
      notifications_paused: boolValue(data.notifications_paused),
    }) });
    closeModal();
    await render();
    notice("Regra atualizada.");
  });
}

function deliveriesTable(items, details = false) {
  const table = `<table><thead><tr><th>Data</th><th>Painel/Objeto</th><th>Contato</th><th>Origem</th><th>Canal</th><th>Status</th>${details ? "<th>Ações</th>" : ""}</tr></thead><tbody>${items.map((item) => `
    <tr><td>${formatDate(item.created_at)}</td><td>${escapeHtml(item.panel_name || item.panel_id || "-")}<br><small>${escapeHtml(item.object_name || item.object_id || item.reference_period || "")}</small></td><td>${escapeHtml(item.contact_name || item.contact_email || item.contact_phone || "-")}</td><td>${triggerLabel(item.trigger_type)}</td><td>${displayChannel(item.channel)}</td><td>${deliveryStatusTag(item.status)}</td>${details ? `<td><button class="secondary" data-delivery-details="${item.id}">Ver detalhes</button></td>` : ""}</tr>
  `).join("") || emptyRow(details ? 7 : 6)}</tbody></table>`;
  return tableWrap(table);
}

function triggerLabel(value) {
  return escapeHtml({ manual: "Manual", test: "Teste", scheduled: "Scheduler", watcher: "Watcher" }[value] || value || "-");
}

function deliveryReasonLabel(value) {
  return {
    manual_forced: "Reenvio manual forçado após confirmação",
    recent_equivalent_delivery: "Bloqueado por deduplicação dentro da janela anti-spam",
  }[value] || value || "-";
}

function deliveryStatusTag(value) {
  const labels = { sent: "Enviado", error: "Erro", pending: "Pendente", skipped: "Ignorado", deduplicated: "Deduplicado", partial: "Parcial" };
  const tone = value === "sent" ? "ok" : value === "error" ? "error" : value === "deduplicated" || value === "pending" ? "warning" : "info";
  return tag(labels[value] || value || "-", tone);
}

function tokenResolutionRows(original, resolved) {
  const before = original?.selections || [];
  const after = resolved?.selections || [];
  const rows = [];
  before.forEach((selection, index) => {
    const finalSelection = after[index] || {};
    (selection.values || []).forEach((value, valueIndex) => {
      const finalValue = (finalSelection.values || [])[valueIndex];
      if (String(value).includes("**") && finalValue !== undefined) rows.push(`${value} → ${finalValue}`);
    });
  });
  return rows;
}

async function openDeliveryDetails(deliveryId) {
  const item = await api(`/admin/api/notifications/${deliveryId}`);
  const resolutions = tokenResolutionRows(item.original_filter_config, item.resolved_filter_config);
  openModal("Detalhes da notificação", `
    <div class="detail-grid">
      <div class="detail-item"><strong>Data e hora</strong>${formatDate(item.created_at)}</div>
      <div class="detail-item"><strong>Status</strong>${deliveryStatusTag(item.status)}</div>
      <div class="detail-item"><strong>Painel</strong>${escapeHtml(item.panel_name || item.panel_id || "-")}</div>
      <div class="detail-item"><strong>Contato</strong>${escapeHtml(item.contact_name || item.contact_email || item.contact_phone || "-")}</div>
      <div class="detail-item"><strong>Origem e canal</strong>${triggerLabel(item.trigger_type)} · ${displayChannel(item.channel)}</div>
      <div class="detail-item"><strong>Regra e referência</strong>${escapeHtml(item.rule_panel_id || "-")} · ${escapeHtml(item.reference_period || "-")}</div>
      <div class="detail-item"><strong>Tentativas</strong>${item.attempts ?? 0}</div>
      <div class="detail-item"><strong>Motivo/erro</strong>${escapeHtml(item.dedup_reason ? deliveryReasonLabel(item.dedup_reason) : item.error || "-")}</div>
    </div>
    <section><h3>Tokens resolvidos</h3>${resolutions.length ? `<ul>${resolutions.map((row) => `<li><code>${escapeHtml(row)}</code></li>`).join("")}</ul>` : '<p class="helper">Nenhum token dinâmico registrado.</p>'}</section>
    <section><h3>Filtros originais</h3><pre>${escapeHtml(JSON.stringify(item.original_filter_config || {}, null, 2))}</pre></section>
    <section><h3>Filtros resolvidos e seleções aplicadas</h3><pre>${escapeHtml(JSON.stringify({ filters: item.resolved_filter_config || {}, selections: item.applied_selections || [] }, null, 2))}</pre></section>
    <section><h3>Mensagem registrada</h3><pre>${escapeHtml(item.message || item.summary || "Sem mensagem armazenada.")}</pre></section>
    <section><h3>Resposta resumida do provedor</h3><pre>${escapeHtml(JSON.stringify(item.provider_response || {}, null, 2))}</pre></section>`);
}

function runsTable(items) {
  return tableWrap(`<table><thead><tr><th>Processo</th><th>Início</th><th>Fim</th><th>Status</th><th>Erro</th></tr></thead><tbody>${items.map((item) => `
    <tr><td>${escapeHtml(item.process_name)}</td><td>${formatDate(item.started_at)}</td><td>${formatDate(item.finished_at)}</td><td>${tag(item.status === "success" ? "Sucesso" : "Erro", item.status === "success" ? "ok" : "error")}</td><td>${escapeHtml(item.error || "-")}</td></tr>
  `).join("") || emptyRow(5)}</tbody></table>`);
}

function envTable(items) {
  return tableWrap(`<table><thead><tr><th>Variável</th><th>Status</th></tr></thead><tbody>${Object.entries(items).map(([key, value]) => `<tr><td>${escapeHtml(key)}</td><td>${tag(value ? "Configurada" : "Ausente", value ? "ok" : "warning")}</td></tr>`).join("")}</tbody></table>`);
}

function tag(label, tone = "info") {
  const normalized = tone === true ? "ok" : tone === false ? "error" : tone;
  return `<span class="tag ${["ok", "error", "warning", "info"].includes(normalized) ? normalized : "info"}">${escapeHtml(label)}</span>`;
}

function tableWrap(table) {
  return `<div class="table-wrap">${table}</div>`;
}

function displayChannel(channel) {
  if (String(channel || "").startsWith("whatsapp")) return "WhatsApp";
  if (channel === "email") return "E-mail";
  if (channel === "both") return "WhatsApp e e-mail";
  return escapeHtml(channel || "-");
}

function emptyRow(cols) {
  return `<tr><td colspan="${cols}"><div class="empty-state"><strong>Nenhum registro encontrado</strong>Os dados aparecerão aqui quando estiverem disponíveis.</div></td></tr>`;
}

function openModal(title, body) {
  const activeElement = document.activeElement;
  closeModal(false);
  lastFocusedElement = activeElement instanceof HTMLElement ? activeElement : null;
  const modal = document.createElement("div");
  modal.className = "modal-backdrop";
  const titleId = `modal-title-${Date.now()}`;
  modal.innerHTML = `
    <div class="modal" role="dialog" aria-modal="true" aria-labelledby="${titleId}">
      <header><h2 id="${titleId}">${escapeHtml(title)}</h2><button class="secondary" type="button" data-close-modal aria-label="Fechar janela: ${escapeHtml(title)}">Fechar</button></header>
      <div class="modal-body">${body}</div>
    </div>`;
  document.body.appendChild(modal);
  enhanceAccessibility(modal);
  const initialFocus = modal.querySelector("input:not([type=hidden]), select, textarea, button");
  window.setTimeout(() => initialFocus?.focus(), 0);
}

function closeModal(restoreFocus = true) {
  document.querySelector(".modal-backdrop")?.remove();
  if (restoreFocus && lastFocusedElement?.isConnected) lastFocusedElement.focus();
  if (restoreFocus) lastFocusedElement = null;
}

async function openPanelSendConfirmation(panelId) {
  await loadLookups();
  const panel = state.panels.find((item) => String(item.id) === String(panelId));
  const permissions = await api(`/admin/api/panels/${panelId}/permissions`);
  const recipients = permissions
    .filter((item) => item.is_active && item.contact?.is_active && item.contact?.email)
    .map((item) => item.contact);
  if (!recipients.length) throw new Error("Nenhum destinatário ativo com e-mail está autorizado para este painel.");

  const options = recipients.map((contact) => {
    const label = contact.name || contact.email || `Contato ${contact.id}`;
    return `<option value="${contact.id}">${escapeHtml(label)} - ${escapeHtml(contact.email)}</option>`;
  }).join("");
  const configuredFilters = (panel?.filter_config?.selections || [])
    .map((selection) => `${selection.field}: ${(selection.values || []).join(", ")}`)
    .join(" | ") || "Nenhum filtro configurado";
  openModal("Confirmar envio manual", `
    <form id="manual-panel-send-form" class="form-grid">
      <div class="detail-grid wide">
        <div class="detail-item"><strong>Painel</strong>${escapeHtml(panel?.name || panelId)}</div>
        <div class="detail-item"><strong>Tipo de envio</strong>Envio real e manual</div>
        <div class="detail-item"><strong>Canal</strong>E-mail</div>
        <div class="detail-item"><strong>Filtros configurados</strong>${escapeHtml(configuredFilters)}</div>
      </div>
      <label class="wide">Destinatários<select name="contact_id" required><option value="" selected disabled>Selecione quem receberá</option>${options}<option value="all">Todos os ${recipients.length} contatos autorizados</option></select><small>Para um teste seguro, selecione apenas o seu contato. A opção “Todos” exige uma escolha explícita.</small></label>
      <div class="notice-warning wide" data-send-recipient-count><strong>Confirmação necessária.</strong> Selecione os destinatários para continuar.</div>
      <div class="form-error wide" data-manual-send-error></div>
      <div class="form-actions"><button type="button" class="secondary" data-close-modal>Cancelar</button><button type="submit">Confirmar e enviar</button></div>
    </form>`);

  const form = $("#manual-panel-send-form");
  form.contact_id.addEventListener("change", () => {
    const count = form.contact_id.value === "all" ? recipients.length : 1;
    form.querySelector("[data-send-recipient-count]").innerHTML = `<strong>Confirmação necessária.</strong> Este envio será enviado para ${count} destinatário(s).`;
    const submitButton = form.querySelector('button[type="submit"]');
    delete submitButton.dataset.force;
    submitButton.textContent = "Confirmar e enviar";
    form.querySelector("[data-manual-send-error]").textContent = "";
  });
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const contactId = form.contact_id.value;
    const errorArea = form.querySelector("[data-manual-send-error]");
    const submitButton = form.querySelector('button[type="submit"]');
    if (!contactId) {
      errorArea.textContent = "Selecione quem receberá o envio.";
      return;
    }
    errorArea.textContent = "";
    const force = submitButton.dataset.force === "true";
    submitButton.disabled = true;
    submitButton.textContent = force ? "Forçando envio..." : "Enviando...";
    try {
      const result = await api(`/admin/api/panels/${panelId}/send-email`, {
        method: "POST",
        body: JSON.stringify({ confirmed: true, contact_id: contactId === "all" ? null : Number(contactId), force }),
      });
      closeModal();
      notice(`${result.forced ? "Reenvio forçado" : "E-mail enviado"} para ${result.recipients || 0} destinatário(s), com ${result.objects || 0} objeto(s) capturado(s).`);
    } catch (error) {
      if (error.status === 409 && error.detail?.code === "duplicate_manual_delivery") {
        errorArea.innerHTML = `<strong>Possível envio duplicado.</strong> ${escapeHtml(error.detail.message)}<br><small>${escapeHtml(error.detail.duplicate_recipients || 1)} destinatário(s) com envio equivalente.</small>`;
        submitButton.dataset.force = "true";
        submitButton.textContent = "Forçar novo envio";
      } else {
        errorArea.textContent = error.message;
        submitButton.textContent = "Confirmar e enviar";
      }
      submitButton.disabled = false;
    }
  });
}

function channelOptions(selected) {
  return `
    <option value="both" ${selected === "both" ? "selected" : ""}>WhatsApp e e-mail</option>
    <option value="whatsapp" ${selected === "whatsapp" ? "selected" : ""}>WhatsApp</option>
    <option value="email" ${selected === "email" ? "selected" : ""}>E-mail</option>`;
}

function permissionOptions(selected) {
  return `
    <option value="admin" ${selected === "admin" ? "selected" : ""}>Administrador</option>
    <option value="nivel1" ${selected === "nivel1" ? "selected" : ""}>Gestor</option>
    <option value="nivel2" ${selected === "nivel2" ? "selected" : ""}>Observador</option>
    <option value="nivel3" ${selected === "nivel3" ? "selected" : ""}>Tecnico</option>`;
}

function summaryOptions(selected) {
  return `
    <option value="full" ${selected === "full" ? "selected" : ""}>Completo</option>
    <option value="short" ${selected === "short" ? "selected" : ""}>Resumido</option>`;
}

function frequencyOptions(selected) {
  return `
    <option value="daily" ${selected === "daily" ? "selected" : ""}>Diaria</option>
    <option value="weekly" ${selected === "weekly" ? "selected" : ""}>Semanal</option>
    <option value="monthly" ${selected === "monthly" ? "selected" : ""}>Mensal</option>
    <option value="on_change_only" ${selected === "on_change_only" ? "selected" : ""}>Somente quando mudar</option>
    <option value="interval" ${selected === "interval" ? "selected" : ""}>A cada intervalo</option>`;
}

async function openContactEditor(contactId) {
  return openContactAdmin(contactId, "data");
}

async function openContactPermissions(contactId) {
  return openContactAdmin(contactId, "panels");
}

async function openContactAdmin(contactId, tab = "data") {
  await loadLookups();
  const contact = state.contacts.find((item) => String(item.id) === String(contactId));
  if (!contact) throw new Error("Contato nao encontrado.");
  const rows = await api(`/admin/api/contacts/${contactId}/panels`);
  const rules = await api("/admin/api/notification-rules");
  openModal("Contato", `
    <div class="modal-tabs">
      <button class="${tab === "data" ? "active" : ""}" data-contact-modal-tab="data" data-contact-id="${contactId}">Dados do contato</button>
      <button class="${tab === "panels" ? "active" : ""}" data-contact-modal-tab="panels" data-contact-id="${contactId}">Paineis e acesso</button>
      <button class="${tab === "rules" ? "active" : ""}" data-contact-modal-tab="rules" data-contact-id="${contactId}">Horarios e regras</button>
    </div>
    ${tab === "data" ? contactDataTab(contact) : ""}
    ${tab === "panels" ? contactPanelsTab(contact, rows) : ""}
    ${tab === "rules" ? contactRulesTab(contact, rows, rules) : ""}`);
  bindContactModal(contactId, tab);
}

function contactDataTab(contact) {
  return `
    <form id="edit-contact-form" class="form-grid">
      <label>Nome<input name="name" value="${escapeHtml(contact.name || "")}"></label>
      <label>Telefone E.164<input name="phone_e164" value="${escapeHtml(contact.phone_e164 || "")}" placeholder="+5581999990012"></label>
      <label>E-mail<input name="email" type="email" value="${escapeHtml(contact.email || "")}"></label>
      <label>Cargo<input name="role" value="${escapeHtml(contact.role || "")}"></label>
      <label>Setor<input name="department" value="${escapeHtml(contact.department || "")}"></label>
      <label>Canal preferido<select name="preferred_channel">${channelOptions(contact.preferred_channel)}</select></label>
      <label>Ativo<select name="is_active"><option value="true" ${contact.is_active ? "selected" : ""}>Sim</option><option value="false" ${!contact.is_active ? "selected" : ""}>Nao</option></select></label>
      <button type="submit">Salvar contato</button>
    </form>`;
}

function contactPanelsTab(contact, rows) {
  return `
    <p><strong>${escapeHtml(contact.name || contact.email || contact.phone_e164 || `Contato ${contact.id}`)}</strong><br><small>O nivel e definido por painel. Contatos inativos ou recebimentos inativos nao recebem notificacoes.</small></p>
    ${contactPermissionsTable(rows, contact)}
    <h3>Adicionar ou atualizar painel deste contato</h3>
    <form id="contact-permission-form" class="form-grid">
      <label>Painel<select name="panel_id">${panelOptions()}</select></label>
      <label>Nivel de acesso<select name="permission_level">${permissionOptions("nivel3")}</select></label>
      <label>Tipo de resumo<select name="summary_mode">${summaryOptions("full")}</select></label>
      <label>Recebimento ativo<select name="is_active"><option value="true">Sim</option><option value="false">Nao</option></select></label>
      <button type="submit">Salvar painel do contato</button>
    </form>`;
}

function contactPanelOptions(rows, selected) {
  const panelIds = new Set(rows.map((row) => String(row.panel?.id || row.permission?.panel_id || row.panel_id)));
  const panels = state.panels.filter((panel) => panelIds.has(String(panel.id)));
  return (panels.length ? panels : state.panels)
    .map((panel) => `<option value="${panel.id}" ${String(panel.id) === String(selected || "") ? "selected" : ""}>${escapeHtml(panel.name)}</option>`)
    .join("");
}

function contactRulesTab(contact, rows, rules) {
  const firstPanelId = rows[0]?.panel?.id || rows[0]?.permission?.panel_id || rows[0]?.panel_id || state.panels[0]?.id;
  const selectedRule = rules.find((rule) => String(rule.panel_id) === String(firstPanelId)) || {};
  return `
    <p><strong>${escapeHtml(contact.name || contact.email || contact.phone_e164 || `Contato ${contact.id}`)}</strong><br><small>As regras de horario sao do painel e valem para todos os contatos ativos que recebem aquele painel.</small></p>
    ${contactRulesTable(rows, rules)}
    <h3>Criar ou atualizar horario/regra de um painel</h3>
    <form id="contact-rule-form" class="form-grid">
      <label>Painel<select name="panel_id">${contactPanelOptions(rows, firstPanelId)}</select></label>
      <label>Frequencia<select name="frequency">${frequencyOptions(selectedRule.frequency || "daily")}</select></label>
      <label>Intervalo em segundos<input name="interval_seconds" type="number" value="${escapeHtml(selectedRule.interval_seconds || "")}" placeholder="Use apenas na frequencia intervalo"></label>
      <label>Objeto especifico opcional<input name="object_id" value="${escapeHtml(selectedRule.object_id || "")}" placeholder="Object ID do Qlik"></label>
      <label>Canal da regra<select name="channel">${channelOptions(selectedRule.channel || "both")}</select><small>Quando definido aqui, tem prioridade sobre o canal preferido do contato.</small></label>
      <label>Enviar mesmo sem mudanca<select name="send_if_no_change"><option value="false" ${!selectedRule.send_if_no_change ? "selected" : ""}>Nao</option><option value="true" ${selectedRule.send_if_no_change ? "selected" : ""}>Sim</option></select></label>
      <label>Regra ativa<select name="is_active"><option value="true" ${selectedRule.is_active !== false ? "selected" : ""}>Sim</option><option value="false" ${selectedRule.is_active === false ? "selected" : ""}>Nao</option></select></label>
      <label>Notificações automáticas<select name="notifications_paused"><option value="true" ${selectedRule.notifications_paused !== false ? "selected" : ""}>Pausadas</option><option value="false" ${selectedRule.notifications_paused === false ? "selected" : ""}>Ativas</option></select></label>
      <button type="submit">Salvar horario/regra</button>
    </form>`;
}

function bindContactModal(contactId, tab) {
  document.querySelectorAll("[data-contact-modal-tab]").forEach((button) => {
    button.addEventListener("click", () => openContactAdmin(button.dataset.contactId, button.dataset.contactModalTab));
  });
  $("#edit-contact-form")?.addEventListener("submit", async (event) => {
    event.preventDefault();
    const data = formData(event.currentTarget);
    await api(`/admin/api/contacts/${contactId}`, {
      method: "PATCH",
      body: JSON.stringify({
        name: data.name || null,
        phone_e164: data.phone_e164 || null,
        email: data.email || null,
        role: data.role || null,
        department: data.department || null,
        preferred_channel: data.preferred_channel,
        is_active: boolValue(data.is_active),
      }),
    });
    closeModal();
    await render();
    notice("Contato atualizado.");
  });
  $("#contact-permission-form")?.addEventListener("submit", async (event) => {
    event.preventDefault();
    const data = formData(event.currentTarget);
    await api(`/admin/api/panels/${data.panel_id}/permissions`, {
      method: "POST",
      body: JSON.stringify({
        contact_id: Number(contactId),
        permission_level: data.permission_level,
        summary_mode: data.summary_mode,
        is_active: boolValue(data.is_active),
      }),
    });
    await openContactAdmin(contactId, "panels");
    notice("Painel do contato salvo.");
  });
  $("#contact-rule-form")?.addEventListener("submit", async (event) => {
    event.preventDefault();
    const data = formData(event.currentTarget);
    await api("/admin/api/notification-rules", {
      method: "POST",
      body: JSON.stringify({
        panel_id: Number(data.panel_id),
        frequency: data.frequency,
        interval_seconds: numberOrNull(data.interval_seconds),
        object_id: data.object_id || null,
        channel: data.channel,
        send_if_no_change: boolValue(data.send_if_no_change),
        is_active: boolValue(data.is_active),
        notifications_paused: boolValue(data.notifications_paused),
      }),
    });
    await openContactAdmin(contactId, "rules");
    notice("Horario/regra salvo.");
  });
  document.querySelectorAll("[data-fill-contact-permission]").forEach((button) => {
    button.addEventListener("click", () => {
      const form = $("#contact-permission-form");
      if (!form) return;
      form.panel_id.value = button.dataset.panelId || "";
      form.permission_level.value = button.dataset.permissionLevel || "nivel3";
      form.summary_mode.value = button.dataset.summaryMode || "full";
      form.is_active.value = button.dataset.active || "true";
      form.scrollIntoView({ behavior: "smooth", block: "center" });
    });
  });
}

function contactPermissionsTable(rows, contact) {
  return `<table><thead><tr><th>Painel</th><th>Nivel</th><th>Resumo</th><th>Canal</th><th>Status</th><th>Acoes</th></tr></thead><tbody>${rows.map((row) => {
    const permission = row.permission || {};
    const panel = row.panel || {};
    return `<tr><td>${escapeHtml(panel.name || panel.file_name || permission.panel_id)}</td><td>${permissionLabel(permission.permission_level)}</td><td>${summaryLabel(permission.summary_mode)}</td><td>${displayChannel(contact.preferred_channel)}</td><td>${tag(permission.is_active ? "Ativo" : "Inativo", permission.is_active)}</td><td><button class="secondary" data-fill-contact-permission data-panel-id="${permission.panel_id}" data-permission-level="${escapeHtml(permission.permission_level)}" data-summary-mode="${escapeHtml(permission.summary_mode)}" data-active="${permission.is_active}">Editar linha</button></td></tr>`;
  }).join("") || emptyRow(6)}</tbody></table>`;
}

function contactRulesTable(rows, rules) {
  const panelIds = new Set(rows.map((row) => String(row.panel?.id || row.permission?.panel_id || row.panel_id)));
  const scopedRules = rules.filter((rule) => panelIds.has(String(rule.panel_id)));
  return `<table><thead><tr><th>Painel</th><th>Frequencia</th><th>Canal</th><th>Objeto</th><th>Status</th></tr></thead><tbody>${scopedRules.map((rule) => {
    const panel = state.panels.find((item) => String(item.id) === String(rule.panel_id));
    return `<tr><td>${escapeHtml(panel?.name || rule.panel_id)}</td><td>${escapeHtml(rule.frequency || "-")}<br><small>${rule.interval_seconds ? `${rule.interval_seconds}s` : ""}</small></td><td>${displayChannel(rule.channel)}</td><td>${escapeHtml(rule.object_id || "-")}</td><td>${tag(rule.is_active ? "Ativa" : "Inativa", rule.is_active)}</td></tr>`;
  }).join("") || emptyRow(5)}</tbody></table>`;
}

async function openPanelEditor(panelId) {
  await Promise.all([loadLookups(), loadRuntimeConfig()]);
  const panel = state.panels.find((item) => String(item.id) === String(panelId));
  if (!panel) throw new Error("Painel nao encontrado.");
  openModal("Editar painel", `
    <form id="edit-panel-form" class="form-grid">
      <label>Nome<input name="name" required value="${escapeHtml(panel.name || "")}"></label>
      <label>Nome tecnico interno<input name="file_name" required value="${escapeHtml(panel.file_name || "")}"></label>
      <label>ID do aplicativo no Qlik<input name="qlik_app_id" value="${escapeHtml(panel.qlik_app_id || "")}"><small>Copie o ID do app no Qlik.</small></label>
      <label>Nivel minimo de acesso<select name="min_permission_level">${permissionOptions(panel.min_permission_level || "nivel3")}</select><small>Administrador > Gestor > Observador > Tecnico.</small></label>
      <label>Frequencia de verificacao/envio<input name="schedule_cron" value="${escapeHtml(panel.schedule_cron || "")}" placeholder="0 8 * * *"><small data-cron-help>${escapeHtml(cronHelp(panel.schedule_cron))}</small></label>
      <label>Ativo<select name="is_active"><option value="true" ${panel.is_active ? "selected" : ""}>Sim</option><option value="false" ${!panel.is_active ? "selected" : ""}>Nao</option></select></label>
      <label>Notificações automáticas<select name="notifications_paused"><option value="true" ${panel.notifications_paused ? "selected" : ""}>Pausadas</option><option value="false" ${!panel.notifications_paused ? "selected" : ""}>Ativas</option></select></label>
      <label class="wide">Descricao<textarea name="description">${escapeHtml(panel.description || "")}</textarea></label>
      ${visualFilterBuilderMarkup(panelId, panel.filter_config)}
      <div class="form-actions"><button type="button" class="secondary" data-close-modal>Cancelar</button><button type="submit">Salvar painel</button></div>
    </form>`);
  const filterBuilder = $("#edit-panel-form [data-filter-builder]");
  const scheduleCron = $("#edit-panel-form [name='schedule_cron']");
  scheduleCron.addEventListener("input", () => {
    $("#edit-panel-form [data-cron-help]").textContent = cronHelp(scheduleCron.value);
  });
  initializeFilterBuilder(filterBuilder, panel.filter_config);
  loadBuilderFields(filterBuilder).catch((error) => {
    filterBuilder.querySelector("[data-filter-result]").innerHTML = `<div class="notice-warning"><strong>Não foi possível carregar os campos agora.</strong> ${escapeHtml(error.message)}</div>`;
  });
  $("#edit-panel-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const data = formData(event.currentTarget);
    await api(`/admin/api/panels/${panelId}`, {
      method: "PATCH",
      body: JSON.stringify({
        name: data.name,
        file_name: data.file_name,
        qlik_app_id: data.qlik_app_id || null,
        min_permission_level: data.min_permission_level || null,
        schedule_cron: data.schedule_cron || null,
        description: data.description || null,
        filter_config: jsonOrNull(data.filter_config),
        is_active: boolValue(data.is_active),
        notifications_paused: boolValue(data.notifications_paused),
      }),
    });
    closeModal();
    await render();
    notice("Painel atualizado.");
  });
}

document.addEventListener("click", async (event) => {
  const target = event.target;
  if (!(target instanceof HTMLElement)) return;
  try {
    if (target.dataset.openView) {
      await setView(target.dataset.openView);
    }
    if (target.dataset.insertFilterToken) {
      const textarea = target.closest("form")?.querySelector('textarea[name="filter_config"]');
      if (!textarea) throw new Error("Campo de filtros não encontrado.");
      const token = `"${target.dataset.insertFilterToken}"`;
      textarea.setRangeText(token, textarea.selectionStart, textarea.selectionEnd, "end");
      textarea.focus();
      notice(`Token inserido: ${target.dataset.insertFilterToken}`);
    }
    if (target.dataset.closeModal !== undefined) {
      closeModal();
    }
    if (target.dataset.builderLoadFields !== undefined) {
      await loadBuilderFields(target.closest("[data-filter-builder]"));
    }
    if (target.dataset.builderAddFilter !== undefined) {
      const builder = target.closest("[data-filter-builder]");
      const state = builderState(builder);
      state.filters.push({ field: "", mode: "fixed", values: [], results: [], search: "" });
      renderVisualFilterBuilder(builder);
    }
    if (target.dataset.builderRemoveFilter !== undefined) {
      const builder = target.closest("[data-filter-builder]");
      builderState(builder).filters.splice(Number(target.dataset.filterIndex), 1);
      renderVisualFilterBuilder(builder);
    }
    if (target.dataset.builderSearchValues !== undefined) {
      await searchBuilderFieldValues(target.closest("[data-filter-builder]"), Number(target.dataset.filterIndex));
    }
    if (target.dataset.builderRemoveValue !== undefined) {
      const builder = target.closest("[data-filter-builder]");
      const filter = builderState(builder).filters[Number(target.dataset.filterIndex)];
      filter.values.splice(Number(target.dataset.valueIndex), 1);
      renderVisualFilterBuilder(builder);
    }
    if (target.dataset.builderValidate !== undefined) {
      await validateVisualFilters(target.closest("[data-filter-builder]"));
    }
    if (target.dataset.builderPreview !== undefined) {
      const builder = target.closest("[data-filter-builder]");
      const result = await validateVisualFilters(builder);
      renderReportPreview(builder, result);
    }
    if (target.dataset.builderToggleJson !== undefined) {
      const builder = target.closest("[data-filter-builder]");
      const panel = builder.querySelector("[data-builder-json-panel]");
      const show = panel.classList.contains("hidden");
      panel.classList.toggle("hidden", !show);
      target.textContent = show ? "Ocultar JSON avançado" : "Mostrar JSON avançado";
    }
    if (target.dataset.builderApplyJson !== undefined) {
      const builder = target.closest("[data-filter-builder]");
      let config;
      try {
        config = jsonOrNull(builder.querySelector('textarea[name="filter_config"]').value) || { selections: [], scenarios: [] };
      } catch (_error) {
        throw new Error("O JSON dos filtros está inválido. Revise vírgulas, chaves e aspas.");
      }
      const parsed = parseVisualFilterConfig(config);
      const state = builderState(builder);
      state.compatible = parsed.compatible;
      state.reason = parsed.reason || "";
      state.filters = parsed.filters;
      for (const filter of parsed.filters) {
        if (!state.fields.some((field) => (field.technical_name || field.name) === filter.field)) {
          state.fields.push({ name: filter.field, technical_name: filter.field, display_name: filter.field });
        }
      }
      renderVisualFilterBuilder(builder, { syncJson: parsed.compatible });
      notice(parsed.compatible ? "JSON aplicado ao construtor visual." : parsed.reason, parsed.compatible);
    }
    if (target.dataset.builderReset !== undefined) {
      const builder = target.closest("[data-filter-builder]");
      const state = builderState(builder);
      state.compatible = true;
      state.reason = "";
      state.filters = [];
      renderVisualFilterBuilder(builder);
      notice("Configuração visual iniciada. O JSON avançado anterior foi substituído.");
    }
    if (target.dataset.listFilterFields !== undefined) {
      const container = target.closest(".filter-diagnostics");
      const panelId = diagnosticsPanelId(container);
      if (!panelId) throw new Error("Selecione um painel para consultar o Qlik.");
      container.querySelector("[data-filter-result]").innerHTML = "<small>Consultando campos no Qlik...</small>";
      const result = await api(`/admin/api/panels/${panelId}/fields`);
      renderFieldsResult(container, result.fields || []);
    }
    if (target.dataset.searchFilterValues !== undefined) {
      const container = target.closest(".filter-diagnostics");
      const panelId = diagnosticsPanelId(container);
      const field = container.querySelector("[data-filter-field]")?.value;
      const search = container.querySelector("[data-filter-search]")?.value || "";
      if (!panelId) throw new Error("Selecione um painel para consultar o Qlik.");
      if (!field) throw new Error("Liste os campos e selecione um campo antes da busca.");
      container.querySelector("[data-filter-result]").innerHTML = "<small>Consultando valores reais no Qlik...</small>";
      const params = new URLSearchParams({ limit: "200", search });
      const result = await api(`/admin/api/panels/${panelId}/fields/${encodeURIComponent(field)}/values?${params}`);
      renderFieldValues(container, result);
    }
    if (target.dataset.testPanelFilters !== undefined) {
      const container = target.closest(".filter-diagnostics");
      const panelId = diagnosticsPanelId(container);
      const textarea = container.closest("form")?.querySelector('textarea[name="filter_config"]');
      if (!panelId) throw new Error("Selecione um painel para validar os filtros.");
      let filterConfig;
      try {
        filterConfig = jsonOrNull(textarea?.value) || {};
      } catch (_error) {
        throw new Error("O JSON dos filtros está inválido. Revise vírgulas, chaves e aspas.");
      }
      container.querySelector("[data-filter-result]").innerHTML = "<small>Validando filtros e lendo objetos...</small>";
      const result = await api(`/admin/api/panels/${panelId}/filters/test`, {
        method: "POST",
        body: JSON.stringify(filterConfig),
      });
      renderFilterTestResult(container, result);
    }
    if (target.dataset.addFilterValue !== undefined) {
      const container = target.closest(".filter-diagnostics");
      const item = container._qlikFieldValues?.[Number(target.dataset.addFilterValue)];
      if (!item) throw new Error("O valor selecionado não está mais disponível. Faça a busca novamente.");
      addFieldValueToJson(container, item);
      notice(`Valor exato adicionado ao JSON: ${item.text}`);
    }
    if (target.dataset.editContact) {
      await openContactEditor(target.dataset.editContact);
    }
    if (target.dataset.contactPermissions) {
      await openContactPermissions(target.dataset.contactPermissions);
    }
    if (target.dataset.contactPanelSettings) {
      await openContactAdmin(target.dataset.contactPanelSettings, "panels");
    }
    if (target.dataset.editPanel) {
      await openPanelEditor(target.dataset.editPanel);
    }
    if (target.dataset.editRule) {
      await openRuleEditor(target.dataset.editRule);
    }
    if (target.dataset.ruleHistory) {
      await setView("history", { historyPanelId: target.dataset.ruleHistory });
    }
    if (target.dataset.deliveryDetails) {
      await openDeliveryDetails(target.dataset.deliveryDetails);
    }
    if (target.dataset.editObject) {
      await openObjectEditor(target.dataset.editObject);
    }
    if (target.dataset.objectSample) {
      const panelId = $("#object-panel-select")?.value || state.objectPanelId;
      const objects = await api(`/admin/api/panels/${panelId}/objects`);
      const item = objects.find((entry) => String(entry.id) === String(target.dataset.objectSample));
      openModal("Amostra do objeto", `<div class="detail-grid"><div class="detail-item"><strong>Objeto</strong>${escapeHtml(item?.name || item?.object_id || "-")}</div><div class="detail-item"><strong>Última leitura</strong>${formatDate(item?.last_read_at)}</div></div><pre>${escapeHtml(JSON.stringify(item?.last_value || {}, null, 2))}</pre>`);
    }
    if (target.dataset.fillPermission) {
      const form = $("#permission-form");
      form.contact_id.value = target.dataset.contactId;
      form.permission_level.value = target.dataset.level;
      form.summary_mode.value = target.dataset.summary;
      form.is_active.value = target.dataset.active;
      form.scrollIntoView({ behavior: "smooth", block: "center" });
    }
    if (target.dataset.togglePermission) {
      await api(`/admin/api/permissions/${target.dataset.togglePermission}`, { method: "PATCH", body: JSON.stringify({ is_active: target.dataset.active !== "true" }) });
      await render();
      notice("Recebimento atualizado.");
    }
    if (target.dataset.panelObjects) {
      await setView("objects", { objectPanelId: target.dataset.panelObjects });
    }
    if (target.dataset.panelPermissions) {
      await setView("permissions", { permissionPanelId: target.dataset.panelPermissions });
    }
    if (target.dataset.panelRules) {
      await setView("rules", { rulePanelId: target.dataset.panelRules });
    }
    if (target.dataset.testPanel) {
      const result = await api(`/admin/api/panels/${target.dataset.testPanel}/test-qlik`, { method: "POST" });
      notice(`Qlik OK: ${result.title || result.app_id || "conectado"}`);
    }
    if (target.dataset.sendPanelEmail) {
      await openPanelSendConfirmation(target.dataset.sendPanelEmail);
    }
    if (target.dataset.testContact) {
      const contact = state.contacts.find((item) => String(item.id) === String(target.dataset.testContact));
      if (!confirm(`Enviar teste somente para ${contact?.name || contact?.email || "este contato"}?`)) return;
      await api(`/admin/api/contacts/${target.dataset.testContact}/test-send`, {
        method: "POST",
        body: JSON.stringify({ confirmed: true }),
      });
      notice("Teste enviado para o webhook.");
    }
    if (target.dataset.testRule) {
      const permissions = await api(`/admin/api/panels/${target.dataset.testRule}/permissions`);
      const count = permissions.filter((item) => item.is_active && item.contact?.is_active).length;
      if (!confirm(`Este teste será enviado para ${count} destinatário(s). Deseja continuar?`)) return;
      await api(`/admin/api/notification-rules/${target.dataset.testRule}/test`, {
        method: "POST",
        body: JSON.stringify({ confirmed: true }),
      });
      notice("Teste de regra enviado para o webhook.");
    }
    if (target.dataset.testObject) {
      const panelId = $("#object-panel-select").value;
      const result = await api(`/admin/api/panels/${panelId}/objects/${target.dataset.testObject}/test-read`, { method: "POST" });
      const formatted = JSON.stringify(result.value || {}, null, 2);
      await render();
      notice(`${result.message || "Leitura realizada."} Última leitura: ${result.last_read_at || "-"} Tipo: ${result.object_type || "-"}`);
      const container = document.createElement("div");
      container.className = "panel";
      container.style.marginTop = "14px";
      container.innerHTML = `<h2>Resultado da leitura</h2><pre>${escapeHtml(formatted || "Sem valor retornado.")}</pre>`;
      $("#view").prepend(container);
    }
    if (target.dataset.togglePanel) {
      await api(`/admin/api/panels/${target.dataset.togglePanel}`, {
        method: "PATCH",
        body: JSON.stringify({ is_active: target.dataset.active !== "true" }),
      });
      await render();
    }
    if (target.dataset.togglePanelNotifications) {
      await api(`/admin/api/panels/${target.dataset.togglePanelNotifications}`, {
        method: "PATCH",
        body: JSON.stringify({ notifications_paused: target.dataset.paused !== "true" }),
      });
      await render();
    }
    if (target.dataset.toggleContact) {
      await api(`/admin/api/contacts/${target.dataset.toggleContact}`, {
        method: "PATCH",
        body: JSON.stringify({ is_active: target.dataset.active !== "true" }),
      });
      await render();
    }
    if (target.dataset.toggleObject) {
      const panelId = $("#object-panel-select").value;
      await api(`/admin/api/panels/${panelId}/objects/${target.dataset.toggleObject}`, {
        method: "PATCH",
        body: JSON.stringify({ is_active: target.dataset.active !== "true" }),
      });
      await render();
    }
    if (target.dataset.toggleRule) {
      await api(`/admin/api/notification-rules/${target.dataset.toggleRule}`, {
        method: "PATCH",
        body: JSON.stringify({ is_active: target.dataset.active !== "true" }),
      });
      await render();
    }
    if (target.dataset.toggleRuleNotifications) {
      await api(`/admin/api/notification-rules/${target.dataset.toggleRuleNotifications}`, {
        method: "PATCH",
        body: JSON.stringify({ notifications_paused: target.dataset.paused !== "true" }),
      });
      await render();
    }
    if (target.dataset.toggleGlobalNotifications !== undefined) {
      await api("/admin/api/notification-control", {
        method: "PATCH",
        body: JSON.stringify({ notifications_paused: target.dataset.paused !== "true" }),
      });
      await render();
    }
  } catch (error) {
    notice(error.message, false);
  }
});

document.addEventListener("change", (event) => {
  const target = event.target;
  if (!(target instanceof HTMLElement)) return;
  const builder = target.closest("[data-filter-builder]");
  if (!builder) return;
  const state = builderState(builder);
  if (target.dataset.builderField !== undefined) {
    const filter = state.filters[Number(target.dataset.filterIndex)];
    filter.field = target.value;
    filter.values = [];
    filter.results = [];
    renderVisualFilterBuilder(builder);
  }
  if (target.dataset.builderMode !== undefined) {
    const filter = state.filters[Number(target.dataset.filterIndex)];
    filter.mode = target.value;
    filter.values = target.value === "dynamic" ? [DYNAMIC_FILTER_VALUES[0].token] : [];
    filter.results = [];
    renderVisualFilterBuilder(builder);
  }
  if (target.dataset.builderDynamic !== undefined) {
    const filter = state.filters[Number(target.dataset.filterIndex)];
    filter.values = [target.value];
    renderVisualFilterBuilder(builder);
  }
  if (target.dataset.builderResultValue !== undefined) {
    const filter = state.filters[Number(target.dataset.filterIndex)];
    const item = filter.results[Number(target.dataset.resultIndex)];
    if (!item) return;
    if (target.checked && !filter.values.includes(item.text)) filter.values.push(item.text);
    if (!target.checked) filter.values = filter.values.filter((value) => value !== item.text);
    renderVisualFilterBuilder(builder);
  }
});

document.addEventListener("keydown", (event) => {
  const modal = document.querySelector(".modal[role=dialog]");
  if (!modal) return;
  if (event.key === "Escape") {
    event.preventDefault();
    closeModal();
    return;
  }
  if (event.key !== "Tab") return;
  const focusable = Array.from(modal.querySelectorAll(
    'button:not([disabled]), input:not([disabled]):not([type="hidden"]), select:not([disabled]), textarea:not([disabled]), [href], [tabindex]:not([tabindex="-1"])'
  )).filter((element) => element.offsetParent !== null);
  if (!focusable.length) return;
  const first = focusable[0];
  const last = focusable[focusable.length - 1];
  if (event.shiftKey && document.activeElement === first) {
    event.preventDefault();
    last.focus();
  } else if (!event.shiftKey && document.activeElement === last) {
    event.preventDefault();
    first.focus();
  }
});

$("#login-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  $("#login-error").textContent = "";
  try {
    const data = formData(event.currentTarget);
    const result = await api("/admin/api/auth/login", { method: "POST", body: JSON.stringify(data) });
    showApp(result.user);
    await render();
  } catch (error) {
    $("#login-error").textContent = error.message;
  }
});

$("#logout").addEventListener("click", async () => {
  await api("/admin/api/auth/logout", { method: "POST" });
  showLogin();
});

$("#refresh").addEventListener("click", render);

document.querySelectorAll(".sidebar nav button").forEach((button) => {
  button.addEventListener("click", async () => {
    state.view = button.dataset.view;
    await render();
  });
});

(async function init() {
  try {
    const user = await api("/admin/api/auth/me");
    showApp(user);
    await render();
  } catch {
    showLogin();
  }
})();
