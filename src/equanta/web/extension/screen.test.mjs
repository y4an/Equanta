// Unit tests for screen.js. Run with: node --test screen.test.mjs
import test from "node:test";
import assert from "node:assert/strict";

import {
  BUSY_MESSAGE, CANT_READ, KEY_MESSAGE, OFFLINE, QUEUE_TEXT_DEFAULT, QUEUE_TITLE_MAX, SETUP_MESSAGE, SITE_MESSAGE,
  buildQueueInfoRequest, buildQueueRequest, buildRequest, describeQueued, pickMode, checkKey, checkSite, cleanSite, describe, pageProblem,
  permissionPattern, planSave, readPage, setupProblem, SITE_CHANGED_MESSAGE,
} from "./screen.js";

const KEY = "eq_" + "A1b2C3d4".repeat(5) + "-_x";
const SITE = "https://equanta.example";

// ---- site address: same rule as equanta.connection.checked_site ----

test("checkSite accepts https origins and the local preview", () => {
  for (const url of [
    "https://equanta.co", "https://equanta.co/", "https://equanta.co:8443",
    "https://a.b-c.example/", "http://127.0.0.1:8765", "http://localhost:8765/",
  ]) {
    assert.equal(checkSite(url), null, url);
  }
});

test("cleanSite returns the origin without a trailing slash", () => {
  assert.equal(cleanSite("https://equanta.co/"), "https://equanta.co");
  assert.equal(cleanSite("https://Equanta.CO:8443/"), "https://equanta.co:8443");
  assert.equal(cleanSite("http://localhost:08765"), "http://localhost:8765");
  assert.equal(cleanSite("https://equanta.co:443"), "https://equanta.co"); // like checked_site
  assert.equal(cleanSite("https://equanta.co:443/"), "https://equanta.co");
  assert.equal(cleanSite("https://equanta.co:0443"), "https://equanta.co");
  assert.equal(cleanSite("http://127.0.0.1:80"), "http://127.0.0.1:80"); // the preview keeps its port
  assert.equal(cleanSite("https://evil.example/x"), null);
});

test("checkSite refuses a path, query, fragment, userinfo, http and other schemes", () => {
  for (const url of [
    "https://equanta.co/app", "https://equanta.co//", "https://equanta.co?x=1",
    "https://equanta.co/#top", "https://user@equanta.co", "https://user:pw@equanta.co",
    "http://equanta.co", "http://127.0.0.1", "http://localhost", "http://192.168.0.5:8765",
    "ftp://equanta.co", "javascript:alert(1)", "chrome://extensions", "equanta.co",
    "", " https://equanta.co", "https://equanta.co ", "https://equanta.co\n",
    "https://", "https://-bad.example", "https://bad.example-",
    "https://equanta.co:0", "https://equanta.co:65536", "https://equanta.co:80a",
    "http://127.0.0.1:0", "https://equanta.co:",
  ]) {
    assert.equal(checkSite(url), SITE_MESSAGE, JSON.stringify(url));
  }
});

test("checkSite refuses things that are not text", () => {
  for (const v of [null, undefined, 5, {}, ["https://equanta.co"]]) {
    assert.equal(checkSite(v), SITE_MESSAGE);
  }
});

test("permissionPattern is the origin plus /*", () => {
  assert.equal(permissionPattern("https://equanta.co"), "https://equanta.co/*");
  assert.equal(permissionPattern("http://127.0.0.1:8765"), "http://127.0.0.1:8765/*");
});

// ---- key ----

test("checkKey accepts eq_ plus url-safe characters only", () => {
  assert.equal(checkKey(KEY), null);
  for (const bad of ["", "eq_", "abc", "eq_ has space", "eq_a+b", "eq_a/b", "EQ_abc", "eq_abc\n",
                     null, undefined, 7]) {
    assert.equal(checkKey(bad), KEY_MESSAGE, JSON.stringify(bad));
  }
});

// ---- setup and page checks (no request is sent when these fail) ----

