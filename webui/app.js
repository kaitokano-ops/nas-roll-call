"use strict";

const APP = "nas-roll-call";
const API = "/v2/proxy/" + APP + "/api/";
const HELP = "@HELP_URL@";
const PRIVACY = "@PRIVACY_URL@";
const VERSION = "@VERSION@";
const AREAS = ["volumes", "raid", "folders", "apps", "services", "ports", "containers",
  "network", "sharing", "ssh", "firewall"];
const CHECKS_UPDATE = ["drives", "encrypted", "backup", "rights", "vpn", "media", "smart", "shares", "cron", "usb", "containers"];
const CHECKS_RESTART = ["drives", "encrypted", "usb", "containers"];

let view = null;          // what the service last told us
let tab = "call";
let shown = null;         // an opened comparison in "lists" or "past"
let busy = false;
let mask = true;
let language = pickLanguage();

// ---------------------------------------------------------------- words

function pickLanguage() {
  let saved = "";
  try { saved = localStorage.getItem(APP + ".language") || ""; } catch (error) { /* not allowed here */ }
  if (STRINGS[saved]) return saved;
  const wanted = (navigator.languages || [navigator.language || "en"]).map((l) => l.toLowerCase());
  for (const one of wanted) {
    if (one.startsWith("zh")) return "zh";
    if (one.startsWith("en")) return "en";
  }
  return "en";
}

function t(key, facts) {
  let text = STRINGS[language][key];
  if (text === undefined) text = STRINGS.en[key];
  if (text === undefined) return key;
  return text.replace(/\{(\w+)\}/g, (whole, name) => (facts && facts[name] !== undefined ? String(facts[name]) : whole));
}

function many(key, n, facts) {
  const text = Object.assign({ n }, facts);
  if (n === 0 && STRINGS.en[key + "_0"]) return t(key + "_0", text);
  if (n === 1 && STRINGS.en[key + "_1"]) return t(key + "_1", text);
  return t(STRINGS.en[key + "_n"] ? key + "_n" : key, text);
}

