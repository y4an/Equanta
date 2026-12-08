// The popup. On open it asks the user's own Equanta site one question (does it
// screen pages itself, or only keep a queue?) and shows the matching buttons.
// On click it reads the active tab, sends the text to that site, and shows the
// answer. All server text goes in with textContent, never as HTML. The key and
// the page text are never logged or shown.
import {
  CANT_READ, NO_PERMISSION, QUEUE_TEXT_DEFAULT, buildQueueInfoRequest, buildQueueRequest,
  buildRequest, cleanSite, describe, describeQueued, pageProblem, permissionPattern, pickMode,
  readPage, setupProblem,
} from "./screen.js";

const $ = (id) => document.getElementById(id);

// ASSUMPTION: 8 seconds is long enough for the one small "which mode" question; after that the old popup shows.
const INFO_WAIT_MS = 8000;

let queueCap = QUEUE_TEXT_DEFAULT; // the site's own text cap, once it has told us

function setStatus(text, isError) {
  const el = $("status");
  el.textContent = text;
  el.classList.toggle("status--error", Boolean(isError));
  el.hidden = !text;
}

function clearResult() {
  $("result").hidden = true;
  $("title").textContent = "";
  $("title").hidden = true;
  $("lines").replaceChildren();
  $("open").hidden = true;
  setStatus("", false);
}

function show(d) {
  if (d.disclaimer) $("disclaimer").textContent = d.disclaimer;
  if (d.error) {
    setStatus(d.error, true);
    return;
  }
  setStatus("", false); // drop the "Screening..." line
  $("title").textContent = d.title;
  $("title").hidden = !d.title;
  const list = $("lines");
  for (const line of d.lines) {
    const li = document.createElement("li");
    li.className = `line line--${line.kind}`;
    li.textContent = line.text;
    list.append(li);
  }
  const open = $("open");
  if (d.link) {
    open.href = d.link;
    open.target = "_blank"; // a new tab
    open.rel = "noopener noreferrer";
    open.hidden = false;
  }
  $("result").hidden = false;
}

// Which buttons show. "send" = Send only; "both" = Screen + a small Send instead;
// "screen" = today's popup; "blocked" = none (the status line says why).
function setButtons(mode, sendLabel) {
  const screen = $("screen");
  const send = $("send");
  screen.hidden = mode === "send" || mode === "blocked";
  send.hidden = mode !== "send" && mode !== "both";
  if (sendLabel) send.textContent = sendLabel;
  send.className = mode === "both" ? "textbtn" : "btn";
}

// Read the active tab. Returns {error}, or {site, key, page}. Every error sends no request.
async function readThisPage() {
  const settings = await chrome.storage.local.get(["site", "key"]);
  const setup = setupProblem(settings);
  if (setup) return { error: setup };
  const site = cleanSite(settings.site);

  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  const bad = pageProblem(tab && tab.url);
  if (bad) return { error: bad };

  // Chrome only lets us call the site once the user has granted it (options page).
  const allowed = await chrome.permissions.contains({ origins: [permissionPattern(site)] });
  if (!allowed) return { error: NO_PERMISSION };

  let page = null;
  try {
    const injected = await chrome.scripting.executeScript({ target: { tabId: tab.id }, func: readPage });
    page = injected && injected[0] ? injected[0].result : null;
  } catch {
    return { error: CANT_READ };
  }
  if (!page || typeof page.text !== "string" || !page.text.trim() || typeof page.url !== "string") {
    return { error: CANT_READ };
  }
  return { site, key: settings.key, page };
}

// Returns the answer to show. Every early return sends no request.
async function screenThisPage() {
  const read = await readThisPage();
  if (read.error) return { error: read.error };

  setStatus("Screening this page. This can take a few seconds.", false);
  let status = 0;
  let reply = null;
  try {
    const { url, init } = buildRequest(read.site, read.key, read.page);
    const res = await fetch(url, init);
    status = res.status;
    reply = await res.json().catch(() => null);
  } catch {
    status = 0; // no answer at all
  }
  return describe(reply, status, read.site);
}

// Same, but saves the page in the user's queue for Claude on the Mac.
async function sendThisPage() {
  const read = await readThisPage();
  if (read.error) return { error: read.error };

  setStatus("Saving this page for Claude.", false);
  let status = 0;
  let reply = null;
  let cut = false; // true when this popup cut the page text itself
  try {
    const built = buildQueueRequest(read.site, read.key, read.page, queueCap);
    cut = built.cut;
    const res = await fetch(built.url, built.init);
    status = res.status;
    reply = await res.json().catch(() => null);
  } catch {
    status = 0; // no answer at all
  }
  return describeQueued(reply, status, queueCap, cut);
}

// Run one of the two actions with both buttons switched off meanwhile.
async function run(action) {
  const buttons = [$("screen"), $("send")];
  for (const b of buttons) b.disabled = true;
  clearResult();
  try {
    show(await action());
  } catch {
    show({ error: CANT_READ });
  } finally {
    for (const b of buttons) b.disabled = false;
  }
}

// On open: the one question to the site. It runs only after the setup and
// permission checks, so a popup that is not set up sends nothing.
async function chooseMode() {
  const settings = await chrome.storage.local.get(["site", "key"]);
  if (setupProblem(settings)) return { mode: "screen", sendLabel: null, idle: "", notice: null };
  const site = cleanSite(settings.site);
  const allowed = await chrome.permissions.contains({ origins: [permissionPattern(site)] });
  if (!allowed) return { mode: "screen", sendLabel: null, idle: "", notice: null };

  let status = 0;
  let reply = null;
  try {
    const { url, init } = buildQueueInfoRequest(site, settings.key);
    const res = await fetch(url, { ...init, signal: AbortSignal.timeout(INFO_WAIT_MS) });
    status = res.status;
    reply = await res.json().catch(() => null);
  } catch {
    status = 0;
  }
  return pickMode(reply, status);
}

async function start() {
  let picked;
  try {
    picked = await chooseMode();
  } catch {
    picked = { mode: "screen", sendLabel: null, idle: "", notice: null };
  }
  if (Number.isInteger(picked.cap) && picked.cap > 0) queueCap = picked.cap;
  setButtons(picked.mode, picked.sendLabel);
  if (picked.notice) setStatus(picked.notice, true);
  else if (picked.idle) setStatus(picked.idle, false);
}

$("screen").addEventListener("click", () => run(screenThisPage));
$("send").addEventListener("click", () => run(sendThisPage));
$("options").addEventListener("click", () => chrome.runtime.openOptionsPage());
start();