test("setupProblem asks for a site and key when either is missing or bad", () => {
  assert.equal(setupProblem({}), SETUP_MESSAGE);
  assert.equal(setupProblem({ site: SITE }), SETUP_MESSAGE);
  assert.equal(setupProblem({ key: KEY }), SETUP_MESSAGE);
  assert.equal(setupProblem({ site: "http://evil.example", key: KEY }), SETUP_MESSAGE);
  assert.equal(setupProblem({ site: SITE, key: "nope" }), SETUP_MESSAGE);
  assert.equal(setupProblem(undefined), SETUP_MESSAGE);
  assert.equal(setupProblem({ site: SITE, key: KEY }), null);
  assert.equal(SETUP_MESSAGE, "Open Equanta options and add your site and key.");
});

test("pageProblem refuses pages the extension can't read", () => {
  for (const url of [
    "chrome://extensions", "chrome-extension://abc/popup.html", "about:blank", "file:///tmp/x.html",
    "view-source:https://example.com", "data:text/html,hi", "edge://settings",
    "https://chromewebstore.google.com/detail/x", "https://chrome.google.com/webstore/detail/x",
    "https://example.com/listing.pdf", "https://example.com/files/Listing.PDF?dl=1",
    "", undefined, null, "not a url",
  ]) {
    assert.equal(pageProblem(url), CANT_READ, String(url));
  }
  assert.equal(CANT_READ, "Equanta can't read this page. Open the listing itself and try again.");
});

test("pageProblem lets ordinary http and https pages through", () => {
  for (const url of [
    "https://www.bizbuysell.com/Business-Opportunity/x/123/", "http://example.com/a?b=1#c",
    "https://example.com/pdf-guide", "https://chrome.google.com/other",
  ]) {
    assert.equal(pageProblem(url), null, url);
  }
});

test("readPage returns the visible text and the address of the page", () => {
  const saved = [globalThis.document, globalThis.location];
  globalThis.document = { body: { innerText: "Hello listing" } };
  globalThis.location = { href: "https://example.com/x" };
  try {
    assert.deepEqual(readPage(), { text: "Hello listing", url: "https://example.com/x", title: "" });
    globalThis.document = { title: "Plumbing co. for sale", body: { innerText: "Hello listing" } };
    assert.deepEqual(readPage(), { text: "Hello listing", url: "https://example.com/x", title: "Plumbing co. for sale" });
    globalThis.document = { body: null };
    assert.deepEqual(readPage(), { text: "", url: "https://example.com/x", title: "" });
  } finally {
    [globalThis.document, globalThis.location] = saved;
  }
});

// ---- the request ----

test("buildRequest sends a Bearer key and a JSON body to /api/screen", () => {
  const page = { text: "Plumbing co. for sale, asking $500,000", url: "https://example.com/l/1" };
  const { url, init } = buildRequest(SITE, KEY, page);
  assert.equal(url, "https://equanta.example/api/screen");
  assert.equal(init.method, "POST");
  assert.equal(init.headers.Authorization, `Bearer ${KEY}`);
  assert.equal(init.headers["Content-Type"], "application/json");
  assert.deepEqual(JSON.parse(init.body), { page_text: page.text, source_url: page.url });
  assert.equal(init.redirect, "error");     // never follow a redirect with the key
  assert.equal(init.credentials, "omit");   // no cookies
  assert.ok(!url.includes(KEY));            // the key is never in the address
});

test("buildRequest tolerates a trailing slash on the site", () => {
  const { url } = buildRequest("https://equanta.example/", KEY, { text: "t", url: "https://e.com/" });
  assert.equal(url, "https://equanta.example/api/screen");
});

test("buildRequest refuses a bad site or key rather than sending them", () => {
  const page = { text: "t", url: "https://e.com/" };
  assert.throws(() => buildRequest("http://evil.example", KEY, page));
  assert.throws(() => buildRequest(SITE, "not-a-key", page));
});

// ---- the reply ----

function okReply(over = {}, listing = {}) {
  return {
    id: 6,
    message: "Saved.",
    not_read: [],
    listing: {
      id: 6, rank: 2, name: "48-Year South Florida HVAC", industry: "hvac", status: "new",
      source_url: "https://example.com/l/1", gone: "", on_paper: 74, full_picture: null,
      capped: false, verdict: "Worth a call", flags: ["Owner is GM", "Lease terms not stated"],
      multiple: 3, dscr: 1.6, cash_return: 0.3, ...listing,
    },
    disclaimer: "Screening only. Test sentence.",
    ...over,
  };
}

