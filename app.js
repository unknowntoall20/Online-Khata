"use strict";
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const inr = n => "₹" + Number(n || 0).toLocaleString("en-IN", { maximumFractionDigits: 2 });
const isoToday = () => me?.today || new Date().toISOString().slice(0, 10);
const fmtDate = d => d ? new Date(d + "T00:00:00").toLocaleDateString("en-IN", { day: "numeric", month: "short" }) : "";
let token = localStorage.getItem("kh_token");
let me = null;

async function api(path, { method = "GET", body } = {}) {
  const res = await fetch("/api" + path, {
    method,
    headers: { "Content-Type": "application/json", ...(token ? { Authorization: "Bearer " + token } : {}) },
    body: body ? JSON.stringify(body) : undefined,
  });
  const data = await res.json().catch(() => ({}));
  if (res.status === 401 && !path.startsWith("/auth")) { logout(); throw new Error("Your session ended. Sign in again."); }
  if (!res.ok) {
    let msg = data.detail;
    if (Array.isArray(msg)) msg = msg.map(e => `${(e.loc || []).slice(1).join(" ")}: ${e.msg}`).join("; ");
    throw new Error(msg || "Something went wrong. Check the details and try again.");
  }
  return data;
}

let toastTimer;
function toast(msg, bad = false) {
  const t = $("#toast");
  t.textContent = msg; t.className = "show" + (bad ? " bad" : "");
  clearTimeout(toastTimer); toastTimer = setTimeout(() => (t.className = ""), 3500);
}
const guard = fn => async (...a) => { try { return await fn(...a); } catch (e) { toast(e.message, true); } };

/* ---------- modal ---------- */
function openModal(html) { const m = $("#modal"); m.innerHTML = html; if (!m.open) m.showModal(); return m; }
function closeModal() { const m = $("#modal"); if (m.open) m.close(); }
$("#modal").addEventListener("click", e => { if (e.target.id === "modal") closeModal(); });

/* ---------- auth ---------- */
async function showLogin() {
  $("#app").hidden = true; $("#login").hidden = false;
  const { setup_needed } = await api("/auth/status");
  $("#shopRow").hidden = !setup_needed;
  $("#loginBtn").textContent = setup_needed ? "Create owner account" : "Sign in";
  $("#loginHint").textContent = setup_needed ? "First time here. Create the owner account for your shop." : "Sign in to your shop.";
  $("#loginForm").dataset.setup = setup_needed ? "1" : "";
}
function logout() { token = null; localStorage.removeItem("kh_token"); location.hash = ""; showLogin(); }
$("#logout").onclick = logout;
$("#loginForm").addEventListener("submit", async e => {
  e.preventDefault();
  const f = new FormData(e.target), setup = e.target.dataset.setup === "1";
  $("#loginError").textContent = ""; $("#loginBtn").disabled = true;
  try {
    const r = await api(setup ? "/auth/register" : "/auth/login", { method: "POST", body: Object.fromEntries(f) });
    token = r.token; localStorage.setItem("kh_token", token); e.target.reset(); await start();
  } catch (err) { $("#loginError").textContent = err.message; }
  $("#loginBtn").disabled = false;
});

/* ---------- shared pieces ---------- */
const statusPill = (s, label) => `<span class="pill ${esc(s)}">${esc(label || s)}</span>`;
const DELIV = { pending: "Not started", out: "Out for delivery", delivered: "Delivered", failed: "Not delivered" };
const itemsText = items => items.map(i => `${+i.qty}${i.unit ? " " + i.unit : ""} ${i.name}`).join(", ");

function itemRow(i = {}) {
  return `<tr>
    <td class="n"><input aria-label="Item" value="${esc(i.name || "")}" placeholder="Item"></td>
    <td class="q"><input aria-label="Quantity" type="number" min="0" step="any" value="${i.qty ?? 1}"></td>
    <td class="u"><input aria-label="Unit" value="${esc(i.unit || "")}" placeholder="kg"></td>
    <td class="p"><input aria-label="Price per unit" type="number" min="0" step="any" value="${i.price ?? 0}" ${i.price ? "" : 'style="border-color:var(--turmeric)"'}></td>
    <td class="x"><button class="ghost" data-act="rmItem" aria-label="Remove item">✕</button></td></tr>`;
}
const itemsEditor = items => `<table class="items"><thead><tr><th>Item</th><th>Qty</th><th>Unit</th><th>Price ₹</th><th></th></tr></thead><tbody>${items.map(itemRow).join("")}</tbody></table>
  <button class="ghost" data-act="addItem" style="margin-top:.3rem">Add item</button>`;