function when(seconds) {
  const date = new Date(seconds * 1000);
  const options = { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" };
  if (date.getFullYear() !== new Date().getFullYear()) options.year = "numeric";
  return new Intl.DateTimeFormat(language === "zh" ? "zh-CN" : "en-GB", options).format(date);
}

function size(bytes) {
  const units = ["B", "KB", "MB", "GB", "TB", "PB"];
  let step = 0;
  while (bytes >= 1000 && step < units.length - 1) { bytes /= 1000; step += 1; }
  return (bytes >= 100 || step === 0 ? Math.round(bytes) : bytes.toFixed(1)) + " " + units[step];
}

function minutes(seconds) {
  return many("minutes", Math.max(1, Math.ceil(seconds / 60)));
}

/** "docker-engine.service" becomes "Docker engine", "DockerEngine" becomes "Docker Engine". */
function plain(name) {
  const short = String(name || "").replace(/\.service$/, "").replace(/([a-z])([A-Z])/g, "$1 $2");
  const words = short.replace(/[-_]+/g, " ").trim();
  return (words.charAt(0).toUpperCase() + words.slice(1)).replace(/^Php fpm ?/, "PHP ");
}

/** The app comes first. Its service is named only when it is called differently. */
function serviceName(unit, app) {
  if (!app) return String(unit).replace(/\.service$/, "");
  const own = plain(unit);
  const owner = plain(app);
  const squeeze = (text) => text.toLowerCase().replace(/[^a-z0-9]/g, "");
  return squeeze(owner).includes(squeeze(own)) || squeeze(own).startsWith(squeeze(owner)) ? owner : owner + " (" + own + ")";
}

function title(change) {
  const facts = Object.assign({}, change.facts);
  let name = change.name;
  let key = "c_" + change.area + "_" + change.kind;
  if (change.area === "apps") name = plain(name);
  if (change.area === "services") name = serviceName(name, facts.app);
  if (change.area === "sharing") name = name.toUpperCase().replace("WEBDAV", "WebDAV").replace("RSYNC", "rsync");
  if (change.area === "volumes") {
    for (const one of ["was", "now", "free"]) if (typeof facts[one] === "number") facts[one] = size(facts[one]);
  }
  if (change.area === "ports") {
    if (change.kind === "closed" && facts.service) key += "_of";
    else if (change.kind === "closed" && facts.maybe) key += "_maybe";
    if (change.kind === "taken" && facts.was && facts.now) key += "_of";
    if (change.kind === "opened" && facts.service) key += "_of";
    for (const one of ["service", "was", "now"]) if (facts[one]) facts[one] = plain(facts[one]);
  }
  if (change.area === "network" && change.kind === "gateway" && !facts.now) key += "_none";
  facts.name = name;
  return change.area === "containers" ? many(key, facts.count || facts.was, facts) : t(key, facts);
}

function advice(change) {
  if (!change.hint) return "";
  const key = change.hint === "port_taken" && change.facts.tos ? "h_port_taken_tos" : "h_" + change.hint;
  return t(key, change.facts);
}

// ---------------------------------------------------------------- talking to the service

class Trouble extends Error {}

function cookie(name) {
  const start = name + "=";
  const found = document.cookie.split(";").map((c) => c.trim()).find((c) => c.startsWith(start));
  return found ? found.slice(start.length) : "";
}

async function ask(path, body) {
  const headers = { "X-Csrf-Token": cookie("X-Csrf-Token"), "X-Roll-Call": "1" };
  const options = { method: body ? "POST" : "GET", credentials: "include", headers, cache: "no-store" };
  if (body) {
    headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(body);
  }
  let answer;
  try {
    answer = await fetch(API + path, options);
  } catch (error) {
    throw new Trouble("no_service");
  }
  // TOS may answer in place of the service: with its sign-in page, or with a
  // short note that still has the status 200.
  const type = answer.headers.get("Content-Type") || "";
  if (answer.status === 401) throw new Trouble("signed_out");
  if (answer.status === 403) throw new Trouble("forbidden");
  if (!type.includes("json")) throw new Trouble(answer.redirected ? "signed_out" : "no_service");
  const content = await answer.json().catch(() => null);
  if (!content) throw new Trouble("no_service");
  if (content.ok === true) return content.data;
  if (content.is_login === false || content.code_num === 117) throw new Trouble("signed_out");
  if (content.code_num === 97) throw new Trouble("forbidden");
  if (content.error) throw new Trouble(content.error);
  throw new Trouble("no_service");
}

function showTrouble(code) {
  const box = document.getElementById("trouble");
  box.replaceChildren();
  box.hidden = !code;
  if (!code) return;
  box.append(t(STRINGS.en["err_" + code] ? "err_" + code : "err_other"));
  if (code === "signed_out") {
    box.append(button("err_sign_in", () => { window.top.location.href = "/"; }));
  }
}

async function refresh() {
  try {
    const fresh = await ask("state");
    const same = JSON.stringify(strip(fresh)) === JSON.stringify(strip(view));
    view = fresh;
    showTrouble(fresh.trouble ? "disk_now" : fresh.blind ? "blind" : "");
    if (!same) draw();
  } catch (error) {
    showTrouble(error.message);
    if (error.message === "forbidden" || error.message === "signed_out") {
      view = null;
      document.getElementById("main").replaceChildren();
    }
  }
}

/** Everything except the running clocks, to redraw only when something changed. */
function strip(content) {
  if (!content) return content;
  const copy = JSON.parse(JSON.stringify(content));
  delete copy.now;
  if (copy.latest) delete copy.latest.system.uptime;
  if (copy.call && copy.call.next_in !== null) copy.call.next_in = Math.ceil(copy.call.next_in / 60);
  return copy;
}

/** Do something for a button or a box. What comes in the meantime waits for its turn. */
let turn = Promise.resolve();
function act(work, done) {
  turn = turn.catch(() => {}).then(() => doNow(work, done));
  return turn;
}

async function doNow(work, done) {
  busy = true;
  document.body.setAttribute("aria-busy", "true");
  const buttons = () => document.querySelectorAll("main button, dialog button");
  for (const one of buttons()) one.disabled = true;
  try {
    await work();
    if (done) toast(t(done));
  } catch (error) {
    if (!(error instanceof Trouble)) throw error;
    if (["signed_out", "forbidden", "no_service"].includes(error.message)) showTrouble(error.message);
    else toast(t(STRINGS.en["err_" + error.message] ? "err_" + error.message : "err_other"));
  } finally {
    busy = false;
    document.body.removeAttribute("aria-busy");
    for (const one of buttons()) one.disabled = false;
    await refresh();
    draw();
  }
}

// ---------------------------------------------------------------- small building blocks

function el(name, attributes, ...children) {
  const node = document.createElement(name);
  for (const [key, value] of Object.entries(attributes || {})) {
    if (value === undefined || value === null || value === false) continue;
    if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else node.setAttribute(key, value === true ? "" : value);
  }
  node.append(...children.flat().filter((c) => c !== null && c !== undefined && c !== ""));
  return node;
}

function button(key, onclick, style) {
  return el("button", { type: "button", class: "button " + (style || ""), onclick }, t(key));
}

function link(key, onclick, style) {
  return el("button", { type: "button", class: "link " + (style || ""), onclick }, t(key));
}

let toastTimer = 0;
function toast(text) {
  const box = document.getElementById("toast");
  box.textContent = text;
  box.classList.add("on");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => box.classList.remove("on"), 3500);
}