test("describe: success shows name, On paper, verdict, flags, link and disclaimer", () => {
  const d = describe(okReply(), 200, SITE);
  assert.equal(d.error, null);
  assert.equal(d.title, "48-Year South Florida HVAC");
  assert.equal(d.link, "https://equanta.example/listing/6");
  assert.equal(d.disclaimer, "Screening only. Test sentence.");
  const texts = d.lines.map((l) => l.text);
  assert.deepEqual(texts, ["On paper 74", "Worth a call", "Owner is GM", "Lease terms not stated"]);
  assert.deepEqual(d.lines.map((l) => l.kind), ["scores", "verdict", "flag", "flag"]);
});

test("describe: the site's screening-is-off answer (503) is shown as its own plain message", () => {
  const msg = "Screening on the site isn't switched on yet. Screen this tab with Claude on your Mac instead (the Equanta connector).";
  const d = describe({ error: msg, disclaimer: "Screening only. Test sentence." }, 503, SITE);
  assert.equal(d.error, msg);
  assert.deepEqual(d.lines, []);
  assert.equal(d.link, null);
  assert.equal(d.disclaimer, "Screening only. Test sentence.");
});

test("describe: Full picture shows when present, and a score of 0 still shows", () => {
  const d = describe(okReply({}, { on_paper: 0, full_picture: 68 }), 200, SITE);
  assert.equal(d.lines[0].text, "On paper 0 · Full picture 68");
  const e = describe(okReply({}, { full_picture: 0 }), 200, SITE);
  assert.equal(e.lines[0].text, "On paper 74 · Full picture 0");
});

test("describe: scores with a decimal show one place, like the site", () => {
  const d = describe(okReply({}, { on_paper: 73.66, full_picture: 68.04 }), 200, SITE);
  assert.equal(d.lines[0].text, "On paper 73.7 · Full picture 68");
});

test("describe: a capped listing marks its scores with a star", () => {
  const d = describe(okReply({}, { capped: true, on_paper: 50, full_picture: 50 }), 200, SITE);
  assert.equal(d.lines[0].text, "On paper 50* · Full picture 50*");
  const e = describe(okReply({}, { capped: true, on_paper: 50 }), 200, SITE);
  assert.equal(e.lines[0].text, "On paper 50*");
});

test("describe: only the capped score gets the star", () => {
  const a = describe(okReply({}, { capped: true, on_paper_capped: true, full_picture_capped: false, on_paper: 50, full_picture: 41 }), 200, SITE);
  assert.equal(a.lines[0].text, "On paper 50* · Full picture 41");
  const b = describe(okReply({}, { capped: true, on_paper_capped: false, full_picture_capped: true, on_paper: 48, full_picture: 50 }), 200, SITE);
  assert.equal(b.lines[0].text, "On paper 48 · Full picture 50*");
  const c = describe(okReply({}, { capped: false, on_paper_capped: false, full_picture_capped: false, on_paper: 70, full_picture: 60 }), 200, SITE);
  assert.equal(c.lines[0].text, "On paper 70 · Full picture 60");
});

test("describe: only the first 3 flags are shown", () => {
  const flags = ["a", "b", "c", "d", "e"];
  const d = describe(okReply({}, { flags }), 200, SITE);
  assert.deepEqual(d.lines.filter((l) => l.kind === "flag").map((l) => l.text), ["a", "b", "c"]);
});

test("describe: a listing with no flags shows none", () => {
  const d = describe(okReply({}, { flags: [] }), 200, SITE);
  assert.equal(d.lines.filter((l) => l.kind === "flag").length, 0);
});

test("describe: fields that were not read get a plain note", () => {
  const d = describe(okReply({ not_read: ["asking_price", "sde"] }), 200, SITE);
  const note = d.lines.find((l) => l.kind === "note");
  assert.ok(note);
  assert.match(note.text, /asking price, sde/);
  assert.match(note.text, /Not read/);
  assert.equal(d.lines[d.lines.length - 1], note);
});

