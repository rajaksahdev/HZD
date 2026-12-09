// HazardLens operator console (Stage 22). Plain DOM, no innerHTML with data.
"use strict";

const HEADERS = { "Content-Type": "application/json", "x-hazardlens-console": "1" };
const REFRESH_MS = 20000;
const IST = "Asia/Kolkata";

let state = null; // last /api/overview
let selected = new Set(); // message ids picked for approval
let timer = null;

// --- helpers -------------------------------------------------------------------------------

function h(tag, attrs, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") el.className = v;
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children.flat()) {
    if (c === null || c === undefined || c === false) continue;
    el.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return el;
}

const $ = (id) => document.getElementById(id);

function when(iso, withDate = true) {
  if (!iso) return "–";
  const opts = { timeZone: IST, hour: "2-digit", minute: "2-digit", hour12: false };
  if (withDate) Object.assign(opts, { day: "numeric", month: "short" });
  return new Date(iso).toLocaleString("en-IN", opts);
}

function people(n) {
  if (n === null || n === undefined) return "–";
  if (n >= 100000) return `${(n / 100000).toFixed(1)} lakh`;
  return n.toLocaleString("en-IN");
}

function pct(x) {
  return x === null || x === undefined ? "–" : `${Math.round(x * 100)}%`;
}

function sev(level) {
  return h("span", { class: `sev ${level}` }, level);
}

async function call(method, url, body) {
  const res = await fetch(url, {
    method,
    headers: HEADERS,
    credentials: "same-origin",
    body: body ? JSON.stringify(body) : undefined,
  });
  let data = null;
  try {
    data = await res.json();
  } catch {
    data = {};
  }
  if (res.status === 401 && url !== "/api/login") {
    showLogin();
    throw new Error(data.detail || "log in first");
  }
  if (!res.ok) {
    const detail = Array.isArray(data.detail)
      ? data.detail.map((d) => d.msg).join("; ")
      : data.detail;
    throw new Error(detail || `HTTP ${res.status}`);
  }
  return data;
}

function flash(text, bad = false) {
  const el = $("flash");
  el.textContent = text;
  el.classList.toggle("bad", bad);
  el.hidden = false;
  clearTimeout(flash.t);
  flash.t = setTimeout(() => (el.hidden = true), 12000);
}

// --- login ---------------------------------------------------------------------------------

function showLogin() {
  clearInterval(timer);
  $("app").hidden = true;
  $("login").hidden = false;
  $("login-form").elements.name.focus();
}

$("login-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const f = e.target.elements;
  $("login-error").textContent = "";
  try {
    await call("POST", "/api/login", {
      name: f.name.value.trim(),
      password: f.password.value,
      code: f.code.value.replace(/\s/g, ""),
    });
    f.password.value = "";
    f.code.value = "";
    start();
  } catch (err) {
    $("login-error").textContent = err.message;
  }
});

$("logout").addEventListener("click", async () => {
  await call("POST", "/api/logout").catch(() => {});
  showLogin();
});

// --- overview ------------------------------------------------------------------------------

async function refresh() {
  try {
    state = await call("GET", "/api/overview");
  } catch (err) {
    if ($("app").hidden) return;
    flash(`Could not refresh: ${err.message}`, true);
    return;
  }
  const ids = new Set(state.waiting.map((w) => w.id));
  selected = new Set([...selected].filter((id) => ids.has(id)));
  render();
}

function start() {
  $("login").hidden = true;
  $("app").hidden = false;
  refresh();
  clearInterval(timer);
  timer = setInterval(refresh, REFRESH_MS);
}

function render() {
  renderTop();
  renderStats();
  renderWaiting();
  renderActive();
  renderHelp();
  renderFalseAlarms();
  renderLog();
}

function isFresh() {
  return state && new Date(state.fresh_until) > new Date();
}

function renderTop() {
  const c = state.clock;
  const badges = [];
  if (!c.live) badges.push(h("span", { class: "badge test" }, "TEST: alerts are marked TEST"));
  if (c.simulated) badges.push(h("span", { class: "badge sim" }, "Hindcast drill"));
  badges.push(h("span", { class: "badge clock" }, `Acting as at ${when(c.acting)} IST`));
  $("badges").replaceChildren(...badges);
  $("operator").textContent = state.operator;
  updateFresh();
}

