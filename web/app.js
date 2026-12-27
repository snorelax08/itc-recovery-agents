"use strict";
const $ = (s, el = document) => el.querySelector(s);
const main = $("#main");
const OWNERS = {
  supplier: ["Supplier must fix", "--supplier", "Send them a message"],
  us: ["We must fix", "--us", "Correct it on our side"],
  nobody: ["Wait or accept", "--nobody", "Nothing to correct"],
  human: ["Needs a person to check", "--human", "The records do not settle it"],
};
const CAUSE = {
  NO_ISSUE: "Same invoice, number written differently", SUPPLIER_NOT_FILED: "Supplier has not filed GSTR-1",
  FILED_AFTER_CUTOFF: "Supplier filed late", INVOICE_NOT_REPORTED: "Supplier left this invoice out",
  REPORTED_UNDER_OTHER_GSTIN: "Reported under another GSTIN", SUPPLIER_REPORTING_ERROR: "Supplier reported it wrongly",
  BOOKS_ENTRY_ERROR: "Entered wrongly in our books", CREDIT_NOTE_ADJUSTMENT: "Credit note netted in our books",
  DUPLICATE_BOOKING: "Booked twice", HELD_IN_IMS: "Our team held it in IMS", SPLIT_INVOICE: "Several invoices booked as one",
  MISSING_IN_BOOKS: "Not in our books", INSUFFICIENT_EVIDENCE: "Records do not settle it",
};
const MODE = { rules: "fixed rules", single: "one agent", supervisor: "supervisor team" };
const BY = { rules: "fixed rules, no AI", single: "one AI agent", supervisor: "the supervisor team of AI agents" };
const SHOW = {
  all: ["All of them", () => true],
  waiting: ["Messages waiting for me", (c) => c.draft_status === "waiting"],
  ai: ["Worked out by AI", (c) => c.answered_by !== "rules"],
  rules: ["Worked out by fixed rules", (c) => c.answered_by === "rules"],
};
const rs = (n, d = 0) => "₹" + Number(n || 0).toLocaleString("en-IN", { minimumFractionDigits: d, maximumFractionDigits: d });
const say = (text) => { $("#status").textContent = text; };
const month = (p) => new Date(`${p}-01T00:00:00`).toLocaleDateString("en-IN", { month: "long", year: "numeric" });
const day = (d) => /^\d{4}-\d{2}-\d{2}$/.test(d) ? new Date(`${d}T00:00:00`).toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" }) : d;
let run = null, filter = null, show = "all", query = "", current = null, traceOpen = false, timer = null, health = {};

// All text goes in through textContent, so uploaded files cannot inject markup.
function h(tag, props = {}, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (k === "on") for (const [e, f] of Object.entries(v)) el.addEventListener(e, f);
    else if (k === "style") for (const [p, x] of Object.entries(v)) el.style.setProperty(p, x);
    else if (k in el && k !== "list") el[k] = v; else el.setAttribute(k, v);
  }
  el.append(...kids.flat().filter((x) => x !== null && x !== undefined && x !== false));
  return el;
}
async function api(path, opts) {
  if (window.SNAPSHOT) return window.SNAPSHOT(path, opts);
  const r = await fetch("/api" + path, opts);
  const body = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(typeof body.detail === "string" ? body.detail : "Something went wrong. Try again.");
  return body;
}

async function loadRuns(pick) {
  const runs = await api("/runs");
  const sel = $("#runs");
  sel.replaceChildren(...runs.map((r) => h("option", { value: r.id },
    `${r.status === "recorded" ? "Recorded test run" : r.created.slice(0, 16).replace("T", " ")}, ${MODE[r.mode]}`)));
  if (!runs.length) return empty();
  sel.value = pick || runs[0].id;
  await loadRun(sel.value);
}
function empty() {
  main.replaceChildren(h("section", { className: "card empty" }, h("h2", {}, "Find the tax credit that is stuck"),
    h("p", {}, "Compare your purchase register with GSTR-2B. Each mismatch gets a cause, the rows that prove it, and a message to the supplier when they are the one who must act."),
    h("div", { className: "actions" }, h("button", { on: { click: () => sample("rules") } }, "Try it with sample files"))));
}
async function loadRun(id, polling) {
  clearTimeout(timer);
  const same = run && run.id === id;
  run = await api(`/runs/${id}`);
  if (!same) { filter = null; show = "all"; query = ""; current = null; frame(); }
  await draw(polling);
  if (run.status === "running") timer = setTimeout(() => loadRun(id, true), 1500);
}

