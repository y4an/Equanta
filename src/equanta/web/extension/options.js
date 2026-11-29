// Options page: the site address and personal key, kept in chrome.storage.local.
// The key is never logged, never shown after saving, and never put in an address.
import { checkKey, permissionPattern, planSave } from "./screen.js";

const $ = (id) => document.getElementById(id);

let savedKey = false; // is a key already stored? (known before the click, so Chrome sees the gesture)
let storedSite = null; // the site that key belongs to

function setStatus(text, isError) {
  const el = $("status");
  el.textContent = text;
  el.classList.toggle("status--error", Boolean(isError));
  el.hidden = !text;
}

function showKeyState() {
  $("key").placeholder = savedKey ? "A key is saved. Paste a new one to replace it." : "eq_...";
  $("forget").hidden = !savedKey;
}

async function load() {
  const stored = await chrome.storage.local.get(["site", "key"]);
  if (typeof stored.site === "string") {
    storedSite = stored.site;
    $("site").value = stored.site;
  }
  savedKey = checkKey(stored.key) === null;
  showKeyState();
}

async function save(event) {
  event.preventDefault();
  setStatus("", false);
  const plan = planSave({
    typed: $("site").value.trim(), storedSite, newKey: $("key").value.trim(), hasKey: savedKey,
  });
  if (plan.error) return setStatus(plan.error, true);
  const { site } = plan;

  // Ask Chrome first thing, while the click still counts as a user action.
  const granted = await chrome.permissions.request({ origins: [permissionPattern(site)] });
  if (!granted) {
    return setStatus("Chrome did not allow Equanta to reach that address. Nothing was saved.", true);
  }
  const values = { site };
  if (plan.key) values.key = plan.key; // no new key only when the site is unchanged
  await chrome.storage.local.set(values);
  storedSite = site;
  savedKey = true;
  $("key").value = "";
  $("site").value = site;
  showKeyState();
  setStatus("Saved. Open a listing and click the Equanta button.", false);
}

async function forget() {
  await chrome.storage.local.remove("key");
  savedKey = false;
  showKeyState();
  setStatus("The saved key was removed from this browser.", false);
}

$("form").addEventListener("submit", save);
$("forget").addEventListener("click", forget);
load();