function openDialog(...content) {
  const box = document.getElementById("dialog");
  box.replaceChildren(...content);
  const head = box.querySelector("h2");
  if (head) { head.id = "dialog-title"; box.setAttribute("aria-labelledby", "dialog-title"); }
  if (!box.open) box.showModal();
}

function closeDialog() { document.getElementById("dialog").close(); }

function confirmFirst(head, text, yes, work, style) {
  openDialog(el("h2", {}, t(head)), el("p", {}, text),
    el("div", { class: "do" }, button("cancel", closeDialog),
      button(yes, () => { closeDialog(); act(work); }, style || "main")));
}

// ---------------------------------------------------------------- reading a result

/** Sorts one comparison into what the page shows. */
function sortOut(result, aside) {
  const put = new Set(aside || []);
  const children = {};
  for (const change of result.changes) {
    if (change.under) (children[change.under] = children[change.under] || []).push(change);
  }
  const top = result.changes.filter((c) => !c.under);
  return {
    children,
    open: top.filter((c) => c.level !== "note" && !put.has(c.key)),
    aside: top.filter((c) => c.level !== "note" && put.has(c.key)),
    notes: top.filter((c) => c.level === "note"),
  };
}

function tally(result, sorted) {
  const total = Math.min(result.called, 160);
  if (!total) return null;
  const scale = total / result.called;
  const away = result.called - result.present;
  const risk = Math.min(away, sorted.open.filter((c) => c.level === "alarm").length);
  const marksAway = away ? Math.max(1, Math.round(away * scale)) : 0;
  const marksRisk = Math.min(marksAway, risk);
  const row = el("div", { class: "tally", "aria-hidden": "true" });
  for (let i = 0; i < total; i += 1) {
    const place = total - i;
    row.append(el("i", { class: place <= marksRisk ? "risk" : place <= marksAway ? "away" : null }));
  }
  return row;
}