function updateFresh() {
  const el = $("fresh");
  if (!state) return;
  const left = Math.round((new Date(state.fresh_until) - new Date()) / 1000);
  if (left > 0) {
    el.textContent = `Can send without a code for ${Math.floor(left / 60)}:${String(left % 60).padStart(2, "0")}`;
    el.classList.add("ok");
  } else {
    el.textContent = "Sending needs a fresh code";
    el.classList.remove("ok");
  }
}
setInterval(updateFresh, 1000);

function stat(label, value, sub, alarm = false) {
  return h(
    "div",
    { class: `stat${alarm ? " alarm" : ""}` },
    h("div", { class: "label" }, label),
    h("div", { class: "value" }, value),
    sub ? h("div", { class: "sub" }, sub) : null,
  );
}

function renderStats() {
  const w = state.waiting;
  const redWaiting = w.filter((x) => x.severity === "red").length;
  const a = state.active;
  let subs = 0;
  let reached = 0;
  for (const x of a) {
    if (!x.reach) continue;
    subs += x.reach.subscribers;
    reached += x.reach.reached;
  }
  const fa = state.false_alarms;
  const outcomes = fa.by_outcome;
  const falseOnes = outcomes["false alarm (operator)"] || 0;
  $("stats").replaceChildren(
    stat("Waiting for approval", w.length, redWaiting ? `${redWaiting} red` : "nothing red", redWaiting > 0),
    stat("Active alerts", a.length, `${a.filter((x) => x.severity === "red").length} red`),
    stat("Delivery reach", subs ? `${reached} / ${subs}` : "–", subs ? `${pct(reached / subs)} of subscribers` : "no subscribers for active alerts"),
    stat(
      `Ended alerts, last ${fa.days} days`,
      fa.ended,
      `${outcomes.confirmed || 0} confirmed · ${falseOnes} false alarms`,
    ),
    stat("Wards over false-alarm target", `${fa.over_target} / ${fa.wards.length}`, "their new flood alerts wait here", fa.over_target > 0),
  );
}

// --- waiting -------------------------------------------------------------------------------

function renderWaiting() {
  const rows = state.waiting;
  $("waiting-count").textContent = rows.length ? `(${rows.length})` : "";
  $("approve-btn").disabled = selected.size === 0;
  $("reject-btn").disabled = selected.size === 0;
  $("select-all").disabled = rows.length === 0;
  if (!rows.length) {
    $("waiting").replaceChildren(h("p", { class: "empty" }, "Nothing is waiting for an operator."));
    return;
  }
  const body = rows.map((r) => {
    const box = h("input", {
      type: "checkbox",
      "aria-label": `Select ${r.message_type} for ward ${r.ward_id}`,
      checked: selected.has(r.id),
      onchange: (e) => {
        if (e.target.checked) selected.add(r.id);
        else selected.delete(r.id);
        renderWaiting();
      },
    });
    const change = r.current_severity
      ? h("span", { class: "nowrap" }, sev(r.current_severity), " → ", sev(r.severity))
      : sev(r.severity);
    return h(
      "tr",
      { class: selected.has(r.id) ? "selected" : null },
      h("td", {}, box),
      h("td", {}, change),
      h("td", {}, h("b", {}, r.ward_id)),
      h("td", {}, r.hazard),
      h("td", {}, r.message_type, r.is_test ? h("div", { class: "muted small" }, "TEST") : null),
      h("td", {}, r.trust),
      h("td", {}, h("ul", { class: "reasons" }, r.reasons.map((x) => h("li", {}, x)))),
      h("td", { class: "nowrap" }, when(r.onset), " – ", when(r.expires_at)),
      h("td", { class: "num" }, people(r.population)),
      h("td", { class: "muted small" }, `#${r.id}`, h("br"), when(r.created_at)),
    );
  });
  $("waiting").replaceChildren(
    h(
      "table",
      {},
      h(
        "thead",
        {},
        h(
          "tr",
          {},
          ["", "Level", "Ward", "Hazard", "Message", "Trust", "Why it waits", "Window (IST)", "People", "Draft"].map(
            (t, i) => h("th", { class: i === 8 ? "num" : null }, t),
          ),
        ),
      ),
      h("tbody", {}, body),
    ),
  );
}