test("describe: no link without a good site or a whole-number id", () => {
  assert.equal(describe(okReply(), 200).link, null);
  assert.equal(describe(okReply(), 200, "http://evil.example").link, null);
  assert.equal(describe(okReply({ id: "6/../x" }, { id: "6/../x" }), 200, SITE).link, null);
  assert.equal(describe(okReply({ id: 0 }, { id: 0 }), 200, SITE).link, null);
  // the reply-level id is used when the listing has none
  assert.equal(describe(okReply({ id: 9 }, { id: undefined }), 200, SITE).link,
    "https://equanta.example/listing/9");
});

test("describe: a missing disclaimer in the reply is null, not made up", () => {
  const d = describe(okReply({ disclaimer: undefined }), 200, SITE);
  assert.equal(d.disclaimer, null);
});

test("describe: server text is passed through untouched (it is shown as plain text)", () => {
  const nasty = "<img src=x onerror=alert(1)>";
  const d = describe(okReply({}, { name: nasty, flags: [nasty] }), 200, SITE);
  assert.equal(d.title, nasty);
  assert.equal(d.lines[2].text, nasty);
});

test("describe: 401 shows the server's own words as an error", () => {
  const d = describe({ error: "Sign in again.", disclaimer: "Screening only." }, 401, SITE);
  assert.equal(d.error, "Sign in again.");
  assert.equal(d.link, null);
  assert.deepEqual(d.lines, []);
  assert.equal(d.disclaimer, "Screening only.");
});

test("describe: 429 and 500 show the server's error as is", () => {
  const limit = "Monthly limit reached. Screen with Claude on your Mac (the Equanta connector).";
  assert.equal(describe({ error: limit }, 429, SITE).error, limit);
  assert.equal(describe({ error: "Something went wrong." }, 500, SITE).error, "Something went wrong.");
  assert.equal(describe({ error: "Bad gateway." }, 502, SITE).error, "Bad gateway.");
  assert.equal(describe({ error: "Too big." }, 413, SITE).error, "Too big.");
});

test("describe: an error reply without text, or not JSON, gets a plain fallback", () => {
  for (const [reply, status] of [[{}, 500], [null, 502], ["<html>", 500], [{ error: 5 }, 400],
                                  [{ error: "" }, 429]]) {
    const d = describe(reply, status, SITE);
    assert.equal(typeof d.error, "string");
    assert.ok(d.error.length > 0);
    assert.ok(d.error.includes(String(status)), String(status));
    assert.equal(d.link, null);
  }
});

test("describe: a 200 with a reply that has no listing is an error, not a crash", () => {
  const d = describe({ id: 3 }, 200, SITE);
  assert.ok(d.error);
  assert.equal(d.link, null);
});

test("describe: status 0 (network failure) says Equanta is not reachable", () => {
  const d = describe(null, 0, SITE);
  assert.equal(d.error, OFFLINE);
});

// ---- saving options: a new site never inherits the old site's key ----

const OTHER = "https://other.example";

test("planSave: a changed site without a new key is refused", () => {
  const plan = planSave({ typed: OTHER, storedSite: SITE, newKey: "", hasKey: true });
  assert.equal(plan.error, SITE_CHANGED_MESSAGE);
  assert.equal(SITE_CHANGED_MESSAGE, "The site changed. Paste a key for it.");
});

test("planSave: a changed site with a new key saves both", () => {
  const plan = planSave({ typed: OTHER + "/", storedSite: SITE, newKey: KEY, hasKey: true });
  assert.deepEqual(plan, { site: OTHER, key: KEY });
});

test("planSave: the same site, typed differently, keeps the saved key", () => {
  for (const typed of [SITE, SITE + "/", "https://EQUANTA.example"]) {
    const plan = planSave({ typed, storedSite: SITE, newKey: "", hasKey: true });
    assert.deepEqual(plan, { site: SITE, key: null }, typed);
  }
  const plan = planSave({ typed: "https://equanta.co:443", storedSite: "https://equanta.co", newKey: "", hasKey: true });
  assert.deepEqual(plan, { site: "https://equanta.co", key: null });
});

test("planSave: a saved key with no readable saved site counts as a changed site", () => {
  for (const storedSite of [undefined, null, "", "not a site"]) {
    const plan = planSave({ typed: SITE, storedSite, newKey: "", hasKey: true });
    assert.equal(plan.error, SITE_CHANGED_MESSAGE, String(storedSite));
  }
});