function entry(change, children, tool, past) {
  const kids = children[change.key] || [];
  return el("li", { class: "entry " + change.level },
    change.level === "alarm" ? el("span", { class: "level" }, t("level_alarm")) : null,
    el("div", {}, el("h3", {}, title(change)), !past && advice(change) ? el("p", {}, advice(change)) : null),
    tool || null,
    kids.length ? el("details", {},
      el("summary", {}, many("belongs", kids.length)),
      el("ul", { class: "plain" }, kids.map((kid) => el("li", {}, title(kid))))) : null);
}

function quietList(head, text, rows) {
  if (!rows.length) return null;
  return el("section", { class: "block" }, el("h2", {}, t(head)), text ? el("p", {}, t(text)) : null,
    el("ul", { class: "plain" }, rows));
}

function notesBlock(sorted, past) {
  if (!sorted.notes.length) return null;
  return el("details", { class: "block" },
    el("summary", {}, t("notes_title") + " (" + sorted.notes.length + ")"),
    el("ul", { class: "plain" }, sorted.notes.map((note) =>
      el("li", {}, title(note), !past && advice(note) ? el("small", {}, advice(note)) : null))));
}

function blindBlock(result) {
  return quietList("blind_title", "blind_text", result.blind.map((one) =>
    el("li", {}, t("area_" + one.area) + (one.name ? " – " + one.name : "") + ": " + t("blind_" + one.when),
      el("small", {}, t("why_" + one.why)))));
}

// ---------------------------------------------------------------- the pages

function draw() {
  document.documentElement.lang = language === "zh" ? "zh-CN" : "en";
  document.title = t("app");
  document.getElementById("brand").textContent = t("app");
  const tabs = document.getElementById("tabs");
  const names = ["call", "lists", "past", "settings"];
  tabs.replaceChildren(...names.map((name) => el("button", {
    type: "button", role: "tab", "aria-selected": String(tab === name),
    onclick: () => { tab = name; shown = null; draw(); document.getElementById("main").scrollTop = 0; },
  }, t("tab_" + name))));
  const main = document.getElementById("main");
  const machine = document.getElementById("machine");
  if (!view) { main.replaceChildren(el("p", { class: "lead" }, t("loading"))); return; }
  const system = view.latest ? view.latest.system : {};
  machine.textContent = [system.model, system.tos_version && "TOS " + system.tos_version].filter(Boolean).join(" · ");
  const open = [...main.querySelectorAll("details[open] > summary")].map((s) => s.textContent);
  const place = main.scrollTop;
  const pages = { call: callPage, lists: listsPage, past: pastPage, settings: settingsPage };
  const kept = keepTyping();
  main.replaceChildren(pages[tab]());
  for (const one of main.querySelectorAll("details > summary")) {
    if (open.includes(one.textContent)) one.parentNode.open = true;
  }
  kept();
  main.scrollTop = place;
}

/** Keep what the owner is typing (the note) and the focus when the page is redrawn. */
function keepTyping() {
  const note = document.getElementById("note");
  const text = note ? note.value : "";
  const inside = note && document.activeElement === note;
  return () => {
    const fresh = document.getElementById("note");
    if (fresh) { fresh.value = text; if (inside) fresh.focus(); }
  };
}

function callPage() {
  if (!view.latest) return el("p", { class: "lead" }, t(view.lists.length ? "next_look" : "first_look"));
  return view.call ? openCall() : quiet();
}