$("select-all").addEventListener("click", () => {
  const all = state.waiting.map((w) => w.id);
  selected = selected.size === all.length ? new Set() : new Set(all);
  renderWaiting();
});

$("approve-btn").addEventListener("click", () => {
  const picked = state.waiting.filter((w) => selected.has(w.id));
  const red = picked.filter((w) => w.severity === "red").length;
  confirmAction({
    title: `Approve and send ${picked.length} message${picked.length > 1 ? "s" : ""}?`,
    body: [
      h("p", {}, `Wards: ${picked.map((w) => w.ward_id).join(", ")}.`, red ? ` ${red} red.` : ""),
      h("p", { class: "muted small" }, "Each is signed and goes to the CAP feed and every subscriber of its ward."),
    ],
    go: "Approve and send",
    needsCode: !isFresh(),
    run: async (_, code) => {
      const out = await call("POST", "/api/approve", { message_ids: [...selected], code });
      const ok = out.results.filter((r) => r.ok);
      const bad = out.results.filter((r) => !r.ok);
      selected = new Set();
      flash(
        `Sent ${ok.length}${bad.length ? `; refused ${bad.length}: ${bad.map((b) => b.error).join("; ")}` : ""}. ${deliverySummary(out.delivery)}`,
        bad.length > 0,
      );
    },
  });
});

$("reject-btn").addEventListener("click", () => {
  const picked = state.waiting.filter((w) => selected.has(w.id));
  confirmAction({
    title: `Reject ${picked.length} draft${picked.length > 1 ? "s" : ""}?`,
    body: [h("p", {}, `Wards: ${picked.map((w) => w.ward_id).join(", ")}. Nothing is sent; the next run decides again.`)],
    go: "Reject",
    reason: true,
    run: async (reason) => {
      const out = await call("POST", "/api/reject", { message_ids: [...selected], reason });
      selected = new Set();
      const bad = out.results.filter((r) => !r.ok);
      flash(`Rejected ${out.results.length - bad.length}.${bad.length ? ` Refused ${bad.length}.` : ""}`, bad.length > 0);
    },
  });
});

function deliverySummary(delivery) {
  const parts = [];
  for (const [alertId, d] of Object.entries(delivery || {})) {
    if (d.error) parts.push(`${alertId}: ${d.error}`);
    else if (d.note) parts.push(d.note);
    else {
      const sent = Object.entries(d)
        .filter(([k]) => k.endsWith(" sent"))
        .map(([k, n]) => `${k.split(" ")[0]} ${n}`);
      parts.push(`${alertId}: ${sent.length ? sent.join(", ") : "nothing delivered"}`);
    }
  }
  return parts.length ? `Delivery: ${parts.join(" · ")}` : "";
}

// --- active --------------------------------------------------------------------------------

function reachCell(r) {
  if (!r) return h("span", { class: "muted" }, "–");
  const chips = Object.entries(r.channels).map(([ch, c]) => {
    const cls = c.failed ? "chip bad" : c.reached ? "chip ok" : "chip";
    return h("span", { class: cls }, `${ch} ${c.reached}/${c.subscribers}${c.failed ? `, ${c.failed} failed` : ""}`);
  });
  chips.push(h("span", { class: r.cap_feed ? "chip ok" : "chip" }, r.cap_feed ? "CAP feed ✓" : "CAP feed –"));
  const bar = h("div", { class: "bar" }, h("span"));
  bar.firstChild.style.width = `${Math.round((r.share || 0) * 100)}%`;
  return h(
    "div",
    { class: "reach" },
    h("div", {}, h("b", {}, `${r.reached} of ${r.subscribers}`), " subscribers"),
    bar,
    h("div", { class: "chips" }, chips),
    h("div", { class: "muted small" }, `Ward population ${people(r.population)}`),
  );
}

