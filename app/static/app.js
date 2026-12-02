"use strict";
// CareStar pilot UI. Vanilla JS, no innerHTML with data (XSS-safe), keyboard and screen-reader friendly.

const state = { token: null, me: null, recipientId: null, tab: "overview", chat: {} };

function h(tag, attrs = {}, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "class") el.className = v;
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat()) {
    if (kid === null || kid === undefined || kid === false) continue;
    el.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  }
  return el;
}
const $ = (id) => document.getElementById(id);

function toast(msg) {
  const t = $("toast");
  t.textContent = msg;
  t.classList.add("show");
  setTimeout(() => t.classList.remove("show"), 3500);
}

async function api(path, opts = {}) {
  const headers = opts.headers || {};
  if (state.token) headers["Authorization"] = "Bearer " + state.token;
  if (opts.json !== undefined) {
    headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(opts.json);
  }
  const r = await fetch(path, { ...opts, headers });
  let data = null;
  try { data = await r.json(); } catch (_) { /* empty */ }
  if (!r.ok) {
    const err = new Error((data && (data.detail || JSON.stringify(data))) || r.statusText);
    err.status = r.status; err.data = data;
    throw err;
  }
  return data;
}

const clean = (nodes) => nodes.flat().filter((n) => n !== null && n !== undefined && n !== false);
function setMain(...nodes) {
  $("main").replaceChildren(...clean(nodes));
}

// ---------------- login ----------------

async function renderLogin() {
  $("sidebar").replaceChildren(h("p", { class: "muted small" }, "Sign in to continue."));
  $("whoami").replaceChildren();
  let personas = [];
  try { personas = await api("/api/demo/personas"); } catch (_) { /* demo disabled */ }
  const user = h("input", { id: "u", autocomplete: "username", required: true });
  const pass = h("input", { id: "p", type: "password", autocomplete: "current-password", required: true });
  const otp = h("input", { id: "otp", inputmode: "numeric", autocomplete: "one-time-code", maxlength: "6" });
  const hint = h("p", { class: "muted small", id: "otp-hint" });
  const form = h("form", { class: "card", onsubmit: async (e) => {
    e.preventDefault();
    try {
      const res = await api("/api/auth/login", { method: "POST", json: { username: user.value, password: pass.value, totp: otp.value || null } });
      state.token = res.token;
      await boot();
    } catch (err) {
      if (err.data && err.data.mfa_required) { toast("Multi-factor code required for staff accounts"); otp.focus(); }
      else toast("Sign-in failed: " + err.message);
    }
  } },
    h("h2", {}, "Sign in"),
    h("label", { for: "u" }, "Username"), user,
    h("label", { for: "p" }, "Password"), pass,
    h("label", { for: "otp" }, "Authenticator code (required for Care Guides and admins)"), otp, hint,
    h("div", { class: "row" }, h("button", { type: "submit" }, "Sign in")));
  const list = h("div", { class: "card" }, h("h2", {}, "Demo personas"),
    h("p", { class: "muted small" }, "Synthetic accounts for the pilot walkthrough. Choosing one fills the form."),
    personas.map((p) => h("button", { class: "persona", type: "button", onclick: () => {
      user.value = p.username; pass.value = p.password; otp.value = p.current_totp && p.mfa_required ? p.current_totp : "";
      hint.textContent = p.mfa_required ? "Demo: current code filled from the persona's authenticator secret." : "";
      pass.focus();
    } }, h("strong", {}, p.display_name), " ", h("span", { class: "pill info" }, p.role),
      p.mfa_required ? h("span", { class: "pill warn" }, "MFA") : null)));
  setMain(h("h1", {}, "Welcome to the CareStar pilot"), h("div", { class: "grid" }, form, list));
}

// ---------------- shell ----------------

async function boot() {
  state.me = await api("/api/me");
  const u = state.me.user;
  $("whoami").replaceChildren(...clean([
    h("span", {}, u.display_name), h("span", { class: "pill info" }, u.role),
    u.mfa ? h("span", { class: "pill ok" }, "MFA") : null,
    h("button", { class: "secondary", onclick: () => { state.token = null; state.recipientId = null; renderLogin(); } }, "Sign out")]));
  if (u.role === "admin") return renderAdmin();
  renderSidebar();
  if (!state.recipientId && state.me.recipients.length) state.recipientId = state.me.recipients[0].id;
  if (u.role === "guide") return renderGuideHome();
  renderRecipient();
}

