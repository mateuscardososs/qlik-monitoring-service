const state = {
  view: "dashboard",
  panels: [],
  contacts: [],
  objectPanelId: null,
  permissionPanelId: null,
  rulePanelId: null,
  contactPermissionSummary: {},
};

const $ = (selector) => document.querySelector(selector);

function notice(message, ok = true) {
  $("#notice").innerHTML = message ? `<div class="${ok ? "notice-ok" : "notice-error"}">${escapeHtml(message)}</div>` : "";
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
    throw new Error(formatApiError(data?.detail));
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
}

function showApp(user) {
  $("#login").classList.add("hidden");
  $("#app").classList.remove("hidden");
  $("#admin-user").textContent = user?.username || "";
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
    button.classList.toggle("active", button.dataset.view === state.view);
  });
  const titles = {
    dashboard: "Dashboard",
    panels: "Painéis",
    objects: "Objetos monitorados",
    contacts: "Contatos",
    permissions: "Recebimento",
    rules: "Regras de notificação",
    history: "Histórico",
    status: "Status do sistema",
  };
  $("#view-title").textContent = titles[state.view] || "Admin";
  try {
    if (state.view !== "dashboard" && state.view !== "status") {
      await loadLookups();
    }
    await views[state.view]();
    improveCurrentLabels();
  } catch (error) {
    notice(error.message, false);
  }
}

function improveCurrentLabels() {
  setLabelPrefix('input[name="file_name"]', "Nome tecnico interno");
  setLabelPrefix('input[name="qlik_app_id"]', "ID do aplicativo no Qlik");
  setLabelPrefix('select[name="min_permission_level"]', "Nivel minimo de acesso");
  setLabelPrefix('select[name="schedule_preset"]', "Frequencia de verificacao/envio");
  setLabelPrefix('textarea[name="filter_config"]', "Filtros avancados JSON (opcional)");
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
    label.appendChild(helpText("Administrador > Gestor > Observador > Tecnico."));
  }
  if (selector.includes("filter_config") && !label.querySelector("small")) {
    label.appendChild(helpText('Opcional. Tokens aceitos em values: "**CURRENT_YEAR**", "**CURRENT_MONTH_SHORT**", "**CURRENT_MONTH_NAME**".'));
  }
}

function helpText(text) {
  const small = document.createElement("small");
  small.textContent = text;
  return small;
}

