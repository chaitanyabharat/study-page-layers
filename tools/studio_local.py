"""Page Layers Studio, local mode: a small helper that runs on your own computer.

  python tools/studio_local.py [--port 8812] [--studio PATH_TO_STUDIO_BUILD]

It reads and writes this repository on disk, builds self-contained CMS8 blocks, keeps track of which
block version each article should have and which one was confirmed pasted, and commits every change
with git under YOUR git name (git config user.name / user.email), so the history shows who did what.
Nothing is hosted and nothing is pushed: it listens on 127.0.0.1 only. Push when your team decides where
the repository lives.

The Studio (the dashboard) talks to it at /api/local/... . With --studio, the helper also serves the
Studio's built files, so http://localhost:8812/ opens the dashboard.

API (JSON). Every POST needs the header  X-Page-Layers-Local: 1  (blocks other websites from using it).
  GET  /api/local/status                     repo, branch, your git identity, unpushed/uncommitted state
  GET  /api/local/pages                      every page with its current version and paste status
  GET  /api/local/pages/<id>                 one page: page.json plus status
  GET  /api/local/components                 the component registry
  GET  /api/local/history[?page=<id>]        recent commits (who, when, what)
  POST /api/local/pages/<id>                 {"page": {...}, "message": "...", "create": false}
                                             saves page.json, runs the checks, commits (or refuses with the problems).
                                             Only title, paths, status, components, settings, css, newLookSwitch,
                                             scope and pauseReason are taken from "page"; every other field (expects,
                                             owner, notes, ...) stays as it is on disk. Always-on components are dropped.
  POST /api/local/pages/<id>/block           builds the CMS8 block, records it as the expected version, commits;
                                             returns {"block": "...", "fingerprint": {...}}. If the page hasn't changed
                                             since its last block, returns that same block ("reused": true, no commit).
  POST /api/local/pages/<id>/pasted          {"version": "...", "where": "study.com", "note": "..."}
                                             records that this version was seen on the live article, commits
  GET  /api/local/file?path=...              one file's text (page-layers/, css-refresh/, switch.json, dashboard.json)
  GET  /api/local/list?path=...              a folder's entries [{name, type: "dir"|"file"}]
  POST /api/local/save                       {"files": [{"path", "content"}], "message": "..."}: page files only
                                             (page-layers/pages/<id>/...). Runs the checks for those pages and commits,
                                             or puts everything back and refuses with the problems.
  GET  /api/local/settings                   dashboard.json (local or online for the whole team) and whether you are an admin
  POST /api/local/settings                   {"settings": {...}, "message": "..."}: admins only (dashboard.json "admins",
                                             matched to your git user.name or user.email); commits dashboard.json.
                                             Local -> online only: going back from online to local is refused. The switch
                                             also commits page-layers/online-migration.md (the page checklist).
  GET  /api/local/readiness                  what each page needs before it runs online (tools/online_readiness.py)

Without --studio, the Page Layers dashboard (admin/) is served at http://localhost:8812/admin/.
Paste status per page: "not_built", "not_pasted", "current", "outdated" (pasted version is older than the
last block built), or "rebuild_needed" (the page changed since its last block was built).
"""
import argparse, json, mimetypes, re, subprocess, sys, threading, datetime
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import urlparse, parse_qs

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "css-refresh" / "tools"))
from build_cms8_embed import make_block, make_bundle, version_of, pl  # noqa: E402
sys.path.insert(0, str(ROOT / "tools"))
import online_readiness  # noqa: E402

BLOCKS = ROOT / "page-layers" / "blocks.json"
DASHBOARD = ROOT / "dashboard.json"
READABLE = ("page-layers/", "css-refresh/", "switch.json", "dashboard.json", "layers.config.json")
PAGE_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,79}")
LOCK = threading.Lock()          # one write at a time: git and files stay consistent
MAX_BODY = 1_000_000


class Problem(Exception):
    def __init__(self, status, message, details=None):
        super().__init__(message)
        self.status, self.message, self.details = status, message, details


def git(*args, check=True):
    r = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, encoding="utf-8")
    if check and r.returncode:
        raise Problem(500, f"git {args[0]} failed", r.stderr.strip()[-2000:])
    return r.stdout.strip()


def identity():
    name, email = git("config", "user.name", check=False), git("config", "user.email", check=False)
    if not name or not email:
        raise Problem(400, "Set your git name and email first: git config --global user.name \"Your Name\" "
                           "and git config --global user.email you@study.com")
    return name, email