// Stage 40: check-ins after an alert.
function checkinCell(c) {
  if (!c) return h("span", { class: "muted" }, "–");
  return h(
    "div",
    { class: "reach" },
    h("div", {}, h("b", {}, `${c.confirmed} of ${c.phones}`), " phones confirmed"),
    h(
      "div",
      { class: "chips" },
      h("span", { class: c.safe ? "chip ok" : "chip" }, `safe ${c.safe}`),
      h("span", { class: c.help ? "chip bad" : "chip" }, `need help ${c.help}`),
      h("span", { class: "chip" }, `no answer ${c.no_answer}`),
      c.sms_fallbacks ? h("span", { class: "chip" }, `SMS fallback ${c.sms_fallbacks}`) : null,
    ),
  );
}

function revealNumber(r) {
  confirmAction({
    title: `Reveal the number for call #${r.id}?`,
    body: [h("p", {}, "Use it only to call this person back. The reveal is logged with your name.")],
    go: "Reveal",
    needsCode: true,
    run: async (_reason, code) => {
      const out = await call("POST", "/api/reveal", { status_id: r.id, code });
      flash(`Call #${r.id}: ${out.number}`);
    },
  });
}

function helpTable(rows) {
  if (!rows.length) return h("p", { class: "empty" }, "No calls for help.");
  return h(
    "table",
    {},
    h("thead", {}, h("tr", {}, ["When (IST)", "Ward", "From", "Where", "Alert", ""].map((t) => h("th", {}, t)))),
    h(
      "tbody",
      {},
      rows.map((r) =>
        h(
          "tr",
          {},
          h("td", { class: "nowrap" }, when(r.received_at)),
          h("td", {}, r.ward_id ? h("b", {}, r.ward_id) : h("span", { class: "muted" }, "not linked")),
          h("td", {}, `${r.source} · ${r.hint || "–"}`, r.is_test ? h("div", { class: "muted small" }, "TEST") : null),
          h("td", { class: "small" }, r.cell ? `cell ${r.cell}` : "–"),
          h("td", { class: "small" }, r.alert_id || "–"),
          h("td", {}, r.has_number ? h("button", { class: "ghost", onclick: () => revealNumber(r) }, "Reveal number") : h("span", { class: "muted small" }, "no number")),
        ),
      ),
    ),
  );
}

function renderHelp() {
  const rows = state.help || [];
  $("help-count").textContent = rows.length ? `(${rows.length})` : "";
  $("help").replaceChildren(helpTable(rows));
}

function renderActive() {
  const rows = state.active;
  $("active-count").textContent = rows.length ? `(${rows.length})` : "";
  if (!rows.length) {
    $("active").replaceChildren(h("p", { class: "empty" }, "No alert is in force."));
    return;
  }
  const body = rows.map((r) =>
    h(
      "tr",
      { class: "clickable", onclick: () => showDetail(r.alert_id) },
      h("td", {}, sev(r.severity)),
      h("td", {}, h("b", {}, r.ward_id), h("div", { class: "muted small" }, r.hazard)),
      h("td", {}, h("code", {}, r.alert_id), h("div", { class: "muted small" }, `#${r.sequence} ${r.message_type}${r.is_test ? " · TEST" : ""}`)),
      h("td", { class: "nowrap" }, when(r.issued_at), h("div", { class: "muted small" }, r.approved_by ? `by ${r.approved_by}` : "sent by the rules")),
      h("td", { class: "nowrap" }, when(r.expires_at)),
      h("td", {}, reachCell(r.reach)),
      h("td", {}, checkinCell(r.checkins)),
      h(
        "td",
        {},
        h(
          "button",
          {
            class: "danger",
            onclick: (e) => {
              e.stopPropagation();
              cancelAlert(r);
            },
          },
          "Cancel",
        ),
      ),
    ),
  );
  $("active").replaceChildren(
    h(
      "table",
      {},
      h("thead", {}, h("tr", {}, ["Level", "Ward", "Alert", "Sent (IST)", "Expires", "Reach", "Check-ins", ""].map((t) => h("th", {}, t)))),
      h("tbody", {}, body),
    ),
  );
}

function cancelAlert(r) {
  confirmAction({
    title: `Cancel ${r.alert_id}?`,
    body: [
      h("p", {}, "A signed cancel goes to the CAP feed and to everyone who got the alert. It cannot be undone; a later run can start a new alert."),
    ],
    go: "Send cancel",
    reason: true,
    needsCode: !isFresh(),
    run: async (reason, code) => {
      const out = await call("POST", "/api/cancel", { alert_id: r.alert_id, reason, code });
      flash(`Cancel sent: ${out.alert_id} #${out.sequence}. ${deliverySummary(out.delivery)}`);
    },
  });
}