const done = () => run.cases.filter((c) => c.status === "done");
// The open invoice stays listed after a decision, so it does not vanish while being read.
const listed = () => done().filter((c) => (!filter || c.owner === filter) && (SHOW[show][1](c) || c.id === current) &&
  `${c.supplier} ${c.summary}`.toLowerCase().includes(query.trim().toLowerCase())).sort((a, b) => b.rupees - a.rupees);
const narrow = () => matchMedia("(max-width: 900px)").matches;

// The fixed parts of the page. They are built once per run, so typing and focus survive updates.
function frame() {
  const pick = h("select", { id: "show", on: { change: (e) => { show = e.target.value; current = null; draw(); } } },
    Object.entries(SHOW).map(([k, [label]]) => h("option", { value: k }, label)));
  main.classList.remove("reading");
  main.replaceChildren(
    h("section", { id: "top" }),
    h("section", { className: "work" },
      h("a", { className: "skip", href: "#case", on: { click: (e) => { e.preventDefault(); $("#case").focus(); } } }, "Skip the list, go to the invoice"),
      h("div", { className: "card side" },
        h("div", { className: "find" },
          h("label", {}, "Search", h("input", { id: "search", type: "search", placeholder: "Supplier or invoice number", on: { input: (e) => { query = e.target.value; drawList(); } } })),
          h("label", {}, "Show", pick),
          h("p", { id: "count" })),
        h("ul", { className: "list", "aria-label": "Mismatched invoices" })),
      h("div", { className: "read" },
        h("nav", { className: "step", "aria-label": "Move between invoices" },
          h("button", { className: "plain back", on: { click: back } }, "Back to list"),
          h("span", { id: "place" }),
          h("button", { id: "prev", className: "plain", on: { click: () => move(-1) } }, "Previous"),
          h("button", { id: "next", className: "plain", on: { click: () => move(1) } }, "Next")),
        h("article", { id: "case", tabIndex: -1 }))));
}
function back() {
  main.classList.remove("reading");
  const b = $(`[data-key="${current}"]`);
  b?.scrollIntoView({ block: "center" });
  b?.focus({ preventScroll: true });
}
function move(by) {
  const l = listed(), to = l[l.findIndex((c) => c.id === current) + by];
  if (to) open(to.id);
}
function clearFilters() {
  filter = null; show = "all"; query = "";
  $("#show").value = "all"; $("#search").value = "";
  draw(); $("#search").focus(); say("Showing all invoices");
}

