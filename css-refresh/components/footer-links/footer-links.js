/* Footer links: a compact two-line footer.
   Line 1: logo, the most-used links, an "All links" button that shows the full
   list in place, social icons. Line 2 (the site's own bottom bar): legal links,
   copyright, app badges, BBB.

   Adds and moves; never removes. The top-line links are copies of links already
   in the footer (same address, own analytics name), the full list stays in the
   page for search engines and is only hidden from view, and print shows
   everything. Without this script the footer is shown in full.

   Study.com serves two footers: the older footer#footer (promo templates) and the
   Eureka 2 footer.e2-footer (cx templates). The older one is tried first.
   - Older footer: plain server HTML, so its parts are moved into place.
   - Eureka footer: rendered by React, which re-renders it on resize (link columns
     on desktop, accordions on phones). Moving React's nodes makes React throw and
     rebuild the footer, so nothing of React's is moved: the compact footer is
     built from copies (the link groups, social icons, badges) and React's own
     parts are hidden by footer-links.css. It waits for React to hydrate the
     footer first, and builds again if React ever replaces it.

   Settings (window.STUDY_PAGE.footer; they apply to both footers):
     top      link texts for the top line, in order (from click data); "A|B" takes the
              first of A or B the footer has (the two footers word some links differently)
     label    the button text
     logo     light logo image; by default the header logo's "text-light" twin
     footer   a selector for the older footer, if the page's differs */
