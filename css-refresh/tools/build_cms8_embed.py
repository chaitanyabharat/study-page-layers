"""Build a self-contained CMS8 Embed block that turns on Page Layers for one page, with no engineering.

  python tools/build_cms8_embed.py [page-id] [--by "Name"] [--dev]   (default page: state-of-ai-jobs-and-skills)

Reads the same sources as build.py (the page's page.json, the component registry, newui.js),
minifies them, compresses the bundle (raw DEFLATE) and wraps it as base64 with a tiny loader.
Base64 and the loader avoid every character CMS8 mangles inside an Embed block: < > & in scripts
(read as tags), | [ ] '' !!! (CMS8 markup) and blank lines (turned into paragraphs).

Output: cms8-embed/<page-id>-embed.txt   paste it at the TOP of the article body in CMS8.
To turn the layers off, delete that one Embed block and save. For one view, add ?layers=off to the address.
The block only runs on the sites in layers.config.json. To check which version is pasted, open the
article with ?layers=status: a small badge shows the page, version, build date and builder.

For the hosted version (one short line per page, files on an external host) see build_remote.py.
"""
import argparse, base64, datetime, hashlib, json, re, sys, zlib
from pathlib import Path
R = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(R.parent / "page-layers" / "tools"))
import pl


def make_bundle(pid):
    """The page's whole new look as one minified script: settings, CSS, components, and the Display switch."""
    page = pl.load(pl.PAGES / pid / "page.json")
    reg = pl.registry()
    comps = pl.component_list(page, reg)
    text = lambda ref: pl.resolve(ref, pid).read_text(encoding="utf-8")
    css = [pl.minify_css(text(reg[c]["css"])) for c in comps if reg[c].get("css")] + [pl.minify_css(text(r)) for r in page["css"]]
    js = [pl.minify_js(text(reg[c]["file"])) for c in comps]
    newui = pl.minify_js((R / "newui" / "newui.js").read_text(encoding="utf-8"))
    recolor = pl.minify_js((R / "theme" / "recolor.js").read_text(encoding="utf-8"))
    cfg = {"inline": {"css": css, "js": js}, "recolorSrc": recolor}
    return ("window.STUDY_PAGE=" + json.dumps(page.get("settings") or {}, separators=(",", ":")) +
            ";window.STUDY_NEW_UI=" + json.dumps(cfg, separators=(",", ":")) + ";" + newui), page


def version_of(bundle):
    """The page's version id: the same 12-character hash the hosted build puts in pages/<id>.<hash>.js."""
    return hashlib.sha256(bundle.encode("utf-8")).hexdigest()[:12]


def _safe_attr(text, limit=60):
    """Names and dates go into HTML attributes inside CMS8: keep plain characters only."""
    return re.sub(r"[^A-Za-z0-9 .@_:+-]", "", str(text or ""))[:limit].strip()


# Characters and sequences CMS8 mangles inside an Embed block's script (read as tags or as CMS8 markup).
CMS8_UNSAFE = ["<", ">", "&", "|", "[", "]", "''", "!!!"]