function readItems(root) {
  return $$("tbody tr", root).map(tr => {
    const [n, q, u, p] = $$("input", tr);
    return { name: n.value.trim(), qty: parseFloat(q.value) || 0, unit: u.value.trim(), price: parseFloat(p.value) || 0 };
  }).filter(i => i.name && i.qty > 0);
}
const totalOf = items => items.reduce((s, i) => s + i.qty * i.price, 0);

/* ---------- views ---------- */
const views = {};

views.today = async () => {
  const d = await api("/dashboard/today");
  const s = d.stats;
  $("#view").innerHTML = `
  <div class="head"><div><h1>${new Date(d.date + "T00:00:00").toLocaleDateString("en-IN", { weekday: "long", day: "numeric", month: "long" })}</h1>
    <span class="muted">Namaste, ${esc(me.shop_name)}</span></div>
    <button data-act="newOrder" class="primary">New order</button></div>
  <div class="strip">
    <div><b>${s.requests}</b><span>Requests to review</span></div>
    <div><b>${s.deliveries_done} of ${s.deliveries_total}</b><span>Deliveries done today</span></div>
    <div><b>${inr(s.collected_today)}</b><span>Collected today</span></div>
    <div class="owed"><b>${inr(s.outstanding_total)}</b><span>Total outstanding</span></div>
  </div>
  <section class="sec"><h2>Requests <span class="count">${d.requests.length}</span></h2>
    ${d.requests.length ? d.requests.map(o => `
    <article class="req" data-id="${o.id}">
      <b>${esc(o.customer_name)}</b> <span class="muted">· for ${fmtDate(o.delivery_date)}</span>
      ${o.source_text ? `<p class="said">“${esc(o.source_text)}”</p>` : ""}
      ${itemsEditor(o.items)}
      <div class="foot"><span>Total <span class="amt" data-total>${inr(o.total)}</span></span>
        <span class="acts"><button class="ghost" data-act="reject" data-id="${o.id}">Decline</button>
        <button class="good" data-act="approve" data-id="${o.id}">Approve order</button></span></div>
    </article>`).join("") : `<div class="empty">No requests waiting. New customer messages you add will appear here.</div>`}
  </section>
  <section class="sec"><h2>Deliveries <span class="count">${d.deliveries.length}</span></h2>
    ${d.deliveries.length ? d.deliveries.map(o => `
    <div class="row"><div class="who"><b>${esc(o.customer_name)}</b>
      <span class="muted">${esc(o.address || "No address saved")}</span><br><span>${esc(itemsText(o.items))}</span></div>
      <div>${statusPill(o.delivery_status, DELIV[o.delivery_status])}<br><span class="amt">${inr(o.total)}</span></div>
      <div class="acts">
        ${o.delivery_status !== "out" && o.delivery_status !== "delivered" ? `<button data-act="deliv" data-id="${o.id}" data-s="out">Out for delivery</button>` : ""}
        ${o.delivery_status !== "delivered" ? `<button class="good" data-act="deliv" data-id="${o.id}" data-s="delivered">Delivered</button><button class="ghost" data-act="deliv" data-id="${o.id}" data-s="failed">Not delivered</button>` : ""}
        ${o.customer_balance > 0 ? `<button data-act="pay" data-c="${o.customer_id}" data-amt="${o.customer_balance}">Collect ${inr(o.customer_balance)}</button>` : ""}
      </div></div>`).join("") : `<div class="empty">No deliveries scheduled for today.</div>`}
  </section>
  <section class="sec"><h2>To collect <span class="count">${d.collections.length}</span></h2>
    ${d.collections.length ? d.collections.map(c => `
    <div class="row"><div class="who"><b>${esc(c.name)}</b>
      <span class="muted">${c.delivering_today ? "Delivery today · " : ""}${c.last_payment ? "Last paid " + fmtDate(c.last_payment) : "No payment yet"}</span></div>
      <span class="amt owe">${inr(c.balance)}</span>
      <div class="acts"><button data-act="pay" data-c="${c.customer_id}" data-amt="${c.balance}">Record payment</button>
      <button data-act="remind" data-c="${c.customer_id}">Draft reminder</button></div></div>`).join("") : `<div class="empty">Nobody owes you anything right now.</div>`}
  </section>
  <button class="link muted" onclick="logout()">Sign out</button>`;
};

