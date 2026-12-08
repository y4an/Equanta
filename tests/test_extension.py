"""Checks on the Chrome extension: manifest, safe DOM use, disclaimer, and its JS tests."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from equanta.report import DISCLAIMER

EXT = Path(__file__).resolve().parent.parent / "src" / "equanta" / "web" / "extension"
JS_FILES = sorted(p for p in EXT.glob("*") if p.suffix in {".js", ".mjs"})
HTML_FILES = sorted(EXT.glob("*.html"))


def manifest() -> dict:
    return json.loads((EXT / "manifest.json").read_text(encoding="utf-8"))


def test_manifest_is_mv3_with_minimal_permissions():
    m = manifest()
    assert m["manifest_version"] == 3
    assert m["name"] == "Equanta"
    assert m["action"]["default_popup"] == "popup.html"
    assert m["options_ui"]["page"] == "options.html"
    assert m["permissions"] == ["activeTab", "scripting", "storage"]
    assert m["optional_host_permissions"] == [
        "https://*/*", "http://127.0.0.1/*", "http://localhost/*",
    ]
    for banned in ("host_permissions", "content_scripts", "background",
                   "externally_connectable", "web_accessible_resources"):
        assert banned not in m, banned
    # nothing remote: no URL in the manifest apart from the match patterns above
    rest = {k: v for k, v in m.items() if k != "optional_host_permissions"}
    assert not re.search(r"https?://", json.dumps(rest))


def test_every_file_the_manifest_names_exists():
    m = manifest()
    for name in (m["action"]["default_popup"], m["options_ui"]["page"]):
        assert (EXT / name).is_file(), name


def test_extension_files_load_nothing_remote():
    for p in HTML_FILES + [EXT / "popup.css"] + JS_FILES:
        if p.name == "screen.test.mjs":
            continue  # test data holds example addresses
        text = p.read_text(encoding="utf-8")
        assert not re.search(r"""(src|href)\s*=\s*["']\s*(https?:)?//""", text), p.name
        assert "@import" not in text, p.name
        assert "url(http" not in text, p.name


def test_html_pages_use_only_local_scripts_and_no_inline_code():
    assert HTML_FILES
    for p in HTML_FILES:
        text = p.read_text(encoding="utf-8")
        scripts = re.findall(r"<script\b([^>]*)>(.*?)</script>", text, re.S)
        assert scripts, p.name
        for attrs, body in scripts:
            assert 'src="' in attrs and body.strip() == "", p.name
        assert not re.search(r"\son[a-z]+\s*=", text), p.name  # no inline handlers
        assert "style=" not in text, p.name


def test_no_innerhtml_or_eval_in_extension_js():
    banned = ["innerHTML", "outerHTML", "insertAdjacentHTML", "eval(", "new Function",
              "document.write", 'setTimeout("', 'setInterval("']
    assert JS_FILES
    for p in JS_FILES:
        text = p.read_text(encoding="utf-8")
        for word in banned:
            assert word not in text, f"{p.name} uses {word}"


def test_popup_shows_disclaimer_text():
    html = (EXT / "popup.html").read_text(encoding="utf-8")
    assert "Screening only" in html
    assert DISCLAIMER in html  # the exact sentence the memos carry
    # and the popup shows the API's own disclaimer when the reply has one
    assert "disclaimer" in (EXT / "popup.js").read_text(encoding="utf-8")


def test_popup_shows_what_the_plan_asks_for():
    html = (EXT / "popup.html").read_text(encoding="utf-8")
    assert "Screen this page" in html
    assert "Open in Equanta" in html
    js = (EXT / "popup.js").read_text(encoding="utf-8")
    assert "textContent" in js
    assert '"_blank"' in js and "noopener" in js  # the link opens in a new tab


def test_manifest_is_version_0_4_0_and_names_both_modes():
    m = manifest()
    assert m["version"] == "0.4.0"
    for text in (m["description"], m["action"]["default_title"]):
        assert "Screen" in text and "send" in text.lower(), text


def test_popup_has_send_button_and_queue_states():
    html = (EXT / "popup.html").read_text(encoding="utf-8")
    assert 'id="send"' in html and 'id="screen"' in html
    js = (EXT / "popup.js").read_text(encoding="utf-8")
    screen_js = (EXT / "screen.js").read_text(encoding="utf-8")
    assert "Saving this page for Claude." in js
    assert "Send to Equanta" in screen_js and "Send to queue instead" in screen_js
    for helper in ("buildQueueRequest", "buildQueueInfoRequest", "describeQueued", "pickMode"):
        assert helper in js, helper
    # the info request runs after the setup and permission checks, so no network before them
    mode = js[js.index("async function chooseMode"):]
    assert mode.index("setupProblem") < mode.index("permissions.contains") < mode.index("buildQueueInfoRequest")


def test_extension_text_never_names_the_internal_tabs_command():
    for p in HTML_FILES + [EXT / "popup.css", EXT / "manifest.json"] + JS_FILES:
        if p.name == "screen.test.mjs":
            continue
        assert "/tabs" not in p.read_text(encoding="utf-8"), p.name
    assert 'Screen my Equanta queue.' in (EXT / "screen.js").read_text(encoding="utf-8")


def test_popup_js_puts_server_text_in_only_through_textcontent():
    js = (EXT / "popup.js").read_text(encoding="utf-8")
    assert "popup.js" in {p.name for p in JS_FILES}  # the scan below covers the popup
    # no markup-parsing or attribute sinks fed from the page
    assert not re.search(r"\.(innerHTML|outerHTML|srcdoc|src|onclick|onload)\s*=", js)
    assert not re.search(r"\b(createContextualFragment|DOMParser|insertAdjacent\w*|document\.write)\b", js)
    # the only attribute set from a server value is the listing link, and that is built by listingLink
    assert len(re.findall(r"\.href\s*=", js)) == 1 and "d.link" in js
    # the popup never logs: no key, no page text
    assert "console." not in js
    # every place a line of server text is shown goes via textContent
    assert js.count("textContent") >= 4


def test_js_modules_are_marked_as_modules_for_node():
    pkg = json.loads((EXT / "package.json").read_text(encoding="utf-8"))
    assert pkg["type"] == "module"


def test_options_page_checks_site_and_key_before_saving():
    js = (EXT / "options.js").read_text(encoding="utf-8")
    assert "planSave" in js and "checkKey" in js  # planSave checks the site, the key and a changed site
    assert "permissions.request" in js


@pytest.mark.skipif(shutil.which("node") is None,
                    reason="node is not installed here; the JS tests run in CI (and wherever node exists)")
def test_screen_js_unit_tests_pass_under_node():
    done = subprocess.run(["node", "--test", str(EXT / "screen.test.mjs")],
                          capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stdout + done.stderr
