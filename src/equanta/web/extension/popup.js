// The popup: one button. On click it reads the active tab, sends the text to
// the user's own Equanta site, and shows the answer. All server text goes in
// with textContent, never as HTML. The key is never logged or shown.
import {
  CANT_READ, NO_PERMISSION, buildRequest, cleanSite, describe, pageProblem,
  permissionPattern, readPage, setupProblem,
} from "./screen.js";

const $ = (id) => document.getElementById(id);

function setStatus(text, isError) {
  const el = $("status");
  el.textContent = text;
  el.classList.toggle("status--error", Boolean(isError));
  el.hidden = !text;
}

function clearResult() {
  $("result").hidden = true;
  $("title").textContent = "";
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

// Returns the answer to show. Every early return sends no request.
async function screenThisPage() {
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

  setStatus("Screening this page. This can take a few seconds.", false);
  let status = 0;
  let reply = null;
  try {
    const { url, init } = buildRequest(site, settings.key, page);
    const res = await fetch(url, init);
    status = res.status;
    reply = await res.json().catch(() => null);
  } catch {
    status = 0; // no answer at all
  }
  return describe(reply, status, site);
}

async function onScreen() {
  const button = $("screen");
  button.disabled = true;
  clearResult();
  try {
    show(await screenThisPage());
  } catch {
    show({ error: CANT_READ });
  } finally {
    button.disabled = false;
  }
}

$("screen").addEventListener("click", onScreen);
$("options").addEventListener("click", () => chrome.runtime.openOptionsPage());
