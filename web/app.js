"use strict";
const $ = (s, el = document) => el.querySelector(s);
const main = $("#main");
const OWNERS = {
  supplier: ["Supplier must fix", "--supplier"],
  us: ["We must fix", "--us"],
  nobody: ["Wait or accept", "--nobody"],
  human: ["Needs a person to check", "--human"],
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
const rs = (n, d = 0) => "₹" + Number(n || 0).toLocaleString("en-IN", { minimumFractionDigits: d, maximumFractionDigits: d });
let run = null, filter = null, current = null, timer = null, health = {};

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
  main.replaceChildren(h("section", { className: "empty" }, h("h2", {}, "Find the tax credit that is stuck"),
    h("p", {}, "Compare your purchase register with GSTR-2B. Each mismatch gets a cause, the rows that prove it, and a message to the supplier when they are the one who must act."),
    h("div", { className: "actions" }, h("button", { on: { click: () => sample("rules") } }, "Try it with sample files"))));
}
async function loadRun(id) {
  clearTimeout(timer);
  const same = run && run.id === id;
  run = await api(`/runs/${id}`);
  if (!same) { filter = null; current = null; }
  draw();
  if (run.status === "running") timer = setTimeout(() => loadRun(id), 1500);
}

function draw() {
  const done = run.cases.filter((c) => c.status === "done");
  const total = done.reduce((a, c) => a + (c.rupees || 0), 0);
  const left = run.cases.length - done.length;
  const byOwner = Object.keys(OWNERS).map((o) => [o, done.filter((c) => c.owner === o)]).filter(([, l]) => l.length);
  const shown = done.filter((c) => !filter || c.owner === filter).sort((a, b) => b.rupees - a.rupees);
  const scroll = $(".list")?.scrollTop || 0;
  const asked = done.filter((c) => c.draft_status === "waiting").length;
  main.replaceChildren(
    h("section", {},
      h("p", { className: "sum" }, `${rs(total)} of tax credit is affected by ${run.cases.length} invoices that do not match`),
      h("p", { className: "sub" }, `${run.stats.matched} of ${run.stats.invoices} purchase entries for ${run.stats.period} matched on their own. `,
        run.status === "running" ? `Still working on ${left}.` : run.status === "stopped" ? `Stopped with ${left} left.` :
          `Unclear ones were handled by ${run.mode === "rules" ? "fixed rules" : `${run.mode === "single" ? "one AI agent" : "the supervisor team"} (${run.model})`}. ${asked} messages wait for your decision.`, run.status === "recorded" && " All suppliers and invoices are made up."),
      run.status === "stopped" && h("div", { className: "actions" }, h("button", { on: { click: async () => { await api(`/runs/${run.id}/resume`, { method: "POST" }); loadRun(run.id); } } }, "Continue this run")),
      h("div", { className: "split", role: "group", "aria-label": "Filter by who must act" }, byOwner.map(([o, l]) => {
        const sum = l.reduce((a, c) => a + c.rupees, 0);
        const b = h("button", { style: { "--w": Math.max(sum / (total || 1), .08), "--c": `var(${OWNERS[o][1]})` }, on: { click: () => { filter = filter === o ? null : o; draw(); } } },
          h("b", {}, rs(sum)), `${OWNERS[o][0]} (${l.length})`);
        b.setAttribute("aria-pressed", filter === o);
        return b;
      }))),
    h("section", { className: "work" },
      h("ul", { className: "list", "aria-label": "Mismatched invoices" }, shown.map((c) => {
        const b = h("button", { style: { "--c": `var(${OWNERS[c.owner][1]})` }, on: { click: () => open(c.id) } },
          h("strong", {}, c.supplier), h("span", {}, rs(c.rupees)),
          h("small", {}, CAUSE[c.cause] + (c.draft_status === "approved" ? ", message approved" : c.draft_status === "rejected" ? ", message rejected" : "")));
        b.setAttribute("aria-current", c.id === current);
        return h("li", {}, b);
      })),
      h("article", { className: "case", id: "case" })));
  $(".list").scrollTop = scroll;
  if (!shown.some((c) => c.id === current)) current = shown[0]?.id;
  if (current) open(current, true);
}

