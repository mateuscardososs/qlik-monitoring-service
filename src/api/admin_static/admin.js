const state = {
  view: "dashboard",
  panels: [],
  contacts: [],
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
  } catch (error) {
    notice(error.message, false);
  }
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
          <label class="wide">Configuração de filtros JSON<textarea name="filter_config" placeholder='{"selections":[],"scenarios":[]}'></textarea></label>
          <button type="submit">Cadastrar painel</button>
        </form>
      </section>
      <section class="panel" style="margin-top:14px">
        <h3>Painéis cadastrados</h3>
        ${panelsTable(state.panels)}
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
    const panelId = $("#object-panel-select")?.value || state.panels[0]?.id;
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
    $("#object-panel-select")?.addEventListener("change", render);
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
    state.contacts = await api("/admin/api/contacts");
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
      <section class="panel" style="margin-top:14px"><h3>Contatos</h3>${contactsTable(state.contacts)}</section>`;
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
      notice("Contato cadastrado.");
      await render();
    });
  },

  async permissions() {
    await loadLookups();
    const panelId = $("#permission-panel-select")?.value || state.panels[0]?.id;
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
    $("#permission-panel-select")?.addEventListener("change", render);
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
          <label>Painel<select name="panel_id">${panelOptions()}</select></label>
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

document.addEventListener("click", async (event) => {
  const target = event.target;
  if (!(target instanceof HTMLElement)) return;
  try {
    if (target.dataset.testPanel) {
      const result = await api(`/admin/api/panels/${target.dataset.testPanel}/test-qlik`, { method: "POST" });
      notice(`Qlik OK: ${result.title || result.app_id || "conectado"}`);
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
