# Study.com Page Layers

New looks for Study.com articles, managed outside the site. CMS8 articles carry a single line, and everything else lives here.

```
CMS8 article ── Embed block: <script src="https://YOUR-DOMAIN/pl.js"></script>   (the same line on every page)
                    │
YOUR-DOMAIN/pl.js ──┤  "Is this page listed? Is the kill switch off?"
                    │   no  → nothing happens; the page looks exactly as it does today
                    │   yes → load pages/<page>.<version>.js
                    ▼
pages/<page>.js ──── applies the page's CSS at once, then runs its components when the page is ready
```

## Who does what

| Task | Where | Review |
|---|---|---|
| Turn a page's new look on or off, tick components, change settings or CSS | Dashboard: `YOUR-DOMAIN/admin/` | none; publishes once the automatic checks pass |
| Add a new page | Dashboard → **New page**, then paste the Embed line into the article in CMS8 (once) | none |
| Turn everything off | Dashboard → **Kill switch**, or set `"off": true` in `switch.json` | none |
| New or changed component code (JavaScript) | A pull request on GitHub | a code owner must approve |

Publishing takes a minute or two to deploy. Readers see the change within about 5 minutes, because `pl.js` is cached for 5 minutes.

## What's in the repo

| Path | What it is |
|---|---|
| `page-layers/pages/<id>/` | one folder per page: `page.json` (addresses, status, components, settings) and its CSS |
| `page-layers/components/registry.json` | the component library, with each approved version's fingerprint |
| `css-refresh/components/`, `newui/`, `theme/` | component code, the Display switch, and dark mode |
| `css-refresh/*.css`, `chrome/`, `enhance/` | shared stylesheets |
| `switch.json` | the kill switch (online mode) |
| `dashboard.json` | how the whole team works: **local** or **online**, the git provider/server/repo for online, and who the admins are. Changed from the dashboard's Admin settings. |
| `layers.config.json` | your domain, the sites allowed to load the files, and this repo's name |
| `admin/` | the dashboard (one HTML file) |
| `build.py` | builds `dist/site/` (the website to publish) and `dist/cms8/` (the Embed blocks) |
| `.github/workflows/` | checks on every draft; deploys to GitHub Pages or your own server |
| `tools/dev_server.py` | testing the online way of working: the dashboard at `/admin/?test` (drafts are folders on disk) and a saved copy of the AI report |
| `tools/online_readiness.py` | the local → online checklist: for each page, its check results, unreviewed components, the block in CMS8, and what to do |
| `tools/studio_local.py` | local mode: the helper each editor runs on their own computer. Serves the dashboard at http://localhost:8812/admin/, commits under their git name, builds CMS8 blocks and tracks which version is pasted |
| `tools/cms8-update-bookmarklet.js` | one-click swap of the Page Layers block in a CMS8 article (for the no-host option) |

## Run it locally

```bash
pip install -r requirements.txt
python build.py --dev
python tools/dev_server.py
```

Then open http://127.0.0.1:8800/admin/?test for the dashboard (online way of working, against the files on disk). To test `pl.js` end to end, save a copy of an article's HTML as `tools/fixtures/<page-name>.html`, then open it at `http://127.0.0.1:8800/resources/<page-name>.html`. `tools/fixtures/` isn't in the repo, because the repo is public.

## Local or online: set by an admin

`dashboard.json` decides how the whole team works. **Online is the goal; local is the interim** way of working while the online setup is approved. The product manager (an admin) changes it on the dashboard's admin page (**⚙ Admin** at the bottom of the side column, or `#admin` at the end of the dashboard's address). Team members only see the active mode at the top, and their dashboard adapts to it.

Switching is **one way: local → online**. Live articles keep their self-contained blocks and keep working; they just stop getting updates until each block is replaced by the one-line Embed. The admin page lists what every page needs (`python tools/online_readiness.py` prints the same checklist), and the switch commits it as `page-layers/online-migration.md`. Going back from online to local isn't offered (the helper refuses it too): it would need a block in every article again and would lose the kill switch.

The **Page Layers Studio** (the `page-layers-studio-app` repository, branch `team-mode`) reads the same `dashboard.json`: the same mode badge, an Admin screen with the same one-way switch and checklist, and no per-person local/online choice. Run it locally with `python tools/studio_local.py --studio PATH_TO_STUDIO/dist`. Its online screens talk to GitHub; for GitLab or Gitea/Forgejo use `admin/`.

| | Local | Online |
|---|---|---|
| Where people work | `python tools/studio_local.py`, then http://localhost:8812/admin/ (needs only Python 3 and git: the minifiers the size checks use are bundled in `page-layers/tools/vendor/`) | the hosted dashboard, `https://<host>/admin/`, signed in with their own token |
| Save | checks run, then a git commit on their computer | a draft (pull or merge request) on the git server |
| Publish | build a self-contained CMS8 block, paste it, mark it pasted | merge the draft; readers see it within about 5 minutes |
| Kill switch | none: turn articles off one by one in CMS8 | `switch.json`, for every page at once |

Online works with **GitHub** (github.com or Enterprise Server), **GitLab** (gitlab.com or self-managed) and **Gitea / Forgejo**. Bitbucket and Azure DevOps are not supported yet. For GitLab and Gitea the checks and deploy in `.github/workflows/` have to be set up in that server's CI, and a self-hosted server must allow the dashboard's address in its CORS settings (Gitea: `[cors] ENABLED = true`). Changing `dashboard.json` needs a code owner's approval.

First-time setup is in [SETUP.md](SETUP.md).
