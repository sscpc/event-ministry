/* ==========================================================================
   EVENT MINISTRY — MAIN SCRIPT  (assets/js/main.js)
   Existing behaviour preserved: footer year, scroll reveal, hero scroll drift,
   starfield. Added for the design system: header state, mobile menu,
   active-section highlight. Every block is guarded so pages without the
   matching elements (e.g. the style guide) still run cleanly.
   ========================================================================== */
(() => {
  'use strict';
  const doc = document.documentElement;
  const reduce = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  /* Footer year */
  const year = document.getElementById('year');
  if (year) year.textContent = new Date().getFullYear();

  /* Ticketing app address. Empty = the app is on this same address (normal). If the marketing pages are hosted separately from the
     ticketing app, put the app's address in <meta name="em-app-url" content="https://tickets.example.com"> and these links follow it. */
  const appMeta = document.querySelector('meta[name="em-app-url"]');
  const appBase = ((appMeta && appMeta.content) || '').trim().replace(/\/+$/, '');
  if (/^https:\/\//.test(appBase)) {
    document.querySelectorAll('a[href]').forEach((a) => {
      const h = a.getAttribute('href');
      if (/^\/(tickets|orders|v|privacy|terms|refund-policy|cookies|admin|inquiry)(\/|\?|#|$)|^\/events\/[\w-]/.test(h)) a.setAttribute('href', appBase + h);
    });
  }

  /* Scroll reveal: elements rise into place as they enter the screen (and again each time a tab is opened). */
  const revealEls = document.querySelectorAll('.reveal');
  const rm = window.matchMedia('(prefers-reduced-motion: reduce)');
  let io = null;
  if ('IntersectionObserver' in window) {
    io = new IntersectionObserver((entries) => entries.forEach((e) => {
      if (e.isIntersecting) { e.target.classList.add('in'); io.unobserve(e.target); }
    }), { threshold: .12, rootMargin: '0px 0px -8% 0px' });
    revealEls.forEach((el) => io.observe(el));
  } else {
    revealEls.forEach((el) => el.classList.add('in'));
  }
  const rearmReveals = () => {
    if (!io || rm.matches) return;
    document.querySelectorAll('.reveal').forEach((el) => {
      if (el.closest('[hidden]')) return;
      el.classList.remove('in'); io.unobserve(el); io.observe(el);
    });
  };


  /* Gradient key word: the last word of each section heading gets a mint-to-gold gradient (done in JS so CMS-edited text is covered too) */
  document.querySelectorAll('.section-head h2, .split__copy h2, .contact__copy h2, .ticketfeat__copy h2, .panel__head h2').forEach((h) => {
    if (h.querySelector('.hl')) return;
    const walker = document.createTreeWalker(h, NodeFilter.SHOW_TEXT);
    let last = null, n;
    while ((n = walker.nextNode())) if (n.nodeValue.trim()) last = n;
    if (!last) return;
    const m = last.nodeValue.match(/^([\s\S]*?)(\S+?)([.!?,]*)(\s*)$/);
    if (!m) return;
    const span = document.createElement('span');
    span.className = 'hl'; span.textContent = m[2];
    const frag = document.createDocumentFragment();
    if (m[1]) frag.append(document.createTextNode(m[1]));
    frag.append(span);
    if (m[3] || m[4]) frag.append(document.createTextNode(m[3] + m[4]));
    last.replaceWith(frag);
  });

  /* Numbers strip: count up once when scrolled into view (static values when motion is reduced) */
  const counters = document.querySelectorAll('[data-count]');
  const runCount = (el) => {
    const to = parseInt(el.getAttribute('data-count'), 10) || 0;
    if (rm.matches || !('requestAnimationFrame' in window)) { el.textContent = to; return; }
    const t0 = performance.now(), dur = 1400;
    const tick = (t) => { const k = Math.min(1, (t - t0) / dur); el.textContent = Math.round(to * (1 - Math.pow(1 - k, 3))); if (k < 1) requestAnimationFrame(tick); };
    requestAnimationFrame(tick);
  };
  if ('IntersectionObserver' in window) {
    const co = new IntersectionObserver((es) => es.forEach((e) => { if (e.isIntersecting) { runCount(e.target); co.unobserve(e.target); } }), { threshold: .6 });
    counters.forEach((el) => co.observe(el));
  }

  /* Header: glass appears once the page scrolls */
  const header = document.querySelector('.site-header');
  const setHeader = () => { if (header) header.classList.toggle('is-scrolled', window.scrollY > 16); };
  addEventListener('scroll', setHeader, { passive: true });
  setHeader();

  /* Mobile menu */
  const toggle = document.querySelector('.nav__toggle');
  const panel = document.getElementById('site-menu');
  if (toggle && panel) {
    const setMenu = (open) => {
      toggle.setAttribute('aria-expanded', String(open));
      toggle.setAttribute('aria-label', open ? 'Close menu' : 'Open menu');
      panel.classList.toggle('is-open', open);
      header.classList.toggle('menu-open', open);
      document.body.style.overflow = open ? 'hidden' : '';
    };
    toggle.addEventListener('click', () => setMenu(toggle.getAttribute('aria-expanded') !== 'true'));
    panel.addEventListener('click', (e) => { if (e.target.closest('a')) setMenu(false); });
    addEventListener('keydown', (e) => { if (e.key === 'Escape' && panel.classList.contains('is-open')) { setMenu(false); toggle.focus(); } });
    addEventListener('resize', () => { if (innerWidth > 720) setMenu(false); });
    document.addEventListener('click', (e) => { if (panel.classList.contains('is-open') && !e.target.closest('.nav')) setMenu(false); });
  }

  /* Tabbed views: each nav tab shows only its own sections (About -> only About + Vision).
     Deep links to a sub-section (#vision, #organizers...) open the right tab and scroll to it.
     Without JS every section stays visible. */
  const viewEls = [...document.querySelectorAll('main > [data-view]')];
  /* Real URLs: /about, /events, /services, /contact (the server renders the right tab, titles and canonical). */
  const PATHS = { home: '/', about: '/about', events: '/events', services: '/services', contact: '/contact' };
  const urlFor = (view, id) => PATHS[view] + (id && id !== view && id !== 'home' ? '#' + id : '');
  let SEO = {};
  try { SEO = JSON.parse((document.getElementById('seo-views') || {}).textContent || '{}'); } catch (_) { /* optional */ }
  const syncMeta = (view) => {
    const m = SEO[view]; if (!m) return;
    document.title = m.title;
    const set = (sel, attr, val) => { const el = document.querySelector(sel); if (el) el.setAttribute(attr, val); };
    set('meta[name="description"]', 'content', m.description);
    set('link[rel="canonical"]', 'href', location.origin + m.path);
    set('meta[property="og:url"]', 'content', location.origin + m.path);
    set('meta[property="og:title"]', 'content', m.title);
    set('meta[property="og:description"]', 'content', m.description);
  };
  const swapView = (view, targetId, push) => {
    viewEls.forEach((el) => { el.hidden = el.dataset.view !== view; });
    document.querySelectorAll('[data-tab]').forEach((a) => {
      if (a.dataset.tab === view) a.setAttribute('aria-current', 'true'); else a.removeAttribute('aria-current');
    });
    const target = (targetId && document.getElementById(targetId)) || null;
    document.documentElement.dataset.view = view;
    if (push) history.pushState(null, '', urlFor(view, targetId));
    syncMeta(view);
    document.querySelectorAll('[data-h1]').forEach((h) => { const on = h.closest('[data-view]').dataset.view === view; if (on) h.setAttribute('aria-level', '1'); else h.removeAttribute('aria-level'); });
    /* The home view's main heading is the hero title. The server renders it as <h2> when another tab is the landing page, so promote it
       while Home is showing (it is a real <h1> when the page was loaded on "/", and aria-level 1 is then redundant but harmless). */
    const heroTitle = document.getElementById('hero-title');
    if (heroTitle) { if (view === 'home') heroTitle.setAttribute('aria-level', '1'); else heroTitle.removeAttribute('aria-level'); }
    rearmReveals();
    const y = target && target.dataset.view ? target.getBoundingClientRect().top + scrollY - 8 : 0;
    window.scrollTo({ top: target && target !== viewEls.find((e) => e.dataset.view === view) ? Math.max(0, y) : 0, behavior: 'instant' });
    document.dispatchEvent(new CustomEvent('em:viewchange', { detail: { view } }));
  };
  /* Smooth cross-fade between tabs where the browser supports it; plain swap (with the CSS fade-in) elsewhere. */
  const showView = (view, targetId, push) => {
    const first = !document.documentElement.dataset.view;
    if (first || rm.matches || typeof document.startViewTransition !== 'function') { swapView(view, targetId, push); return; }
    try { document.startViewTransition(() => swapView(view, targetId, push)); } catch (_) { swapView(view, targetId, push); }
  };
  if (viewEls.length) {
    doc.classList.add('js-tabs');
    const viewOf = (id) => { const el = id && document.getElementById(id); return el && el.dataset.view ? el.dataset.view : null; };
    const pathView = () => Object.keys(PATHS).find((k) => PATHS[k] === (location.pathname.replace(/\/+$/, '') || '/')) || null;
    const fromHash = () => {
      const id = decodeURIComponent(location.hash.slice(1));
      const v = viewOf(id) || pathView() || 'home';
      showView(v, viewOf(id) ? id : null, false);
    };
    document.addEventListener('click', (e) => {
      const a = e.target.closest('a[href]');
      if (!a || e.defaultPrevented || e.metaKey || e.ctrlKey || e.shiftKey || e.button || a.target === '_blank') return;
      let u; try { u = new URL(a.getAttribute('href'), location.href); } catch (_) { return; }
      if (u.origin !== location.origin) return;
      const id = decodeURIComponent(u.hash.slice(1));
      if (u.hash === '#main') return;
      let v, target = null;
      if (u.pathname === location.pathname && u.hash) { v = viewOf(id); target = id; }               // in-page "#vision" style link
      else {
        const pv = Object.keys(PATHS).find((k) => PATHS[k] === (u.pathname.replace(/\/+$/, '') || '/'));
        if (!pv || u.search) return;                                                                  // not one of our tab URLs
        v = viewOf(id) || pv; target = viewOf(id) ? id : null;
      }
      if (!v) return;
      e.preventDefault();
      showView(v, target, true);
    });
    addEventListener('popstate', fromHash);
    addEventListener('hashchange', fromHash);
    fromHash();
  }

  /* Active section in navigation */
  const links = [...document.querySelectorAll('.site-header [data-spy]')];
  if (links.length && 'IntersectionObserver' in window) {
    const map = new Map();
    links.forEach((a) => a.dataset.spy.split(/\s+/).forEach((id) => map.set(id, a)));
    const spy = new IntersectionObserver((entries) => entries.forEach((e) => {
      const a = map.get(e.target.id);
      if (a && e.isIntersecting) { links.forEach((l) => l.removeAttribute('aria-current')); a.setAttribute('aria-current', 'true'); }
    }), { rootMargin: '-45% 0px -50% 0px' });
    map.forEach((_, id) => { const s = document.getElementById(id); if (s) spy.observe(s); });
  }

  /* Hero copy drifts up and fades as you scroll (--hp: 0 → 1) */
  const hero = document.getElementById('home');
  if (hero && !reduce) {
    let ticking = false;
    const update = () => {
      hero.style.setProperty('--hp', Math.max(0, Math.min(1, scrollY / (innerHeight * .7))).toFixed(3));
      ticking = false;
    };
    addEventListener('scroll', () => { if (!ticking) { requestAnimationFrame(update); ticking = true; } }, { passive: true });
    addEventListener('resize', update);
    update();
  }

  /* Starfield */
  const canvas = document.getElementById('space');
  if (canvas) {
    const ctx = canvas.getContext('2d');
    let stars = [], resizeTimer;
    const build = () => {
      const dpr = window.devicePixelRatio || 1;
      canvas.width = innerWidth * dpr; canvas.height = innerHeight * dpr;
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      stars = Array.from({ length: Math.min(150, Math.floor(innerWidth * innerHeight / 9000)) }, () => ({
        x: Math.random() * innerWidth, y: Math.random() * innerHeight,
        r: Math.random() * 1.25 + .2, a: Math.random() * .65 + .15, s: Math.random() * .006 + .002
      }));
    };
    const draw = () => {
      if (canvas.offsetParent === null) {            /* hidden (WebGL scene is active): idle cheaply, re-check every 2 s */
        if (!reduce) setTimeout(() => requestAnimationFrame(draw), 2000);
        return;
      }
      ctx.clearRect(0, 0, innerWidth, innerHeight);
      const t = Date.now();
      for (const st of stars) {
        if (!reduce) st.a += Math.sin(t * st.s) * .0015;
        ctx.globalAlpha = Math.max(.1, Math.min(.9, st.a));
        ctx.fillStyle = '#ffffff';
        ctx.beginPath(); ctx.arc(st.x, st.y, st.r, 0, Math.PI * 2); ctx.fill();
      }
      ctx.globalAlpha = 1;
      if (!reduce) requestAnimationFrame(draw);
    };
    addEventListener('resize', () => { clearTimeout(resizeTimer); resizeTimer = setTimeout(() => { build(); if (reduce) draw(); }, 150); });
    build(); draw();
  }

  /* ---- Photo slots: show a branded frame when an image file is missing ---- */
  document.querySelectorAll('.media img').forEach((img) => {
    const miss = () => img.closest('.media').classList.add('is-empty');
    if (img.complete && img.naturalWidth === 0) miss();
    img.addEventListener('error', miss, { once: true });
  });

  /* ---- Event discovery: category filter (client-side, sample data) ---- */
  const filters = document.querySelectorAll('.filter');
  const cards = document.querySelectorAll('.event-card');
  filters.forEach((btn) => btn.addEventListener('click', () => {
    const f = btn.dataset.filter;
    filters.forEach((b) => { const on = b === btn; b.classList.toggle('is-active', on); b.setAttribute('aria-pressed', String(on)); });
    cards.forEach((c) => { c.hidden = !(f === 'All' || c.dataset.cat === f); });
    const grid = document.getElementById('events-grid');
    if (grid && cards.length) grid.dataset.empty = [...grid.querySelectorAll('.event-card')].every((c) => c.hidden) ? 'No events in this category yet.' : '';
  }));

  /* ---- Contact form: topic prefill from buttons, validation, NOT connected to a backend ---- */
  const form = document.getElementById('inquiry-form');
  if (form) {
    const status = document.getElementById('form-status');
    document.querySelectorAll('[data-topic]').forEach((a) => a.addEventListener('click', () => {
      const r = form.querySelector('input[name="topic"][value="' + a.dataset.topic + '"]');
      if (r) r.checked = true;
      const msg = form.elements.message;
      if (a.dataset.note && msg && !msg.value.trim()) msg.value = a.dataset.note;
    }));
    const check = (el) => {
      const field = el.closest('.field'); if (!field) return true;
      const ok = el.checkValidity() && el.value.trim() !== '';
      field.classList.toggle('is-invalid', !ok);
      let err = field.querySelector('.err');
      if (!ok && !err) { err = document.createElement('span'); err.className = 'err'; field.appendChild(err); }
      if (err) { if (ok) err.remove(); else err.textContent = el.type === 'email' ? 'Enter a valid email address.' : 'This field is required.'; }
      return ok;
    };
    form.querySelectorAll('input[required], textarea[required]').forEach((el) => el.addEventListener('blur', () => check(el)));
    form.addEventListener('submit', (e) => {
      e.preventDefault();
      const bad = [...form.querySelectorAll('input[required], textarea[required]')].filter((el) => !check(el));
      status.classList.remove('is-warn');
      if (bad.length) { bad[0].focus(); status.textContent = 'Please complete the highlighted fields.'; return; }
      status.classList.add('is-warn');
      status.textContent = 'Preview mode: your message was NOT sent. This form is not connected to a backend yet, so nothing has been stored or emailed.';
    });
  }
})();


/* Announcement post: dismiss for this visit (remembered per announcement for the browser session) */
(function () {
  const posts = document.querySelectorAll('.announce[data-announce]');
  posts.forEach((el) => {
    const key = 'em-announce-' + el.dataset.announce;
    try { if (sessionStorage.getItem(key)) { el.classList.add('is-hidden'); return; } } catch (e) {}
    const b = el.querySelector('.announce__close');
    if (b) b.addEventListener('click', () => { el.classList.add('is-hidden'); try { sessionStorage.setItem(key, '1'); } catch (e) {} });
  });
})();
