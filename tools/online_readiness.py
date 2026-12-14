"""Moving from local mode to online mode: what each page needs.

  python tools/online_readiness.py            a checklist in Markdown (what the admin page shows)
  python tools/online_readiness.py --json     the same as JSON (the local helper's /api/local/readiness)
  python tools/online_readiness.py --out FILE write the Markdown checklist to FILE

Read-only. For every page it looks at the choices already made (status, addresses, components, settings,
CSS) and at the CMS8 block on record (page-layers/blocks.json), and says what has to happen before the page
runs online:

  ready             nothing to fix; replace its CMS8 block with the one-line Embed when convenient
  fix first         the checks fail, or it uses components that aren't reviewed yet; online publishing would refuse it
  off               switched off: nothing to move (delete any old block in CMS8)

Moving is not urgent: an article that keeps its self-contained block keeps working exactly as it is. It just
stops getting updates (new component versions, fixes, the kill switch) until its block is replaced by the Embed.
"""
import argparse, json, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "page-layers" / "tools"))
import pl  # noqa: E402

BLOCKS = ROOT / "page-layers" / "blocks.json"


def evaluate():
    cfg = json.loads((ROOT / "layers.config.json").read_text(encoding="utf-8"))
    host = cfg["host"]
    reg, pages = pl.registry(), pl.pages()
    blocks = pl.load(BLOCKS, None) or {}
    out = []
    for pid, page in pages.items():
        status = page.get("status", "live")
        rec = blocks.get(pid) or {}
        pasted, expected = rec.get("pasted"), rec.get("expected")
        comps = pl.component_list(page, reg) if status != "off" else []
        unreviewed = [c for c in comps if (reg.get(c) or {}).get("status", "proposed") != "reviewed"]
        errors = [m for lvl, m in pl.check_page(pid, page, pages) if lvl == "error"] if status != "off" else []
        todo = []
        if status == "off":
            state = "off"
            if pasted:
                todo.append("Delete the old Page Layers block from the article in CMS8 (the page is switched off).")
        else:
            for e in errors:
                todo.append("Fix: " + e)
            if unreviewed:
                todo.append("Get these components reviewed, or untick them: " + ", ".join(unreviewed) + ".")
            state = "fix first" if todo else "ready"
            where = ", ".join(page.get("paths", [])) or "(no address)"
            if pasted:
                todo.append(f"In CMS8, replace the article's block (version {pasted['version']}, pasted on {pasted.get('where', '?')}) "
                            f"with the one-line Embed. Articles: {where}.")
            else:
                todo.append(f"In CMS8, add the one-line Embed at the top of the article body. Articles: {where}.")
            todo.append("Check the article with ?layers=status, then ?layers=off for the classic look.")
        out.append({"id": pid, "title": page.get("title", pid), "paths": page.get("paths", []), "status": status,
                    "state": state, "components": comps, "unreviewed": unreviewed, "errors": errors,
                    "block": {"pasted": pasted, "expected": expected,
                              "outdated": bool(pasted and expected and pasted.get("version") != expected.get("version"))},
                    "todo": todo})
    embed = f'[{{Embed\n<script src="https://{host}/pl.js"></script>\n}}]'
    return {"host": host, "embed": embed, "pages": out,
            "summary": {s: sum(1 for p in out if p["state"] == s) for s in ("ready", "fix first", "off")}}


def markdown(r):
    s = r["summary"]
    lines = ["# Moving Page Layers from local to online: page checklist", "",
             f"{len(r['pages'])} page(s): {s['ready']} ready, {s['fix first']} to fix first, {s['off']} off.", "",
             "Nothing breaks if a page waits: an article keeps its self-contained block and keeps working, "
             "but it gets no updates (new component versions, fixes, the kill switch) until its block is replaced "
             "by the one-line Embed below.", "", "The Embed line (the same for every article):", "", "```", r["embed"], "```", ""]
    for p in r["pages"]:
        lines += [f"## {p['title']} ({p['id']}): {p['state']}", ""]
        if p["paths"]:
            lines.append("Articles: " + ", ".join(p["paths"]))
        if p["components"]:
            lines.append("Components: " + ", ".join(p["components"]))
        lines.append("")
        lines += [f"- [ ] {t}" for t in p["todo"]] or ["- Nothing to do."]
        lines.append("")
    return "\n".join(lines)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--out")
    o = ap.parse_args()
    r = evaluate()
    text = json.dumps(r, indent=2, ensure_ascii=False) if o.json else markdown(r)
    if o.out:
        Path(o.out).write_text(text + "\n", encoding="utf-8", newline="\n")
        print(f"wrote {o.out}")
    else:
        sys.stdout.reconfigure(encoding="utf-8")
        print(text)
