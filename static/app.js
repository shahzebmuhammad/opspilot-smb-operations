"use strict";
const $ = (s, el=document) => el.querySelector(s);
const fmt = n => "AED " + Number(n||0).toLocaleString(undefined,{maximumFractionDigits:2});
const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));

async function api(path, opts={}) {
  const res = await fetch(path, {headers:{"Content-Type":"application/json"}, ...opts});
  if (res.status === 401) { showLogin(); throw new Error("login required"); }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || res.statusText);
  return data;
}
const post = (path, body={}) => api(path, {method:"POST", body:JSON.stringify(body)});

function showLogin(){ $("#login").hidden=false; $("#app").hidden=true; }
function showApp(user){
  $("#login").hidden=true; $("#app").hidden=false;
  $("#who").textContent = `${user.display_name||user.username} (${user.role})`;
  loadDashboard();
}

$("#login-form").addEventListener("submit", async e => {
  e.preventDefault();
  const fd = new FormData(e.target);
  try {
    const {user} = await post("/api/login", {username:fd.get("username"), password:fd.get("password")});
    showApp(user);
  } catch (err) { $("#login-error").textContent = err.message; }
});
$("#logout").addEventListener("click", async () => { await post("/api/logout"); showLogin(); });

const loaders = {dashboard:loadDashboard, invoices:loadInvoices, crm:loadCrm,
                 inventory:loadInventory, data:loadData, automation:loadAutomation};
$("#tabs").addEventListener("click", e => {
  const btn = e.target.closest("button[data-tab]"); if (!btn) return;
  document.querySelectorAll("#tabs button").forEach(b => b.classList.toggle("active", b===btn));
  document.querySelectorAll("main section").forEach(s => s.hidden = s.id !== "tab-"+btn.dataset.tab);
  loaders[btn.dataset.tab]();
});

async function loadDashboard(){
  const d = await api("/api/dashboard");
  const aging = Object.entries(d.ar_aging).map(([b,v]) =>
    `<tr><td>${b}</td><td>${v.count}</td><td>${fmt(v.amount)}</td></tr>`).join("");
  $("#tab-dashboard").innerHTML = `
    <div class="kpis">
      ${[["Revenue collected",fmt(d.revenue_collected)],
         ["Receivables outstanding",fmt(d.receivables_outstanding)],
         ["Overdue invoices",d.overdue_invoices],
         ["Expected next 30 days",fmt(d.cashflow.expected_next_30_days)],
         ["Open pipeline",fmt(d.pipeline.open_pipeline_value)],
         ["Overdue follow-ups",d.overdue_follow_ups],
         ["Low-stock SKUs",d.low_stock_count],
         ["Inventory value",fmt(d.inventory_value)],
         ["Open tasks",d.open_tasks],
         ["Customers",d.customers]]
        .map(([l,v])=>`<div class="card kpi"><div class="value">${v}</div><div class="label">${l}</div></div>`).join("")}
    </div>
    <div class="grid2">
      <div class="card"><h2>Receivables aging</h2>
        <table><tr><th>Bucket</th><th>Invoices</th><th>Amount</th></tr>${aging}</table></div>
      <div class="card"><h2>Cash-flow outlook</h2>
        <p>Expected in next 7 days: <b>${fmt(d.cashflow.expected_next_7_days)}</b></p>
        <p>Expected in next 30 days: <b>${fmt(d.cashflow.expected_next_30_days)}</b></p>
        <p>Overdue right now: <b class="alert">${fmt(d.cashflow.overdue_total)}</b></p>
        <p class="muted">Lead conversion rate: ${d.pipeline.conversion_rate}%</p>
        <button class="primary" onclick="runAutomations()">▶ Run automations</button>
        <p id="auto-result" class="muted"></p></div>
    </div>`;
}

async function runAutomations(){
  try {
    const r = await post("/api/automations/run");
    const msg = r.count ? r.actions.join(" · ") : "No actions needed — everything is within thresholds.";
    const el = $("#auto-result"); if (el) el.textContent = msg;
    const el2 = $("#auto-result-2"); if (el2) el2.textContent = msg;
    if ($("#tab-automation").hidden === false) loadAutomation();
  } catch(e){ alert(e.message); }
}

