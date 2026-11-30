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

BLOCKS = ROOT / "page-layers" / "blocks.json"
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


ROUTES_GET = {"status": get_status, "pages": get_pages, "components": get_components, "history": get_history}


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
        if not self.studio_dir:
            return self._send(200, {"ok": True, "about": "Page Layers local helper. API at /api/local/status"})
        if not self._host_ok():
            return self._send(403, {"error": "Use http://localhost or 127.0.0.1."})
        rel = urlparse(self.path).path.lstrip("/") or "index.html"
        f = (self.studio_dir / rel).resolve()
        if self.studio_dir not in f.parents and f != self.studio_dir or not f.is_file():
            f = self.studio_dir / "index.html"
        self._send(200, f.read_bytes(), (mimetypes.guess_type(f.name)[0] or "application/octet-stream"))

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
    srv = ThreadingHTTPServer(("127.0.0.1", o.port), Handler)
    print(f"Page Layers local helper on http://localhost:{o.port}/  (repo: {ROOT}, branch: "
          f"{git('rev-parse', '--abbrev-ref', 'HEAD')}). Ctrl+C to stop.")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