def now():
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat()


def load_blocks():
    data = pl.load(BLOCKS, None) or {}
    data.setdefault("_about", "Which CMS8 block version each article should have (expected) and which version was "
                              "last seen on the live article (pasted). Written by tools/studio_local.py.")
    return data


def commit(paths, message):
    name, email = identity()
    git("add", "--", *[str(p.relative_to(ROOT)) for p in paths])
    if not git("diff", "--cached", "--name-only"):
        return None
    git("-c", f"user.name={name}", "-c", f"user.email={email}", "commit", "-q", "-m", message)
    return git("rev-parse", "--short", "HEAD")


def page_path(pid):
    if not PAGE_ID.fullmatch(pid or ""):
        raise Problem(400, "Page ids use lowercase letters, numbers and dashes.")
    return pl.PAGES / pid / "page.json"


def current_version(pid):
    try:
        return version_of(make_bundle(pid)[0])
    except Exception as e:  # a broken page shouldn't break the list
        return f"error: {e}"


def paste_status(pid, page, blocks):
    rec = blocks.get(pid) or {}
    exp, seen = rec.get("expected"), rec.get("pasted")
    cur = current_version(pid) if page.get("status", "live") != "off" else None
    if page.get("status") == "off":
        state = "off"
    elif not exp:
        state = "not_built"
    elif cur != exp["version"]:
        state = "rebuild_needed"
    elif not seen:
        state = "not_pasted"
    elif seen["version"] == exp["version"]:
        state = "current"
    else:
        state = "outdated"
    return {"state": state, "current_version": cur, "expected": exp, "pasted": seen,
            "log": rec.get("log", [])[-10:]}


def summary(pid, page, blocks):
    return {"id": pid, "title": page.get("title", pid), "paths": page.get("paths", []),
            "status": page.get("status", "live"), "components": page.get("components", []),
            "paste": paste_status(pid, page, blocks)}


def run_checks(pid):
    r = subprocess.run([sys.executable, "-I", str(ROOT / "page-layers" / "tools" / "cli.py"), "check", pid],
                       cwd=ROOT, capture_output=True, text=True, encoding="utf-8")
    return r.returncode == 0, (r.stdout + r.stderr).strip()


# ---- handlers -------------------------------------------------------------------------------------------

def get_status(_q):
    name, email = git("config", "user.name", check=False), git("config", "user.email", check=False)
    upstream = git("rev-parse", "--abbrev-ref", "@{u}", check=False)
    return {"mode": "local", "repo": str(ROOT), "branch": git("rev-parse", "--abbrev-ref", "HEAD"),
            "head": git("rev-parse", "--short", "HEAD"), "user": {"name": name, "email": email},
            "uncommitted": bool(git("status", "--porcelain", check=False)),
            "unpushed": int(git("rev-list", "--count", f"{upstream}..HEAD", check=False) or 0) if upstream else None,
            "upstream": upstream or None,
            "sites": json.loads((ROOT / "layers.config.json").read_text(encoding="utf-8"))["sites"]}


def get_pages(_q):
    blocks = load_blocks()
    return [summary(pid, page, blocks) for pid, page in pl.pages().items()]


def get_page(pid):
    p = page_path(pid)
    if not p.exists():
        raise Problem(404, f"No page called {pid}.")
    page = pl.load(p)
    return {"page": page, **summary(pid, page, load_blocks())}


def get_components(_q):
    return pl.registry()


def get_history(q):
    pid = (q.get("page") or [None])[0]
    paths = ["page-layers/pages", "page-layers/blocks.json", "switch.json"]
    if pid:
        page_path(pid)
        paths = [f"page-layers/pages/{pid}", "page-layers/blocks.json"]
    out = git("log", "-n", "50", "--format=%h%x1f%an%x1f%ae%x1f%aI%x1f%s", "--", *paths, check=False)
    rows = [dict(zip(["sha", "who", "email", "when", "message"], line.split("\x1f"))) for line in out.splitlines() if line]
    return rows


# The only page.json fields the Studio may change. Everything else (expects, owner, notes, ...) is kept
# exactly as it is on disk, so a dashboard bug can't wipe the markup contract or other hand-written data.
EDITABLE = {"title": str, "paths": list, "status": str, "components": list, "settings": dict, "css": list,
            "newLookSwitch": bool, "scope": str, "pauseReason": str}