async function loadInvoices(){
  const [invoices, customers, reminders] = await Promise.all([
    api("/api/invoices"), api("/api/customers"), api("/api/reminders")]);
  $("#tab-invoices").innerHTML = `
    <div class="card"><h2>Invoices &amp; receivables</h2>
    <table><tr><th>Number</th><th>Customer</th><th>Due</th><th>Total</th><th>Paid</th><th>Balance</th><th>Status</th><th></th></tr>
    ${invoices.map(i=>`<tr><td>${i.number}</td><td>${esc(i.customer_name)}</td><td>${i.due_date}
      ${i.days_overdue?`<span class="alert">(${i.days_overdue}d overdue)</span>`:""}</td>
      <td>${fmt(i.total)}</td><td>${fmt(i.paid)}</td><td><b>${fmt(i.balance)}</b></td>
      <td><span class="badge b-${i.status}">${i.status}</span></td>
      <td>${i.balance>0?`<button class="small" onclick="payInvoice(${i.id},${i.balance})">Record payment</button>
      <button class="small" onclick="remind(${i.id})">Queue reminder</button>`:""}</td></tr>`).join("")}
    </table></div>
    <div class="card"><h3>New invoice</h3>
      <form class="inline" id="inv-form">
        <label>Customer <select name="customer_id">${customers.map(c=>`<option value="${c.id}">${esc(c.name)}</option>`).join("")}</select></label>
        <label>Description <input name="description" required placeholder="Goods / services"></label>
        <label>Qty <input name="qty" type="number" value="1" min="1"></label>
        <label>Unit price (AED) <input name="unit_price" type="number" step="0.01" required></label>
        <button class="primary">Create invoice</button>
      </form></div>
    <div class="card"><h3>Reminder queue (${reminders.length})</h3>
      ${reminders.slice(0,10).map(r=>`<p class="small"><b>#${r.id}</b> [${r.channel}/${r.status}] ${esc(r.message)}</p>`).join("") || '<p class="muted">No reminders queued yet — run automations.</p>'}
    </div>`;
  $("#inv-form").addEventListener("submit", async e => {
    e.preventDefault(); const fd = new FormData(e.target);
    await post("/api/invoices", {customer_id:+fd.get("customer_id"),
      items:[{description:fd.get("description"), qty:+fd.get("qty"), unit_price:+fd.get("unit_price")}]});
    loadInvoices();
  });
}
async function payInvoice(id, balance){
  const amount = prompt(`Payment amount (balance ${fmt(balance)}):`, balance);
  if (!amount) return;
  await post(`/api/invoices/${id}/pay`, {amount:+amount}); loadInvoices();
}
async function remind(id){
  const r = await post(`/api/invoices/${id}/remind`);
  alert("Reminder queued:\n\n" + r.message); loadInvoices();
}

async function loadCrm(){
  const [leads, stats] = await Promise.all([api("/api/leads"), api("/api/leads/stats")]);
  const stages = ["new","contacted","qualified","quoted","won","lost"];
  $("#tab-crm").innerHTML = `
    <div class="card"><h2>CRM pipeline</h2>
      <p class="muted">Open pipeline ${fmt(stats.open_pipeline_value)} · conversion ${stats.conversion_rate}%</p>
      <div class="pipeline">${stages.map(stage=>`
        <div class="stage"><h3>${stage} <span class="muted">(${stats[stage].count})</span></h3>
        ${leads.filter(l=>l.stage===stage).map(l=>`
          <div class="lead"><b>${esc(l.name)}</b><br><span class="muted">${esc(l.company||"")}</span><br>
          ${fmt(l.value)} · via ${esc(l.source)}<br>
          ${l.next_follow_up?`Follow up: ${l.next_follow_up} ${l.follow_up_overdue?'<span class="alert">overdue!</span>':""}<br>`:""}
          <select onchange="moveLead(${l.id}, this.value)">
            ${stages.map(s=>`<option ${s===stage?"selected":""}>${s}</option>`).join("")}
          </select></div>`).join("")}
        </div>`).join("")}
      </div></div>
    <div class="card"><h3>Add lead</h3>
      <form class="inline" id="lead-form">
        <label>Name <input name="name" required></label>
        <label>Company <input name="company"></label>
        <label>Email <input name="email" type="email"></label>
        <label>Value (AED) <input name="value" type="number" value="0"></label>
        <label>Source <input name="source" value="website"></label>
        <label>Follow up <input name="next_follow_up" type="date"></label>
        <button class="primary">Add lead</button>
      </form></div>`;
  $("#lead-form").addEventListener("submit", async e => {
    e.preventDefault(); const fd = new FormData(e.target);
    await post("/api/leads", Object.fromEntries(fd)); loadCrm();
  });
}
async function moveLead(id, stage){ await post(`/api/leads/${id}/stage`, {stage}); loadCrm(); }

async function loadInventory(){
  const [products, pos, movements] = await Promise.all([
    api("/api/products"), api("/api/purchase-orders"), api("/api/stock-movements")]);
  $("#tab-inventory").innerHTML = `
    <div class="card"><h2>Inventory</h2>
    <table><tr><th>SKU</th><th>Product</th><th>Stock</th><th>Reorder at</th><th>Unit cost</th><th>Stock value</th><th>Supplier</th><th></th></tr>
    ${products.map(p=>`<tr><td>${p.sku}</td><td>${esc(p.name)} ${p.low_stock?'<span class="badge b-low">low stock</span>':""}</td>
      <td><b>${p.stock_qty}</b></td><td>${p.reorder_point}</td><td>${fmt(p.unit_cost)}</td>
      <td>${fmt(p.stock_value)}</td><td>${esc(p.supplier_name||"")}</td>
      <td><button class="small" onclick="adjustStock(${p.id})">Adjust</button></td></tr>`).join("")}
    </table></div>
    <div class="grid2">
      <div class="card"><h3>Purchase orders</h3>
        ${pos.map(po=>`<p><b>${po.number}</b> <span class="badge b-${po.status}">${po.status}</span>
          ${esc(po.supplier_name||"")} · ${fmt(po.total)} · expected ${po.expected_date||"—"}
          ${po.status!=="received"?`<button class="small" onclick="receivePo(${po.id})">Receive stock</button>`:""}
          <br><span class="muted small">${po.items.map(i=>`${i.qty} × ${esc(i.product_name)}`).join(", ")}</span></p>`).join("")
          || '<p class="muted">No purchase orders yet — run automations to draft reorders.</p>'}
      </div>
      <div class="card"><h3>Recent stock movements</h3>
        ${movements.slice(0,15).map(m=>`<p class="small">${m.created_at} · ${m.sku} · <b>${m.delta>0?"+":""}${m.delta}</b> · ${esc(m.reason)}</p>`).join("")}
      </div>
    </div>`;
}
async function adjustStock(id){
  const delta = prompt("Stock adjustment (+receive / −issue):");
  if (!delta) return;
  try { await post(`/api/products/${id}/adjust`, {delta:+delta, reason:"manual adjustment"}); loadInventory(); }
  catch(e){ alert(e.message); }
}
async function receivePo(id){ await post(`/api/purchase-orders/${id}/receive`); loadInventory(); }

function loadData(){
  $("#tab-data").innerHTML = `
    <div class="card"><h2>Replace the spreadsheets</h2>
      <p class="muted">Import customers, products or leads from CSV. Every row is validated;
      bad rows are reported, good rows are imported — one source of truth in SQLite.</p>
      <form id="import-form">
        <label>Type <select name="kind"><option>customers</option><option>products</option><option>leads</option></select></label>
        <textarea name="csv" rows="8" placeholder="name,email,phone,city,payment_terms_days&#10;Example Trading LLC,accounts@example.com,+971 4 555 0199,Dubai,30"></textarea>
        <p><button class="primary">Import CSV</button></p>
      </form>
      <pre id="import-result"></pre>
      <h3>Export</h3>
      <p>${["customers","products","leads"].map(k=>`<a href="/api/export/${k}.csv"><button class="small">⬇ ${k}.csv</button></a>`).join(" ")}</p>
    </div>`;
  $("#import-form").addEventListener("submit", async e => {
    e.preventDefault(); const fd = new FormData(e.target);
    const res = await fetch(`/api/import/${fd.get("kind")}`,
      {method:"POST", headers:{"Content-Type":"text/csv"}, body:fd.get("csv")});
    $("#import-result").textContent = JSON.stringify(await res.json(), null, 2);
  });
}

async function loadAutomation(){
  const [tasks, log] = await Promise.all([api("/api/tasks"), api("/api/automation-log")]);
  $("#tab-automation").innerHTML = `
    <div class="card"><h2>Automation rules</h2>
      <ul>
        <li>Invoice overdue ≥ 3 days → queue payment reminder + chase task</li>
        <li>Stock at/below reorder point → draft purchase order + review task</li>
        <li>Lead idle ≥ 5 days or follow-up overdue → follow-up task</li>
      </ul>
      <button class="primary" onclick="runAutomations()">▶ Run automations</button>
      <p id="auto-result-2" class="muted"></p></div>
    <div class="grid2">
      <div class="card"><h3>Tasks</h3>
        ${tasks.map(t=>`<p>${t.status==="open"
          ? `<button class="small" onclick="doneTask(${t.id})">✓ Done</button>`
          : "✅"} ${esc(t.title)} <span class="muted small">(${t.kind})</span></p>`).join("")
          || '<p class="muted">No tasks yet.</p>'}
      </div>
      <div class="card"><h3>Automation log</h3>
        ${log.map(l=>`<p class="small">${l.created_at} · ${esc(l.action)}</p>`).join("")
          || '<p class="muted">Nothing logged yet.</p>'}
      </div>
    </div>`;
}
async function doneTask(id){ await post(`/api/tasks/${id}/done`); loadAutomation(); }

// resume session if cookie still valid
api("/api/me").then(showApp).catch(() => showLogin());
