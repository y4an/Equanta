"""The Vercel entry (root app.py): it starts without the anthropic package, and finds its files from anywhere."""

import fnmatch
import json
import subprocess
import sys
from pathlib import Path

from equanta.web import live
from equanta.web.api import SCREEN_OFF

ROOT = Path(__file__).resolve().parents[1]

# imports the root app.py by path with anthropic blocked, makes one request, prints what happened
RUNNER = """
import importlib.util, io, json, sys
sys.modules["anthropic"] = None  # a blocked import raises ImportError, like a missing package
spec = importlib.util.spec_from_file_location("vercel_entry", sys.argv[1])
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
seen = {}
def start(status, headers):
    seen["status"] = status
environ = {"REQUEST_METHOD": "GET", "PATH_INFO": "/", "QUERY_STRING": "", "SERVER_NAME": "x.example",
           "SERVER_PORT": "443", "HTTP_HOST": "x.example", "wsgi.url_scheme": "https",
           "REMOTE_ADDR": "203.0.113.5", "wsgi.input": io.BytesIO(b""), "CONTENT_LENGTH": "0"}
body = b"".join(mod.app(environ, start)).decode()
print(json.dumps({"callable": callable(mod.app), "status": seen["status"], "body": body}))
"""

GOOD_ENV = {
    "SUPABASE_URL": "https://project-ref.supabase.co",
    "SUPABASE_ANON_KEY": "anon-secret-value-222",
    "SUPABASE_SERVICE_ROLE_KEY": "service-ROLE-secret-value-111",
    "ANTHROPIC_API_KEY": "sk-ant-secret-value-333",
    "EQUANTA_SECRET": "ab" * 32,
    "EQUANTA_PUBLIC_ORIGIN": "https://equanta.example",
    "EQUANTA_ALLOWED_USERS": "owner@example.com",
    "EQUANTA_OWNER_EMAILS": "owner@example.com",
}


def run(tmp_path, env):
    # clean environment, working directory somewhere else, anthropic blocked
    proc = subprocess.run([sys.executable, "-c", RUNNER, str(ROOT / "app.py")], cwd=tmp_path, env=env,
                          capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout.strip().splitlines()[-1]), proc.stderr


def test_import_without_anthropic_gives_wsgi_callable(tmp_path):
    out, _ = run(tmp_path, {})
    assert out["callable"] is True


def test_first_request_with_no_settings_is_the_fixed_reply(tmp_path):
    out, err = run(tmp_path, {})
    assert out["status"].startswith("500")
    assert out["body"] == live.FIXED_REPLY
    assert "site not set up" in err


def test_key_set_but_anthropic_missing_gives_a_clear_startup_error(tmp_path):
    out, err = run(tmp_path, dict(GOOD_ENV))
    assert out["body"] == live.FIXED_REPLY
    assert "anthropic package is not installed" in err
    assert GOOD_ENV["ANTHROPIC_API_KEY"] not in err  # names only, never a value


# a signed-in POST to /api/screen on the entry, anthropic blocked; only the key store and the owner's email lookup are swapped
SCREEN_RUNNER = """
import importlib.util, io, json, sys
sys.modules["anthropic"] = None
spec = importlib.util.spec_from_file_location("vercel_entry", sys.argv[1])
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
from equanta.web import keys, live
store = keys.MemoryKeyStore()
store.add("alice", keys.hash_key("eq_entry_key"), "test")
live.SupabaseKeys = lambda rest: store  # no network: the real store would call the database
live.SupabaseAdmin.email_for = lambda self, uid: 'owner@example.com'  # no network: the key's owner is on the list
seen = {}
body = b'{"page_text": "x", "source_url": "https://example.com/a"}'
environ = {"REQUEST_METHOD": "POST", "PATH_INFO": "/api/screen", "QUERY_STRING": "", "SERVER_NAME": "x.example",
           "SERVER_PORT": "443", "HTTP_HOST": "x.example", "wsgi.url_scheme": "https", "REMOTE_ADDR": "203.0.113.5",
           "wsgi.input": io.BytesIO(body), "CONTENT_LENGTH": str(len(body)),
           "HTTP_AUTHORIZATION": "Bearer eq_entry_key"}
out = b"".join(mod.app(environ, lambda s, h: seen.update(status=s))).decode()
print(json.dumps({"status": seen["status"], "body": out}))
"""


def test_no_key_and_no_anthropic_package_builds_the_site_and_screen_says_503(tmp_path):
    env = {k: v for k, v in GOOD_ENV.items() if k != "ANTHROPIC_API_KEY"}
    proc = subprocess.run([sys.executable, "-c", SCREEN_RUNNER, str(ROOT / "app.py")], cwd=tmp_path, env=env,
                          capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout.strip().splitlines()[-1])
    assert out["status"].startswith("503")
    assert json.loads(out["body"])["error"] == SCREEN_OFF
    assert "anthropic package" not in proc.stderr and "not set up" not in proc.stderr  # nothing failed to build


def test_no_key_and_no_package_serves_the_public_page(tmp_path):
    env = {k: v for k, v in GOOD_ENV.items() if k != "ANTHROPIC_API_KEY"}
    out, err = run(tmp_path, env)
    assert out["status"].startswith("200") and "tab's text goes" not in out["body"]
    assert "anthropic package" not in err