function renderSidebar() {
  const u = state.me.user;
  const items = state.me.recipients.map((r) => h("li", {}, h("button", {
    "aria-current": r.id === state.recipientId ? "true" : "false",
    onclick: () => { state.recipientId = r.id; state.tab = "overview"; renderSidebar(); renderRecipient(); },
  }, h("strong", {}, r.display_name), h("br"), h("span", { class: "muted small" }, `${r.relationship_label} · ${r.state}`))));
  const nodes = [h("h2", {}, u.role === "guide" ? "My caseload (consented)" : "People I care for"), h("ul", { class: "navlist" }, items)];
  if (u.role === "guide") nodes.push(h("button", { class: "secondary", onclick: renderGuideHome }, "Caseload overview"));
  if (u.role === "caregiver") nodes.push(addRecipientForm());
  if (!state.me.recipients.length) nodes.push(h("p", { class: "muted" }, "No recipients available."));
  $("sidebar").replaceChildren(...nodes);
}

function addRecipientForm() {
  const name = h("input", { id: "nr-name", required: true });
  const rel = h("input", { id: "nr-rel", required: true, placeholder: "e.g. Grandmother" });
  const st = h("input", { id: "nr-state", required: true, maxlength: "2", placeholder: "PA" });
  return h("details", { class: "small" }, h("summary", {}, "Add a care recipient"),
    h("form", { onsubmit: async (e) => {
      e.preventDefault();
      const r = await api("/api/recipients", { method: "POST", json: { display_name: name.value, relationship_label: rel.value, state: st.value } });
      state.recipientId = r.id; toast("Profile created"); boot();
    } }, h("label", { for: "nr-name" }, "Name"), name, h("label", { for: "nr-rel" }, "Relationship"), rel,
      h("label", { for: "nr-state" }, "State (jurisdiction)"), st, h("div", { class: "row" }, h("button", { type: "submit" }, "Create"))));
}

function current() { return state.me.recipients.find((r) => r.id === state.recipientId); }
const can = (perm) => (current()?.permissions || []).includes(perm);

// ---------------- recipient workspace ----------------

const TABS = [
  ["overview", "Overview", null],
  ["documents", "Documents", "documents.read"],
  ["facts", "Review facts", "facts.read"],
  ["ask", "Ask CareStar", "guidance.ask"],
  ["notes", "Care Guide notes", null],
  ["sharing", "Sharing & consent", "consent.manage"],
  ["costs", "Cost scenarios", null],
];

async function renderRecipient() {
  const r = current();
  if (!r) return setMain(h("p", {}, "Select a recipient."));
  const tabs = TABS.filter(([, , perm]) => !perm || can(perm));
  if (!tabs.find(([k]) => k === state.tab)) state.tab = "overview";
  const tablist = h("div", { class: "tabs", role: "tablist", "aria-label": "Recipient sections" },
    tabs.map(([k, label]) => h("button", { role: "tab", id: "tab-" + k, "aria-selected": String(state.tab === k),
      "aria-controls": "panel", tabindex: state.tab === k ? "0" : "-1",
      onclick: () => { state.tab = k; renderRecipient(); },
      onkeydown: (e) => {
        const i = tabs.findIndex(([kk]) => kk === k);
        if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
          const n = tabs[(i + (e.key === "ArrowRight" ? 1 : tabs.length - 1)) % tabs.length][0];
          state.tab = n; renderRecipient().then(() => $("tab-" + n).focus());
        }
      } }, label)));
  const panel = h("section", { id: "panel", role: "tabpanel", "aria-labelledby": "tab-" + state.tab });
  const hidden = TABS.filter(([, , perm]) => perm && !can(perm)).map(([, l]) => l);
  setMain(h("h1", {}, r.display_name, " ", h("span", { class: "muted small" }, `${r.relationship_label} · ${r.state}`)),
    hidden.length && state.me.user.role === "guide" ? h("p", { class: "banner small" },
      "Consent-limited view. Not shared with you: " + hidden.join(", ") + ".") : null,
    tablist, panel);
  const fn = { overview: tabOverview, documents: tabDocuments, facts: tabFacts, ask: tabAsk, notes: tabNotes, sharing: tabSharing, costs: tabCosts }[state.tab];
  try { await fn(panel, r); } catch (e) { panel.replaceChildren(h("p", { class: "banner" }, "Could not load: " + e.message)); }
}