async function showDetail(alertId) {
  let d;
  try {
    d = await call("GET", `/api/alerts/${encodeURIComponent(alertId)}`);
  } catch (err) {
    flash(err.message, true);
    return;
  }
  $("detail-title").textContent = alertId;
  const msgs = h(
    "table",
    {},
    h("thead", {}, h("tr", {}, ["#", "Message", "Level", "Trust", "Sent", "Expires", "Key"].map((t) => h("th", {}, t)))),
    h(
      "tbody",
      {},
      d.messages.map((m) =>
        h(
          "tr",
          {},
          h("td", {}, m.sequence),
          h("td", {}, m.message_type),
          h("td", {}, sev(m.severity)),
          h("td", {}, m.trust),
          h("td", { class: "nowrap" }, when(m.issued_at)),
          h("td", { class: "nowrap" }, when(m.expires_at)),
          h("td", { class: "muted small" }, m.key_id),
        ),
      ),
    ),
  );
  const dels = d.deliveries.length
    ? h(
        "table",
        {},
        h("thead", {}, h("tr", {}, ["#", "Channel", "Subscriber", "Lang", "Status", "Reason", "Sent"].map((t) => h("th", {}, t)))),
        h(
          "tbody",
          {},
          d.deliveries.map((x) =>
            h(
              "tr",
              {},
              h("td", {}, x.sequence),
              h("td", {}, x.channel),
              h("td", { class: "muted small" }, x.subscriber_id || "feed"),
              h("td", {}, x.language),
              h("td", {}, x.status),
              h("td", { class: "small" }, x.reason || ""),
              h("td", { class: "nowrap" }, when(x.sent_at)),
            ),
          ),
        ),
      )
    : h("p", { class: "empty" }, "No deliveries logged yet.");
  $("detail-body").replaceChildren(
    h("h4", {}, "Reach"),
    reachCell(d.reach),
    h("h4", {}, "Check-ins"),
    checkinCell(d.checkins),
    h("h4", {}, "Calls for help"),
    h("div", { class: "table-wrap" }, helpTable(d.help || [])),
    h("h4", {}, "Signed messages"),
    h("div", { class: "table-wrap" }, msgs),
    h("h4", {}, "Delivery log"),
    h("div", { class: "table-wrap" }, dels),
  );
  $("detail").showModal();
}

// --- false alarms --------------------------------------------------------------------------

const OUTCOME_HELP = {
  confirmed: "a validated report saw flooding",
  "false alarm (operator)": "cancelled by an operator",
  "not seen": "only 'no flooding' reports",
  "no reports": "no validated report either way",
  "no outcome data": "heat: no outcome reports",
};

