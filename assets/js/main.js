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
    span.className = 'hl'; span.setAttribute('data-earth-behind', ''); span.textContent = m[2];
    const frag = document.createDocumentFragment();
    if (m[1]) frag.append(document.createTextNode(m[1]));
    frag.append(span);
    if (m[3] || m[4]) frag.append(document.createTextNode(m[3] + m[4]));
    last.replaceWith(frag);
  });
  /* Outline filter used by .hl (see sections.css): keeps only the outer 1.5px edge of each glyph, so the gradient shows as a clean outline */
  if (document.querySelector('.hl') && !document.getElementById('em-outline')) {
    const NS = 'http://www.w3.org/2000/svg';
    const svg = document.createElementNS(NS, 'svg');
    svg.setAttribute('width', '0'); svg.setAttribute('height', '0'); svg.setAttribute('aria-hidden', 'true');
    svg.style.cssText = 'position:absolute;width:0;height:0;overflow:hidden';
    svg.innerHTML = '<defs><filter id="em-outline" x="-5%" y="-10%" width="110%" height="120%" color-interpolation-filters="sRGB">'
      + '<feMorphology in="SourceAlpha" operator="erode" radius="1.5" result="in"/>'
      + '<feComposite in="SourceAlpha" in2="in" operator="out" result="edge"/>'
      + '<feComposite in="SourceGraphic" in2="edge" operator="in"/></filter></defs>';
    document.body.appendChild(svg);
  }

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


  /* Ticket: cursor-reactive 3D. The ticket tilts toward the pointer, a light spot follows it, the seal / QR / title
     drift at different depths (parallax), it lifts on hover and presses in on click. Touch drag works too.
     Reduced motion: static pose. */
  const tArt = document.querySelector('.ticketfeat__art .t3d');
  if (tArt && !rm.matches) {
    const sec = tArt.closest('.ticketfeat'), svg = tArt.querySelector('svg');
    const cur = { rx: 9, ry: -16, px: 0, py: 0, sx: .3, sy: .2, gx: .35, lift: 0 };
    const tgt = { ...cur };
    let raf = 0, hover = false, down = false;
    const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
    const apply = () => {
      tArt.style.setProperty('--rx', cur.rx.toFixed(2) + 'deg');
      tArt.style.setProperty('--ry', cur.ry.toFixed(2) + 'deg');
      tArt.style.setProperty('--px', cur.px.toFixed(3));
      tArt.style.setProperty('--py', cur.py.toFixed(3));
      tArt.style.setProperty('--sx', cur.sx.toFixed(3));
      tArt.style.setProperty('--sy', cur.sy.toFixed(3));
      tArt.style.setProperty('--gx', cur.gx.toFixed(3));
      tArt.style.setProperty('--lift', cur.lift.toFixed(3));
    };
    const loop = () => {
      let moving = false;
      for (const k in cur) { const d = tgt[k] - cur[k]; if (Math.abs(d) > .002) { cur[k] += d * .14; moving = true; } else cur[k] = tgt[k]; }
      apply();
      raf = moving ? requestAnimationFrame(loop) : 0;
    };
    const kick = () => { if (!raf) raf = requestAnimationFrame(loop); };
    const aim = (e) => {
      const r = svg.getBoundingClientRect();
      const nx = clamp((e.clientX - (r.left + r.width / 2)) / (r.width * .75), -1, 1);
      const ny = clamp((e.clientY - (r.top + r.height / 2)) / (r.height * 1.1), -1, 1);
      tgt.ry = nx * 24; tgt.rx = -ny * 16;
      tgt.px = nx; tgt.py = ny;
      tgt.sx = clamp((e.clientX - r.left) / r.width, -.2, 1.2);
      tgt.sy = clamp((e.clientY - r.top) / r.height, -.2, 1.2);
      tgt.gx = .5 + nx * .5;
      kick();
    };
    const rest = () => { Object.assign(tgt, { rx: 9, ry: -16, px: 0, py: 0, sx: .3, sy: .2, gx: .35, lift: 0 }); kick(); };
    sec.addEventListener('pointermove', (e) => { hover = true; aim(e); });
    sec.addEventListener('pointerleave', () => { hover = false; down = false; tArt.classList.remove('is-down'); rest(); });
    svg.addEventListener('pointerenter', () => { tgt.lift = 1; kick(); });
    svg.addEventListener('pointerleave', () => { tgt.lift = 0; kick(); });
    svg.addEventListener('pointerdown', () => { down = true; tArt.classList.add('is-down'); });
    addEventListener('pointerup', () => { down = false; tArt.classList.remove('is-down'); if (!hover) rest(); });
    tArt.classList.add('is-live');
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
    /* Scroll to the requested item. A section is aligned just under the top; an item inside a section (e.g. #svc-3) clears the sticky header. */
    const root = viewEls.find((e) => e.dataset.view === view);
    const hd = document.querySelector('.site-header');
    const gap = target && target.dataset.view ? 8 : (hd ? hd.offsetHeight : 0) + 12;
    const y = target ? target.getBoundingClientRect().top + scrollY - gap : 0;
    window.scrollTo({ top: target && target !== root ? Math.max(0, y) : 0, behavior: 'instant' });
    document.dispatchEvent(new CustomEvent('em:viewchange', { detail: { view } }));
  };
  /* Smooth cross-fade between tabs where the browser supports it; plain swap (with the CSS fade-in) elsewhere. */
  const showView = (view, targetId, push) => {
    const first = !document.documentElement.dataset.view;
    if (first || rm.matches || typeof document.startViewTransition !== 'function') { swapView(view, targetId, push); return; }
    try {
      /* a second navigation while a transition is running skips the first; its promises reject, which is expected, so do not let it log as an error */
      const vt = document.startViewTransition(() => swapView(view, targetId, push));
      ['ready', 'finished', 'updateCallbackDone'].forEach((k) => { if (vt && vt[k] && vt[k].catch) vt[k].catch(() => {}); });
    } catch (_) { swapView(view, targetId, push); }
  };
  if (viewEls.length) {
    doc.classList.add('js-tabs');
    /* the tab an id lives in: the element itself or any ancestor with data-view (so #svc-1 inside the Services section resolves too) */
    const viewOf = (id) => { const el = id && document.getElementById(id); const host = el && el.closest('[data-view]'); return host ? host.dataset.view : null; };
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
    const row = btn.parentElement;
    if (row && row.scrollWidth > row.clientWidth + 2) row.scrollTo({ left: btn.offsetLeft - (row.clientWidth - btn.offsetWidth) / 2, behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' });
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

/* ==========================================================================
   CURSOR EFFECTS (desktop mouse only)
   1. Cursor glow: a soft emerald light follows the pointer across the page.
   2. Card spotlight: a highlight follows the pointer inside each mint card (--mx/--my, see sections.css).
   3. Mega menu: hovering "Our Events" or "What We Do" opens a rich panel (categories, popular events, featured),
      built from the content already on the page. Keyboard: focus opens it, Escape closes it.
   Everything is skipped on touch devices and for reduced-motion users (the mega menu still works, without animation).
   ========================================================================== */
(() => {
  'use strict';
  const fine = window.matchMedia('(hover: hover) and (pointer: fine)');
  const reduce = window.matchMedia('(prefers-reduced-motion: reduce)');
  if (!fine.matches) return;
  const doc = document.documentElement;

  /* 1 + 2: pointer light and card spotlight, one rAF-throttled listener */
  const glow = document.createElement('div');
  glow.className = 'cursor-glow'; glow.setAttribute('aria-hidden', 'true');
  document.body.appendChild(glow);
  const CARD = '.card, .event-card, .project, .format, .step, .stat';
  let px = -999, py = -999, raf = 0, card = null;
  const paint = () => {
    raf = 0;
    glow.style.transform = 'translate3d(' + (px - 260) + 'px,' + (py - 260) + 'px,0)';
    if (card) {
      const r = card.getBoundingClientRect();
      card.style.setProperty('--mx', (px - r.left) + 'px');
      card.style.setProperty('--my', (py - r.top) + 'px');
    }
  };
  addEventListener('pointermove', (e) => {
    if (e.pointerType !== 'mouse') return;
    px = e.clientX; py = e.clientY;
    card = e.target.closest ? e.target.closest(CARD) : null;
    doc.classList.add('has-cursor');
    if (!raf) raf = requestAnimationFrame(paint);
  }, { passive: true });
  doc.addEventListener('mouseleave', () => doc.classList.remove('has-cursor'));

  /* 3: mega menu */
  const nav = document.querySelector('.site-header .nav');
  if (!nav) return;
  const esc = (t) => String(t == null ? '' : t).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  const icon = (n) => '<svg class="icon" aria-hidden="true"><use href="#i-' + n + '"/></svg>';
  const txt = (el) => (el ? el.textContent.replace(/\s+/g, ' ').trim() : '');

  const eventsMenu = () => {
    const cats = [...document.querySelectorAll('.filter')].map((b) => b.dataset.filter).filter((c) => c && c !== 'All');
    const evs = [...document.querySelectorAll('#events-grid .event-card, .events-grid--home .event-card')];
    const seen = new Set(), list = [];
    evs.forEach((c) => {
      const title = txt(c.querySelector('h3'));
      if (!title || seen.has(title)) return; seen.add(title);
      const img = c.querySelector('.media img');
      list.push({ title, meta: txt(c.querySelector('.event-card__facts dd')) || txt(c.querySelector('.tag')), href: (c.querySelector('a[href]') || {}).getAttribute ? c.querySelector('a[href]').getAttribute('href') : '#events', img: img && img.getAttribute('src') });
    });
    const items = list.slice(0, 8).map((e) => '<a class="mega__ev" href="' + esc(e.href) + '">' +
      (e.img ? '<img src="' + esc(e.img) + '" alt="" loading="lazy" decoding="async">' : '<span class="mega__ev-ico">' + icon('ticket') + '</span>') +
      '<span><b>' + esc(e.title) + '</b><small>' + esc(e.meta) + '</small></span></a>').join('');
    const feat = list[0];
    return '<div class="mega__col"><h4>Browse by category</h4><ul class="mega__list">' +
        '<li><a class="is-top" href="#events" data-filter="All">Top events' + icon('arrow') + '</a></li>' +
        cats.map((c) => '<li><a href="#events" data-filter="' + esc(c) + '">' + esc(c) + '</a></li>').join('') +
        '<li><a href="/tickets">All tickets' + icon('arrow') + '</a></li></ul></div>' +
      '<div class="mega__col mega__col--wide"><h4>Explore events</h4>' +
        (items ? '<div class="mega__evs">' + items + '</div>' :
          '<p class="mega__empty">New events are on the way. Tell us what you like and we will let you know when tickets open.</p><a class="btn btn--primary btn--sm" href="#contact" data-topic="attend">Get notified' + icon('arrow') + '</a>') + '</div>' +
      '<aside class="mega__feat"><h4>Featured</h4>' +
        (feat ? '<a class="mega__feat-card" href="' + esc(feat.href) + '">' + (feat.img ? '<img src="' + esc(feat.img) + '" alt="" loading="lazy" decoding="async">' : '') + '<b>' + esc(feat.title) + '</b><small>' + esc(feat.meta) + '</small><span class="btn btn--primary btn--sm">View event</span></a>'
              : '<a class="mega__feat-card mega__feat-card--empty" href="/tickets"><span class="mega__ev-ico">' + icon('ticket') + '</span><b>Check ticket availability</b><small>Secure checkout, digital pass with its own QR code.</small><span class="btn btn--primary btn--sm">Buy tickets</span></a>') + '</aside>';
  };
  const servicesMenu = () => {
    const svcs = [...document.querySelectorAll('.svc')].map((a) => ({ id: a.id, title: txt(a.querySelector('h3')), lead: txt(a.querySelector('.t-lead')) })).filter((x) => x.title);
    return '<div class="mega__col"><h4>What we do</h4><ul class="mega__list">' +
        svcs.map((x) => '<li><a href="#' + esc(x.id) + '">' + esc(x.title) + '</a></li>').join('') + '</ul></div>' +
      '<div class="mega__col mega__col--wide"><h4>How it works</h4><div class="mega__evs">' +
        [['Discover', 'Find your event', 'search'], ['Book', 'Choose your tickets', 'ticket'], ['Receive', 'Get your digital pass', 'qr'], ['Experience', 'Enjoy the moment', 'star']]
          .map((x) => '<a class="mega__ev" href="#how-it-works"><span class="mega__ev-ico">' + icon(x[2]) + '</span><span><b>' + x[0] + '</b><small>' + x[1] + '</small></span></a>').join('') + '</div></div>' +
      '<aside class="mega__feat"><h4>For organizers</h4><a class="mega__feat-card mega__feat-card--empty" href="#organizers"><span class="mega__ev-ico">' + icon('sliders') + '</span><b>One command center</b><small>Publish events, sell tickets, verify entry at the gate and follow your results.</small><span class="btn btn--primary btn--sm">See organizer tools</span></a></aside>';
  };

  const MENUS = { events: eventsMenu, services: servicesMenu };
  const mega = document.createElement('div');
  mega.className = 'mega'; mega.id = 'mega-menu'; mega.hidden = true;
  nav.appendChild(mega);
  let openKey = null, closeT = 0, trigger = null, quietFocus = false;
  const open = (key, link) => {
    clearTimeout(closeT);
    if (openKey !== key) {
      mega.innerHTML = '<div class="mega__inner">' + MENUS[key]() + '</div>';
      if (trigger) trigger.setAttribute('aria-expanded', 'false');
      trigger = link; link.setAttribute('aria-expanded', 'true');
      openKey = key;
    }
    mega.hidden = false;
    requestAnimationFrame(() => mega.classList.add('is-open'));
    doc.classList.add('mega-open');
  };
  const close = () => {
    clearTimeout(closeT);
    mega.classList.remove('is-open'); doc.classList.remove('mega-open');
    if (trigger) trigger.setAttribute('aria-expanded', 'false');
    closeT = setTimeout(() => { if (!mega.classList.contains('is-open')) { mega.hidden = true; openKey = null; trigger = null; } }, reduce.matches ? 0 : 220);
  };
  const later = () => { clearTimeout(closeT); closeT = setTimeout(close, 160); };

  nav.querySelectorAll('.nav__link[data-tab]').forEach((a) => {
    const key = a.dataset.tab;
    if (!MENUS[key]) return;
    a.setAttribute('aria-haspopup', 'true'); a.setAttribute('aria-expanded', 'false'); a.setAttribute('aria-controls', 'mega-menu');
    a.classList.add('has-mega');
    const li = a.closest('li');
    li.addEventListener('mouseenter', () => { if (innerWidth > 720) open(key, a); });
    li.addEventListener('mouseleave', later);
    a.addEventListener('focus', () => { if (!quietFocus && innerWidth > 720) open(key, a); });
  });
  /* other nav links close the menu as soon as the pointer reaches them */
  nav.querySelectorAll('.nav__link:not(.has-mega), .nav__cta a, .brand').forEach((a) => a.addEventListener('mouseenter', close));
  mega.addEventListener('mouseenter', () => clearTimeout(closeT));
  mega.addEventListener('mouseleave', later);
  /* Escape returns focus to the trigger link; that focus must not re-open the menu it has just closed (it did when the menu was opened by hover) */
  addEventListener('keydown', (e) => { if (e.key === 'Escape' && openKey) { const t = trigger; close(); if (t) { quietFocus = true; t.focus({ preventScroll: true }); quietFocus = false; } } });
  addEventListener('scroll', () => { if (openKey) close(); }, { passive: true });
  addEventListener('resize', () => { if (innerWidth <= 720) close(); });
  document.addEventListener('focusin', (e) => { if (openKey && !e.target.closest('.nav')) close(); });
  mega.addEventListener('click', (e) => {
    const a = e.target.closest('a'); if (!a) return;
    const f = a.dataset.filter;
    close();
    if (f) setTimeout(() => { const b = document.querySelector('.filter[data-filter="' + f.replace(/"/g, '') + '"]'); if (b) b.click(); }, 160);
  });
})();