async function tabOverview(panel, r) {
  const info = await api(`/api/recipients/${r.id}`);
  const actions = await api(`/api/recipients/${r.id}/actions`);
  const esc = await api(`/api/recipients/${r.id}/escalations`);
  const kpis = h("div", { class: "grid" },
    h("div", { class: "card" }, h("div", { class: "kpi" }, info.confirmed_facts), h("div", { class: "muted" }, "Confirmed facts")),
    can("facts.confirm") ? h("div", { class: "card" }, h("div", { class: "kpi" }, info.pending_facts), h("div", { class: "muted" }, "Facts awaiting your review"),
      info.pending_facts ? h("button", { class: "link", onclick: () => { state.tab = "facts"; renderRecipient(); } }, "Review now") : null) : null,
    h("div", { class: "card" }, h("div", { class: "kpi" }, info.open_actions), h("div", { class: "muted" }, "Open actions")));
  const newAction = h("input", { id: "new-action", placeholder: "Add an action" });
  const actionList = h("ul", { class: "navlist" }, actions.map((a) => h("li", {}, h("label", { class: "row" },
    h("input", { type: "checkbox", style: null, checked: a.done, disabled: !can("actions.write"), onchange: async (e) => {
      await api(`/api/actions/${a.id}`, { method: "PATCH", json: { done: e.target.checked } }); toast("Updated");
    } }), h("span", {}, a.text), h("span", { class: "pill info" }, a.source)))));
  panel.replaceChildren(...clean([kpis,
    h("div", { class: "card" }, h("h2", {}, "Action list"), actions.length ? actionList : h("p", { class: "muted" }, "No actions yet."),
      can("actions.write") ? h("form", { class: "row", onsubmit: async (e) => {
        e.preventDefault(); if (!newAction.value.trim()) return;
        await api(`/api/recipients/${r.id}/actions`, { method: "POST", json: { text: newAction.value } }); renderRecipient();
      } }, h("label", { for: "new-action", class: "small" }, "New action"), newAction, h("button", { type: "submit" }, "Add")) : null),
    h("div", { class: "card" }, h("h2", {}, "Escalations"), esc.length ? h("table", {}, h("thead", {}, h("tr", {}, h("th", {}, "When"), h("th", {}, "Kind"), h("th", {}, "Reason"), h("th", {}, "Status"))),
      h("tbody", {}, esc.map((e) => h("tr", {}, h("td", {}, new Date(e.created_at).toLocaleString()), h("td", {}, h("span", { class: "pill " + (e.kind === "crisis" ? "bad" : "warn") }, e.kind)), h("td", {}, e.reason), h("td", {}, e.status)))))
      : h("p", { class: "muted" }, "None."))]));
}

function sourceView(text, start, end) {
  if (start == null) return h("div", { class: "source" }, text);
  return h("div", { class: "source", tabindex: "0", "aria-label": "Source page text with the extracted span highlighted" },
    text.slice(0, start), h("mark", {}, text.slice(start, end)), text.slice(end));
}

