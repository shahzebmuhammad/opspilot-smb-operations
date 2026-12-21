"use strict";
/* OpsPilot front-end. Vanilla JS, no build step.
   Safety: every interpolated value goes through html`` which HTML-escapes it by
   default (use raw() only for markup we built ourselves). No inline handlers or
   inline styles are used, so the strict Content-Security-Policy holds. */

// ---------------------------------------------------------------- helpers
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = s => String(s ?? "").replace(/[&<>"']/g, c =>
  ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
class Raw { constructor(s) { this.s = s; } }
const raw = s => new Raw(s);
const val = v => v instanceof Raw ? v.s : Array.isArray(v) ? v.map(val).join("") : esc(v);
const html = (strs, ...vals) => new Raw(strs.reduce((o, s, i) => o + s + (i < vals.length ? val(vals[i]) : ""), ""));
const fmt = n => "AED " + Number(n || 0).toLocaleString(undefined, {maximumFractionDigits: 2});
const cls = s => String(s).replace(/[^a-z0-9]+/gi, "-").toLowerCase();   // safe CSS class fragment
const badge = s => html`<span class="badge b-${cls(s)}">${s}</span>`;

let me = null;

async function api(path, opts = {}) {
  const res = await fetch(path, {headers: {"Content-Type": "application/json"}, ...opts});
  const data = await res.json().catch(() => ({}));
  if (res.status === 401 && path !== "/api/login") { showLogin(); throw new Error("Please sign in again"); }
  if (!res.ok) throw new Error(data.error || res.statusText);
  return data;
}
const post = (path, body = {}) => api(path, {method: "POST", body: JSON.stringify(body)});

function toast(message, isError = false) {
  const t = document.createElement("div");
  t.className = "toast" + (isError ? " err" : "");
  t.textContent = message;
  $("#toasts").append(t);
  setTimeout(() => t.remove(), isError ? 6000 : 3500);
}
/** Run an async UI action; surface any error as a toast instead of failing silently. */
async function run(fn) { try { return await fn(); } catch (e) { toast(e.message || String(e), true); } }

// ------------------------------------------------------- dialogs (no prompt())
function openDialog(content) {
  const d = $("#dialog");
  d.innerHTML = content.s;
  d.showModal();
  return new Promise(resolve => {
    d.onclose = () => resolve(d.returnValue === "ok" ? Object.fromEntries(new FormData($("form", d))) : null);
  });
}
const askNumber = (title, label, value = "", hint = "") => openDialog(html`
  <form method="dialog"><h3 id="dialog-title">${title}</h3><p class="muted small">${hint}</p>
  <label class="field">${label}<input name="n" type="number" step="any" value="${value}" required autofocus></label>
  <div class="row"><button class="btn btn-ghost" value="cancel" formnovalidate>Cancel</button>
  <button class="btn btn-primary" value="ok">Confirm</button></div></form>`).then(r => r && r.n);
const showMessage = (title, body) => openDialog(html`
  <form method="dialog"><h3 id="dialog-title">${title}</h3><div class="msg">${body}</div>
  <div class="row"><button class="btn btn-primary" value="ok">Done</button></div></form>`);

/** Widths are applied via CSSOM (allowed by CSP) from data-w="percent". */
function applyWidths(root) { $$("[data-w]", root).forEach(el => { el.style.width = el.dataset.w + "%"; }); }
const pct = (v, max) => max > 0 && v > 0 ? Math.max(2, Math.round(100 * v / max)) : 0;

// -------------------------------------------------------------- auth/shell
function showLogin() { me = null; $("#app").hidden = true; $("#login").hidden = false; }
function showApp(user) {
  me = user;
  $("#login").hidden = true; $("#app").hidden = false;
  $("#who-name").textContent = user.display_name || user.username;
  $("#who-role").textContent = user.role;
  route();
}

const TABS = {dashboard: loadDashboard, invoices: loadInvoices, crm: loadCrm,
              inventory: loadInventory, data: loadData, automation: loadAutomation};

function route() {
  if (!me) return;
  const tab = TABS[location.hash.slice(1)] ? location.hash.slice(1) : "dashboard";
  $$("#tabs a").forEach(a => { if (a.dataset.tab === tab) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current"); });
  run(TABS[tab]);
}
window.addEventListener("hashchange", route);

function render(html_, after) {
  const view = $("#view");
  view.innerHTML = html_.s;
  applyWidths(view);
  if (after) after(view);
}
const head = (kicker, title, sub = "", actions = "") => html`
  <div class="page-head"><div><p class="kicker">${kicker}</p><h2>${title}</h2>${sub ? html`<p>${sub}</p>` : ""}</div>
  <div>${actions}</div></div>`;
const table = (cols, rows_, empty) => rows_.length ? html`
  <div class="table-wrap"><table><thead><tr>${cols.map(c => html`<th class="${c.r ? "r" : ""}">${c.t}</th>`)}</tr></thead>
  <tbody>${rows_}</tbody></table></div>` : html`<p class="empty">${empty}</p>`;

// -------------------------------------------------------------- dashboard
async function loadDashboard() {
  const d = await api("/api/dashboard");
  const aging = Object.entries(d.ar_aging);
  const maxAge = Math.max(...aging.map(([, v]) => v.amount), 0);
  const stages = ["new", "contacted", "qualified", "quoted", "won", "lost"];
  const maxStage = Math.max(...stages.map(s => d.pipeline[s].count), 0);
  const hour = new Date().getHours();
  const greet = hour < 12 ? "Good morning" : hour < 18 ? "Good afternoon" : "Good evening";
  const tile = (label, value, extra = "") => html`<div class="card kpi ${extra}"><div class="label">${label}</div><div class="value num">${value}</div></div>`;
  render(html`
    ${head("Live dashboard", `${greet}, ${(me.display_name || me.username).split(" ")[0]}.`,
      "Everything that needs your attention today, in one place.",
      me.role === "admin" ? html`<button class="btn btn-primary" data-action="run-auto">▶ Run automations</button>` : "")}
    <div class="stack">
      <div class="kpis">
        ${tile("Revenue collected", fmt(d.revenue_collected))}
        ${tile("Receivables outstanding", fmt(d.receivables_outstanding))}
        ${tile("Overdue invoices", d.overdue_invoices, d.overdue_invoices ? "bad" : "")}
        ${tile("Expected next 30 days", fmt(d.cashflow.expected_next_30_days))}
      </div>
      <div class="kpis minor">
        ${tile("Open pipeline", fmt(d.pipeline.open_pipeline_value), "small")}
        ${tile("Overdue follow-ups", d.overdue_follow_ups, "small")}
        ${tile("Low-stock SKUs", d.low_stock_count, "small")}
        ${tile("Inventory value", fmt(d.inventory_value), "small")}
        ${tile("Open tasks", d.open_tasks, "small")}
        ${tile("Customers", d.customers, "small")}
      </div>
      <div class="grid2">
        <div class="card"><p class="kicker">Receivables</p><h3>Aging</h3>
          <div class="bars">${aging.map(([b, v]) => html`
            <div class="barrow bk-${cls(b)}"><span class="name">${b}</span>
            <div class="bar"><span data-w="${pct(v.amount, maxAge)}"></span></div>
            <span class="val num">${fmt(v.amount)} <span class="muted small">(${v.count})</span></span></div>`)}</div></div>
        <div class="card dark"><p class="kicker">Cash-flow outlook</p><h3>What's coming in</h3>
          <p>Next 7 days <b class="num">${fmt(d.cashflow.expected_next_7_days)}</b></p>
          <p>Next 30 days <b class="num">${fmt(d.cashflow.expected_next_30_days)}</b></p>
          <p>Overdue right now <b class="num">${fmt(d.cashflow.overdue_total)}</b></p>
          <p class="muted small">Lead conversion rate: ${d.pipeline.conversion_rate}%</p>
          <p id="auto-result" class="muted small"></p></div>
      </div>
      <div class="card"><p class="kicker">CRM</p><h3>Pipeline by stage</h3>
        <div class="bars">${stages.map(s => html`
          <div class="barrow st-${s}"><span class="name">${s}</span>
          <div class="bar"><span data-w="${pct(d.pipeline[s].count, maxStage)}"></span></div>
          <span class="val num">${d.pipeline[s].count} · ${fmt(d.pipeline[s].value)}</span></div>`)}</div></div>
    </div>`);
}

async function runAutomations() {
  const r = await post("/api/automations/run");
  const msg = r.count ? r.actions.join(" · ") : "No actions needed — everything is within thresholds.";
  toast(r.count ? `Automations ran: ${r.count} action(s)` : "Nothing to do — all within thresholds");
  const el = $("#auto-result"); if (el) el.textContent = msg;
  if (location.hash === "#automation") loadAutomation();
  else if (!el) route();
}

// --------------------------------------------------------------- invoices
async function loadInvoices() {
  const [invoices, customers, reminders] = await Promise.all([
    api("/api/invoices"), api("/api/customers"), api("/api/reminders")]);
  render(html`
    ${head("Receivables", "Invoices & payments", "Track who owes you, chase it, and record it when it lands.")}
    <div class="stack">
      <div class="card"><h3>All invoices</h3>
        ${table([{t: "Number"}, {t: "Customer"}, {t: "Due"}, {t: "Total", r: 1}, {t: "Paid", r: 1}, {t: "Balance", r: 1}, {t: "Status"}, {t: ""}],
          invoices.map(i => html`<tr><td><b>${i.number}</b></td><td>${i.customer_name}</td>
            <td>${i.due_date} ${i.days_overdue ? html`<span class="alert small">${i.days_overdue}d overdue</span>` : ""}</td>
            <td class="r num">${fmt(i.total)}</td><td class="r num">${fmt(i.paid)}</td><td class="r num"><b>${fmt(i.balance)}</b></td>
            <td>${badge(i.status)}</td>
            <td>${i.balance > 0 && i.status !== "cancelled" ? html`<div class="actions">
              <button class="btn btn-ghost btn-small" data-action="pay" data-id="${i.id}" data-balance="${i.balance}">Record payment</button>
              <button class="btn btn-ghost btn-small" data-action="remind" data-id="${i.id}">Queue reminder</button></div>` : ""}</td></tr>`),
          "No invoices yet.")}</div>
      <div class="grid2">
        <form class="card" data-form="invoice"><h3>New invoice</h3>
          <label class="field">Customer <select name="customer_id" required>${customers.map(c => html`<option value="${c.id}">${c.name}</option>`)}</select></label>
          <div class="lines" id="lines">${lineRow()}</div>
          <p><button type="button" class="btn btn-ghost btn-small" data-action="add-line">+ Add line</button></p>
          <button class="btn btn-primary">Create invoice</button></form>
        <form class="card" data-form="customer"><h3>New customer</h3>
          <label class="field">Name <input name="name" required></label>
          <label class="field">Email <input name="email" type="email"></label>
          <label class="field">Phone <input name="phone"></label>
          <label class="field">City <input name="city"></label>
          <label class="field">Payment terms (days) <input name="payment_terms_days" type="number" min="0" value="30"></label>
          <button class="btn btn-primary">Add customer</button></form>
      </div>
      <div class="card"><h3>Reminder queue (${reminders.length})</h3>
        ${reminders.length ? reminders.slice(0, 10).map(r => html`<div class="msg"><b>#${r.id}</b> ${badge(r.status)} <span class="muted small">${r.channel}</span><br>${r.message}</div>`)
          : html`<p class="empty">No reminders queued yet — record one above or run automations.</p>`}</div>
    </div>`);
}
const lineRow = () => html`<div class="line-row">
  <label class="field">Description <input name="description" required placeholder="Goods / services"></label>
  <label class="field">Qty <input name="qty" type="number" value="1" min="0.01" step="any" required></label>
  <label class="field">Unit price (AED) <input name="unit_price" type="number" step="0.01" min="0" required></label></div>`;

// -------------------------------------------------------------------- CRM
async function loadCrm() {
  const [leads, stats] = await Promise.all([api("/api/leads"), api("/api/leads/stats")]);
  const stages = ["new", "contacted", "qualified", "quoted", "won", "lost"];
  render(html`
    ${head("Pipeline", "CRM pipeline", `Open pipeline ${fmt(stats.open_pipeline_value)} · conversion ${stats.conversion_rate}%`)}
    <div class="stack">
      <div class="pipeline">${stages.map(stage => html`
        <div class="stage"><h4>${stage} <span class="muted">${stats[stage].count}</span></h4>
        ${leads.filter(l => l.stage === stage).map(l => html`
          <div class="lead"><b>${l.name}</b><br><span class="muted">${l.company || ""}</span><br>
          <span class="num">${fmt(l.value)}</span> · via ${l.source}<br>
          ${l.next_follow_up ? html`<span class="small">Follow up ${l.next_follow_up} ${l.follow_up_overdue ? html`<span class="alert">overdue</span>` : ""}</span><br>` : ""}
          <select data-action="move-lead" data-id="${l.id}" aria-label="Move ${l.name} to stage">
            ${stages.map(s => html`<option ${s === stage ? raw("selected") : ""}>${s}</option>`)}</select></div>`)}
        </div>`)}</div>
      <form class="card" data-form="lead"><h3>Add lead</h3>
        <div class="grid-form">
        <label class="field">Name <input name="name" required></label>
        <label class="field">Company <input name="company"></label>
        <label class="field">Email <input name="email" type="email"></label>
        <label class="field">Value (AED) <input name="value" type="number" min="0" value="0"></label>
        <label class="field">Source <input name="source" value="website"></label>
        <label class="field">Follow up <input name="next_follow_up" type="date"></label>
        <button class="btn btn-primary">Add lead</button></div></form>
    </div>`);
}

// -------------------------------------------------------------- inventory
async function loadInventory() {
  const [products, pos, movements] = await Promise.all([
    api("/api/products"), api("/api/purchase-orders"), api("/api/stock-movements")]);
  render(html`
    ${head("Stock", "Inventory & purchasing", "Live stock levels, reorder alerts and a full movement ledger.")}
    <div class="stack">
      <div class="card"><h3>Products</h3>
        ${table([{t: "SKU"}, {t: "Product"}, {t: "Stock"}, {t: "Reorder at", r: 1}, {t: "Unit cost", r: 1}, {t: "Stock value", r: 1}, {t: "Supplier"}, {t: ""}],
          products.map(p => html`<tr class="${p.low_stock ? "low" : ""}"><td><b>${p.sku}</b></td>
            <td>${p.name} ${p.low_stock ? badge("low") : ""}</td>
            <td><div class="num"><b>${p.stock_qty}</b></div><div class="bar stockbar"><span data-w="${pct(p.stock_qty, Math.max(p.reorder_point * 3, p.stock_qty))}"></span></div></td>
            <td class="r num">${p.reorder_point}</td><td class="r num">${fmt(p.unit_cost)}</td><td class="r num">${fmt(p.stock_value)}</td>
            <td>${p.supplier_name || ""}</td>
            <td><div class="actions"><button class="btn btn-ghost btn-small" data-action="adjust" data-id="${p.id}" data-sku="${p.sku}">Adjust</button></div></td></tr>`),
          "No products yet.")}</div>
      <div class="grid2">
        <div class="card"><h3>Purchase orders</h3>
          ${pos.length ? pos.map(po => html`<div class="msg"><b>${po.number}</b> ${badge(po.status)} ${po.supplier_name || ""}<br>
            <span class="num">${fmt(po.total)}</span> · expected ${po.expected_date || "—"}<br>
            <span class="muted small">${po.items.map(i => `${i.qty} × ${i.product_name}`).join(", ")}</span>
            ${po.status !== "received" && po.status !== "cancelled" ? html`<br><button class="btn btn-ghost btn-small" data-action="receive-po" data-id="${po.id}">Receive stock</button>` : ""}</div>`)
            : html`<p class="empty">No purchase orders yet — run automations to draft reorders.</p>`}</div>
        <div class="card"><h3>Recent stock movements</h3>
          ${movements.slice(0, 15).map(m => html`<div class="logline"><time>${m.created_at}</time><b>${m.sku}</b> · <b class="num">${m.delta > 0 ? "+" : ""}${m.delta}</b> · ${m.reason}</div>`)}</div>
      </div>
      <form class="card" data-form="product"><h3>New product</h3>
        <div class="grid-form">
        <label class="field">SKU <input name="sku" required></label>
        <label class="field">Name <input name="name" required></label>
        <label class="field">Category <input name="category"></label>
        <label class="field">Unit cost <input name="unit_cost" type="number" min="0" step="0.01" value="0"></label>
        <label class="field">Unit price <input name="unit_price" type="number" min="0" step="0.01" value="0"></label>
        <label class="field">Opening stock <input name="stock_qty" type="number" min="0" value="0"></label>
        <label class="field">Reorder point <input name="reorder_point" type="number" min="0" value="10"></label>
        <label class="field">Reorder qty <input name="reorder_qty" type="number" min="1" value="50"></label>
        <button class="btn btn-primary">Add product</button></div></form>
    </div>`);
}

// ------------------------------------------------------------ import/export
function loadData() {
  render(html`
    ${head("Data", "Replace the spreadsheets", "Import customers, products or leads from CSV. Every row is validated — bad rows are reported, good rows are imported.")}
    <div class="stack">
      <form class="card" data-form="import"><h3>Import CSV</h3>
        <label class="field">Type <select name="kind"><option>customers</option><option>products</option><option>leads</option></select></label>
        <label class="field">CSV <textarea name="csv" class="csv" required placeholder="name,email,phone,city,payment_terms_days&#10;Example Trading LLC,accounts@example.com,+971 4 555 0199,Dubai,30"></textarea></label>
        <p><button class="btn btn-primary">Import CSV</button></p>
        <pre id="import-result" class="result" hidden></pre></form>
      <div class="card"><h3>Export</h3><p>
        ${["customers", "products", "leads"].map(k => html`<a class="btn btn-ghost btn-small" href="/api/export/${k}.csv" download>⬇ ${k}.csv</a> `)}</p></div>
    </div>`);
}

// -------------------------------------------------------------- automation
async function loadAutomation() {
  const [tasks, log] = await Promise.all([api("/api/tasks"), api("/api/automation-log")]);
  render(html`
    ${head("Rules engine", "Automation & tasks", "Rules run on demand and never create duplicate open tasks.",
      me.role === "admin" ? html`<button class="btn btn-primary" data-action="run-auto">▶ Run automations</button>` : "")}
    <div class="stack">
      <div class="card"><h3>Active rules</h3><ul class="rules">
        <li>Invoice overdue ≥ 3 days → queue payment reminder + chase task</li>
        <li>Stock at/below reorder point → draft purchase order + review task</li>
        <li>Lead idle ≥ 5 days or follow-up overdue → follow-up task</li></ul></div>
      <div class="grid2">
        <div class="card"><h3>Tasks</h3>
          ${tasks.length ? tasks.map(t => html`<div class="task ${t.status === "done" ? "done" : ""}">
            ${t.status === "open" ? html`<button class="btn btn-ghost btn-small" data-action="task-done" data-id="${t.id}">✓ Done</button>` : html`<span>✅</span>`}
            <div class="t">${t.title} <span class="muted small">(${t.kind})</span></div></div>`) : html`<p class="empty">No tasks yet.</p>`}</div>
        <div class="card"><h3>Automation log</h3>
          ${log.length ? log.map(l => html`<div class="logline"><time>${l.created_at}</time>${l.action}</div>`) : html`<p class="empty">Nothing logged yet.</p>`}</div>
      </div>
    </div>`);
}

// ----------------------------------------------------------------- events
const actions = {
  logout: async () => { await post("/api/logout"); showLogin(); },
  demo: el => { const f = $("#login-form"); f.username.value = el.dataset.user; f.password.value = el.dataset.pass; },
  "run-auto": runAutomations,
  "add-line": () => $("#lines").insertAdjacentHTML("beforeend", lineRow().s),
  pay: async el => {
    const amount = await askNumber("Record payment", "Amount (AED)", el.dataset.balance,
      `Outstanding balance: ${fmt(el.dataset.balance)}`);
    if (!amount) return;
    await post(`/api/invoices/${el.dataset.id}/pay`, {amount: +amount});
    toast("Payment recorded"); await loadInvoices();
  },
  remind: async el => {
    const r = await post(`/api/invoices/${el.dataset.id}/remind`);
    await loadInvoices(); await showMessage("Reminder queued", r.message);
  },
  adjust: async el => {
    const delta = await askNumber(`Adjust stock — ${el.dataset.sku}`, "Change (+ receive / − issue)", "",
      "Use a negative number to remove stock.");
    if (!delta || !+delta) return;
    await post(`/api/products/${el.dataset.id}/adjust`, {delta: Math.trunc(+delta), reason: "manual adjustment"});
    toast("Stock updated"); await loadInventory();
  },
  "receive-po": async el => { await post(`/api/purchase-orders/${el.dataset.id}/receive`); toast("Stock received"); await loadInventory(); },
  "task-done": async el => { await post(`/api/tasks/${el.dataset.id}/done`); await loadAutomation(); },
};
document.addEventListener("click", e => {
  const el = e.target.closest("[data-action]");
  if (!el || el.tagName === "SELECT") return;
  e.preventDefault();
  el.disabled = true;
  run(() => actions[el.dataset.action](el)).finally(() => { el.disabled = false; });
});
document.addEventListener("change", e => {
  const el = e.target.closest("select[data-action='move-lead']");
  if (el) run(async () => { await post(`/api/leads/${el.dataset.id}/stage`, {stage: el.value}); toast(`Moved to ${el.value}`); await loadCrm(); });
});

const forms = {
  login: async f => {
    $("#login-error").textContent = "";
    try {
      const {user} = await post("/api/login", {username: f.username.value, password: f.password.value});
      showApp(user);
    } catch (err) { $("#login-error").textContent = err.message; }
  },
  invoice: async f => {
    const rows_ = $$(".line-row", f);
    const items = rows_.map(r => ({description: $("[name=description]", r).value, qty: +$("[name=qty]", r).value,
                                   unit_price: +$("[name=unit_price]", r).value}));
    await post("/api/invoices", {customer_id: +f.customer_id.value, items});
    toast("Invoice created"); await loadInvoices();
  },
  customer: async f => { await post("/api/customers", Object.fromEntries(new FormData(f))); toast("Customer added"); await loadInvoices(); },
  lead: async f => {
    const data = Object.fromEntries(new FormData(f));
    if (!data.next_follow_up) delete data.next_follow_up;
    await post("/api/leads", data); toast("Lead added"); await loadCrm();
  },
  product: async f => { await post("/api/products", Object.fromEntries(new FormData(f))); toast("Product added"); await loadInventory(); },
  import: async f => {
    const res = await fetch(`/api/import/${f.kind.value}`, {method: "POST", headers: {"Content-Type": "text/csv"}, body: f.csv.value});
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || res.statusText);
    const out = $("#import-result"); out.hidden = false; out.textContent = JSON.stringify(data, null, 2);
    toast(`Imported ${data.imported} row(s)${data.errors.length ? `, ${data.errors.length} rejected` : ""}`, data.errors.length > 0);
  },
};
document.addEventListener("submit", e => {
  const f = e.target.closest("form[data-form]");
  if (!f) return;
  e.preventDefault();
  const btn = $("button:not([type=button])", f);
  if (btn) btn.disabled = true;
  run(() => forms[f.dataset.form](f)).finally(() => { if (btn) btn.disabled = false; });
});

// Resume an existing session if the cookie is still valid.
api("/api/me").then(showApp).catch(showLogin);