test("planSave: no key at all asks for one; a bad key or bad site is refused first", () => {
  assert.equal(planSave({ typed: SITE, storedSite: undefined, newKey: "", hasKey: false }).error,
               "Paste your personal key.");
  assert.equal(planSave({ typed: SITE, storedSite: SITE, newKey: "nope", hasKey: true }).error, KEY_MESSAGE);
  assert.equal(planSave({ typed: "http://equanta.example", storedSite: SITE, newKey: KEY, hasKey: true }).error,
               SITE_MESSAGE);
});

test("the error messages never contain the key", () => {
  for (const m of [CANT_READ, KEY_MESSAGE, OFFLINE, SETUP_MESSAGE, SITE_MESSAGE, BUSY_MESSAGE]) {
    assert.ok(!m.includes(KEY));
  }
});

// ---- queue mode: send the page to the user's queue instead of screening it ----

const QPAGE = { text: "Plumbing co. for sale,\n\n\n\n  asking   $500,000\t\tcash", url: "https://example.com/l/1", title: "Plumbing co." };

test("buildQueueRequest sends a Bearer key and {url, title, text} to /api/queue", () => {
  const { url, init } = buildQueueRequest(SITE, KEY, QPAGE);
  assert.equal(url, "https://equanta.example/api/queue");
  assert.equal(init.method, "POST");
  assert.equal(init.headers.Authorization, `Bearer ${KEY}`);
  assert.equal(init.headers["Content-Type"], "application/json");
  assert.deepEqual(JSON.parse(init.body), {
    url: QPAGE.url, title: "Plumbing co.", text: "Plumbing co. for sale,\n\nasking $500,000 cash",
  });
  assert.equal(init.redirect, "error");
  assert.equal(init.credentials, "omit");
  assert.equal(init.cache, "no-store");
  assert.ok(!url.includes(KEY));
});

test("buildQueueRequest cuts the text to the cap, the server's cap or 12000", () => {
  const long = { text: "a".repeat(QUEUE_TEXT_DEFAULT + 500), url: "https://e.com/", title: "t" };
  assert.equal(QUEUE_TEXT_DEFAULT, 12000);
  assert.equal(JSON.parse(buildQueueRequest(SITE, KEY, long).init.body).text.length, 12000);
  assert.equal(JSON.parse(buildQueueRequest(SITE, KEY, long, 100).init.body).text.length, 100);
  for (const bad of [0, -5, 1.5, "9", null, NaN]) {
    assert.equal(JSON.parse(buildQueueRequest(SITE, KEY, long, bad).init.body).text.length, 12000, String(bad));
  }
});

test("buildQueueRequest never leaves half a surrogate pair at the cut", () => {
  const page = { text: "ab" + "\u{1F600}".repeat(4), url: "https://e.com/", title: "" };
  const text = JSON.parse(buildQueueRequest(SITE, KEY, page, 3).init.body).text;
  assert.equal(text, "ab"); // the emoji would be split, so it is dropped
});

test("buildQueueRequest: a missing title is blank; a bad site or key is refused", () => {
  const body = JSON.parse(buildQueueRequest(SITE, KEY, { text: "t", url: "https://e.com/" }).init.body);
  assert.equal(body.title, "");
  assert.throws(() => buildQueueRequest("http://equanta.example", KEY, QPAGE), { message: SITE_MESSAGE });
  assert.throws(() => buildQueueRequest(SITE, "nope", QPAGE), { message: KEY_MESSAGE });
});

test("buildQueueInfoRequest is a GET to /api/queue with the same safety settings", () => {
  const { url, init } = buildQueueInfoRequest(SITE + "/", KEY);
  assert.equal(url, "https://equanta.example/api/queue");
  assert.equal(init.method, "GET");
  assert.equal(init.headers.Authorization, `Bearer ${KEY}`);
  assert.equal(init.body, undefined);
  assert.equal(init.redirect, "error");
  assert.equal(init.credentials, "omit");
  assert.equal(init.cache, "no-store");
  assert.throws(() => buildQueueInfoRequest("https://x.example/app", KEY), { message: SITE_MESSAGE });
  assert.throws(() => buildQueueInfoRequest(SITE, "nope"), { message: KEY_MESSAGE });
});