(() => {
  'use strict';
  const doc = document;
  const VARIANTS = {
    legacy: {
      footer: 'footer#footer',
      groups: ':scope > .container-fluid:not(.copyright)',      // the full list of link groups
      bottom: ':scope > .container-fluid.copyright',            // the bottom bar
      social: '.footer__connect__container .footer__connect__social',   // moved to the top line
      toBottom: ['.appDownloads.hidden-xs', ':scope > .bbbLogo'],  // moved to the bottom bar, in this order
    },
    e2: {
      footer: 'footer.e2-footer',
      company: ':scope > .e2-footer__company-section',
      sections: ':scope > :is(.e2-footer__link-section, .e2-accordion-section)',   // columns (desktop) or accordions (phones)
      bottom: ':scope > .e2-footer__copyright-section',
      social: '.e2-footer__social-media-buttons',
      toBottom: ['.e2-footer__mobile-apps-buttons', '.e2-footer__bbb-link'],   // copied to the bottom bar, in this order
    },
  };
  const PAGE = (window.STUDY_PAGE && window.STUDY_PAGE.footer) || {};
  const COMMON = {
    top: ['Plans', 'Blog', 'Careers', 'Teach For Us', 'Scholarships', 'Contact Support|Support', 'FAQ'],
    label: 'All links',
    logo: '',
    logoHref: '/',
  };
  const pick = () => {
    for (const id of ['legacy', 'e2']) {
      const f = doc.querySelector((PAGE.footer && id === 'legacy') ? PAGE.footer : VARIANTS[id].footer);
      if (f) return Object.assign({ id }, COMMON, VARIANTS[id], PAGE, { footer: null, el: f });
    }
    return null;
  };
  const clean = (s) => s.replace(/\s+/g, ' ').trim();
  const el = (t, a = {}) => { const n = doc.createElement(t); for (const k in a) n.setAttribute(k, a[k]); return n; };
  const copy = (n) => {   // a copy without ids or test ids, so nothing on the page is duplicated
    const c = n.cloneNode(true);
    [c, ...c.querySelectorAll('[id], [test-id]')].forEach((x) => { x.removeAttribute('id'); x.removeAttribute('test-id'); });
    return c;
  };

  // Line 1 and the button, shared by both footers.
  const topLine = (S, f, groups, social) => {
    const top = el('div', { class: 'ftl-top' });
    let src = S.logo;
    if (!src) { const navLogo = doc.querySelector(':is(nav, .cx-navigation) img[src*="text-dark"]'); if (navLogo) src = navLogo.getAttribute('src').replace('text-dark', 'text-light'); }
    if (src) {
      const a = el('a', { class: 'ftl-logo', href: S.logoHref, 'data-cname': 'enh_footer_logo' });
      const img = el('img', { src, alt: 'Study.com home', width: '120', height: '30' });
      img.addEventListener('error', () => a.remove(), { once: true });
      a.append(img); top.append(a);
    }
    const nav = el('nav', { class: 'ftl-nav', 'aria-label': 'Popular links' });
    const links = Array.from(groups.querySelectorAll('a[href]'));
    S.top.forEach((entry) => {
      const alts = entry.split('|').map((s) => s.trim());
      let orig = null;
      for (const alt of alts) { orig = links.find((l) => clean(l.textContent).toLowerCase() === alt.toLowerCase()); if (orig) break; }
      if (!orig) return;
      const a = copy(orig);
      a.className = 'ftl-link';
      a.setAttribute('data-cname', 'enh_footer_top_' + alts[0].toLowerCase().replace(/[^a-z0-9]+/g, '_'));   // one name whichever wording matched
      nav.append(a);
    });
    top.append(nav);
    if (!groups.id) groups.id = 'ftl-all';
    const btn = el('button', { type: 'button', class: 'ftl-more', 'aria-expanded': 'false', 'aria-controls': groups.id, 'data-cname': 'enh_footer_all_links' });
    btn.innerHTML = '<span></span><svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M5 9l7 7 7-7" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"/></svg>';
    btn.firstChild.textContent = S.label;
    top.append(btn);
    if (social) top.append(social);
    f.insertBefore(top, groups);
    groups.setAttribute('role', 'region'); groups.setAttribute('aria-label', 'All footer links');

    const set = (open) => { f.classList.toggle('ftl-open', open); btn.setAttribute('aria-expanded', String(open)); };
    btn.addEventListener('click', () => {
      const open = btn.getAttribute('aria-expanded') !== 'true'; set(open);
      if (open) { const first = Array.from(groups.querySelectorAll('a[href]')).find((a) => a.textContent.trim() && a.getClientRects().length); if (first) first.focus({ preventScroll: true }); groups.scrollIntoView({ block: 'nearest', behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' }); }
    });
    groups.addEventListener('keydown', (e) => { if (e.key === 'Escape') { set(false); btn.focus(); } });
    f.setAttribute('data-ftl-variant', S.id);
    f.classList.add('ftl');
    set(false);
  };

  // Older footer: server HTML, so its parts are moved.
  const legacy = (S) => {
    const f = S.el; if (f.classList.contains('ftl')) return;
    const groups = f.querySelector(S.groups), bottom = f.querySelector(S.bottom);
    if (!groups || !bottom) return;
    topLine(S, f, groups, f.querySelector(S.social));
    S.toBottom.forEach((sel) => { const n = f.querySelector(sel); if (n) bottom.append(n); });
  };

  // Eureka footer: React's nodes stay where React put them; the compact footer is copies.
  const e2 = (S) => {
    const f = S.el;
    if (f.querySelector(':scope > .ftl-top')) { f.classList.add('ftl'); return; }
    const bottom = f.querySelector(S.bottom);
    const sections = Array.from(f.querySelectorAll(S.sections));
    if (!bottom || !sections.length) return;
    f.querySelectorAll(':scope > .ftl-groups').forEach((n) => n.remove());   // left over if React dropped only part of ours
    const groups = el('div', { class: 'ftl-groups' });
    const company = f.querySelector(S.company);
    if (company) { const c = copy(company); c.querySelectorAll(S.toBottom.join(',')).forEach((n) => n.remove()); groups.append(c); }
    sections.forEach((sec) => {   // one shape for both layouts: header link + list
      const head = sec.querySelector('.e2-footer__link-section-header'), list = sec.querySelector('.e2-footer__link-list');
      if (!list) return;
      const s = el('div', { class: 'e2-footer__link-section' });
      if (head) s.append(copy(head));
      s.append(copy(list)); groups.append(s);
    });
    f.insertBefore(groups, f.firstChild);
    const social = f.querySelector(S.social);
    topLine(S, f, groups, social ? copy(social) : null);
    bottom.querySelectorAll(':scope > [data-ftl-copy]').forEach((n) => n.remove());
    S.toBottom.forEach((sel) => { const n = f.querySelector(sel); if (n) { const c = copy(n); c.setAttribute('data-ftl-copy', ''); bottom.append(c); } });
  };

  const run = () => {
    const S = pick(); if (!S) return;
    if (S.id === 'legacy') { legacy(S); return; }
    const host = S.el.closest('react-ssr') || S.el.parentElement;
    const hydrated = () => !host.querySelector(':scope > script[data-props]') || Object.keys(host).some((k) => k.startsWith('__reactContainer'));
    const start = Date.now();
    const go = () => {
      if (!hydrated() && Date.now() - start < 8000) { setTimeout(go, 200); return; }
      e2(S);
      let queued = false;   // if React replaces the footer or drops our parts, build again
      new MutationObserver(() => {
        if (queued) return; queued = true;
        requestAnimationFrame(() => { queued = false; const T = pick(); if (T && T.id === 'e2') e2(T); });
      }).observe(host, { childList: true, subtree: true });
    };
    go();
  };
  if (doc.readyState === 'loading') doc.addEventListener('DOMContentLoaded', run, { once: true }); else run();
})();