function quiet() {
  const last = view.lists[0];
  return el("div", { class: "sheet" },
    el("div", {},
      el("h1", {}, view.unread ? t("unread_title") : t("quiet_title")),
      el("p", { class: "lead" }, view.unread ? t("unread_sub") : t("quiet_sub")),
      view.foreign ? el("p", { class: "early" }, t("foreign_lists")) : null,
      el("p", { class: "facts" }, last && last.taken_at ? el("span", {}, t("quiet_last", { when: when(last.taken_at) })) : null,
        el("span", {}, t("looked", { when: when(view.latest.taken_at) }))),
      el("section", { class: "block" }, el("p", {}, t("quiet_how"))),
      el("section", { class: "block" },
        el("h2", {}, t("save_title")),
        el("p", {}, t("save_text")),
        el("label", { class: "field" }, el("span", {}, t("save_note")),
          el("input", { type: "text", id: "note", maxlength: 120, placeholder: t("save_note_hint") })),
        el("p", { class: "field" }, button("save_button", () => {
          const note = document.getElementById("note").value;
          act(async () => { await ask("save", { note }); document.getElementById("note").value = ""; }, "saved");
        }, "main")))),
    el("aside", {}, el("section", {}, el("h2", {}, t("on_list")), areaTable(false))));
}

function areaTable(withReasons) {
  return el("dl", { class: "areas" }, AREAS.map((area) => {
    const one = view.latest.areas[area];
    let text = String(one.count);
    if (one.status === "absent") text = t("not_on_nas");
    else if (one.status !== "ok") text = t("cannot_see");
    else if (withReasons) text = t("seen_ok");
    else if (one.on !== undefined) text = t(one.on ? "is_on" : "is_off");
    const reason = (why) => (withReasons && why ? " – " + t("why_" + why) : "");
    if (one.status === "unreadable") text += reason(one.why);
    for (const [volume, why] of Object.entries(one.closed || {})) text += " · " + volume + ": " + t("cannot_see") + reason(why);
    return el("div", {}, el("dt", {}, t("area_" + area)), el("dd", {}, text));
  }));
}

function openCall() {
  const call = view.call;
  // While the NAS settles after one more restart, an older result says nothing.
  const result = call.fresh ? call.result : null;
  if (!result) return waiting(call);
  const sorted = sortOut(result, call.aside);
  const n = sorted.open.length;
  const back = call.back.filter((b) => !b.under);
  const checks = call.updated ? CHECKS_UPDATE : CHECKS_RESTART;
  const early = call.stage === "waiting" ? "early" : call.stage === "first" ? "early_first" : null;
  return el("div", { class: "sheet" },
    el("div", {},
      el("h1", {}, !n && (sorted.aside.length || call.dark || result.present < result.called)
        ? t("missing_none_open") : many("missing", n)),
      callFacts(call, result),
      n ? null : el("p", { class: "lead" }, t("missing_0_sub")),
      call.all_there ? el("p", {}, t(call.over ? "over" : "leave_it")) : null,
      call.dark ? el("p", { class: "early" }, many("dark", call.dark)) : null,
      !call.all_there && view.now - call.opened_at > 24 * 3600
        ? el("p", { class: "early" }, t("open_long", { when: when(call.opened_at) })) : null,
      view.foreign ? el("p", { class: "early" }, t("foreign_lists")) : null,
      tally(result, sorted),
      el("p", { class: "count" }, t("of_all", { present: result.present, called: result.called })),
      early ? el("p", { class: "early" }, t(early, { min: minutes(call.next_in) })) : null,
      n ? el("ul", { class: "entries" }, sorted.open.map((change) => entry(change, sorted.children,
        button("aside", () => act(() => ask("aside", { key: change.key, on: true })))))) : null,
      quietList("back_title", "back_text", back.map((b) =>
        el("li", {}, backTitle(b), el("small", {}, when(b.back_at))))),
      sorted.aside.length ? el("section", { class: "block" }, el("h2", {}, t("aside_title")),
        el("ul", { class: "entries" }, sorted.aside.map((change) => el("li", { class: "entry aside" },
          el("h3", {}, title(change)),
          link("aside_undo", () => act(() => ask("aside", { key: change.key, on: false }))))))) : null,
      blindBlock(result),
      notesBlock(sorted)),
    el("aside", {},
      el("section", { class: "steps" },
        call.over ? null : button("again", () => act(() => ask("check", {})), n ? "main" : ""),
        button("close", () => confirmFirst("close_title",
          n ? many("close_text_open", n) : t("close_text_clear"), "close_yes", () => ask("close", {})), n ? "" : "main"),
        link("report", () => reportDialog(result, call.aside, call.back)),
        link("change_before", chooseBefore)),
      el("section", {},
        el("h2", {}, t("unseen_title")),
        el("p", {}, t("unseen_text")),
        el("div", { class: "ticks" }, checks.map((item) => el("label", {},
          el("input", { type: "checkbox", checked: call.ticks.includes(item),
            onchange: (event) => act(() => ask("tick", { item, on: event.target.checked })) }),
          el("span", {}, t("u_" + item))))))));
}