const views = {
  async dashboard() {
    const data = await api("/admin/api/dashboard");
    $("#view").innerHTML = `
      <div class="grid cards">
        ${metric("Painéis", data.counts.panels)}
        ${metric("Objetos", data.counts.objects)}
        ${metric("Contatos", data.counts.contacts)}
        ${metric("Notificações", data.counts.deliveries)}
      </div>
      <div class="grid" style="margin-top:14px">
        <section class="panel"><h3>Últimas notificações</h3>${deliveriesTable(data.recent_deliveries)}</section>
        <section class="panel"><h3>Execuções recentes</h3>${runsTable(data.latest_runs)}</section>
        <section class="panel"><h3>Erros recentes</h3>${deliveriesTable(data.recent_errors)}</section>
      </div>`;
  },

  async panels() {
    state.panels = await api("/admin/api/panels");
    $("#view").innerHTML = `
      <section class="panel">
        <h3>Novo painel</h3>
        <form id="panel-form" class="form-grid">
          <label>Nome<input name="name" required></label>
          <label>Arquivo/Nome técnico<input name="file_name" required placeholder="Painel.qvf"></label>
          <label>Qlik app id<input name="qlik_app_id"></label>
          <label>Nível mínimo<select name="min_permission_level"><option value="nivel3">Técnico</option><option value="nivel2">Observador</option><option value="nivel1">Gestor</option><option value="admin">Administrador</option></select></label>
          <label>Cron<select name="schedule_preset"><option value="">Sem cron</option><option value="0 8 * * *">Diário 08h UTC</option><option value="0 12 * * 1">Segunda 12h UTC</option></select></label>
          <label>Ativo<select name="is_active"><option value="true">Sim</option><option value="false">Não</option></select></label>
          <label class="wide">Descrição<textarea name="description"></textarea></label>
          <label class="wide">Filtros avancados JSON (opcional)<textarea name="filter_config" placeholder='{"selections":[{"field":"Ano Reportado","values":["**CURRENT_YEAR**"]},{"field":"Mês Reportado","values":["**CURRENT_MONTH_SHORT**"]}],"scenarios":[]}'></textarea><small>Use valores fixos ou tokens: "**CURRENT_YEAR**", "**CURRENT_MONTH_SHORT**", "**CURRENT_MONTH_NAME**".</small></label>
          <button type="submit">Cadastrar painel</button>
        </form>
      </section>
      <section class="panel" style="margin-top:14px">
        <h3>Painéis cadastrados</h3>
        ${enhancedPanelsTable(state.panels)}
      </section>`;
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
        <h3>Novo objeto</h3>
        <form id="object-form" class="form-grid">
          <label>Object ID<input name="object_id" required></label>
          <label>Tipo<select name="object_type"><option value="kpi">KPI</option><option value="hypercube">Hypercube/Tabela</option><option value="pivot-table">Pivot</option></select></label>
          <label>Nome amigável<input name="name"></label>
          <label>Posição<input name="position" type="number"></label>
          <button type="submit">Adicionar objeto</button>
        </form>
      </section>
      <section class="panel" style="margin-top:14px">
        <h3>Objetos do painel</h3>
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
      $("#discovered").innerHTML = `<h3>Objetos encontrados no Qlik</h3>${discoveredTable(result.objects || [])}`;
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
        <h3>Novo contato</h3>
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
      <section class="panel" style="margin-top:14px"><h3>Contatos</h3>${enhancedContactsTable(state.contacts)}</section>`;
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
    $("#view").innerHTML = `
      <div class="toolbar"><label>Painel<select id="permission-panel-select">${panelOptions(panelId)}</select></label></div>
      <section class="panel">
        <h3>Novo recebimento</h3>
        <form id="permission-form" class="form-grid">
          <label>Contato<select name="contact_id">${contactOptions()}</select></label>
          <label>Nível<select name="permission_level"><option value="admin">Administrador</option><option value="nivel1">Gestor</option><option value="nivel2">Observador</option><option value="nivel3">Técnico</option></select></label>
          <label>Resumo<select name="summary_mode"><option value="full">Completo</option><option value="short">Resumido</option></select></label>
          <button type="submit">Salvar recebimento</button>
        </form>
      </section>
      <section class="panel" style="margin-top:14px"><h3>Recebimentos do painel</h3>${permissionsTable(permissions)}</section>`;
    $("#permission-panel-select")?.addEventListener("change", (event) => {
      state.permissionPanelId = event.currentTarget.value;
      render();
    });
    $("#permission-form")?.addEventListener("submit", async (event) => {
      event.preventDefault();
      const data = formData(event.currentTarget);
      await api(`/admin/api/panels/${$("#permission-panel-select").value}/permissions`, {
        method: "POST",
        body: JSON.stringify({
          contact_id: Number(data.contact_id),
          permission_level: data.permission_level,
          summary_mode: data.summary_mode,
        }),
      });
      notice("Recebimento salvo.");
      await render();
    });
  },

  async rules() {
    await loadLookups();
    const rules = await api("/admin/api/notification-rules");
    $("#view").innerHTML = `
      <section class="panel">
        <h3>Regra por painel</h3>
        <form id="rule-form" class="form-grid">
          <label>Painel<select name="panel_id">${panelOptions(state.rulePanelId)}</select></label>
          <label>Frequência<select name="frequency"><option value="daily">Diária</option><option value="weekly">Semanal</option><option value="monthly">Mensal</option><option value="on_change_only">Somente mudança</option><option value="interval">A cada intervalo</option></select></label>
          <label>Intervalo em segundos<input name="interval_seconds" type="number"></label>
          <label>Object ID opcional<input name="object_id" placeholder="Use quando a regra for para um objeto específico"></label>
          <label>Canal<select name="channel"><option value="both">WhatsApp e e-mail</option><option value="whatsapp">WhatsApp</option><option value="email">E-mail</option></select></label>
          <label>Enviar sem mudança<select name="send_if_no_change"><option value="false">Não</option><option value="true">Sim</option></select></label>
          <button type="submit">Salvar regra</button>
        </form>
      </section>
      <section class="panel" style="margin-top:14px"><h3>Regras cadastradas</h3>${rulesTable(rules)}</section>`;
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
        }),
      });
      notice("Regra salva.");
      await render();
    });
  },

  async history() {
    await loadLookups();
    const panelId = $("#history-panel")?.value || "";
    const contactId = $("#history-contact")?.value || "";
    const status = $("#history-status")?.value || "";
    const channel = $("#history-channel")?.value || "";
    const dateFrom = $("#history-from")?.value || "";
    const dateTo = $("#history-to")?.value || "";
    const query = new URLSearchParams();
    if (panelId) query.set("panel_id", panelId);
    if (contactId) query.set("contact_id", contactId);
    if (status) query.set("status", status);
    if (channel) query.set("channel", channel);
    if (dateFrom) query.set("date_from", dateFrom);
    if (dateTo) query.set("date_to", dateTo);
    const deliveries = await api(`/admin/api/notifications?${query.toString()}`);
    $("#view").innerHTML = `
      <div class="toolbar">
        <label>Painel<select id="history-panel"><option value="">Todos</option>${panelOptions(panelId)}</select></label>
        <label>Contato<select id="history-contact"><option value="">Todos</option>${contactOptions(contactId)}</select></label>
        <label>Canal<select id="history-channel"><option value="">Todos</option><option value="whatsapp">WhatsApp</option><option value="email">E-mail</option></select></label>
        <label>Status<select id="history-status"><option value="">Todos</option><option value="sent">Enviado</option><option value="error">Erro</option><option value="skipped">Ignorado</option></select></label>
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
    $("#history-from").addEventListener("change", render);
    $("#history-to").addEventListener("change", render);
  },

  async status() {
    const data = await api("/admin/api/system/status");
    $("#view").innerHTML = `
      <div class="grid cards">
        ${statusCard("Webhook", data.webhook === "online")}
        ${statusCard("Qlik configurado", data.qlik_configured)}
        ${statusCard("WhatsApp configurado", data.whatsapp_configured)}
        ${statusCard("SMTP configurado", data.smtp_configured)}
      </div>
      <section class="panel" style="margin-top:14px">
        <h3>Variáveis obrigatórias</h3>
        ${envTable(data.required_env)}
      </section>
      <section class="panel" style="margin-top:14px">
        <h3>Execuções</h3>${runsTable(data.runs)}
      </section>`;
  },
};