def test_config_and_static_files_resolve_from_the_repo_root():
    assert live.REPO_CONFIG == ROOT / "config.toml" and live.REPO_CONFIG.is_file()
    from equanta.web import site
    assert site._static_bytes("style.css")


def test_config_and_static_files_resolve_when_cwd_is_elsewhere(tmp_path):
    code = (
        "import sys; sys.path.insert(0, sys.argv[1] + '/src')\n"
        "from equanta.web import live, site\n"
        "assert live.REPO_CONFIG.is_file()\n"
        "cfg, text = live._load({}, None)\n"
        "assert text and site._static_bytes('app.js')\n"
        "print('ok')\n"
    )
    proc = subprocess.run([sys.executable, "-c", code, str(ROOT)], cwd=tmp_path, env={},
                          capture_output=True, text=True, timeout=60)
    assert proc.stdout.strip() == "ok", proc.stderr


def ignored(path, patterns):
    """Gitignore-style check for plain patterns: a trailing / means a folder, no / means any level,
    a leading ! puts the file back, and the last matching line wins."""
    parts = path.split("/")
    result = False
    for line in patterns:
        negate = line.startswith("!")
        pat = line[1:] if negate else line
        folder = pat.endswith("/")
        pat = pat.rstrip("/")
        if "/" in pat:
            hit = fnmatch.fnmatchcase(path, pat) or any(
                fnmatch.fnmatchcase("/".join(parts[:n]), pat) for n in range(1, len(parts)))
        elif folder:
            hit = any(fnmatch.fnmatchcase(p, pat) for p in parts[:-1])
        else:
            hit = any(fnmatch.fnmatchcase(p, pat) for p in parts)
        if hit:
            result = not negate
    return result


# what the live site needs on the host: the entry, the settings, the package and its build files
DEPLOY_FILES = {"app.py", "config.toml", "pyproject.toml", "uv.lock", "LICENSE", ".python-version", "vercel.json"}


def _vercelignore_lines():
    return [ln.strip() for ln in (ROOT / ".vercelignore").read_text().splitlines()
            if ln.strip() and not ln.startswith("#")]


def _tracked():
    return subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.splitlines()


def would_deploy(tmp_path, files):
    """The files that survive .vercelignore. Git reads the same pattern syntax, so a scratch repo
    with the file as its .gitignore lists exactly what is left."""
    repo = tmp_path / "deploy"
    for f in files:
        (repo / f).parent.mkdir(parents=True, exist_ok=True)
        (repo / f).write_text("x")
    (repo / ".gitignore").write_text((ROOT / ".vercelignore").read_text())
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    out = subprocess.run(["git", "ls-files", "-o", "--exclude-standard"], cwd=repo, capture_output=True,
                         text=True, check=True).stdout.splitlines()
    return sorted(out)


def test_vercelignore_is_an_allow_list_that_keeps_every_file_the_live_path_needs():
    lines = _vercelignore_lines()
    assert lines[0] == "*"  # everything is ignored first, then the needed files are let back in
    tracked = _tracked()
    needed = [f for f in tracked if f in DEPLOY_FILES or f.startswith("src/")]
    assert "src/equanta/web/static/style.css" in needed and "app.py" in needed and "LICENSE" in needed
    assert [f for f in needed if ignored(f, lines)] == []


def test_what_would_deploy_is_exactly_the_allow_list(tmp_path):
    # run on the tracked files plus every kind of file that must never ship
    never = [".reports/STATUS.md", ".claude/settings.json", "CLAUDE.md", ".internal.git/HEAD", ".env", ".env.local",
             "docs/notes.md", "output/01-x.md", "tests/test_app.py", "fixtures/sample_listings.csv", "README.md",
             ".github/workflows/tests.yml", ".vscode/settings.json", "notes.txt", ".reports/a/b.md"]
    tracked = _tracked()
    got = would_deploy(tmp_path, sorted(set(tracked) | set(never)))
    assert got == sorted(f for f in tracked if f in DEPLOY_FILES or f.startswith("src/"))
    for f in never:
        assert f not in got
    for prefix in (".reports", ".claude", "CLAUDE.md", ".internal.git", "tests/", "fixtures/", "README"):
        assert not [f for f in got if f.startswith(prefix)], prefix


def test_vercelignore_names_no_internal_folder():
    text = (ROOT / ".vercelignore").read_text()
    for internal in (".reports", ".claude", ".internal.git", "CLAUDE"):
        assert internal not in text  # the allow-list never mentions them: anything not listed is dropped


def test_missing_package_is_its_own_error_not_a_settings_error():
    assert not issubclass(live.MissingPackageError, live.LiveConfigError)
    assert str(live.MissingPackageError()) == live.PACKAGE_MISSING


def test_vercel_json_has_the_daily_cron_for_the_digest_run_and_nothing_else():
    import json
    from equanta.web.digest_run import DIGEST_PATH
    conf = json.loads((ROOT / "vercel.json").read_text())
    assert conf == {"crons": [{"path": DIGEST_PATH, "schedule": "0 13 * * *"}]}  # daily 13:00 UTC: Monday's run sends, a failed week is retried the next day
    assert "!vercel.json" in _vercelignore_lines()  # the allow-list lets it through