async function tabDocuments(panel, r) {
  const docs = await api(`/api/recipients/${r.id}/documents`);
  const file = h("input", { id: "doc-file", type: "file", accept: ".txt,.md,.pdf,.png,.jpg,.jpeg", required: true });
  const cat = h("select", { id: "doc-cat" }, ["medical", "insurance", "legal", "other"].map((c) => h("option", { value: c }, c)));
  const viewer = h("div");
  const upload = can("documents.write") ? h("form", { class: "card", onsubmit: async (e) => {
    e.preventDefault();
    const fd = new FormData(); fd.append("file", file.files[0]); fd.append("category", cat.value);
    try {
      const d = await api(`/api/recipients/${r.id}/documents`, { method: "POST", body: fd });
      toast(d.status === "quarantined" ? "Upload quarantined: " + d.status_detail : "Uploaded. Extracted facts are waiting for your review.");
      renderRecipient();
    } catch (err) { toast("Upload failed: " + err.message); }
  } }, h("h2", {}, "Upload a document"),
    h("p", { class: "muted small" }, "Files are scanned, stored privately, and processed. Extracted facts are not used by AI until you confirm them."),
    h("label", { for: "doc-file" }, "File (text, PDF, or image)"), file, h("label", { for: "doc-cat" }, "Category"), cat,
    h("div", { class: "row" }, h("button", { type: "submit" }, "Upload"))) : null;
  const table = h("table", {}, h("thead", {}, h("tr", {}, h("th", {}, "File"), h("th", {}, "Category"), h("th", {}, "Status"), h("th", {}, "Actions"))),
    h("tbody", {}, docs.map((d) => h("tr", {},
      h("td", {}, d.filename, d.version > 1 ? h("span", { class: "muted small" }, ` v${d.version}`) : null),
      h("td", {}, d.category),
      h("td", {}, h("span", { class: "pill " + (d.status === "ready" ? "ok" : d.status === "quarantined" ? "bad" : "warn") }, d.status), d.status_detail ? h("div", { class: "small muted" }, d.status_detail) : null),
      h("td", { class: "row" },
        d.status === "ready" ? h("button", { class: "secondary", onclick: async () => {
          const full = await api(`/api/documents/${d.id}`);
          viewer.replaceChildren(h("div", { class: "card" }, h("h2", {}, full.filename), full.pages.map((p) => [h("h3", {}, "Page " + p.page_no), sourceView(p.text)])));
          viewer.scrollIntoView({ behavior: "smooth" });
        } }, "View") : null,
        can("recipient.delete") ? h("button", { class: "danger", onclick: async () => {
          if (!window.confirm(`Delete ${d.filename} and everything derived from it (text, facts, AI index, AI evidence)?`)) return;
          const rec = await api(`/api/documents/${d.id}`, { method: "DELETE" });
          toast(`Deleted. Verified clean: ${rec.verified_clean}. Removed ${JSON.stringify(rec.counts)}`);
          renderRecipient();
        } }, "Delete") : null)))));
  panel.replaceChildren(upload || h("span"), h("div", { class: "card" }, h("h2", {}, "Documents"), docs.length ? table : h("p", { class: "muted" }, "No documents yet.")), viewer);
}

async function tabFacts(panel, r) {
  const facts = await api(`/api/recipients/${r.id}/facts`);
  const pending = facts.filter((f) => f.status === "pending");
  const confirmed = facts.filter((f) => f.status === "confirmed");
  const pageCache = {};
  const factCard = (f) => {
    const src = h("div");
    const corr = h("input", { id: "c-" + f.id, value: f.value });
    return h("div", { class: "fact" },
      h("div", { class: "row" }, h("strong", {}, f.label), h("span", { class: "pill info" }, f.fact_type),
        h("span", { class: "pill " + (f.status === "confirmed" ? "ok" : f.status === "rejected" ? "bad" : "warn") }, f.status),
        h("span", { class: "muted small" }, `${f.document_filename || "document"} · page ${f.page_no} · ${f.extractor}`)),
      h("p", {}, f.value),
      f.original_value ? h("p", { class: "small muted" }, "Corrected from: " + f.original_value) : null,
      h("button", { class: "link", onclick: async () => {
        if (!can("documents.read")) { src.replaceChildren(h("p", { class: "evidence" }, "“" + f.source_quote + "”", h("span", { class: "muted small" }, " (source document not shared with you)"))); return; }
        pageCache[f.document_id] = pageCache[f.document_id] || await api(`/api/documents/${f.document_id}`);
        const page = pageCache[f.document_id].pages.find((p) => p.page_no === f.page_no);
        src.replaceChildren(sourceView(page.text, f.char_start, f.char_end));
      } }, "Show source"), src,
      f.status === "pending" && can("facts.confirm") ? h("div", {},
        h("label", { for: "c-" + f.id, class: "small" }, "Value (edit to correct before confirming)"), corr,
        h("div", { class: "row" },
          h("button", { onclick: async () => { await api(`/api/facts/${f.id}/review`, { method: "POST", json: { decision: "confirm", corrected_value: corr.value } }); toast("Confirmed. Now available to AI guidance."); renderRecipient(); } }, "Confirm"),
          h("button", { class: "secondary", onclick: async () => { await api(`/api/facts/${f.id}/review`, { method: "POST", json: { decision: "reject" } }); toast("Rejected"); renderRecipient(); } }, "Reject"))) : null);
  };
  panel.replaceChildren(...clean([
    can("facts.confirm") ? h("div", { class: "card" }, h("h2", {}, `Awaiting review (${pending.length})`),
      h("p", { class: "muted small" }, "Each fact links to the exact text it came from. Only confirmed facts are used by AI guidance."),
      pending.length ? pending.map(factCard) : h("p", { class: "muted" }, "Nothing to review.")) : null,
    h("div", { class: "card" }, h("h2", {}, `Confirmed facts (${confirmed.length})`), confirmed.length ? confirmed.map(factCard) : h("p", { class: "muted" }, "None yet."))]));
}