function drawTop() {
  const all = done(), left = run.cases.length - all.length;
  const total = all.reduce((a, c) => a + (c.rupees || 0), 0);
  const drafts = all.filter((c) => c.draft_status), waiting = drafts.filter((c) => c.draft_status === "waiting").length;
  const focused = $("#top").contains(document.activeElement) ? document.activeElement.dataset.key : null;
  const handled = run.mode === "rules" ? "fixed rules" : `${run.mode === "single" ? "one AI agent" : "the supervisor team"} (${run.model})`;
  $("#top").replaceChildren(
    h("div", { className: "intro" },
      h("div", {},
        h("h2", { className: "sum" }, `${rs(total)} of tax credit is affected by ${run.cases.length} invoices that do not match`),
        h("p", { className: "sub" }, "This compares a company's purchase records with GSTR-2B, the list of what its suppliers reported to the tax department. Where they differ, it works out why and who has to act."),
        h("p", { className: "sub" }, `${run.stats.matched} of ${run.stats.invoices} purchase entries for ${month(run.stats.period)} matched on their own. `,
          run.status === "running" ? `Still working on ${left}.` : run.status === "stopped" ? `Stopped with ${left} left.` : `Unclear ones were handled by ${handled}.`,
          run.status === "recorded" && " All suppliers and invoices are made up."),
        run.stats.unchecked?.length > 0 && h("p", { className: "sub" }, `Not checked: ${run.stats.unchecked.join(", ")}.`),
        run.status === "stopped" && h("div", { className: "actions" }, h("button", { on: { click: async () => { await api(`/runs/${run.id}/resume`, { method: "POST" }); loadRun(run.id); } } }, "Continue this run"))),
      drafts.length > 0 && h("div", { className: "card todo" },
        h("h3", {}, waiting ? `${waiting} ${waiting === 1 ? "message needs" : "messages need"} your decision` : "Every message is decided"),
        h("p", {}, `${drafts.length - waiting} of ${drafts.length} done`),
        h("div", { className: "bar-track", "aria-hidden": "true" }, h("div", { style: { "--w": (drafts.length - waiting) / drafts.length } })),
        waiting > 0 && h("button", { on: { click: nextMessage } }, waiting === drafts.length ? "Start with the largest" : "Go to the next one"))),
    h("div", { className: "owners", role: "group", "aria-label": "Filter by who must act" }, Object.entries(OWNERS).map(([o, [label, color, hint]]) => {
      const l = all.filter((c) => c.owner === o), sum = l.reduce((a, c) => a + c.rupees, 0);
      const b = h("button", { className: "card owner", disabled: !l.length, style: { "--c": `var(${color})`, "--w": sum / (total || 1) }, on: { click: () => {
        filter = filter === o ? null : o; current = null; draw();
        say(filter ? `Showing ${listed().length} invoices: ${label}` : "Showing all invoices");
      } } },
        h("span", { className: "name" }, label), h("b", {}, rs(sum)),
        h("span", { className: "bar-track" }, h("span", {})),
        h("span", { className: "hint" }, `${l.length} ${l.length === 1 ? "invoice" : "invoices"}. ${hint}.`));
      b.setAttribute("aria-pressed", filter === o);
      b.dataset.key = o;
      return b;
    })));
  if (focused) $(`#top [data-key="${focused}"]`)?.focus({ preventScroll: true });
}
function nextMessage() {
  const l = done().filter((c) => c.draft_status === "waiting").sort((a, b) => b.rupees - a.rupees);
  if (!l.length) return;
  if (!listed().some((c) => c.id === l[0].id)) { filter = null; query = ""; $("#search").value = ""; }
  show = "waiting"; $("#show").value = show;
  current = l[0].id;
  drawTop(); drawList();
  open(l[0].id).then(() => { $("#case").focus({ preventScroll: true }); $(".read").scrollIntoView(); });
}
function drawList() {
  const list = $(".list"), scroll = list.scrollTop, l = listed();
  const focused = list.contains(document.activeElement) ? document.activeElement.dataset.key : null;
  const narrowed = filter || show !== "all" || query;
  $("#count").replaceChildren(`${l.length} ${l.length === 1 ? "invoice" : "invoices"}${filter ? `, ${OWNERS[filter][0].toLowerCase()}` : ""}, largest first `,
    ...(narrowed ? [h("button", { className: "link", on: { click: clearFilters } }, "Show all")] : []));
  list.replaceChildren(...l.map((c) => {
    const b = h("button", { style: { "--c": `var(${OWNERS[c.owner][1]})` }, on: { click: () => open(c.id) } },
      h("strong", {}, c.supplier), h("span", { className: "money" }, rs(c.rupees)), h("span", { className: "why" }, CAUSE[c.cause]),
      h("span", { className: "tag" }, OWNERS[c.owner][0]),
      c.draft_status && c.draft_status !== "waiting" && h("span", { className: "tag done" }, c.draft_status === "approved" ? "Approved" : "Rejected"));
    b.setAttribute("aria-current", c.id === current);
    b.dataset.key = c.id;
    return h("li", {}, b);
  }));
  if (!l.length) list.append(h("li", { className: "none" }, "No invoice fits this search."));
  list.scrollTop = scroll;
  if (focused) $(`.list [data-key="${focused}"]`)?.focus({ preventScroll: true });
  drawPlace();
}
function drawPlace() {
  const l = listed(), i = l.findIndex((c) => c.id === current);
  $("#place").textContent = i < 0 ? "" : `${i + 1} of ${l.length}`;
  $("#prev").disabled = i <= 0;
  $("#next").disabled = i < 0 || i === l.length - 1;
}

