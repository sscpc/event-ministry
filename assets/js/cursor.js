/* ==========================================================================
   EVENT MINISTRY - premium cursor (assets/js/cursor.js + assets/css/cursor.css)
   Mouse: glow dot + lagging glass ring. Over copy the ring becomes a glowing text caret sized to the text; over links and
   buttons it grows into a disc (label from data-cursor="Explore", optional). Touch: the same effect follows the finger
   EXACTLY (no offset), ripples where it lands, and floats the label above the fingertip. Never touches form fields,
   never blocks scrolling or taps (passive listeners, pointer-events none).
   ========================================================================== */
(() => {
  'use strict';
  const de = document.documentElement;
  if (!document.body) return;
  const mk = (cls, html) => { const d = document.createElement('div'); d.className = cls; d.setAttribute('aria-hidden', 'true'); if (html) d.innerHTML = html; document.body.appendChild(d); return d; };
  const ring = mk('em-cur em-ring', '<i></i><span class="em-lab"></span>'), dot = mk('em-cur em-dot');
  const lab = ring.querySelector('.em-lab');
  const reduce = matchMedia('(prefers-reduced-motion: reduce)');
  const LINK = 'a[href], button, [role="button"], summary, [data-cursor]';
  const TEXT = 'h1, h2, h3, h4, h5, h6, p, li, blockquote, figcaption, label, dt, dd, .eyebrow, .t-label, .hl, .t-gradient';
  const FIELD = 'input, textarea, select, [contenteditable="true"]';
  let x = innerWidth / 2, y = innerHeight / 2, rx = x, ry = y, touch = false, hideT = 0, raf = 0, lr = 0, over = false;
  const LENS = 72;                                             /* radius of the reveal circle, px */

  const state = (t) => {
    if (!t || !t.closest || t.closest(FIELD)) { de.classList.remove('em-link', 'em-text', 'em-labelled'); de.classList.toggle('em-in', false); return; }
    de.classList.toggle('em-behind', !!t.closest('.hl, .t-gradient, [data-earth-behind]'));   /* lettering the globe can cover */
    const a = t.closest(LINK), tx = !a && t.closest(TEXT);
    de.classList.toggle('em-link', !!a);
    de.classList.toggle('em-text', !!tx);
    const text = a && a.getAttribute('data-cursor');
    de.classList.toggle('em-labelled', !!text);
    if (text) lab.textContent = text;
    if (tx) ring.style.setProperty('--em-ch', Math.min(60, Math.max(20, parseFloat(getComputedStyle(tx).fontSize) * 1.2)) + 'px');
  };
  const ripple = (px, py) => {
    if (reduce.matches) return;
    const r = document.createElement('i'); r.className = 'em-rip'; r.style.translate = px + 'px ' + py + 'px';
    document.body.appendChild(r); setTimeout(() => r.remove(), 750);
  };
  const loop = () => {
    const k = reduce.matches ? 1 : (touch ? .45 : .16);
    rx += (x - rx) * k; ry += (y - ry) * k;
    /* checked every frame: the globe moves while the pointer stays still */
    de.classList.toggle('em-planet', !!(window.EMOcclude && window.EMOcclude.hit && window.EMOcclude.hit(x, y)));
    /* reveal lens: grows over lettering hidden by the globe, shrinks away elsewhere */
    const O = window.EMOcclude;
    const goal = over && de.classList.contains('em-in') ? LENS : 0;
    lr = reduce.matches ? goal : lr + (goal - lr) * .18;
    if (lr < .5 && !goal) lr = 0;
    over = !!(O && O.lens && O.lens(rx, ry, lr));
    de.classList.toggle('em-lens', over);
    dot.style.transform = 'translate(' + x + 'px,' + y + 'px)';
    ring.style.transform = 'translate(' + rx + 'px,' + ry + 'px)';
    raf = (Math.abs(x - rx) > .1 || Math.abs(y - ry) > .1 || de.classList.contains('em-in') || lr > 0) ? requestAnimationFrame(loop) : 0;
  };
  const run = () => { if (!raf) raf = requestAnimationFrame(loop); };

  de.classList.add('em-fx');
  /* mouse */
  if (matchMedia('(hover: hover) and (pointer: fine)').matches) {
    de.classList.add('em-mouse');
    addEventListener('pointermove', (e) => {
      if (e.pointerType === 'touch') return;
      touch = false; de.classList.remove('em-touch'); de.classList.add('em-mouse', 'em-in');
      x = e.clientX; y = e.clientY; state(e.target); if (!de.classList.contains('em-in')) return; run();
    }, { passive: true });
    addEventListener('pointerdown', (e) => { if (e.pointerType !== 'touch') de.classList.add('em-down'); });
    addEventListener('pointerup', () => de.classList.remove('em-down'));
    document.addEventListener('pointerleave', () => de.classList.remove('em-in'));
  }
  /* touch: touch events keep arriving while the page scrolls (pointer events are cancelled by the scroll) */
  const at = (e) => { const t = e.touches[0] || e.changedTouches[0]; x = t.clientX; y = t.clientY; return t; };
  addEventListener('touchstart', (e) => {
    touch = true; de.classList.add('em-touch'); de.classList.remove('em-mouse'); clearTimeout(hideT);
    const t = at(e); rx = x; ry = y;                          /* start exactly under the finger: no sliding in from elsewhere */
    de.classList.add('em-in', 'em-down'); state(document.elementFromPoint(t.clientX, t.clientY));
    if (!de.classList.contains('em-in')) return;
    ripple(t.clientX, t.clientY); run();
  }, { passive: true });
  addEventListener('touchmove', (e) => { const t = at(e); de.classList.add('em-in'); state(document.elementFromPoint(t.clientX, t.clientY)); run(); }, { passive: true });
  const end = () => { de.classList.remove('em-down'); hideT = setTimeout(() => de.classList.remove('em-in'), 220); };
  addEventListener('touchend', end, { passive: true });
  addEventListener('touchcancel', end, { passive: true });
  addEventListener('blur', () => de.classList.remove('em-in'));
})();