def make_block(pid, by="", sites=None):
    """The self-contained Embed block for one page, and its fingerprint.

    The fingerprint (page, version, built, by) is written into the block and onto <html> as
    data-pl-version="<page>@<version>" whenever the block runs on an allowed site, so anyone can tell
    which version is pasted: open the article with ?layers=status to see a small badge.
    """
    bundle, page = make_bundle(pid)
    version = version_of(bundle)
    if sites is None:
        sites = json.loads((R.parent / "layers.config.json").read_text(encoding="utf-8"))["sites"]
    for s in sites:
        assert re.fullmatch(r"[a-z0-9.-]+", s), f"site name not allowed in a block: {s!r}"
    b64 = lambda data: base64.b64encode(data).decode("ascii")
    c = zlib.compressobj(9, zlib.DEFLATED, -15, 9)
    z = b64(c.compress(bundle.encode("utf-8")) + c.flush())
    # A ~2 KB synchronous inflater (tools/inflate.js). The browser's DecompressionStream is asynchronous,
    # which made the layers land after the first paint. Decoding synchronously applies the CSS while the
    # page is still being read. Its code has < and &, so it travels as base64 too.
    inflate = b64(pl.minify_js((R / "tools" / "inflate.js").read_text(encoding="utf-8")).encode("utf-8"))

    # The loader: none of CMS8_UNSAFE anywhere, so CMS8 passes it through untouched. A script element added
    # with textContent runs at once, so everything here happens before the parser moves on.
    # It runs only on the allowed sites, skips the new look for ?layers=off, and always marks <html> with
    # the page and version (also under ?layers=off) so a pasted block can be checked.
    loader = ('(function(){var el=document.getElementById("pl-layers-data");if(!el)return;'
              'var S=el.getAttribute("data-sites").split(","),q=location.search,h=document.documentElement;'
              'if(S.indexOf(location.hostname)==-1)return;'
              'var id=el.getAttribute("data-page")+"@"+el.getAttribute("data-version");'
              'h.setAttribute("data-pl-version",id);'
              'var off=q.indexOf("layers=off")!=-1,state="off for this view (layers=off)";'
              'function run(code){var s=document.createElement("script");s.textContent=code;document.head.appendChild(s)}'
              'function bytes(b){b=atob(b);return Uint8Array.from(b,function(c){return c.charCodeAt(0)})}'
              'if(!off){var td=new TextDecoder();'
              'try{run(td.decode(bytes(el.getAttribute("data-inflate"))));'
              'run(td.decode(window.plInflate(bytes(el.getAttribute("data-z")))));'
              'var ms=String(Math.round(performance.now()));el.setAttribute("data-applied",ms);state="applied in "+ms+" ms"}'
              'catch(e){el.setAttribute("data-error",String(e));state="ERROR: "+String(e)}}'
              'if(q.indexOf("layers=status")==-1)return;'
              'function badge(){var b=document.createElement("div");b.setAttribute("role","status");'
              'b.setAttribute("data-pl-status",id);'
              'b.style.cssText="position:fixed;left:12px;bottom:12px;z-index:2147483647;max-width:92vw;'
              'background:#072435;color:#fff;font:600 13px/1.4 Inter,Arial,sans-serif;padding:10px 14px;'
              'border-radius:8px;box-shadow:0 4px 16px rgba(0,0,0,.3)";'
              'b.textContent="Page Layers: "+el.getAttribute("data-page")+" \\u00b7 version "+el.getAttribute("data-version")+'
              '" \\u00b7 built "+el.getAttribute("data-built")+" by "+el.getAttribute("data-by")+'
              '" \\u00b7 "+state;document.body.appendChild(b)}'
              'if(document.body)badge();else document.addEventListener("DOMContentLoaded",badge)})();')
    bad = [ch for ch in CMS8_UNSAFE if ch in loader]
    assert not bad, f"loader contains characters CMS8 mangles: {bad}"

    built = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    by = _safe_attr(by) or "unknown"
    fingerprint = {"page": pid, "version": version, "built": built, "by": by, "sites": sites,
                   "bundle_chars": len(bundle)}
    # No blank lines inside the block: CMS8 turns them into paragraphs.
    block = ("[{Embed\n"
             f"<!-- Page Layers for {pid}, version {version}, built {built} by {by}. "
             "Keep this block at the top of the article body. Delete it to turn the new look off. "
             "Check it: open the article with ?layers=status -->\n"
             f'<div id="pl-layers-data" hidden data-page="{pid}" data-version="{version}" data-built="{built}" '
             f'data-by="{by}" data-sites="{",".join(sites)}" data-inflate="{inflate}" data-z="{z}"></div>\n'
             f"<script>{loader}</script>\n}}]\n")
    assert "\n\n" not in block
    return block, fingerprint


def main():
    ap = argparse.ArgumentParser(description="Build the self-contained CMS8 block for one page.")
    ap.add_argument("page", nargs="?", default="state-of-ai-jobs-and-skills")
    ap.add_argument("--by", default="", help="who built it (shown in the block and its status badge)")
    ap.add_argument("--dev", action="store_true", help="also run on localhost (testing only; never paste a --dev block)")
    o = ap.parse_args()
    sites = json.loads((R.parent / "layers.config.json").read_text(encoding="utf-8"))["sites"]
    if o.dev:
        sites = sites + ["localhost", "127.0.0.1"]
    block, fp = make_block(o.page, o.by, sites)
    out = R / "cms8-embed" / f"{o.page}-embed.txt"
    out.parent.mkdir(exist_ok=True)
    out.write_text(block, encoding="utf-8", newline="\n")
    print(f"{out.name}: version {fp['version']}, {len(block):,} chars in the Embed block "
          f"(bundle {fp['bundle_chars']:,} chars minified){' DEV build: localhost allowed' if o.dev else ''}")


if __name__ == "__main__":
    main()
