/* ==========================================================================
   EVENT MINISTRY — MAIN SCRIPT  (assets/js/main.js)
   Existing behaviour preserved: footer year, scroll reveal, planet parallax,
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

  /* Scroll reveal */
  const revealEls = document.querySelectorAll('.reveal');
  if ('IntersectionObserver' in window) {
    const io = new IntersectionObserver((entries) => entries.forEach((e) => {
      if (e.isIntersecting) { e.target.classList.add('in'); io.unobserve(e.target); }
    }), { threshold: .14, rootMargin: '0px 0px -7% 0px' });
    revealEls.forEach((el) => io.observe(el));
  } else {
    revealEls.forEach((el) => el.classList.add('in'));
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

  /* Active section in navigation */
  const links = [...document.querySelectorAll('.site-header .nav__link[href^="#"]')];
  if (links.length && 'IntersectionObserver' in window) {
    const map = new Map(links.map((a) => [a.getAttribute('href').slice(1), a]));
    const spy = new IntersectionObserver((entries) => entries.forEach((e) => {
      const a = map.get(e.target.id);
      if (a && e.isIntersecting) { links.forEach((l) => l.removeAttribute('aria-current')); a.setAttribute('aria-current', 'true'); }
    }), { rootMargin: '-45% 0px -50% 0px' });
    map.forEach((_, id) => { const s = document.getElementById(id); if (s) spy.observe(s); });
  }

  /* Planet parallax */
  const planet = document.getElementById('planet');
  if (planet && !reduce) {
    let ticking = false, max = 1;
    const measure = () => { max = Math.max(1, doc.scrollHeight - innerHeight); };
    const move = () => {
      const p = Math.min(1, scrollY / max);
      const x = Math.sin(p * Math.PI * 2) * Math.min(innerWidth * .12, 130);
      const y = -36 + p * 25;
      const s = 1.08 - p * .28;
      planet.style.transform = `translate(calc(-50% + ${x}px), ${y}%) scale(${s})`;
      ticking = false;
    };
    addEventListener('scroll', () => { if (!ticking) { requestAnimationFrame(move); ticking = true; } }, { passive: true });
    addEventListener('resize', () => { measure(); move(); });
    measure(); move();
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
})();