async function draw(polling) {
  const before = current;
  if (!listed().some((c) => c.id === current)) current = listed()[0]?.id || null;
  drawTop(); drawList();
  if (!current) return $("#case").replaceChildren(h("div", { className: "card" }, h("p", {}, run.status === "running" ? "The first invoices are on their way." : "Nothing to show here.")));
  // While a run is in progress, leave the open invoice alone so an edit is not lost.
  if (polling && before === current) return;
  await open(current, true);
}

async function open(id, quiet) {
  current = id;
  const c = await api(`/runs/${run.id}/cases/${id}`);
  if (current !== id) return;
  $("#case").replaceChildren(...detail(c));
  document.querySelectorAll(".list button").forEach((b) => b.setAttribute("aria-current", b.dataset.key === id));
  drawPlace();
  if (quiet) return;
  say(`Opened ${c.data.supplier_name}: ${CAUSE[c.cause]}`);
  const row = $(`.list [data-key="${id}"]`), list = $(".list");
  if (row && (row.offsetTop < list.scrollTop || row.offsetTop + row.offsetHeight > list.scrollTop + list.clientHeight)) list.scrollTop = row.offsetTop - 60;
  if (narrow()) { main.classList.add("reading"); $(".read").scrollIntoView(); $("#case").focus({ preventScroll: true }); }
  else if ($(".read").getBoundingClientRect().top < 0) $(".read").scrollIntoView();
}