/** What came back is named by its subject, not by the old complaint. */
function backTitle(change) {
  if (change.area === "ports") return t("area_ports") + ": " + change.name;
  if (change.area === "services") return serviceName(change.name, change.facts.app);
  if (change.area === "apps") return plain(change.name);
  if (change.area === "sharing") return change.name.toUpperCase();
  if (change.area === "volumes" || change.area === "folders" || change.area === "network") return change.name;
  return t("area_" + change.area);
}

function callFacts(call, result) {
  const from = result.from_version, to = result.to_version;
  return el("p", { class: "facts" },
    el("span", {}, t("compared_with", { when: when(result.before_at) })),
    from && to && from !== to ? el("span", {}, t("version_change", { from, to }))
      : to ? el("span", {}, t("version_same", { to })) : null,
    call.restarts ? el("span", {}, many("restarts", call.restarts)) : null,
    el("span", {}, t("looked", { when: when(result.now_at) })));
}

function waiting(call) {
  return el("div", { class: "wide" },
    el("h1", {}, t(call.restarts ? "wait_title" : "wait_title_update")),
    el("p", { class: "lead" }, t("wait_sub", { min: minutes(call.next_in || 60) })),
    el("p", { class: "field" }, button("wait_button", () => act(() => ask("check", {})))));
}

function chooseBefore() {
  const rows = view.lists.filter((l) => !l.broken).map((l) => el("li", {},
    el("div", {}, when(l.taken_at), el("br"), el("small", {}, listFacts(l))),
    el("div", { class: "do" }, l.id === view.call.before_id ? el("small", {}, "✓")
      : link("with_now", () => { closeDialog(); act(() => ask("before", { id: l.id })); }))));
  openDialog(el("h2", {}, t("change_before")), el("ul", { class: "rows" }, rows),
    el("div", { class: "do" }, button("cancel", closeDialog)));
}

function listFacts(line) {
  const parts = [t("list_" + (["first", "manual", "accepted"].includes(line.reason) ? line.reason : "auto"))];
  if (line.note) parts.push("“" + line.note + "”");
  if (line.tos_version) parts.push("TOS " + line.tos_version);
  return parts.join(" · ");
}

function listsPage() {
  if (shown) return comparison(shown);
  const lists = view.lists;
  return el("div", { class: "wide" },
    el("h1", {}, t("tab_lists")),
    el("p", { class: "lead" }, t("lists_text")),
    lists.length ? el("ul", { class: "rows" }, lists.map((line, place) => {
      const remove = link("delete", () => confirmFirst("delete_title", t("delete_text"), "delete",
        () => ask("delete", { id: line.id }), "danger"), "danger");
      if (line.broken) return el("li", {}, el("div", {}, line.id, el("br"), el("small", {}, t("list_broken"))), el("div", { class: "do" }, remove));
      const older = lists.slice(place + 1).find((l) => !l.broken);
      const counts = line.counts;
      const enough = counts.apps !== undefined && counts.services !== undefined && counts.ports !== undefined;
      return el("li", {},
        el("div", {}, when(line.taken_at), el("br"),
          el("small", {}, listFacts(line)), enough ? el("br") : null,
          enough ? el("small", {}, t("list_counts", counts)) : null),
        el("div", { class: "do" },
          older ? link("with_earlier", () => open(older.id, line.id)) : null,
          link("with_now", () => open(line.id, "now")),
          view.call && view.call.before_id === line.id ? null : remove));
    })) : el("p", { class: "lead" }, t("lists_empty")));

  function open(first, second) {
    act(async () => {
      const result = await ask("compare?first=" + first + "&second=" + second);
      if (tab === "lists") shown = { result, now: second === "now" };
    });
  }
}