function renderAnswer(text, onCite) {
  const wrap = h("div");
  let list = null;
  for (const line of text.split("\n")) {
    if (!line.trim()) { list = null; continue; }
    const isBullet = /^\s*[-*]\s+/.test(line);
    const content = line.replace(/^\s*[-*]\s+/, "");
    const node = isBullet ? h("li") : h("p");
    for (const part of content.split(/(\[S\d+\]|\*\*[^*]+\*\*)/)) {
      if (!part) continue;
      const c = part.match(/^\[(S\d+)\]$/);
      const b = part.match(/^\*\*(.+)\*\*$/);
      if (c) node.append(h("button", { class: "cite", "aria-label": "Source " + c[1], onclick: () => onCite(c[1]) }, c[1]));
      else if (b) node.append(h("strong", {}, b[1]));
      else node.append(part);
    }
    if (isBullet) { if (!list) { list = h("ul"); wrap.append(list); } list.append(node); } else { list = null; wrap.append(node); }
  }
  return wrap;
}

async function tabAsk(panel, r) {
  const log = h("div", { class: "chat", "aria-live": "polite" });
  const history = state.chat[r.id] || (state.chat[r.id] = []);
  const q = h("textarea", { id: "q", placeholder: "e.g. What medications is she taking? How can I prevent falls? What programs can help pay for home care?" });
  const draw = () => {
    log.replaceChildren(...history.map((m) => m.role === "user" ? h("div", { class: "msg user" }, m.text) : botMsg(m.res, r)));
  };
  panel.replaceChildren(
    h("div", { class: "card" }, h("p", { class: "muted small" },
      `Answers use only approved CareStar knowledge (US + ${r.state}) and ${r.display_name}'s confirmed records. Each statement links to its source. CareStar is not an emergency service.`),
      log,
      h("form", { onsubmit: async (e) => {
        e.preventDefault(); const text = q.value.trim(); if (!text) return;
        history.push({ role: "user", text }); q.value = ""; draw();
        try { history.push({ role: "bot", res: await api(`/api/recipients/${r.id}/guidance`, { method: "POST", json: { question: text } }) }); }
        catch (err) { toast(err.message); }
        draw();
      } }, h("label", { for: "q" }, "Ask about " + r.display_name), q, h("div", { class: "row" }, h("button", { type: "submit" }, "Ask")))));
  draw();
}