const INFO = { items: [], count: 3, max: 25, text_max_chars: 8000, screen_on: false };

test("pickMode: 200 with screen off is one Send to Equanta button", () => {
  const m = pickMode(INFO, 200);
  assert.equal(m.mode, "send");
  assert.equal(m.sendLabel, "Send to Equanta");
  assert.equal(m.idle, "3 pages waiting for Claude");
  assert.equal(m.cap, 8000);
  assert.equal(m.notice, null);
});

test("pickMode: 200 with screen on is Screen (primary) plus Send to queue instead", () => {
  const m = pickMode({ ...INFO, screen_on: true, count: 1 }, 200);
  assert.equal(m.mode, "both");
  assert.equal(m.sendLabel, "Send to queue instead");
  assert.equal(m.idle, "1 page waiting for Claude");
});

test("pickMode: an empty queue says so", () => {
  assert.equal(pickMode({ ...INFO, count: 0 }, 200).idle, "No pages waiting for Claude");
});

test("pickMode: an older site (404, 405) keeps today's popup", () => {
  for (const status of [404, 405]) {
    const m = pickMode({ error: "Not found." }, status);
    assert.equal(m.mode, "screen", String(status));
    assert.equal(m.notice, null);
    assert.equal(m.idle, "");
    assert.equal(m.cap, QUEUE_TEXT_DEFAULT);
  }
});

test("pickMode: 401 shows the sign-in message and no buttons", () => {
  const m = pickMode({ error: "Sign in again: the key is missing or not valid." }, 401);
  assert.equal(m.mode, "blocked");
  assert.equal(m.notice, "Sign in again: the key is missing or not valid.");
  assert.equal(pickMode(null, 401).mode, "blocked");
  assert.ok(pickMode(null, 401).notice.length > 0);
});

test("pickMode: offline hides Send and keeps Screen, with the offline message", () => {
  const m = pickMode(null, 0);
  assert.equal(m.mode, "screen");
  assert.equal(m.notice, OFFLINE);
});

test("pickMode: any other answer falls back to today's popup, nothing is trusted", () => {
  for (const [reply, status] of [[null, 500], [{}, 200], [{ screen_on: "yes", count: 1 }, 200], ["x", 200], [INFO, 302]]) {
    const m = pickMode(reply, status);
    assert.equal(m.mode, "screen", `${status} ${JSON.stringify(reply)}`);
    assert.equal(m.notice, null);
  }
});

test("pickMode: odd count or cap values are ignored", () => {
  const m = pickMode({ screen_on: false, count: -1, text_max_chars: "big" }, 200);
  assert.equal(m.mode, "send");
  assert.equal(m.idle, "");
  assert.equal(m.cap, QUEUE_TEXT_DEFAULT);
});

const SAVED = { message: "Saved.", count: 3, max: 25, replaced: false, truncated: false, already_saved: false, disclaimer: "Screening only." };
const allText = (d) => d.lines.map((l) => l.text).join(" | ");

test("describeQueued: a plain save", () => {
  const d = describeQueued(SAVED, 200);
  assert.equal(d.error, null);
  assert.equal(d.title, "");
  assert.equal(d.lines[0].text, 'Saved for Claude. 3 pages waiting. In Claude on your Mac, ask: "Screen my Equanta queue."');
  assert.ok(!allText(d).includes("/tabs"));
  assert.equal(d.lines.length, 1);
  assert.equal(d.disclaimer, "Screening only.");
});

test("describeQueued: one page waiting is singular", () => {
  assert.match(describeQueued({ ...SAVED, count: 1 }, 200).lines[0].text, /Saved for Claude\. 1 page waiting\./);
});

test("describeQueued: replaced adds the saved-copy line", () => {
  const d = describeQueued({ ...SAVED, replaced: true }, 200);
  assert.ok(allText(d).includes("Already in the queue, saved copy updated."));
});

test("describeQueued: truncated names the cap, the server's or 12,000", () => {
  assert.ok(allText(describeQueued({ ...SAVED, truncated: true }, 200)).includes("Long page, saved the first 12,000 characters."));
  assert.ok(allText(describeQueued({ ...SAVED, truncated: true }, 200, 8000)).includes("Long page, saved the first 8,000 characters."));
});

