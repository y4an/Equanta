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
    title: document.title || "",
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

// ---- queue mode: save the page for Claude on the Mac instead of screening it here ----

export const BUSY_MESSAGE = "Busy, try again.";
export const TOO_LARGE_MESSAGE = "This page is too large to send. Try a shorter page.";
export const SIGN_IN_MESSAGE = "Sign in again: the key is missing or not valid.";
// Text cap when the site does not say its own. Same as queue.text_max_chars in the site's config.toml.
export const QUEUE_TEXT_DEFAULT = 12000;
export const SEND_LABEL = "Send to Equanta";
export const SEND_INSTEAD_LABEL = "Send to queue instead";

function count(n, one, many) {
  return `${n} ${n === 1 ? one : many}`;
}

function wholeNumber(v) {
  return Number.isInteger(v) && v >= 0 ? v : null;
}

// ASSUMPTION: same as queue.title_max_chars in the site's config.toml (200); the server cuts again if it differs.
export const QUEUE_TITLE_MAX = 200;

/** Cut s to at most limit characters (UTF-16 units), never leaving half an emoji. */
function cutTo(s, limit) {
  const out = s.slice(0, limit);
  const last = out.charCodeAt(out.length - 1);
  return s.length > limit && last >= 0xd800 && last <= 0xdbff ? out.slice(0, -1) : out;
}

/** Page text for the queue: tidy spaces and blank lines, then cut to cap. {text, cut}: cut says it was cut here. */
function queueText(raw, cap) {
  const limit = Number.isInteger(cap) && cap > 0 ? cap : QUEUE_TEXT_DEFAULT;
  const tidy = String(raw)
    .replace(/[^\S\n]+/g, " ")
    .replace(/ *\n */g, "\n")
    .replace(/\n{3,}/g, "\n\n")
    .trim();
  return { text: cutTo(tidy, limit), cut: tidy.length > limit };
}

/**
 * The request that saves a page to the queue: {url, init, cut} for fetch. cut is true when the page
 * text was cut here (the server then sees a text that fits, so it never says "truncated").
 * Refuses a bad site or key.
 */
export function buildQueueRequest(site, key, page, cap) {
  const origin = cleanSite(site);
  if (origin === null) throw new Error(SITE_MESSAGE);
  if (checkKey(key) !== null) throw new Error(KEY_MESSAGE);
  const body = queueText(page.text, cap);
  return {
    cut: body.cut,
    url: `${origin}/api/queue`,
    init: {
      method: "POST",
      headers: {
        Authorization: `Bearer ${key}`,
        "Content-Type": "application/json",
      },
      body: JSON.stringify({
        url: page.url,
        title: typeof page.title === "string" ? cutTo(page.title, QUEUE_TITLE_MAX) : "",
        text: body.text,
      }),
      redirect: "error", // never carry the key to another address
      credentials: "omit", // no cookies
      cache: "no-store",
    },
  };
}

/** The request that asks the site about the queue (and whether it can screen): {url, init}. */
export function buildQueueInfoRequest(site, key) {
  const origin = cleanSite(site);
  if (origin === null) throw new Error(SITE_MESSAGE);
  if (checkKey(key) !== null) throw new Error(KEY_MESSAGE);
  return {
    url: `${origin}/api/queue`,
    init: {
      method: "GET",
      headers: { Authorization: `Bearer ${key}` },
      redirect: "error",
      credentials: "omit",
      cache: "no-store",
    },
  };
}

/**
 * Which buttons the popup shows, from the answer to GET /api/queue.
 * mode: "send" (Send only), "both" (Screen + Send instead), "screen" (today's popup),
 * "blocked" (no buttons). notice is an error line to show at once, idle a quiet status line.
 */
export function pickMode(reply, status) {
  const body = isObject(reply) ? reply : {};
  const plain = { mode: "screen", sendLabel: null, idle: "", notice: null, cap: QUEUE_TEXT_DEFAULT };
  if (status === 0) return { ...plain, notice: OFFLINE };
  if (status === 401) {
    const own = typeof body.error === "string" && body.error ? body.error : SIGN_IN_MESSAGE;
    return { ...plain, mode: "blocked", notice: own };
  }
  // 404/405: an older site without the queue. Anything else odd: the old popup still works.
  if (status !== 200 || typeof body.screen_on !== "boolean") return plain;
  const waiting = wholeNumber(body.count);
  return {
    mode: body.screen_on ? "both" : "send",
    sendLabel: body.screen_on ? SEND_INSTEAD_LABEL : SEND_LABEL,
    idle: waiting === null ? "" : waiting === 0
      ? "No pages waiting for Claude"
      : `${count(waiting, "page", "pages")} waiting for Claude`,
    notice: null,
    cap: Number.isInteger(body.text_max_chars) && body.text_max_chars > 0 ? body.text_max_chars : QUEUE_TEXT_DEFAULT,
  };
}

/**
 * Turn the reply to POST /api/queue into what the popup shows:
 * {title, lines: [{kind, text}], link, error, disclaimer}. status 0 means no answer.
 * cap is the text cap the request used, for the "long page" line. cut is buildQueueRequest's cut:
 * the line shows when the extension cut the page or the server says it did.
 */
export function describeQueued(reply, status, cap, cut) {
  const body = isObject(reply) ? reply : {};
  const disclaimer = typeof body.disclaimer === "string" && body.disclaimer ? body.disclaimer : null;
  if (status === 0) return failure(OFFLINE, disclaimer);
  if (status === 409) return failure(BUSY_MESSAGE, disclaimer);
  const own = typeof body.error === "string" && body.error ? body.error : null;
  if (status === 401) return failure(own || SIGN_IN_MESSAGE, disclaimer);
  if (status === 413) return failure(own || TOO_LARGE_MESSAGE, disclaimer);
  const waiting = wholeNumber(body.count);
  if (!(status >= 200 && status < 300 && waiting !== null)) {
    return failure(own || `Equanta online had a problem (status ${status}). Try again later.`, disclaimer);
  }

  const lines = [{
    kind: "ok",
    text: `Saved for Claude. ${count(waiting, "page", "pages")} waiting. In Claude on your Mac, ask: "Screen my Equanta queue."`,
  }];
  if (body.replaced === true) lines.push({ kind: "note", text: "Already in the queue, saved copy updated." });
  if (body.already_saved === true) {
    lines.push({ kind: "note", text: "This link is already saved as a listing. Claude will re-check it." });
  }
  if (body.truncated === true || cut === true) {
    const shownCap = Number.isInteger(cap) && cap > 0 ? cap : QUEUE_TEXT_DEFAULT;
    lines.push({ kind: "note", text: `Long page, saved the first ${shownCap.toLocaleString("en-US")} characters.` });
  }
  return { title: "", lines, link: null, error: null, disclaimer };
}