function botMsg(res, r) {
  const evidence = h("div");
  const byLabel = Object.fromEntries(res.citations.map((c) => [c.label, c]));
  const showCite = (label) => {
    const c = byLabel[label]; if (!c) return;
    evidence.replaceChildren(h("div", { class: "evidence" },
      h("strong", {}, `${label} · ${c.source_type === "knowledge" ? "Approved knowledge" : c.source_type === "fact" ? "Confirmed record" : "Care Guide note"}: `), c.title,
      c.knowledge_version ? h("div", { class: "small muted" }, `Article ${c.knowledge_id} v${c.knowledge_version}`) : null,
      c.quote ? h("div", { class: "small" }, `Source quote (page ${c.page_no}): “${c.quote}”`) : null,
      h("div", { class: "small muted" }, "Relevance " + c.score)));
  };
  const cls = res.outcome === "escalated_crisis" ? "msg bot crisis" : ["abstained", "no_confirmed_records"].includes(res.outcome) ? "msg bot abstain" : "msg bot";
  return h("div", { class: cls },
    h("div", { class: "row small" }, h("span", { class: "pill " + (res.outcome === "answered" ? "ok" : ["abstained", "no_confirmed_records"].includes(res.outcome) ? "warn" : "bad") }, res.outcome.replaceAll("_", " ")),
      h("span", { class: "pill info" }, "confidence: " + res.confidence), res.escalated ? h("span", { class: "pill warn" }, "Care Guide notified") : null),
    renderAnswer(res.answer, showCite), evidence,
    res.pending_review && can("facts.confirm") ? h("div", { class: "row" }, h("button", { class: "secondary", onclick: () => { state.tab = "facts"; renderRecipient(); } },
      `Review ${res.pending_review} waiting item${res.pending_review === 1 ? "" : "s"}`)) : null,
    res.action_steps.length ? h("div", {}, h("h3", {}, "Suggested next steps"), h("ul", {}, res.action_steps.map((s) => h("li", {}, s, " ",
      can("actions.write") ? h("button", { class: "link small", onclick: async (e) => {
        await api(`/api/recipients/${r.id}/actions`, { method: "POST", json: { text: s, source: "guidance" } });
        e.target.disabled = true; e.target.textContent = "Added"; toast("Added to action list");
      } }, "Add to my actions") : null)))) : null,
    h("div", { class: "row small muted" }, `Model ${res.model_id} · prompt ${res.prompt_version} · ${res.safety_rules_version}`,
      res.trace_id ? h("button", { class: "link", onclick: async (e) => { await api(`/api/guidance/${res.trace_id}/feedback`, { method: "POST", json: { rating: "helpful" } }); e.target.textContent = "Thanks!"; } }, "Helpful") : null,
      res.trace_id ? h("button", { class: "link", onclick: async (e) => { await api(`/api/guidance/${res.trace_id}/feedback`, { method: "POST", json: { rating: "not_helpful" } }); e.target.textContent = "Noted"; } }, "Not helpful") : null));
}

async function tabNotes(panel, r) {
  const notes = await api(`/api/recipients/${r.id}/guide-notes`);
  const sum = h("textarea", { id: "note-sum" });
  const steps = h("textarea", { id: "note-steps", placeholder: "One step per line" });
  panel.replaceChildren(...clean([
    can("notes.write") ? h("form", { class: "card", onsubmit: async (e) => {
      e.preventDefault();
      await api(`/api/recipients/${r.id}/guide-notes`, { method: "POST", json: { summary: sum.value, next_steps: steps.value.split("\n").map((s) => s.trim()).filter(Boolean) } });
      toast("Sent to the caregiver for review"); renderRecipient();
    } }, h("h2", {}, "Session notes"), h("p", { class: "muted small" }, "The caregiver reviews and chooses whether to accept and post these to the record."),
      h("label", { for: "note-sum" }, "Summary"), sum, h("label", { for: "note-steps" }, "Next steps"), steps,
      h("div", { class: "row" }, h("button", { type: "submit" }, "Send for review"))) : null,
    h("div", { class: "card" }, h("h2", {}, "Notes from Care Guides"), notes.length ? notes.map((n) => h("div", { class: "fact" },
      h("div", { class: "row" }, h("strong", {}, n.author), h("span", { class: "pill " + (n.status === "accepted" ? "ok" : n.status === "declined" ? "bad" : "warn") }, n.status)),
      h("p", {}, n.summary), n.next_steps.length ? h("ul", {}, n.next_steps.map((s) => h("li", {}, s))) : null,
      n.status === "proposed" && can("notes.decide") ? h("div", { class: "row" },
        h("button", { onclick: async () => { await api(`/api/guide-notes/${n.id}/decision`, { method: "POST", json: { decision: "accept" } }); toast("Accepted and posted. Next steps added to actions."); renderRecipient(); } }, "Accept and post"),
        h("button", { class: "secondary", onclick: async () => { await api(`/api/guide-notes/${n.id}/decision`, { method: "POST", json: { decision: "decline" } }); renderRecipient(); } }, "Decline")) : null))
      : h("p", { class: "muted" }, "No notes yet."))]));
}