views.new = async () => {
  const customers = await api("/customers");
  $("#view").innerHTML = `
  <div class="head"><h1>New order</h1></div>
  <div class="grid2"><label>Customer<select id="nCust">${customers.map(c => `<option value="${c.id}">${esc(c.name)}</option>`).join("")}</select></label>
  <label>Delivery date<input id="nDate" type="date" value="${isoToday()}"></label></div>
  <label>What the customer asked for
    <textarea id="nText" rows="3" placeholder="e.g. same as last week, but no sugar and add 2 kg onions"></textarea></label>
  <button class="primary" data-act="interpret">Read the order</button>
  <div id="nPreview" style="margin-top:1.2rem"></div>`;
  if (!customers.length) $("#view").insertAdjacentHTML("beforeend", `<p class="empty">Add a customer first in the Customers tab.</p>`);
};

views.orders = async () => {
  const orders = await api("/orders");
  $("#view").innerHTML = `<div class="head"><h1>Orders</h1></div>
  <div class="tools"><input id="oQ" placeholder="Search customer" aria-label="Search customer">
  <select id="oS" aria-label="Filter by status"><option value="">All statuses</option><option>request</option><option>confirmed</option><option>delivered</option><option>cancelled</option></select></div>
  <div id="oList"></div>`;
  const draw = () => {
    const q = $("#oQ").value.toLowerCase(), s = $("#oS").value;
    const rows = orders.filter(o => (!s || o.status === s) && o.customer_name.toLowerCase().includes(q));
    $("#oList").innerHTML = rows.length ? rows.map(o => `<div class="row"><div class="who"><b>${esc(o.customer_name)}</b>
      <span class="muted">${fmtDate(o.delivery_date)} · ${esc(itemsText(o.items))}</span></div>
      ${statusPill(o.status)} <span class="amt">${inr(o.total)}</span>
      ${o.status !== "cancelled" ? `<button class="ghost" data-act="cancelOrder" data-id="${o.id}">Cancel</button>` : ""}</div>`).join("")
      : `<div class="empty">No orders match.</div>`;
  };
  $("#oQ").oninput = draw; $("#oS").onchange = draw; draw();
};

views.customers = async () => {
  const cs = await api("/customers");
  $("#view").innerHTML = `<div class="head"><h1>Customers</h1><button class="primary" data-act="addCustomer">Add customer</button></div>
  <div class="tools"><input id="cQ" placeholder="Search by name or phone" aria-label="Search customers"></div><div id="cList"></div>`;
  const draw = () => {
    const q = $("#cQ").value.toLowerCase();
    const rows = cs.filter(c => (c.name + c.phone).toLowerCase().includes(q));
    $("#cList").innerHTML = rows.length ? rows.map(c => `<div class="row"><div class="who"><b>${esc(c.name)}</b>
      <span class="muted">${esc(c.phone)} ${c.address ? "· " + esc(c.address) : ""}</span></div>
      <span class="amt ${c.balance > 0 ? "owe" : ""}">${c.balance > 0 ? inr(c.balance) + " due" : "Settled"}</span>
      <button data-act="openCustomer" data-c="${c.id}">Open khata</button></div>`).join("")
      : `<div class="empty">No customers yet. Add your first one to start a khata.</div>`;
  };
  $("#cQ").oninput = draw; draw();
};

views.payments = async () => {
  const ps = await api("/payments");
  $("#view").innerHTML = `<div class="head"><h1>Payments</h1><button class="primary" data-act="pay">Record payment</button></div>
  ${ps.length ? ps.map(p => `<div class="row"><div class="who"><b>${esc(p.customer_name)}</b>
    <span class="muted">${fmtDate(p.paid_at)} · ${esc(p.method.toUpperCase())}${p.note ? " · " + esc(p.note) : ""}</span></div>
    <span class="amt" style="color:var(--leaf)">${inr(p.amount)}</span>
    <button class="ghost" data-act="delPay" data-id="${p.id}">Delete</button></div>`).join("") : `<div class="empty">No payments recorded yet.</div>`}`;
};

/* ---------- modals ---------- */
async function paymentModal(customerId, amount) {
  const cs = await api("/customers");
  openModal(`<div class="top"><h2>Record payment</h2><button class="ghost" data-act="close" aria-label="Close">✕</button></div>
  <label>Customer<select id="pC">${cs.map(c => `<option value="${c.id}" ${c.id == customerId ? "selected" : ""}>${esc(c.name)}${c.balance > 0 ? " (owes " + inr(c.balance) + ")" : ""}</option>`).join("")}</select></label>
  <div class="grid2"><label>Amount ₹<input id="pA" type="number" min="1" step="any" value="${amount || ""}"></label>
  <label>Paid by<select id="pM"><option value="cash">Cash</option><option value="upi">UPI</option><option value="card">Card</option><option value="bank">Bank transfer</option><option value="other">Other</option></select></label></div>
  <label>Note (optional)<input id="pN"></label>
  <button class="good" data-act="savePay">Save payment</button>`);
}