const FIELDS = [["invoice_no", "Invoice no."], ["date", "Date"], ["supplier_gstin", "Supplier GSTIN"], ["taxable", "Taxable value"], ["igst", "IGST"], ["cgst", "CGST"], ["sgst", "SGST"]];
const clean = (s) => String(s).toUpperCase().replace(/[^A-Z0-9]/g, "");
// One row per field, so the two sides can be read straight across.
function compare(left, right, bills) {
  const pair = left.length === 1 && right.length === 1;
  const cols = [...(left.length ? left.map((r) => ["Our books", r]) : [["Our books", null, "Not in our purchase register"]]),
    ...(right.length ? right.map((r, i) => [right.length > 1 ? `GSTR-2B, invoice ${i + 1}` : "GSTR-2B", r]) : [["GSTR-2B", null, "Not reported in GSTR-2B"]]),
    ...bills.map((r) => ["The bill", r])];
  const fields = FIELDS.filter(([k]) => !["igst", "cgst", "sgst"].includes(k) || cols.some(([, r]) => r && r[k]));
  let diffs = 0;
  const rows = fields.map(([k, label], i) => {
    const [a, b] = [left[0], right[0]];
    const off = pair && k !== "date" && (typeof a[k] === "number" ? Math.abs(a[k] - b[k]) > 1 : clean(a[k]) !== clean(b[k]));
    if (off) diffs++;
    return h("tr", { className: off ? "off" : "" }, h("th", { scope: "row" }, label, off && h("span", { className: "tag" }, "Different")),
      cols.map(([, r, none]) => r ? h("td", {}, typeof r[k] === "number" ? rs(r[k], 2) : k === "date" ? day(r[k]) : r[k])
        : i === 0 && h("td", { className: "none", rowSpan: fields.length }, none)));
  });
  const missing = cols.find(([, r]) => !r);
  return h("section", { className: "card" },
    h("h3", {}, "Our books against GSTR-2B"),
    h("p", { className: "note" }, missing ? `${missing[2]}.` : right.length > 1 ? `One entry in our books, ${right.length} invoices in GSTR-2B.` : diffs ? `${diffs} ${diffs === 1 ? "field differs" : "fields differ"}.` : "Number, GSTIN and amounts agree."),
    h("div", { className: "scroll" }, h("table", {}, h("thead", {}, h("tr", {}, h("td", {}), cols.map(([t]) => h("th", { scope: "col" }, t)))), h("tbody", {}, rows))));
}
function proofLine(r) {
  if (r.source === "note") return [`“${r.text}” `, h("small", {}, `${r.author === "supplier" ? "Supplier" : "Our accounts team"}, ${day(r.date)} (${r.id})`)];
  if (r.source === "filing") return [r.status === "Not filed" ? `GSTR-1 for ${month(r.period)} is not filed. ` : `GSTR-1 for ${month(r.period)} was filed on ${day(r.filed_on)}. `, h("small", {}, `Filing record ${r.id}`)];
  const name = { books: "our purchase register", gstr2b: "GSTR-2B", credit_note: "GSTR-2B credit notes", ims: "IMS", bill: "the bills" }[r.source];
  return [`${r.invoice_no}, ${rs(r.taxable, 2)} plus tax ${rs(r.tax, 2)}${r.source === "ims" ? `, marked ${r.detail} by our team` : ""}. `, h("small", {}, `${r.id} in ${name}`)];
}
// Saved answers are shown as the model wrote them. Some hit the length limit, so mark where the text stops.
const cutOff = (t) => !t || /[.!?”"')]$/.test(t.trim()) ? t : `${t.trim()}… (the model's text was cut off here)`;
const law = (id) => id.replace(/^S /, "Section ").replace(/^Guide .*/, "the portal guidance");
const plain = (t) => String(t || "").replace(/\b[A-Z]+(?:_[A-Z]+)+\b/g, (k) => CAUSE[k] ? `“${CAUSE[k]}”` : k);
function stepLine(s) {
  const p = s.payload, bad = ["rejected", "objection", "escalated", "stopped"].includes(s.kind);
  const text = {
    brief: () => p.brief, finding: () => `${CAUSE[p.cause] || p.cause}. ${cutOff(p.reason) || ""}`,
    tool_request: () => "Asked for " + p.tools.map((t) => t.name.replaceAll("_", " ")).join(", "),
    results: () => "Returned " + p.results.map((r) => r.tool.replaceAll("_", " ")).join(", "),
    passed: () => "The cited rows support this answer.", rejected: () => plain(p.problem), agreed: () => "Looked at the records without seeing the first answer, and reached the same cause.",
    ignored: () => `Suggested “${CAUSE[p.cause] || p.cause}”, but the records do not support it, so it was ignored.`,
    objection: () => `Reached a different cause: ${CAUSE[p.cause] || p.cause}. ${cutOff(p.reason) || ""}`,
    decision: () => `${{ "first answer": "Kept the first answer", "second opinion": "Went with the second opinion", neither: "Passed it to a person" }[p.chose]}. ${cutOff(p.why) || ""}`,
    escalated: () => p.reason, stopped: () => p.reason, ready: () => "Had enough facts to answer.",
    cited: () => `${p.own_query ? "Searched" : "Searched with standard words"} “${p.query}”. ${p.fits ? `Chose ${law(p.cited)}.` : `${p.pick === "none" ? "Found no passage that fits" : `Chose ${law(p.pick)}, which does not fit this cause`}, so code used ${law(p.cited)}.`}`,
    reply: () => `“${p.text}”`,
    message: () => p.replaced_by_template ? `Draft had a problem (${p.replaced_by_template}), so the safe template was used.` : "Wrote the message.",
  }[s.kind];
  const who = s.actor[0].toUpperCase() + s.actor.slice(1);
  return h("li", { className: bad ? "bad" : "" }, h("b", {}, who + ": "), text ? text() : s.kind, " ",
    s.tokens ? h("small", {}, `${s.tokens.toLocaleString("en-IN")} tokens, ${s.seconds.toFixed(1)} s`) : null);
}
const card = (title, ...kids) => h("section", { className: "card" }, h("h3", {}, title), ...kids);
function detail(c) {
  const me = c.records[0], rest = c.records.slice(1);
  const right = me.source === "gstr2b" ? [me] : rest.filter((r) => r.source === "gstr2b" && (r.cited || c.data.related.includes(r.id)));
  const left = me.source === "books" ? [me] : [];
  const proof = c.records.filter((r) => r.cited && r.id !== me.id);
  const other = c.records.filter((r) => r.source === "note" && !r.cited);
  const ai = c.answered_by !== "rules";
  const lines = (l) => h("ul", { className: "proof" }, l.map((r) => h("li", {}, proofLine(r))));
  const why = (proof.length > 0 || other.length > 0 || (ai && c.finding.reason)) && card("Why",
    ai && c.finding.reason && h("p", { className: "reason" }, cutOff(c.finding.reason)),
    proof.length > 0 && [h("h4", {}, "Records that prove it"), lines(proof)],
    other.length > 0 && [h("h4", {}, "Other notes on file"), lines(other)]);
  const trace = h("details", { className: "card", open: traceOpen, on: { toggle: (e) => { traceOpen = e.target.open; } } },
    h("summary", {}, "How it was worked out ", h("small", {}, `${c.steps.length} ${c.steps.length === 1 ? "step" : "steps"}, ${ai ? `${c.tokens.toLocaleString("en-IN")} tokens` : "no AI used"}`)),
    h("ol", { className: "steps" }, c.steps.map(stepLine)));
  return [
    h("section", { className: "card head", style: { "--c": `var(${OWNERS[c.owner][1]})` } },
      h("div", {}, h("h2", {}, c.data.supplier_name), h("p", { className: "cause" }, CAUSE[c.cause]),
        h("p", { className: "note" }, h("span", { className: "tag" }, OWNERS[c.owner][0]), ` Worked out by ${BY[c.answered_by] || c.answered_by}`)),
      h("p", { className: "amount" }, h("b", {}, rs(c.rupees, 2)), "credit affected"),
      h("p", { className: "todo-line" }, h("b", {}, "What to do: "), c.info.next_step)),
    compare(left, right, c.records.filter((r) => r.source === "bill")),
    h("div", { className: "pair" }, why, c.draft && message(c)),
    c.cause === "INSUFFICIENT_EVIDENCE" && answer(c),
    c.law && lawCard(c),
    trace,
  ].filter(Boolean);
}
function lawCard(c) {
  const l = c.law, official = l.kind === "law";
  return card(official ? "The law behind it" : "The official guidance behind it",
    h("p", {}, h("a", { href: l.url, target: "_blank", rel: "noopener" }, l.source), official ? `, ${l.title[0].toLowerCase()}${l.title.slice(1)}` : ""),
    h("blockquote", {}, l.text),
    l.why && h("p", {}, h("b", {}, "Why the agent chose it: "), cutOff(l.why)),
    c.rules.length > 0 && official && h("p", {}, h("b", {}, "Related guidance: "), c.rules[0].text + " ", h("a", { href: c.rules[0].url, target: "_blank", rel: "noopener" }, c.rules[0].source)),
    h("p", { className: "note" }, official ? `Official text from the tax department's site, copied on ${day(l.fetched)}. ` : "A summary. The Act and Rules do not cover this. ",
      l.picked_by === "agent" ? "An agent searched for it and code checked that it fits this cause. " : "Picked by code from a fixed list. ", "Not tax advice."));
}
// A person types in what came back by mail or phone, and the case is looked at again.
function answer(c) {
  if (run.status === "recorded") return card("When the supplier answers", h("p", {}, "In the installed app you add the reply here, and the case is worked out again with it. This saved copy cannot do that."));
  const text = h("textarea", { className: "short", required: true });
  text.setAttribute("aria-label", "The reply");
  const from = h("select", {}, h("option", { value: "supplier" }, "The supplier"), h("option", { value: "our accounts team" }, "Our accounts team"));
  const err = h("p", { className: "error", role: "alert" });
  const b = h("button", { type: "button", on: { click: async () => {
    b.disabled = true; err.textContent = "";
    try {
      await api(`/runs/${run.id}/cases/${c.id}/reply`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text: text.value, author: from.value }) });
      say("Reply saved. Checking this invoice again.");
      await settled(c.id);
    } catch (e) { err.textContent = e.message; b.disabled = false; }
  } } }, "Add reply and check again");
  return card("Got an answer?", h("p", { className: "note" }, "Paste what they wrote. It is treated as a claim to check, not as an order."),
    h("label", {}, "Who answered? ", from), text, err, h("div", { className: "actions" }, b));
}
async function settled(id) {
  for (;;) {
    run = await api(`/runs/${run.id}`);
    if (run.status !== "running") break;
    await new Promise((r) => setTimeout(r, 700));
  }
  filter = null; show = "all"; query = ""; $("#show").value = "all"; $("#search").value = "";
  current = id;
  await draw();
  $("#case").focus({ preventScroll: true });
  const c = run.cases.find((x) => x.id === id);
  say(`Checked again: ${CAUSE[c.cause]}`);
}
function message(c) {
  const asking = c.cause === "INSUFFICIENT_EVIDENCE";
  const box = h("textarea", { value: c.draft, disabled: c.draft_status !== "waiting" });
  box.setAttribute("aria-label", "Message to the supplier");
  const err = h("p", { className: "error", role: "alert" });
  const send = (decision) => async () => {
    try {
      await api(`/runs/${run.id}/cases/${c.id}/decision`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ decision, text: box.value }) });
      await loadRun(run.id);
      say(decision === "approved" ? "Message approved. Saved, not sent." : "Message rejected.");
      $(".stamp")?.focus({ preventScroll: true });
    } catch (e) { err.textContent = e.message; }
  };
  const more = done().some((x) => x.draft_status === "waiting");
  return card(asking ? "Question to the supplier" : "Message to the supplier", box, err,
    c.draft_status === "waiting"
      ? [h("div", { className: "actions" }, h("button", { on: { click: send("approved") } }, "Approve message"), h("button", { className: "plain", on: { click: send("rejected") } }, "Reject message")),
        h("p", { className: "note" }, "You can edit it first. This demo saves your decision and never sends anything.")]
      : h("div", { className: "actions" }, h("p", { className: `stamp ${c.draft_status}`, tabIndex: -1 }, c.draft_status === "approved" ? "Approved. Saved, not sent." : "Rejected."),
        more && h("button", { on: { click: nextMessage } }, "Go to the next message")));
}