async function open(id, quiet) {
  current = id;
  document.querySelectorAll(".list button").forEach((b, i) => b.setAttribute("aria-current", false));
  const c = await api(`/runs/${run.id}/cases/${id}`);
  if (current !== id) return;
  const idx = run.cases.filter((x) => x.status === "done" && (!filter || x.owner === filter)).sort((a, b) => b.rupees - a.rupees).findIndex((x) => x.id === id);
  document.querySelectorAll(".list button")[idx]?.setAttribute("aria-current", true);
  $("#case").replaceChildren(...detail(c));
  if (!quiet && matchMedia("(max-width: 820px)").matches) $("#case").scrollIntoView();
}

const FIELDS = [["invoice_no", "Invoice no."], ["date", "Date"], ["supplier_gstin", "Supplier GSTIN"], ["taxable", "Taxable value"], ["igst", "IGST"], ["cgst", "CGST"], ["sgst", "SGST"]];
const clean = (s) => String(s).toUpperCase().replace(/[^A-Z0-9]/g, "");
function leaf(title, rows, other, none) {
  return h("div", { className: "leaf" }, h("h3", {}, title), rows.length ? rows.map((r) => h("dl", {}, FIELDS.flatMap(([k, label]) => {
    if (["igst", "cgst", "sgst"].includes(k) && !r[k] && !(other && other[k])) return [];
    const num = typeof r[k] === "number";
    const off = other && (num ? Math.abs(r[k] - other[k]) > 1 : clean(r[k]) !== clean(other[k])) && k !== "date";
    return [h("dt", {}, label), h("dd", { className: off ? "off" : "" }, h("span", { title: off ? "Differs from the other side" : "" }, num ? rs(r[k], 2) : r[k]))];
  }))) : h("p", { className: "none" }, none));
}
function proofLine(r) {
  if (r.source === "note") return [`“${r.text}” `, h("small", {}, `${r.author === "supplier" ? "Supplier" : "Our accounts team"}, ${r.date} (${r.id})`)];
  if (r.source === "filing") return [r.status === "Not filed" ? `GSTR-1 for ${r.period} is not filed. ` : `GSTR-1 for ${r.period} was filed on ${r.filed_on}. `, h("small", {}, `Filing record ${r.id}`)];
  const name = { books: "our purchase register", gstr2b: "GSTR-2B", credit_note: "GSTR-2B credit notes", ims: "IMS" }[r.source];
  return [`${r.invoice_no}, ${rs(r.taxable, 2)} plus tax ${rs(r.tax, 2)}${r.source === "ims" ? `, marked ${r.detail} by our team` : ""}. `, h("small", {}, `${r.id} in ${name}`)];
}
function stepLine(s) {
  const p = s.payload, bad = ["rejected", "objection", "escalated", "stopped"].includes(s.kind);
  const text = {
    brief: () => p.brief, finding: () => `${CAUSE[p.cause] || p.cause}. ${p.reason || ""}`,
    tool_request: () => "Asked for " + p.tools.map((t) => t.name.replaceAll("_", " ")).join(", "),
    results: () => "Returned " + p.results.map((r) => r.tool.replaceAll("_", " ")).join(", "),
    passed: () => "The cited rows support this answer.", rejected: () => p.problem, agreed: () => "Looked at the records without seeing the first answer, and reached the same cause.",
    ignored: () => `Suggested “${CAUSE[p.cause] || p.cause}”, but the records do not support it, so it was ignored.`,
    objection: () => `Reached a different cause: ${CAUSE[p.cause] || p.cause}. ${p.reason || ""}`,
    decision: () => `${{ "first answer": "Kept the first answer", "second opinion": "Went with the second opinion", neither: "Passed it to a person" }[p.chose]}. ${p.why || ""}`,
    escalated: () => p.reason, stopped: () => p.reason, ready: () => "Had enough facts to answer.",
    message: () => p.replaced_by_template ? `Draft had a problem (${p.replaced_by_template}), so the safe template was used.` : "Wrote the message.",
  }[s.kind];
  const who = s.actor[0].toUpperCase() + s.actor.slice(1);
  return h("li", { className: bad ? "bad" : "" }, h("b", {}, who + ": "), text ? text() : s.kind, " ",
    s.tokens ? h("small", {}, `${s.tokens.toLocaleString("en-IN")} tokens, ${s.seconds.toFixed(1)} s`) : null);
}
function detail(c) {
  const me = c.records[0], rest = c.records.slice(1);
  const right = me.source === "gstr2b" ? [me] : rest.filter((r) => r.source === "gstr2b" && (r.cited || c.data.related.includes(r.id)));
  const left = me.source === "books" ? [me] : [];
  const pair = left.length === 1 && right.length === 1;
  const proof = c.records.filter((r) => r.cited && r.id !== me.id);
  const other = c.records.filter((r) => r.source === "note" && !r.cited);
  const out = [
    h("h2", {}, `${c.data.supplier_name}: ${CAUSE[c.cause].toLowerCase().replace("gstr-1", "GSTR-1").replace("gstin", "GSTIN").replace(" ims", " IMS")}`),
    h("p", { className: "next" }, c.info.next_step, " ", h("b", {}, c.rupees ? `${rs(c.rupees, 2)} of credit is affected.` : "No credit is affected.")),
    h("div", { className: "book" }, leaf("Our books", left, pair ? right[0] : null, "Not in our purchase register."), leaf("GSTR-2B", right, pair ? left[0] : null, "Not reported in GSTR-2B.")),
  ];
  if (c.finding.reason && c.answered_by !== "rules") out.push(h("p", { className: "next" }, c.finding.reason));
  if (proof.length) out.push(h("section", { className: "block" }, h("h3", {}, "What proves it"), h("ul", { className: "proof" }, proof.map((r) => h("li", {}, proofLine(r))))));
  if (other.length) out.push(h("section", { className: "block" }, h("h3", {}, "Other notes on file"), h("ul", { className: "proof" }, other.map((r) => h("li", {}, proofLine(r))))));
  if (c.draft) out.push(message(c));
  if (c.rules.length) out.push(h("section", { className: "block" }, h("h3", {}, "The rule behind it"), h("ul", { className: "proof" }, c.rules.map((r) => h("li", {}, r.text + " ", h("a", { href: r.url, target: "_blank", rel: "noopener" }, r.source))))));
  out.push(h("details", { className: "block" }, h("summary", {}, `How it was worked out (${c.steps.length} ${c.steps.length === 1 ? "step" : "steps"})`), h("ol", { className: "steps" }, c.steps.map(stepLine))));
  return out;
}
function message(c) {
  const box = h("textarea", { value: c.draft, disabled: c.draft_status !== "waiting" });
  box.setAttribute("aria-label", "Message to the supplier");
  const err = h("p", { className: "error", role: "alert" });
  const send = (decision) => async () => {
    try {
      await api(`/runs/${run.id}/cases/${c.id}/decision`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ decision, text: box.value }) });
      await loadRun(run.id);
    } catch (e) { err.textContent = e.message; }
  };
  return h("section", { className: "block" }, h("h3", {}, "Message to the supplier"), box, err,
    c.draft_status === "waiting"
      ? h("div", { className: "actions" }, h("button", { on: { click: send("approved") } }, "Approve message"), h("button", { className: "plain", on: { click: send("rejected") } }, "Reject message"), h("small", {}, "This demo saves your decision. It never sends anything."))
      : h("p", { className: `stamp ${c.draft_status}` }, c.draft_status === "approved" ? "Approved. Saved, not sent." : "Rejected."));
}

const dialog = $("#new");
async function begin(call) {
  $("#upload-error").textContent = "";
  try { const r = await call(); dialog.close(); await loadRuns(r.id); } catch (e) { $("#upload-error").textContent = e.message; if (!dialog.open) dialog.showModal(); }
}
const sample = (mode) => begin(() => api(`/runs/sample?mode=${mode}`, { method: "POST" }));
const mode = () => $("input[name=mode]:checked").value;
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
  await loadRuns();
})().catch((e) => main.replaceChildren(h("p", { className: "error" }, e.message)));