async function customerModal(id) {
  const [c, ledger] = await Promise.all([api("/customers/" + id), api(`/customers/${id}/ledger`)]);
  const mem = c.memory.local;
  openModal(`<div class="top"><div><h2>${esc(c.name)}</h2><span class="muted">${esc(c.phone)} ${c.address ? "· " + esc(c.address) : ""}</span></div>
    <button class="ghost" data-act="close" aria-label="Close">✕</button></div>
  <p>Balance due: <span class="amt ${c.balance > 0 ? "owe" : ""}">${inr(c.balance)}</span>
   <span class="muted">· billed ${inr(c.billed)} · paid ${inr(c.paid)}</span></p>
  <div class="acts" style="display:flex;gap:.4rem;flex-wrap:wrap;margin-bottom:.8rem">
    <button data-act="pay" data-c="${c.id}" data-amt="${Math.max(c.balance, 0)}">Record payment</button>
    ${c.balance > 0 ? `<button data-act="remind" data-c="${c.id}">Draft reminder</button>` : ""}
    <button class="ghost" data-act="delCustomer" data-c="${c.id}">Delete customer</button></div>
  <h3>Khata</h3>
  <div class="khata-wrap khata"><table><thead><tr><th>Date</th><th>Details</th><th class="num">Billed</th><th class="num">Paid</th><th class="num">Balance</th></tr></thead><tbody>
  ${ledger.length ? ledger.map(e => `<tr><td>${fmtDate(e.date)}</td><td>${esc(e.desc)}</td>
    <td class="num dr">${e.debit ? inr(e.debit) : ""}</td><td class="num cr">${e.credit ? inr(e.credit) : ""}</td><td class="num">${inr(e.balance)}</td></tr>`).join("")
    : `<tr><td colspan="5" class="muted">No entries yet.</td></tr>`}</tbody></table></div>
  <h3 style="margin-top:1rem">What we remember <span class="muted" style="font-size:.8rem;font-family:var(--font)">(${esc(c.memory.backend)})</span></h3>
  <ul>${mem.length ? mem.map(m => `<li>${esc(m.text)}</li>`).join("") : `<li class="muted">Nothing saved yet.</li>`}</ul>
  <div style="display:flex;gap:.4rem"><input id="memText" placeholder="Add a note, e.g. prefers evening delivery"><button data-act="addMemory" data-c="${c.id}" style="width:auto">Save note</button></div>`);
}