const dialog = $("#new");
async function begin(call) {
  $("#upload-error").textContent = "";
  try { const r = await call(); dialog.close(); await loadRuns(r.id); } catch (e) { $("#upload-error").textContent = e.message; if (!dialog.open) dialog.showModal(); }
}
const sample = (mode) => begin(() => api(`/runs/sample?mode=${mode}`, { method: "POST" }));
const mode = () => $("input[name=mode]:checked").value;
const label = () => { $("#theme").textContent = document.documentElement.dataset.theme === "dark" ? "Light mode" : "Dark mode"; };
$("#theme").onclick = () => {
  const t = document.documentElement.dataset.theme = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
  try { localStorage.setItem("theme", t); } catch {} // blocked storage only means the choice is not remembered
  label();
};
label();
$("#open-new").onclick = () => dialog.showModal();
$("#close-new").onclick = () => dialog.close();
$("#use-sample").onclick = () => sample(mode());
$("#runs").onchange = (e) => loadRun(e.target.value);
$("#upload").onsubmit = (e) => {
  e.preventDefault();
  const body = new FormData();
  for (const f of $("#files").files) body.append("files", f);
  if (![...body].length) { $("#upload-error").textContent = "Choose the files first."; return; }
  begin(() => api(`/runs?mode=${mode()}`, { method: "POST", body }));
};
(async () => {
  health = await api("/health");
  if (!health.model) { $("#nomodel").hidden = false; document.querySelectorAll("input[name=mode]:not([value=rules])").forEach((i) => (i.disabled = true)); }
  if (window.SNAPSHOT) {
    $("#nomodel").textContent = "This page is a saved copy of two test runs, so it cannot check files. Install the app to do that (see the README).";
    ["#check", "#use-sample", "#files"].forEach((s) => ($(s).disabled = true));
    document.querySelectorAll("input[name=mode]").forEach((i) => (i.disabled = true));
  }
  await loadRuns();
})().catch((e) => main.replaceChildren(h("p", { className: "error" }, e.message)));
