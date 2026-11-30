// Pure helpers for the Equanta popup and options page.
// Nothing here touches the browser (except readPage, which runs inside the tab),
// so node can test all of it. Text from the server is data: callers show it
// with textContent only.

export const SITE_MESSAGE = "The site address must be a plain https address, like https://equanta.co.";
export const SITE_CHANGED_MESSAGE = "The site changed. Paste a key for it.";
export const KEY_MESSAGE = "That does not look like an Equanta key. Copy it again from Settings, Create key (it starts with eq_).";
export const SETUP_MESSAGE = "Open Equanta options and add your site and key.";
export const CANT_READ = "Equanta can't read this page. Open the listing itself and try again.";
export const OFFLINE = "Equanta online is not reachable. Check your connection and try again.";
export const NO_PERMISSION = "Equanta has no permission to reach your site yet. Open Equanta options and save again.";

const MAX_FLAGS = 3; // the popup is small: first 3 flags only; the rest are on the site
const PORT_MAX = 65535;
const HTTPS_PORT = 443; // the default https port, dropped like equanta.connection.checked_site does
const ONE_PLACE = 10; // scores show one decimal place at most, like the site

// Same rule as equanta.connection.checked_site:
// https://host[:port], or the local preview http://127.0.0.1:port / http://localhost:port,
// with at most one trailing slash. Nothing else.
const SHAPE = /^(?:https:\/\/[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?(?::[0-9]+)?\/?|http:\/\/(?:127\.0\.0\.1|localhost):[0-9]+\/?)$/;
const PARTS = /^(https?):\/\/([^:/]+)(?::([0-9]+))?\/?$/;
const KEY_SHAPE = /^eq_[A-Za-z0-9_-]+$/; // "eq_" + url-safe base64

/** The site's origin without a trailing slash, or null if the address is not allowed. */
export function cleanSite(url) {
  if (typeof url !== "string" || !SHAPE.test(url)) return null;
  const parts = PARTS.exec(url);
  if (!parts) return null;
  let port = "";
  if (parts[3] !== undefined) {
    const n = Number(parts[3]);
    if (!(n >= 1 && n <= PORT_MAX)) return null;
    // https drops its default port, so one site always gives one string (the local preview keeps its port)
    if (!(parts[1] === "https" && n === HTTPS_PORT)) port = `:${n}`;
  }
  return `${parts[1]}://${parts[2].toLowerCase()}${port}`;
}

/**
 * What the options page should do on Save. Returns {error}, or {site, key}
 * where key is the new key to store, or null to keep the saved one.
 * A key belongs to one site: if the site changed, a new key is required.
 */
export function planSave({ typed, storedSite, newKey, hasKey }) {
  const site = cleanSite(typed);
  if (site === null) return { error: SITE_MESSAGE };
  if (newKey && checkKey(newKey)) return { error: KEY_MESSAGE };
  if (!newKey) {
    if (!hasKey) return { error: "Paste your personal key." };
    // an unreadable saved site counts as changed: its key can't be tied to this one
    if (cleanSite(storedSite) !== site) return { error: SITE_CHANGED_MESSAGE };
  }
  return { site, key: newKey || null };
}

/** Error text, or null when the site address is fine. */
export function checkSite(url) {
  return cleanSite(url) === null ? SITE_MESSAGE : null;
}

/** Error text, or null when the key looks like an Equanta key. */
export function checkKey(key) {
  return typeof key === "string" && KEY_SHAPE.test(key) ? null : KEY_MESSAGE;
}

/** The permission to ask Chrome for: the site and everything under it. */
export function permissionPattern(site) {
  return `${site}/*`;
}

/** The message to show when the site or key is not set yet, else null. */
export function setupProblem(settings) {
  const s = settings && typeof settings === "object" ? settings : {};
  if (checkSite(s.site) !== null || checkKey(s.key) !== null) return SETUP_MESSAGE;
  return null;
}

/** The message to show when this tab can't be read, else null. */
export function pageProblem(url) {
  if (typeof url !== "string") return CANT_READ;
  let u;
  try {
    u = new URL(url);
  } catch {
    return CANT_READ;
  }
  if (u.protocol !== "https:" && u.protocol !== "http:") return CANT_READ;
  const host = u.hostname.toLowerCase();
  if (host === "chromewebstore.google.com") return CANT_READ;
  if (host === "chrome.google.com" && u.pathname.startsWith("/webstore")) return CANT_READ;
  if (u.pathname.toLowerCase().endsWith(".pdf")) return CANT_READ;
  return null;
}

/** Runs inside the tab (so it must not use anything outside itself). */
export function readPage() {
  return {
    text: document.body ? document.body.innerText : "",
    url: location.href,
  };
}

/** The request to send: {url, init} for fetch. Refuses a bad site or key. */
export function buildRequest(site, key, page) {
  const origin = cleanSite(site);
  if (origin === null) throw new Error(SITE_MESSAGE);
  if (checkKey(key) !== null) throw new Error(KEY_MESSAGE);
  return {
    url: `${origin}/api/screen`,
    init: {
      method: "POST",
      headers: {
        Authorization: `Bearer ${key}`,
        "Content-Type": "application/json",
      },
      body: JSON.stringify({ page_text: page.text, source_url: page.url }),
      redirect: "error", // never carry the key to another address
      credentials: "omit", // no cookies
      cache: "no-store",
    },
  };
}

/** The listing's page on the site, or null if the site or id is not usable. */
export function listingLink(site, id) {
  const origin = cleanSite(site);
  if (origin === null || !Number.isInteger(id) || id < 1) return null;
  return `${origin}/listing/${id}`;
}

function isObject(v) {
  return v !== null && typeof v === "object" && !Array.isArray(v);
}

function shown(n) {
  return String(Math.round(n * ONE_PLACE) / ONE_PLACE);
}

function failure(error, disclaimer) {
  return { title: "", lines: [], link: null, error, disclaimer };
}

/**
 * Turn the API's reply into what the popup shows:
 * {title, lines: [{kind, text}], link, error, disclaimer}.
 * status 0 means the request never got an answer.
 */
export function describe(reply, status, site) {
  const body = isObject(reply) ? reply : {};
  const disclaimer = typeof body.disclaimer === "string" && body.disclaimer ? body.disclaimer : null;
  if (status === 0) return failure(OFFLINE, disclaimer);
  const listing = body.listing;
  if (!(status >= 200 && status < 300 && isObject(listing))) {
    const text = typeof body.error === "string" && body.error
      ? body.error
      : `Equanta online had a problem (status ${status}). Try again later.`;
    return failure(text, disclaimer);
  }

  const lines = [];
  // Star only the score that is capped; an older site sends just "capped", which stars both.
  const star = (own) => ((typeof own === "boolean" ? own : listing.capped) ? "*" : "");
  const scores = [];
  if (Number.isFinite(listing.on_paper)) scores.push(`On paper ${shown(listing.on_paper)}${star(listing.on_paper_capped)}`);
  if (Number.isFinite(listing.full_picture)) scores.push(`Full picture ${shown(listing.full_picture)}${star(listing.full_picture_capped)}`);
  if (scores.length) lines.push({ kind: "scores", text: scores.join(" · ") });
  if (typeof listing.verdict === "string" && listing.verdict) {
    lines.push({ kind: "verdict", text: listing.verdict });
  }
  const flags = Array.isArray(listing.flags) ? listing.flags.filter((f) => typeof f === "string") : [];
  for (const flag of flags.slice(0, MAX_FLAGS)) lines.push({ kind: "flag", text: flag });
  const notRead = Array.isArray(body.not_read) ? body.not_read.filter((n) => typeof n === "string") : [];
  if (notRead.length) {
    const names = notRead.map((n) => n.replace(/_/g, " ")).join(", ");
    lines.push({ kind: "note", text: `Not read from the page: ${names}. Check these on the listing.` });
  }

  const id = Number.isInteger(listing.id) ? listing.id : body.id;
  const title = typeof listing.name === "string" && listing.name ? listing.name : "Saved";
  return { title, lines, link: listingLink(site, id), error: null, disclaimer };
}