function comparison(what) {
  const { result } = what;
  const sorted = sortOut(result, what.aside);
  const later = what.now ? t("now_word") : when(result.now_at);
  return el("div", { class: "wide" },
    link("back_to_lists", () => { shown = null; draw(); }),
    el("h1", {}, t("between", { from: when(result.before_at), to: later })),
    el("p", { class: "count" }, t("of_all", { present: result.present, called: result.called })),
    sorted.open.length ? el("ul", { class: "entries" }, sorted.open.map((c) => entry(c, sorted.children, null, !what.now))) : null,
    !result.changes.length ? el("p", { class: "lead" }, t("nothing_changed")) : null,
    sorted.aside.length ? quietList("aside_title", null, sorted.aside.map((c) => el("li", {}, title(c)))) : null,
    what.back ? quietList("back_title", null, what.back.filter((b) => !b.under).map((b) =>
      el("li", {}, backTitle(b), el("small", {}, when(b.back_at))))) : null,
    blindBlock(result),
    notesBlock(sorted, !what.now));
}

function pastPage() {
  if (shown) return comparison(shown);
  return el("div", { class: "wide" },
    el("h1", {}, t("tab_past")),
    view.past.length ? el("ul", { class: "rows" }, view.past.map((one) => el("li", {},
      el("div", {},
        t(one.updated ? "past_update" : "past_restart") + ", " + when(one.opened_at), el("br"),
        el("small", {}, [
          one.updated && one.from_version && one.to_version
            ? t("version_change", { from: one.from_version, to: one.to_version }) : "",
          one.open ? t("past_result_n", { n: one.open }) : t("past_result_0"),
          one.back ? t("past_back", { n: one.back }) : "",
        ].filter(Boolean).join(" · "))),
      el("div", { class: "do" }, link("past_open", () => act(async () => {
        const past = await ask("past?id=" + one.id);
        if (tab === "past") shown = { result: past.result, aside: past.aside, back: past.back_items };
      })))))) : el("p", { class: "lead" }, t("past_empty")));
}

function settingsPage() {
  const now = view.settings;
  const choose = (name, values, unit) => el("select", {
    "aria-label": t("set_" + name),
    onchange: (event) => act(() => ask("settings", { [name]: Number(event.target.value) }), "saved"),
  }, values.map((n) => el("option", { value: n, selected: now[name] === n }, many(unit, n))));
  return el("div", { class: "wide settings" },
    el("section", {}, el("h2", {}, t("set_wait")), el("p", {}, t("set_wait_text")),
      choose("wait", [5, 10, 15, 20, 30], "minutes")),
    el("section", {}, el("h2", {}, t("set_days")), choose("days", [30, 90, 180, 365], "days")),
    el("section", {}, el("h2", {}, t("set_language")), el("select", {
      "aria-label": t("set_language"),
      onchange: (event) => {
        language = event.target.value;
        try { localStorage.setItem(APP + ".language", language); } catch (error) { /* not allowed here */ }
        draw();
      },
    }, Object.keys(STRINGS).map((code) => el("option", { value: code, selected: code === language }, STRINGS[code]._name)))),
    el("section", {}, el("h2", {}, t("set_seen")), el("p", {}, t("set_seen_text")),
      view.latest ? areaTable(true) : null),
    el("section", {}, el("h2", {}, t("set_data")), el("p", {}, t("set_data_text")),
      el("div", { class: "do" },
        button("export", () => act(async () => download("nas-roll-call.json", JSON.stringify(await ask("export"), null, 1)))),
        button("delete_all", () => confirmFirst("delete_all_title", t("delete_all_text"), "delete_all_yes",
          async () => { await ask("delete-all", {}); shown = null; }, "danger"), "danger"))),
    el("section", {}, el("h2", {}, t("set_about")), el("p", {}, t("about_text", { version: VERSION })),
      el("p", {}, el("a", { href: HELP, target: "_blank", rel: "noopener noreferrer" }, t("help_link")), "  ·  ",
        el("a", { href: PRIVACY, target: "_blank", rel: "noopener noreferrer" }, t("privacy_link")))));
}