/* ---------- actions ---------- */
const actions = {
  close: closeModal,
  addItem(_, b) { $("tbody", b.closest("article, #nPreview")).insertAdjacentHTML("beforeend", itemRow({ qty: 1 })); },
  rmItem(_, b) { b.closest("tr").remove(); refreshTotal(b); },
  newOrder() { location.hash = "#new"; },
  approve: guard(async (d, b) => {
    const art = b.closest("article"), items = readItems(art);
    if (!items.length) return toast("Add at least one item first.", true);
    if (items.some(i => !i.price) && !confirm("Some items have no price. Approve anyway?")) return;
    await api("/orders/" + d.id, { method: "PATCH", body: { items, status: "confirmed" } });
    toast("Order approved"); route();
  }),
  reject: guard(async d => { if (!confirm("Decline this request?")) return; await api("/orders/" + d.id, { method: "PATCH", body: { status: "cancelled" } }); toast("Request declined"); route(); }),
  cancelOrder: guard(async d => { if (!confirm("Cancel this order? It will no longer count toward the balance.")) return; await api("/orders/" + d.id, { method: "PATCH", body: { status: "cancelled" } }); toast("Order cancelled"); route(); }),
  deliv: guard(async d => { await api(`/orders/${d.id}/delivery`, { method: "PATCH", body: { delivery_status: d.s } }); toast(DELIV[d.s]); route(); }),
  pay: guard(async d => paymentModal(d.c, d.amt)),
  savePay: guard(async () => {
    const r = await api("/payments", { method: "POST", body: { customer_id: +$("#pC").value, amount: parseFloat($("#pA").value), method: $("#pM").value, note: $("#pN").value } });
    closeModal(); toast(`Payment saved. Balance now ${inr(r.balance)}`); route();
  }),
  delPay: guard(async d => { if (!confirm("Delete this payment? The balance will go up.")) return; await api("/payments/" + d.id, { method: "DELETE" }); route(); }),
  openCustomer: guard(async d => customerModal(d.c)),
  addMemory: guard(async d => { const t = $("#memText").value.trim(); if (!t) return; await api(`/customers/${d.c}/memory`, { method: "POST", body: { text: t } }); customerModal(d.c); }),
  delCustomer: guard(async d => { if (!confirm("Delete this customer and all their orders and payments? This cannot be undone.")) return; await api("/customers/" + d.c, { method: "DELETE" }); closeModal(); route(); }),
  addCustomer() {
    openModal(`<div class="top"><h2>Add customer</h2><button class="ghost" data-act="close" aria-label="Close">✕</button></div>
    <label>Name<input id="cuN"></label><label>Phone (10 digits)<input id="cuP" inputmode="tel"></label>
    <label>Address<input id="cuA"></label><label>Notes<textarea id="cuT" rows="2" placeholder="Preferences, delivery timing"></textarea></label>
    <button class="primary" data-act="saveCustomer">Save customer</button>`);
  },
  saveCustomer: guard(async () => {
    await api("/customers", { method: "POST", body: { name: $("#cuN").value, phone: $("#cuP").value, address: $("#cuA").value, notes: $("#cuT").value } });
    closeModal(); toast("Customer added"); route();
  }),
  remind: guard(async d => {
    const r = await api(`/customers/${d.c}/reminder`);
    openModal(`<div class="top"><h2>Payment reminder</h2><button class="ghost" data-act="close" aria-label="Close">✕</button></div>
    <p class="muted">Draft for ${inr(r.balance)} due. Edit it, then send.</p>
    <textarea class="draft" id="remText">${esc(r.text)}</textarea>
    <div style="display:flex;gap:.5rem;margin-top:.6rem;flex-wrap:wrap"><button data-act="copyRem">Copy message</button>
    ${r.whatsapp_url ? `<a href="${esc(r.whatsapp_url)}" target="_blank" rel="noopener"><button class="good">Open in WhatsApp</button></a>` : `<span class="muted">Add a phone number to send on WhatsApp.</span>`}</div>`);
  }),
  copyRem: async () => { await navigator.clipboard.writeText($("#remText").value); toast("Message copied"); },
  interpret: guard(async (_, b) => {
    const text = $("#nText").value.trim();
    if (!text) return toast("Type or paste what the customer asked for.", true);
    b.disabled = true;
    try {
      const r = await api("/orders/interpret", { method: "POST", body: { customer_id: +$("#nCust").value, text } });
      $("#nPreview").innerHTML = `<h2>Check the order</h2>
      ${r.notes.length ? `<div class="notes">${r.used_llm ? "Read with AI. " : ""}Confidence: ${esc(r.confidence)}<ul>${r.notes.map(n => `<li>${esc(n)}</li>`).join("")}</ul></div>` : ""}
      ${itemsEditor(r.items)}
      <div class="foot"><span>Total <span class="amt" data-total>${inr(r.total)}</span></span>
      <span class="acts"><button data-act="saveNew" data-s="request">Save as request</button><button class="good" data-act="saveNew" data-s="confirmed">Confirm order</button></span></div>`;
    } finally { b.disabled = false; }
  }),
  saveNew: guard(async d => {
    const items = readItems($("#nPreview"));
    if (!items.length) return toast("Add at least one item.", true);
    await api("/orders", { method: "POST", body: { customer_id: +$("#nCust").value, items, status: d.s, delivery_date: $("#nDate").value, source_text: $("#nText").value } });
    toast(d.s === "confirmed" ? "Order confirmed" : "Saved as request"); location.hash = "#today";
  }),
};
function refreshTotal(el) {
  const root = el.closest("article, #nPreview"); if (!root) return;
  const t = $("[data-total]", root); if (t) t.textContent = inr(totalOf(readItems(root)));
}
document.addEventListener("click", e => { const b = e.target.closest("[data-act]"); if (b && actions[b.dataset.act]) actions[b.dataset.act](b.dataset, b); });
document.addEventListener("input", e => { if (e.target.closest(".items")) refreshTotal(e.target); });

/* ---------- router ---------- */
async function route() {
  const v = (location.hash.slice(1) || "today");
  const name = views[v] ? v : "today";
  $$("#nav a").forEach(a => a.classList.toggle("on", a.dataset.v === name));
  try { await views[name](); } catch (e) { $("#view").innerHTML = `<p class="error">${esc(e.message)}</p>`; }
}
window.addEventListener("hashchange", () => { route(); window.scrollTo(0, 0); });

async function start() {
  if (!token) return showLogin();
  try { me = await api("/me"); } catch { return showLogin(); }
  $("#login").hidden = true; $("#app").hidden = false;
  $("#shopName").textContent = me.shop_name;
  route();
}
start();