async function tabSharing(panel, r) {
  const data = await api(`/api/recipients/${r.id}/consents`);
  const who = h("input", { id: "g-user", value: "gina" });
  const purpose = h("input", { id: "g-purpose", value: "Care planning support" });
  const days = h("input", { id: "g-days", type: "number", value: "90", min: "1", max: "365" });
  const boxes = data.available_scopes.map((s) => h("label", { class: "row small" }, h("input", { type: "checkbox", value: s, checked: ["profile", "facts"].includes(s) }), s));
  panel.replaceChildren(
    h("div", { class: "card" }, h("h2", {}, "Who can see " + r.display_name + "'s information"),
      h("table", {}, h("thead", {}, h("tr", {}, h("th", {}, "Care Guide"), h("th", {}, "Scopes"), h("th", {}, "Expires"), h("th", {}, "Status"), h("th", {}, ""))),
        h("tbody", {}, data.grants.map((g) => h("tr", {}, h("td", {}, g.grantee), h("td", {}, g.scopes.join(", ")),
          h("td", {}, g.expires_at ? new Date(g.expires_at).toLocaleDateString() : "—"),
          h("td", {}, h("span", { class: "pill " + (g.active ? "ok" : "bad") }, g.active ? "active" : g.revoked_at ? "revoked" : "expired")),
          h("td", {}, g.active ? h("button", { class: "danger", onclick: async () => { await api(`/api/consents/${g.id}/revoke`, { method: "POST" }); toast("Access revoked immediately"); renderRecipient(); } }, "Revoke") : null)))))),
    h("form", { class: "card", onsubmit: async (e) => {
      e.preventDefault();
      const scopes = boxes.map((b) => b.querySelector("input")).filter((i) => i.checked).map((i) => i.value);
      try { await api(`/api/recipients/${r.id}/consents`, { method: "POST", json: { grantee_username: who.value, scopes, purpose: purpose.value, days: +days.value } }); toast("Consent granted"); renderRecipient(); }
      catch (err) { toast(err.message); }
    } }, h("h2", {}, "Grant a Care Guide access"),
      h("label", { for: "g-user" }, "Care Guide username"), who, h("label", { for: "g-purpose" }, "Purpose"), purpose,
      h("fieldset", {}, h("legend", {}, "What they can access"), boxes), h("label", { for: "g-days" }, "Expires after (days)"), days,
      h("div", { class: "row" }, h("button", { type: "submit" }, "Grant access"))));
}

async function tabCosts(panel) {
  const fields = [["months", "Months to plan", 12], ["home_care_hours_per_week", "In-home care hours per week", 20], ["home_care_hourly_rate", "Home care hourly rate ($)", 34],
    ["adult_day_days_per_week", "Adult day program days per week", 0], ["adult_day_daily_rate", "Adult day daily rate ($)", 95],
    ["assisted_living_monthly", "Assisted living monthly ($)", 5900], ["nursing_home_monthly", "Nursing home monthly ($)", 9800],
    ["monthly_benefit_offset", "Monthly benefits or insurance offset ($)", 0], ["annual_inflation_pct", "Annual cost increase (%)", 3]];
  const inputs = Object.fromEntries(fields.map(([k, , v]) => [k, h("input", { id: "f-" + k, type: "number", step: "any", value: String(v) })]));
  const out = h("div", { "aria-live": "polite" });
  const fmt = (n) => n.toLocaleString(undefined, { style: "currency", currency: "USD", maximumFractionDigits: 0 });
  panel.replaceChildren(h("form", { class: "card", onsubmit: async (e) => {
    e.preventDefault();
    const res = await api("/api/cost-scenarios", { method: "POST", json: Object.fromEntries(Object.entries(inputs).map(([k, i]) => [k, +i.value])) });
    out.replaceChildren(h("div", { class: "card" }, h("h2", {}, "Scenario comparison"),
      h("table", {}, h("thead", {}, h("tr", {}, h("th", {}, "Scenario"), h("th", {}, "Monthly cost"), h("th", {}, "Monthly out of pocket"), h("th", {}, "Total over period"))),
        h("tbody", {}, res.scenarios.map((s) => h("tr", {}, h("td", {}, s.scenario.replace(/_/g, " ")), h("td", {}, fmt(s.monthly_cost)), h("td", {}, fmt(s.monthly_out_of_pocket)), h("td", {}, fmt(s.total_out_of_pocket)))))),
      h("p", { class: "small muted" }, res.disclaimer + " Assumptions version " + res.assumptions_version + ".")));
  } }, h("h2", {}, "Care cost scenarios"), h("p", { class: "muted small" }, "Deterministic calculation with visible assumptions. AI guidance never computes costs."),
    h("div", { class: "grid" }, fields.map(([k, label]) => h("div", {}, h("label", { for: "f-" + k }, label), inputs[k]))),
    h("div", { class: "row" }, h("button", { type: "submit" }, "Compare"))), out);
}