function metric(label, value) {
  return `<div class="card metric"><strong>${value}</strong>${escapeHtml(label)}</div>`;
}

function statusCard(label, ok) {
  return `<div class="card metric"><strong><span class="tag ${ok ? "ok" : "error"}">${ok ? "OK" : "Atenção"}</span></strong>${escapeHtml(label)}</div>`;
}

function panelsTable(items) {
  return `<table><thead><tr><th>Nome</th><th>Qlik App</th><th>Status</th><th>Cron</th><th>Ações</th></tr></thead><tbody>${items.map((item) => `
    <tr><td>${escapeHtml(item.name)}<br><small>${escapeHtml(item.file_name)}</small></td><td>${escapeHtml(item.qlik_app_id || "-")}</td><td>${tag(item.is_active ? "Ativo" : "Inativo", item.is_active)}</td><td>${escapeHtml(item.schedule_cron || "-")}</td><td class="actions"><button data-test-panel="${item.id}">Testar Qlik</button><button class="secondary" data-toggle-panel="${item.id}" data-active="${item.is_active}">${item.is_active ? "Desativar" : "Ativar"}</button></td></tr>
  `).join("") || emptyRow(5)}</tbody></table>`;
}

function enhancedPanelsTable(items) {
  return `<table><thead><tr><th>Nome</th><th>Qlik App</th><th>Status</th><th>Cron</th><th>Acoes</th></tr></thead><tbody>${items.map((item) => `
    <tr>
      <td>${escapeHtml(item.name)}<br><small>${escapeHtml(item.file_name)}</small></td>
      <td>${escapeHtml(item.qlik_app_id || "-")}</td>
      <td>${tag(item.is_active ? "Ativo" : "Inativo", item.is_active)}</td>
      <td>${escapeHtml(item.schedule_cron || "-")}</td>
      <td class="actions">
        <button data-edit-panel="${item.id}">Editar</button>
        <button data-send-panel-email="${item.id}">Enviar e-mail</button>
        <button class="secondary" data-panel-objects="${item.id}">Objetos</button>
        <button class="secondary" data-panel-permissions="${item.id}">Recebimentos</button>
        <button class="secondary" data-panel-rules="${item.id}">Regras</button>
        <button data-test-panel="${item.id}">Testar Qlik</button>
        <button class="secondary" data-toggle-panel="${item.id}" data-active="${item.is_active}">${item.is_active ? "Desativar" : "Ativar"}</button>
      </td>
    </tr>
  `).join("") || emptyRow(5)}</tbody></table>`;
}