function renderFalseAlarms() {
  const fa = state.false_alarms;
  const order = ["confirmed", "false alarm (operator)", "not seen", "no reports", "no outcome data"];
  const boxes = order
    .filter((k) => fa.by_outcome[k] || k === "confirmed" || k === "false alarm (operator)")
    .map((k) => h("div", { class: "outcome" }, h("b", {}, fa.by_outcome[k] || 0), h("div", {}, k), h("div", { class: "muted small" }, OUTCOME_HELP[k])));
  const recent = fa.recent.slice(0, 12);
  const list = recent.length
    ? h(
        "table",
        {},
        h("thead", {}, h("tr", {}, ["Alert", "Level", "State", "Reports", "Outcome"].map((t) => h("th", {}, t)))),
        h(
          "tbody",
          {},
          recent.map((r) =>
            h(
              "tr",
              { class: "clickable", onclick: () => showDetail(r.alert_id) },
              h("td", {}, h("b", {}, r.ward_id), " ", h("span", { class: "muted small" }, `${r.hazard} · ${when(r.first_issued)}`)),
              h("td", {}, sev(r.severity)),
              h("td", {}, r.state, r.cancelled_by ? h("div", { class: "muted small" }, `by ${r.cancelled_by}`) : null),
              h(
                "td",
                { class: "small nowrap" },
                `${r.reports.flooding} yes · ${r.reports.no_flooding} no`,
                r.reports.unchecked ? h("div", { class: "muted" }, `${r.reports.unchecked} unchecked`) : null,
              ),
              h("td", {}, r.outcome),
            ),
          ),
        ),
      )
    : h("p", { class: "empty" }, `No alerts in the last ${fa.days} days.`);
  const wards = fa.wards.map((w) => {
    const bar = h("div", { class: `bar${w.over ? " over" : ""}` }, h("span"));
    bar.firstChild.style.width = `${Math.round((w.false_alarm || 0) * 100)}%`;
    return h(
      "div",
      { class: `ward${w.over ? " over" : ""}`, title: `${w.alerts ?? 0} alert-days, ${w.confirmed ?? 0} confirmed; target ${pct(w.max_false_alarm)}` },
      h("b", {}, w.ward_id),
      " ",
      w.judged ? pct(w.false_alarm) : "–",
      bar,
    );
  });
  const period = fa.wards.find((w) => w.period)?.period;
  $("false-alarms").replaceChildren(
    h("div", { class: "outcomes" }, boxes),
    h("h4", {}, `Alerts in the last ${fa.days} days`),
    h("div", { class: "table-wrap" }, list),
    h("h4", {}, "Unconfirmed share of flood alert-days per ward"),
    h(
      "p",
      { class: "muted small" },
      `${period || "Not measured yet"}. A day without a flood report counts as unconfirmed, so this is an upper bound. Red outline: over the ward's target.`,
    ),
    h("div", { class: "wards" }, wards),
  );
}

// --- log -----------------------------------------------------------------------------------

function renderLog() {
  const rows = state.log;
  if (!rows.length) {
    $("log").replaceChildren(h("p", { class: "empty" }, "Nothing yet."));
    return;
  }
  $("log").replaceChildren(
    h(
      "table",
      {},
      h("thead", {}, h("tr", {}, ["When (IST)", "Operator", "Action", "Target", "Result"].map((t) => h("th", {}, t)))),
      h(
        "tbody",
        {},
        rows.map((r) =>
          h(
            "tr",
            {},
            h("td", { class: "nowrap" }, when(r.at), r.acting_as ? h("div", { class: "muted small" }, `as at ${when(r.acting_as)}`) : null),
            h("td", {}, r.operator || "–"),
            h("td", {}, r.action),
            h("td", { class: "small" }, r.target || ""),
            h("td", { class: r.ok ? "small" : "small error" }, r.ok ? r.detail || "ok" : `refused: ${r.detail || ""}`),
          ),
        ),
      ),
    ),
  );
}

// --- confirm dialog ------------------------------------------------------------------------

function confirmAction({ title, body, go, reason = false, needsCode = false, run }) {
  const dlg = $("confirm");
  const form = $("confirm-form");
  $("confirm-title").textContent = title;
  $("confirm-body").replaceChildren(...body);
  $("confirm-go").textContent = go;
  $("confirm-error").textContent = "";
  $("reason-label").hidden = !reason;
  $("code-label").hidden = !needsCode;
  form.elements.reason.required = reason;
  form.elements.code.required = needsCode;
  form.elements.reason.value = "";
  form.elements.code.value = "";
  form.onsubmit = async (e) => {
    if (e.submitter && e.submitter.value === "cancel") return;
    e.preventDefault();
    const goBtn = $("confirm-go");
    goBtn.disabled = true;
    try {
      const code = form.elements.code.value.replace(/\s/g, "") || null;
      await run(form.elements.reason.value.trim(), code);
      dlg.close();
      await refresh();
    } catch (err) {
      $("confirm-error").textContent = err.message;
      if (/fresh authenticator code/.test(err.message)) {
        $("code-label").hidden = false;
        form.elements.code.required = true;
        form.elements.code.focus();
      }
    } finally {
      goBtn.disabled = false;
    }
  };
  dlg.showModal();
  (reason ? form.elements.reason : needsCode ? form.elements.code : $("confirm-go")).focus();
}

// --- boot ----------------------------------------------------------------------------------

call("GET", "/api/me")
  .then(start)
  .catch(() => showLogin());