test("describeQueued: the notice shows when the extension cut the page, even if the server says truncated:false", () => {
  // the real path: a long page, the request built, a server reply for the (already cut) text
  const long = { text: "a".repeat(QUEUE_TEXT_DEFAULT + 1), url: "https://e.com/", title: "t" };
  const built = buildQueueRequest(SITE, KEY, long, 8000);
  assert.equal(built.cut, true);
  assert.equal(JSON.parse(built.init.body).text.length, 8000);
  const reply = { ...SAVED, truncated: false };
  const d = describeQueued(reply, 200, 8000, built.cut);
  assert.ok(allText(d).includes("Long page, saved the first 8,000 characters."));
});

test("describeQueued: no cut and truncated:false shows no long-page notice", () => {
  const built = buildQueueRequest(SITE, KEY, { text: "short page", url: "https://e.com/", title: "t" }, 8000);
  assert.equal(built.cut, false);
  assert.ok(!allText(describeQueued({ ...SAVED, truncated: false }, 200, 8000, built.cut)).includes("Long page"));
  assert.ok(!allText(describeQueued({ ...SAVED, truncated: false }, 200)).includes("Long page")); // cut left out
});

test("buildQueueRequest: text exactly at the cap is not a cut", () => {
  const built = buildQueueRequest(SITE, KEY, { text: "a".repeat(100), url: "https://e.com/", title: "" }, 100);
  assert.equal(built.cut, false);
});

test("buildQueueRequest cuts a huge title to 200 characters, never mid-emoji", () => {
  assert.equal(QUEUE_TITLE_MAX, 200);
  const plain = { text: "t", url: "https://e.com/", title: "T".repeat(100000) };
  assert.equal(JSON.parse(buildQueueRequest(SITE, KEY, plain).init.body).title.length, 200);
  const emoji = { text: "t", url: "https://e.com/", title: "x".repeat(199) + "\u{1F600}".repeat(3) };
  const title = JSON.parse(buildQueueRequest(SITE, KEY, emoji).init.body).title;
  assert.equal(title, "x".repeat(199)); // the emoji would be split, so it is dropped
  const exact = { text: "t", url: "https://e.com/", title: "y".repeat(200) };
  assert.equal(JSON.parse(buildQueueRequest(SITE, KEY, exact).init.body).title.length, 200);
});

test("describeQueued: a link that is already a saved listing says Claude will re-check it", () => {
  const d = describeQueued({ ...SAVED, already_saved: true }, 200);
  assert.ok(allText(d).includes("already saved as a listing"));
});

test("describeQueued: full queue shows the server's own words as an error", () => {
  const msg = "The queue is full (25 pages waiting). In Claude on your Mac, ask: \"Screen my Equanta queue.\" Or remove some on your dashboard.";
  const d = describeQueued({ error: msg, disclaimer: "Screening only." }, 400);
  assert.equal(d.error, msg);
  assert.deepEqual(d.lines, []);
  assert.equal(d.disclaimer, "Screening only.");
});

test("describeQueued: 409 is busy, try again", () => {
  assert.equal(describeQueued({ error: "Version conflict." }, 409).error, BUSY_MESSAGE);
  assert.equal(BUSY_MESSAGE, "Busy, try again.");
});

test("describeQueued: 401 shows the server's sign-in words, with a fallback", () => {
  assert.equal(describeQueued({ error: "Sign in again." }, 401).error, "Sign in again.");
  assert.match(describeQueued(null, 401).error, /Sign in again/);
});

test("describeQueued: 0 is offline", () => {
  assert.equal(describeQueued(null, 0).error, OFFLINE);
});

test("describeQueued: too big, a server fault and an empty reply all give a plain error", () => {
  assert.match(describeQueued(null, 413).error, /too large/);
  assert.match(describeQueued({}, 500).error, /status 500/);
  assert.match(describeQueued({ message: "x" }, 200).error, /problem/); // a 200 with no page count is not trusted
});

test("describeQueued: server text stays plain text, never turned into markup", () => {
  const d = describeQueued({ error: "<img src=x onerror=alert(1)>" }, 400);
  assert.equal(d.error, "<img src=x onerror=alert(1)>"); // the popup shows it with textContent only
});