def merge_page(current, incoming, pid):
    page = dict(current)
    for key, kind in EDITABLE.items():
        if key in incoming and incoming[key] is not None:
            if not isinstance(incoming[key], kind):
                raise Problem(400, f"\"{key}\" should be a {kind.__name__}.")
            page[key] = incoming[key]
    if page.get("status", "live") not in ("live", "draft", "off"):
        raise Problem(400, "Status must be live, draft or off.")
    for key in ("paths", "components", "css"):
        if not all(isinstance(x, str) for x in page.get(key, [])):
            raise Problem(400, f"Every entry in \"{key}\" must be text.")
    reg = pl.registry()
    auto = {cid for cid, meta in reg.items() if meta.get("auto")} | {"core"}
    page["components"] = [c for c in dict.fromkeys(page.get("components", [])) if c not in auto]
    page["id"] = pid
    return page


def post_page(pid, body):
    p = page_path(pid)
    page, message = body.get("page"), (body.get("message") or "").strip()
    if not isinstance(page, dict):
        raise Problem(400, "Send the page settings as \"page\".")
    if not message:
        raise Problem(400, "Say what you changed (\"message\").")
    if p.exists() == bool(body.get("create")):
        raise Problem(409, f"{pid} already exists." if p.exists() else f"No page called {pid}.")
    old = p.read_text(encoding="utf-8") if p.exists() else None
    page = merge_page(json.loads(old) if old else {}, page, pid)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(page, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    ok, report = run_checks(pid)
    if not ok:
        if old is None:
            p.unlink(); p.parent.rmdir() if not any(p.parent.iterdir()) else None
        else:
            p.write_text(old, encoding="utf-8", newline="\n")
        raise Problem(422, "The checks found problems, so nothing was saved.", report)
    sha = commit([p], f"{'Add' if old is None else 'Update'} page {pid}: {message}")
    return {"saved": True, "commit": sha, "checks": report, **get_page(pid)}


def post_block(pid, _body):
    p = page_path(pid)
    if not p.exists():
        raise Problem(404, f"No page called {pid}.")
    page = pl.load(p)
    if page.get("status") == "off":
        raise Problem(409, "This page is switched off. To turn it off on the article, delete its block in CMS8 "
                           "and save; there is no block to build.")
    out = ROOT / "dist" / "cms8" / f"{pid}-embed.txt"
    blocks = load_blocks()
    rec = blocks.setdefault(pid, {})
    exp = rec.get("expected") or {}
    # Copying again must not make a new block: if the saved block is the expected, current version, reuse it.
    if exp and out.exists() and current_version(pid) == exp.get("version"):
        block = out.read_text(encoding="utf-8")
        if f'data-version="{exp["version"]}"' in block:
            return {"block": block, "fingerprint": {"page": pid, **{k: exp[k] for k in ("version", "built", "by")}},
                    "commit": None, "reused": True, "saved_to": str(out.relative_to(ROOT)),
                    "check_url_hint": "Open the article with ?layers=status and compare the version in the badge."}
    name, _ = identity()
    block, fp = make_block(pid, name)
    fp_rec = {k: fp[k] for k in ("version", "built", "by")}
    fp_rec["at"] = now()
    rec["expected"] = fp_rec
    rec.setdefault("log", []).append({"event": "built", **fp_rec})
    rec["log"] = rec["log"][-50:]
    pl.dump(BLOCKS, blocks)
    sha = commit([BLOCKS], f"Build CMS8 block for {pid}: version {fp['version']}")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(block, encoding="utf-8", newline="\n")
    return {"block": block, "fingerprint": fp, "commit": sha, "saved_to": str(out.relative_to(ROOT)),
            "check_url_hint": "Open the article with ?layers=status and compare the version in the badge."}


def post_pasted(pid, body):
    p = page_path(pid)
    if not p.exists():
        raise Problem(404, f"No page called {pid}.")
    version = (body.get("version") or "").strip().lower()
    if not re.fullmatch(r"[0-9a-f]{12}", version):
        raise Problem(400, "The version is the 12-character code shown in the ?layers=status badge.")
    where = (body.get("where") or "study.com").strip()
    if where not in json.loads((ROOT / "layers.config.json").read_text(encoding="utf-8"))["sites"]:
        raise Problem(400, f"{where} is not one of the allowed sites.")
    name, _ = identity()
    blocks = load_blocks()
    rec = blocks.setdefault(pid, {})
    seen = {"version": version, "where": where, "confirmed_by": name, "at": now(),
            "note": str(body.get("note") or "")[:300]}
    rec["pasted"] = seen
    rec.setdefault("log", []).append({"event": "pasted", **seen})
    rec["log"] = rec["log"][-50:]
    pl.dump(BLOCKS, blocks)
    exp = (rec.get("expected") or {}).get("version")
    sha = commit([BLOCKS], f"Confirm block on {where} for {pid}: version {version}"
                           f"{'' if version == exp else ' (not the expected ' + str(exp) + ')'}")
    return {"recorded": True, "commit": sha, **get_page(pid)}


# ---- files, saving and the team's dashboard settings ----------------------------------------------------

def repo_file(rel, prefixes=READABLE):
    rel = (rel or "").replace("\\", "/").lstrip("/")
    if not rel or ".." in rel.split("/") or not any(rel == x.rstrip("/") or rel.startswith(x) for x in prefixes):
        raise Problem(403, f"{rel or 'That path'} isn't something the dashboard may open.")
    p = (ROOT / rel).resolve()
    if ROOT not in p.parents:
        raise Problem(403, "Outside the repository.")
    return p


def get_file(q):
    p = repo_file((q.get("path") or [""])[0])
    if not p.is_file():
        raise Problem(404, "Not found.")
    return p.read_text(encoding="utf-8")


def get_list(q):
    p = repo_file((q.get("path") or [""])[0])
    if not p.is_dir():
        raise Problem(404, "Not found.")
    return [{"name": c.name, "type": "dir" if c.is_dir() else "file"} for c in sorted(p.iterdir())]


def post_save(body):
    files, message = body.get("files"), (body.get("message") or "").strip()
    if not isinstance(files, list) or not files or not all(isinstance(f, dict) for f in files):
        raise Problem(400, "Send the changed files as \"files\".")
    if not message:
        raise Problem(400, "Say what you changed (\"message\").")
    todo, pids = [], set()
    for f in files:
        p = repo_file(f.get("path"), ("page-layers/pages/",))
        rel = p.relative_to(ROOT).as_posix().split("/")
        if len(rel) != 4 or not PAGE_ID.fullmatch(rel[2]) or not isinstance(f.get("content"), str):
            raise Problem(400, f"{f.get('path')}: only files directly inside a page's folder can be saved here.")
        text = f["content"]
        if rel[3] == "page.json":
            try:
                incoming = json.loads(text)
            except ValueError:
                raise Problem(400, "page.json isn't valid JSON.")
            current = pl.load(p) if p.exists() else {}
            text = json.dumps(merge_page(current, incoming, rel[2]), indent=2, ensure_ascii=False) + "\n"
        elif not rel[3].endswith(".css"):
            raise Problem(400, f"{f.get('path')}: only page.json and .css files can be saved here.")
        todo.append((p, text)); pids.add(rel[2])
    backup = {p: (p.read_bytes() if p.exists() else None) for p, _ in todo}
    for p, text in todo:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8", newline="\n")
    problems = []
    for pid in sorted(pids):
        ok, report = run_checks(pid)
        if not ok:
            problems.append(report)
    if problems:
        for p, b in backup.items():
            p.unlink() if b is None else p.write_bytes(b)
        raise Problem(422, "The checks found problems, so nothing was saved.", "\n\n".join(problems))
    sha = commit([p for p, _ in todo], message)
    blocks = load_blocks()
    return {"saved": True, "commit": sha,
            "pages": {pid: summary(pid, pl.load(page_path(pid)), blocks) for pid in sorted(pids)}}


PROVIDERS = ("github", "gitlab", "gitea")


def load_dashboard():
    return pl.load(DASHBOARD, None) or {"mode": "local", "online": {}, "admins": []}


def is_admin(settings):
    admins = {a.strip().lower() for a in settings.get("admins", []) if isinstance(a, str) and a.strip()}
    name, email = git("config", "user.name", check=False), git("config", "user.email", check=False)
    return not admins or name.lower() in admins or email.lower() in admins


def get_settings(_q):
    s = load_dashboard()
    return {"settings": s, "isAdmin": is_admin(s)}


def get_readiness(_q):
    return online_readiness.evaluate()


def post_settings(body):
    current = load_dashboard()
    if not is_admin(current):
        raise Problem(403, "Only the admins listed in dashboard.json can change how the team works.")
    new, message = body.get("settings"), (body.get("message") or "").strip()
    if not isinstance(new, dict) or new.get("mode") not in ("local", "online"):
        raise Problem(400, "mode must be local or online.")
    if current.get("mode") == "online" and new["mode"] == "local":
        raise Problem(409, "Going back from online to local isn't allowed from the dashboard: every article would need "
                           "a pasted block again and the kill switch would stop working. Plan it with engineering first.")
    online = new.get("online") or {}
    if new["mode"] == "online":
        if online.get("provider") not in PROVIDERS:
            raise Problem(400, "The git provider must be one of: " + ", ".join(PROVIDERS) + ".")
        if not re.fullmatch(r"https://[^\s/]+(/[^\s]*)?", online.get("server") or ""):
            raise Problem(400, "The server address must start with https://")
        if not re.fullmatch(r"[\w.-]+(/[\w.-]+)+", online.get("repo") or ""):
            raise Problem(400, "The repository looks like group/name.")
    admins = [a.strip() for a in new.get("admins", current.get("admins", [])) if isinstance(a, str) and a.strip()]
    if not admins:
        raise Problem(400, "Keep at least one admin.")
    going_online = current.get("mode") != "online" and new["mode"] == "online"
    name, _ = identity()
    out = {"_about": current.get("_about", ""), "mode": new["mode"],
           "online": {"provider": online.get("provider", "github"), "server": (online.get("server") or "").rstrip("/"),
                      "repo": online.get("repo", ""), "branch": online.get("branch") or "main",
                      "requireChecks": bool(online.get("requireChecks", True))},
           "admins": admins}
    if current.get("onlineSince"):
        out["onlineSince"] = current["onlineSince"]
    paths = [DASHBOARD]
    if going_online:
        out["onlineSince"] = {"at": now(), "by": name}
        checklist = ROOT / "page-layers" / "online-migration.md"
        checklist.write_text(online_readiness.markdown(online_readiness.evaluate()) + "\n", encoding="utf-8", newline="\n")
        paths.append(checklist)
    pl.dump(DASHBOARD, out)
    sha = commit(paths, message or f"Dashboard: the team uses {new['mode']} mode")
    return {"saved": True, "commit": sha, "settings": out, "isAdmin": is_admin(out),
            "checklist": "page-layers/online-migration.md" if going_online else None}


ROUTES_GET = {"status": get_status, "pages": get_pages, "components": get_components, "history": get_history,
              "list": get_list, "settings": get_settings, "readiness": get_readiness}


class Handler(BaseHTTPRequestHandler):
    server_version = "PageLayersLocal/1"
    studio_dir = None

    def log_message(self, fmt, *args):
        sys.stderr.write("  " + (fmt % args) + "\n")

    def _host_ok(self):
        port = self.server.server_address[1]
        return self.headers.get("Host", "") in (f"127.0.0.1:{port}", f"localhost:{port}")

    def _origin_ok(self):
        origin = self.headers.get("Origin")
        port = self.server.server_address[1]
        return origin is None or origin in (f"http://127.0.0.1:{port}", f"http://localhost:{port}")

    def _send(self, status, data, ctype="application/json; charset=utf-8"):
        body = data if isinstance(data, bytes) else json.dumps(data, indent=1, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _api(self, method):
        url = urlparse(self.path)
        parts = [x for x in url.path.split("/") if x][2:]       # after /api/local
        try:
            if not self._host_ok() or not self._origin_ok():
                raise Problem(403, "Only this computer's own Studio may use the local helper.")
            if method == "GET":
                if parts == ["file"]:
                    return self._send(200, get_file(parse_qs(url.query)).encode("utf-8"), "text/plain; charset=utf-8")
                if len(parts) == 1 and parts[0] in ROUTES_GET:
                    return self._send(200, ROUTES_GET[parts[0]](parse_qs(url.query)))
                if len(parts) == 2 and parts[0] == "pages":
                    return self._send(200, get_page(parts[1]))
                raise Problem(404, "Unknown address.")
            if self.headers.get("X-Page-Layers-Local") != "1":
                raise Problem(403, "Missing the X-Page-Layers-Local header.")
            size = int(self.headers.get("Content-Length") or 0)
            if size > MAX_BODY:
                raise Problem(413, "Too much data.")
            try:
                body = json.loads(self.rfile.read(size) or b"{}")
            except ValueError:
                raise Problem(400, "The request body isn't valid JSON.")
            if not isinstance(body, dict):
                raise Problem(400, "Send a JSON object.")
            with LOCK:
                if parts == ["save"]:
                    return self._send(200, post_save(body))
                if parts == ["settings"]:
                    return self._send(200, post_settings(body))
                if len(parts) == 2 and parts[0] == "pages":
                    return self._send(200, post_page(parts[1], body))
                if len(parts) == 3 and parts[0] == "pages" and parts[2] == "block":
                    return self._send(200, post_block(parts[1], body))
                if len(parts) == 3 and parts[0] == "pages" and parts[2] == "pasted":
                    return self._send(200, post_pasted(parts[1], body))
            raise Problem(404, "Unknown address.")
        except Problem as e:
            self._send(e.status, {"error": e.message, "details": e.details})
        except Exception as e:  # keep the helper running; report the problem
            self._send(500, {"error": "Something went wrong in the local helper.", "details": repr(e)})

    def do_GET(self):
        if self.path.startswith("/api/local/"):
            return self._api("GET")
        if self.path.startswith("/api/"):     # e.g. the Studio's Cloudflare sign-in check: not here
            return self._send(404, {"error": "Not available in local mode."})
        if not self._host_ok():
            return self._send(403, {"error": "Use http://localhost or 127.0.0.1."})
        if not self.studio_dir:
            return self._dashboard()
        rel = urlparse(self.path).path.lstrip("/") or "index.html"
        f = (self.studio_dir / rel).resolve()
        if self.studio_dir not in f.parents and f != self.studio_dir or not f.is_file():
            f = self.studio_dir / "index.html"
        self._send(200, f.read_bytes(), (mimetypes.guess_type(f.name)[0] or "application/octet-stream"))

    def _dashboard(self):
        """The Page Layers dashboard (admin/), with site.json made from dashboard.json and layers.config.json."""
        path = urlparse(self.path).path
        if path in ("/", "/admin"):
            self.send_response(302); self.send_header("Location", "/admin/"); self.send_header("Content-Length", "0")
            self.end_headers(); return
        if path == "/admin/site.json":
            cfg = json.loads((ROOT / "layers.config.json").read_text(encoding="utf-8"))
            d = load_dashboard(); o = d.get("online") or {}
            return self._send(200, {"mode": d.get("mode", "local"), "provider": o.get("provider", "github"),
                                    "server": o.get("server", ""), "repo": o.get("repo", cfg.get("repo", "")),
                                    "branch": o.get("branch", "main"), "requireChecks": o.get("requireChecks", True),
                                    "admins": d.get("admins", []), "host": cfg["host"], "sites": cfg["sites"],
                                    "servedBy": "local-helper"})
        admin = (ROOT / "admin").resolve()
        f = (admin / (path[len("/admin/"):] if path.startswith("/admin/") else "")).resolve()
        if f.is_dir():
            f = f / "index.html"
        if (admin not in f.parents and f != admin) or not f.is_file():
            return self._send(404, {"error": "Not found."})
        self._send(200, f.read_bytes(), mimetypes.guess_type(f.name)[0] or "application/octet-stream")

    def do_POST(self):
        if self.path.startswith("/api/local/"):
            return self._api("POST")
        self._send(404, {"error": "Unknown address."})


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--port", type=int, default=8812)
    ap.add_argument("--studio", help="folder with the Studio's built files (its dist/), served at /")
    o = ap.parse_args()
    if o.studio:
        Handler.studio_dir = Path(o.studio).resolve()
        if not (Handler.studio_dir / "index.html").exists():
            sys.exit(f"No index.html in {Handler.studio_dir}")
    if pl.MINIFIERS_MISSING:
        sys.exit("The minifiers are missing (page-layers/tools/vendor/ was removed?), so the size checks would be wrong. "
                 "Restore that folder or run: pip install -r requirements.txt")
    srv = ThreadingHTTPServer(("127.0.0.1", o.port), Handler)
    print(f"Page Layers local helper: dashboard at http://localhost:{o.port}/admin/  (repo: {ROOT}, branch: "
          f"{git('rev-parse', '--abbrev-ref', 'HEAD')}). Ctrl+C to stop.")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