// ---------------- guide ----------------

async function renderGuideHome() {
  const rows = await api("/api/guide/caseload");
  setMain(h("h1", {}, "Care Guide workspace"),
    h("p", { class: "muted" }, "You only see people whose caregiver has granted you consent, limited to the scopes they chose. Revocation takes effect immediately."),
    h("div", { class: "card" }, h("table", {}, h("thead", {}, h("tr", {}, h("th", {}, "Recipient"), h("th", {}, "Consented scopes"), h("th", {}, "Purpose"), h("th", {}, "Open escalations"), h("th", {}, ""))),
      h("tbody", {}, rows.map((c) => h("tr", {}, h("td", {}, c.display_name), h("td", {}, c.scopes.join(", ")), h("td", {}, c.purpose),
        h("td", {}, c.open_escalations ? h("span", { class: "pill bad" }, c.open_escalations) : "0"),
        h("td", {}, h("button", { onclick: () => { state.recipientId = c.recipient_id; state.tab = "overview"; renderSidebar(); renderRecipient(); } }, "Open"))))))));
}

// ---------------- admin ----------------

async function renderAdmin() {
  $("sidebar").replaceChildren(h("h2", {}, "Operations"), h("p", { class: "muted small" }, "Admins see audit and aggregate quality analytics only. No recipient records."));
  const [q, v, ev] = await Promise.all([api("/api/admin/quality"), api("/api/admin/audit/verify"), api("/api/admin/audit?limit=60")]);
  setMain(h("h1", {}, "Operations dashboard"),
    h("div", { class: "grid" },
      h("div", { class: "card" }, h("div", { class: "kpi" }, q.total_requests), h("div", { class: "muted" }, "AI guidance requests")),
      h("div", { class: "card" }, h("div", { class: "kpi" }, Object.entries(q.by_outcome).map(([k, n]) => `${k}: ${n}`).join(" · ") || "—"), h("div", { class: "muted" }, "Outcomes")),
      h("div", { class: "card" }, h("div", { class: "kpi" }, `${q.p50_latency_ms} / ${q.p95_latency_ms} ms`), h("div", { class: "muted" }, "Latency p50 / p95")),
      h("div", { class: "card" }, h("div", { class: "kpi" }, v.chain_intact ? "Intact" : "BROKEN at " + v.first_bad_seq), h("div", { class: "muted" }, `Audit hash chain (${v.events} events)`))),
    h("div", { class: "card" }, h("h2", {}, "Configuration evidence"), h("p", { class: "small" }, `Models: ${q.models.join(", ") || "—"} · Prompts: ${q.prompt_versions.join(", ") || "—"} · Approved articles: ${q.knowledge_articles} · Deletion receipts: ${q.deletion_receipts} · Open escalations: ${q.open_escalations} · Feedback 👍 ${q.feedback.helpful} 👎 ${q.feedback.not_helpful}`)),
    h("div", { class: "card" }, h("h2", {}, "Recent audit events"), h("div", { style: null },
      h("table", {}, h("thead", {}, h("tr", {}, ["Seq", "When", "Actor", "Action", "Decision", "Reason", "Hash"].map((c) => h("th", {}, c)))),
        h("tbody", {}, ev.map((e) => h("tr", {}, h("td", {}, e.seq), h("td", {}, new Date(e.at).toLocaleTimeString()), h("td", {}, e.actor || "system"), h("td", {}, e.action),
          h("td", {}, h("span", { class: "pill " + (e.decision === "deny" ? "bad" : e.decision === "allow" ? "ok" : "info") }, e.decision)), h("td", { class: "small" }, e.reason), h("td", { class: "small muted" }, e.hash))))))));
}

renderLogin();