function download(name, text) {
  const url = URL.createObjectURL(new Blob([text], { type: "application/json" }));
  const a = el("a", { href: url, download: name });
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10000);
}

// ---------------------------------------------------------------- the report

function hidden(change) {
  if (!mask) return change;
  const copy = JSON.parse(JSON.stringify(change));
  if (change.area === "network") for (const key of ["was", "now"]) if (copy.facts[key]) copy.facts[key] = t("r_masked");
  if (change.area === "network" && copy.name !== "gateway") copy.name = t("r_masked");
  if (change.area === "folders" && copy.facts.folder) {
    copy.facts.folder = t("r_masked");
    copy.name = copy.facts.volume + "/" + t("r_masked");
  }
  return copy;
}

function reportText(result, aside, back) {
  const sorted = sortOut(result, aside);
  const part = (head, rows) => ["", t(head) + ":", ...(rows.length ? rows.map((r) => "- " + r) : ["- " + t("r_none")])];
  const withKids = (change) => [title(hidden(change)),
    ...(sorted.children[change.key] || []).map((kid) => "  " + title(hidden(kid)))].join("\n  ");
  const model = view.latest.system.model;
  return [
    t("r_head") + " " + VERSION,
    model ? t("r_model") + ": " + model : null,
    t("r_version") + ": " + (result.from_version || "?") + " → " + (result.to_version || "?"),
    t("r_before") + ": " + when(result.before_at),
    t("r_now") + ": " + when(result.now_at),
    t("of_all", { present: result.present, called: result.called }),
    ...part("r_open", sorted.open.map(withKids)),
    ...(sorted.aside.length ? part("aside_title", sorted.aside.map(withKids)) : []),
    ...part("r_back", (back || []).filter((b) => !b.under).map((b) => backTitle(hidden(b)))),
    ...part("r_notes", sorted.notes.map((n) => title(hidden(n)))),
    ...part("r_blind", result.blind.map((b) => t("area_" + b.area) + ": " + t("why_" + b.why))),
  ].filter((line) => line !== null).join("\n");
}

function reportDialog(result, aside, back) {
  const area = el("textarea", { readonly: true, "aria-label": t("report") });
  const fill = () => { area.value = reportText(result, aside, back); };
  fill();
  openDialog(el("h2", {}, t("report_title")),
    el("div", { class: "ticks" }, el("label", {},
      el("input", { type: "checkbox", checked: mask, onchange: (event) => { mask = event.target.checked; fill(); } }),
      el("span", {}, t("report_mask")))),
    area,
    el("div", { class: "do" }, button("done", closeDialog), button("copy", () => copyText(area), "main")));
}

async function copyText(area) {
  area.select();
  let worked = false;
  try {
    await navigator.clipboard.writeText(area.value);
    worked = true;
  } catch (error) {
    // Pages without https have no clipboard access, the old way still works there.
    worked = document.execCommand("copy");
  }
  toast(t(worked ? "copied" : "copy_failed"));
}

// ---------------------------------------------------------------- start

draw();
refresh().then(draw);
setInterval(() => { if (!document.hidden && !busy) refresh(); }, 15000);
document.addEventListener("visibilitychange", () => { if (!document.hidden && !busy) refresh(); });