function enhancedContactsTable(items) {
  return `<table><thead><tr><th>Nome</th><th>Contato</th><th>Acesso</th><th>Canal</th><th>Status</th><th>Acoes</th></tr></thead><tbody>${items.map((item) => {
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
}

function objectsTable(items) {
  return `<table><thead><tr><th>Objeto</th><th>Tipo</th><th>Status</th><th>Última leitura</th><th>Ações</th></tr></thead><tbody>${items.map((item) => `
    <tr><td>${escapeHtml(item.name || item.object_id)}<br><small>${escapeHtml(item.object_id)}</small></td><td>${escapeHtml(item.object_type || "-")}</td><td>${tag(item.is_active ? "Ativo" : "Inativo", item.is_active)}</td><td>${escapeHtml(item.last_read_at || "-")}</td><td class="actions"><button data-test-object="${item.id}">Ler</button><button class="secondary" data-toggle-object="${item.id}" data-active="${item.is_active}">${item.is_active ? "Desativar" : "Ativar"}</button></td></tr>
  `).join("") || emptyRow(5)}</tbody></table>`;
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
  return `<table><thead><tr><th>Contato</th><th>Nível</th><th>Resumo</th><th>Status</th></tr></thead><tbody>${items.map((item) => `
    <tr><td>${escapeHtml(item.contact?.name || item.contact?.email || item.contact?.phone_e164 || item.contact_id)}</td><td>${escapeHtml(item.permission_level)}</td><td>${escapeHtml(item.summary_mode)}</td><td>${tag(item.is_active ? "Ativo" : "Inativo", item.is_active)}</td></tr>
  `).join("") || emptyRow(4)}</tbody></table>`;
}

function rulesTable(items) {
  return `<table><thead><tr><th>Painel</th><th>Frequência</th><th>Canal</th><th>Objeto</th><th>Status</th><th>Ações</th></tr></thead><tbody>${items.map((item) => `
    <tr><td>${escapeHtml(item.panel_id)}</td><td>${escapeHtml(item.frequency)}<br><small>${escapeHtml(item.interval_seconds || "")}</small></td><td>${displayChannel(item.channel)}</td><td>${escapeHtml(item.object_id || "-")}</td><td>${tag(item.is_active ? "Ativa" : "Inativa", item.is_active)}</td><td class="actions"><button data-test-rule="${item.panel_id}">Testar</button><button class="secondary" data-toggle-rule="${item.panel_id}" data-active="${item.is_active}">${item.is_active ? "Desativar" : "Ativar"}</button></td></tr>
  `).join("") || emptyRow(6)}</tbody></table>`;
}

function deliveriesTable(items, details = false) {
  return `<table><thead><tr><th>Data</th><th>Painel/Objeto</th><th>Contato</th><th>Canal</th><th>Status</th>${details ? "<th>Resumo/Erro</th>" : ""}</tr></thead><tbody>${items.map((item) => `
    <tr><td>${escapeHtml(item.created_at || "-")}</td><td>${escapeHtml(item.panel_name || item.panel_id || "-")}<br><small>${escapeHtml(item.object_name || item.object_id || "")}</small></td><td>${escapeHtml(item.contact_name || item.contact_email || item.contact_phone || "-")}</td><td>${displayChannel(item.channel)}</td><td>${tag(item.status, item.status === "sent")}</td>${details ? `<td>${escapeHtml(item.summary || item.error || "-")}</td>` : ""}</tr>
  `).join("") || emptyRow(details ? 6 : 5)}</tbody></table>`;
}

function runsTable(items) {
  return `<table><thead><tr><th>Processo</th><th>Início</th><th>Fim</th><th>Status</th><th>Erro</th></tr></thead><tbody>${items.map((item) => `
    <tr><td>${escapeHtml(item.process_name)}</td><td>${escapeHtml(item.started_at)}</td><td>${escapeHtml(item.finished_at || "-")}</td><td>${tag(item.status, item.status === "success")}</td><td>${escapeHtml(item.error || "-")}</td></tr>
  `).join("") || emptyRow(5)}</tbody></table>`;
}

function envTable(items) {
  return `<table><thead><tr><th>Variável</th><th>Status</th></tr></thead><tbody>${Object.entries(items).map(([key, value]) => `<tr><td>${escapeHtml(key)}</td><td>${tag(value ? "Configurada" : "Ausente", value)}</td></tr>`).join("")}</tbody></table>`;
}

function tag(label, ok) {
  return `<span class="tag ${ok ? "ok" : "error"}">${escapeHtml(label)}</span>`;
}

function displayChannel(channel) {
  if (String(channel || "").startsWith("whatsapp")) return "WhatsApp";
  if (channel === "email") return "E-mail";
  if (channel === "both") return "WhatsApp e e-mail";
  return escapeHtml(channel || "-");
}

function emptyRow(cols) {
  return `<tr><td colspan="${cols}">Nenhum registro encontrado.</td></tr>`;
}

function openModal(title, body) {
  closeModal();
  const modal = document.createElement("div");
  modal.className = "modal-backdrop";
  modal.innerHTML = `
    <div class="modal">
      <header><h3>${escapeHtml(title)}</h3><button class="secondary" data-close-modal>Fechar</button></header>
      <div class="modal-body">${body}</div>
    </div>`;
  document.body.appendChild(modal);
}

function closeModal() {
  document.querySelector(".modal-backdrop")?.remove();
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
    <h4>Adicionar ou atualizar painel deste contato</h4>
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
    <h4>Criar ou atualizar horario/regra de um painel</h4>
    <form id="contact-rule-form" class="form-grid">
      <label>Painel<select name="panel_id">${contactPanelOptions(rows, firstPanelId)}</select></label>
      <label>Frequencia<select name="frequency">${frequencyOptions(selectedRule.frequency || "daily")}</select></label>
      <label>Intervalo em segundos<input name="interval_seconds" type="number" value="${escapeHtml(selectedRule.interval_seconds || "")}" placeholder="Use apenas na frequencia intervalo"></label>
      <label>Objeto especifico opcional<input name="object_id" value="${escapeHtml(selectedRule.object_id || "")}" placeholder="Object ID do Qlik"></label>
      <label>Canal da regra<select name="channel">${channelOptions(selectedRule.channel || "both")}</select><small>Quando definido aqui, tem prioridade sobre o canal preferido do contato.</small></label>
      <label>Enviar mesmo sem mudanca<select name="send_if_no_change"><option value="false" ${!selectedRule.send_if_no_change ? "selected" : ""}>Nao</option><option value="true" ${selectedRule.send_if_no_change ? "selected" : ""}>Sim</option></select></label>
      <label>Regra ativa<select name="is_active"><option value="true" ${selectedRule.is_active !== false ? "selected" : ""}>Sim</option><option value="false" ${selectedRule.is_active === false ? "selected" : ""}>Nao</option></select></label>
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
  await loadLookups();
  const panel = state.panels.find((item) => String(item.id) === String(panelId));
  if (!panel) throw new Error("Painel nao encontrado.");
  openModal("Editar painel", `
    <form id="edit-panel-form" class="form-grid">
      <label>Nome<input name="name" required value="${escapeHtml(panel.name || "")}"></label>
      <label>Nome tecnico interno<input name="file_name" required value="${escapeHtml(panel.file_name || "")}"></label>
      <label>ID do aplicativo no Qlik<input name="qlik_app_id" value="${escapeHtml(panel.qlik_app_id || "")}"><small>Copie o ID do app no Qlik.</small></label>
      <label>Nivel minimo de acesso<select name="min_permission_level">${permissionOptions(panel.min_permission_level || "nivel3")}</select><small>Administrador > Gestor > Observador > Tecnico.</small></label>
      <label>Frequencia de verificacao/envio<input name="schedule_cron" value="${escapeHtml(panel.schedule_cron || "")}" placeholder="0 8 * * *"></label>
      <label>Ativo<select name="is_active"><option value="true" ${panel.is_active ? "selected" : ""}>Sim</option><option value="false" ${!panel.is_active ? "selected" : ""}>Nao</option></select></label>
      <label class="wide">Descricao<textarea name="description">${escapeHtml(panel.description || "")}</textarea></label>
      <label class="wide">Filtros avancados JSON (opcional)<textarea name="filter_config" placeholder='{"selections":[{"field":"Ano Reportado","values":["**CURRENT_YEAR**"]}],"scenarios":[]}'>${jsonForTextarea(panel.filter_config)}</textarea><small>Opcional. Tokens aceitos em values: "**CURRENT_YEAR**", "**CURRENT_MONTH_SHORT**", "**CURRENT_MONTH_NAME**".</small></label>
      <button type="submit">Salvar painel</button>
    </form>`);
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
    if (target.dataset.closeModal !== undefined) {
      closeModal();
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
      if (!confirm("Enviar e-mail deste painel para os contatos autorizados?")) return;
      const result = await api(`/admin/api/panels/${target.dataset.sendPanelEmail}/send-email`, { method: "POST" });
      notice(`E-mail enviado para ${result.recipients || 0} destinatario(s), com ${result.objects || 0} objeto(s) capturado(s).`);
    }
    if (target.dataset.testContact) {
      await api(`/admin/api/contacts/${target.dataset.testContact}/test-send`, { method: "POST" });
      notice("Teste enviado para o webhook.");
    }
    if (target.dataset.testRule) {
      await api(`/admin/api/notification-rules/${target.dataset.testRule}/test`, { method: "POST" });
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
      container.innerHTML = `<h3>Resultado da leitura</h3><pre>${escapeHtml(formatted || "Sem valor retornado.")}</pre>`;
      $("#view").prepend(container);
    }
    if (target.dataset.togglePanel) {
      await api(`/admin/api/panels/${target.dataset.togglePanel}`, {
        method: "PATCH",
        body: JSON.stringify({ is_active: target.dataset.active !== "true" }),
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
  } catch (error) {
    notice(error.message, false);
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
