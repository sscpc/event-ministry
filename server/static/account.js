/* Visitor sign-in / sign-up: card flip + show/hide password. Display only; the server validates everything.
   Without JavaScript the "Sign up" / "Sign in" links are normal pages, so nothing depends on this file. */
(() => {
  'use strict';
  document.addEventListener('click', (e) => {
    const eye = e.target.closest('.au-eye');
    if (eye) {
      const input = eye.parentElement.querySelector('input');
      const show = input.type === 'password';
      input.type = show ? 'text' : 'password';
      eye.setAttribute('aria-pressed', show ? 'true' : 'false');
      eye.setAttribute('aria-label', show ? 'Hide password' : 'Show password');
    }
  });

  // live password checklist + bar on the sign-up form (advice only; the server re-checks everything)
  const meter = document.querySelector('[data-meter]');
  if (meter) {
    const form = meter.closest('form'), pw = form.elements.password, cf = form.elements.confirm;
    const bar = meter.querySelector('[role=progressbar]'), fill = bar.firstElementChild, label = meter.querySelector('[data-meter-label]');
    const idle = label.textContent, words = ['Start typing a password', 'Too weak', 'Getting there', 'Almost there', 'Strong: all requirements met'];
    const update = () => {
      const v = pw.value;
      const ok = { len: v.length >= 8, lower: /[a-z]/.test(v), upper: /[A-Z]/.test(v), num: /\d/.test(v), match: v !== '' && v === cf.value };
      let n = 0;
      for (const k of ['len', 'lower', 'upper', 'num']) { if (ok[k]) n++; }
      meter.querySelector('[data-rule=match]').classList.toggle('is-met', ok.match);
      for (const k of ['len', 'lower', 'upper', 'num']) meter.querySelector('[data-rule=' + k + ']').classList.toggle('is-met', ok[k]);
      meter.dataset.level = n;
      fill.style.width = n * 25 + '%';
      bar.setAttribute('aria-valuenow', n * 25);
      label.textContent = v ? words[n] + (n === 4 ? (ok.match ? '' : '. Now confirm it.') : '') : idle;
    };
    pw.addEventListener('input', update); cf.addEventListener('input', update); update();
  }

  const card = document.getElementById('au-card');
  if (!card) return;
  const faces = { login: card.querySelector('[data-face="login"]'), signup: card.querySelector('[data-face="signup"]') };
  const titles = { login: 'Sign in', signup: 'Create account' };
  const reduce = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  let busy = false;

  const show = (mode) => {
    for (const k in faces) faces[k].hidden = k !== mode;
    card.dataset.mode = mode;
    document.title = titles[mode] + ' — Event Ministry';
    const first = faces[mode].querySelector('input:not([type=hidden])');
    if (first) first.focus({ preventScroll: true });
  };

  card.addEventListener('click', (e) => {
    const a = e.target.closest('[data-flip]');
    if (!a || busy || e.metaKey || e.ctrlKey || e.shiftKey || e.button) return;
    e.preventDefault();
    const mode = a.dataset.flip;
    const url = new URL(a.href, location.href);
    const swap = () => { show(mode); history.replaceState(null, '', url.pathname + url.search); };
    if (reduce) return swap();
    busy = true;
    card.classList.add('is-flipping');
    setTimeout(() => { swap(); card.classList.remove('is-flipping'); setTimeout(() => { busy = false; }, 380); }, 380);
  });
  // ---- click effect: button squeezes to a circle + spinner, turns into a tick, card tilts to a welcome face, confetti ----
  const page = document.getElementById('au-page'), canvas = document.getElementById('au-confetti');
  const wait = (ms) => new Promise((r) => setTimeout(r, ms));

  const showError = (form, msg) => {
    const face = form.closest('.au-face[data-face]');
    face.querySelectorAll(':scope > .tk-error').forEach((n) => n.remove());
    const box = document.createElement('div'); box.className = 'tk-error'; box.setAttribute('role', 'alert');
    const p = document.createElement('p'); p.textContent = msg; box.appendChild(p);
    face.insertBefore(box, form);
  };

  const confetti = () => {
    if (!canvas || reduce) return;
    const ctx = canvas.getContext('2d'), dpr = Math.min(window.devicePixelRatio || 1, 2);
    const pr = page.getBoundingClientRect(), ar = card.querySelector('.au-avatar').getBoundingClientRect();
    canvas.width = pr.width * dpr; canvas.height = pr.height * dpr; ctx.scale(dpr, dpr);
    const cx = ar.left + ar.width / 2 - pr.left, cy = ar.top + ar.height / 2 - pr.top;
    const colors = ['#12a66a', '#8fd9b8', '#047a4a', '#ffffff', '#d4f5e6', '#2fc98a'];
    const bits = Array.from({ length: 90 }, () => {
      const a = Math.random() * Math.PI * 2, v = 3 + Math.random() * 7;
      return { x: cx, y: cy, vx: Math.cos(a) * v, vy: Math.sin(a) * v - 2, w: 5 + Math.random() * 6, h: 3 + Math.random() * 4,
        r: Math.random() * 6, vr: (Math.random() - .5) * .4, c: colors[(Math.random() * colors.length) | 0], life: 1 };
    });
    const t0 = performance.now();
    const tick = (now) => {
      const t = (now - t0) / 1000;
      ctx.clearRect(0, 0, pr.width, pr.height);
      for (const b of bits) {
        b.vx *= .985; b.vy = b.vy * .985 + .22; b.x += b.vx; b.y += b.vy; b.r += b.vr;
        b.life = Math.max(0, 1 - Math.max(0, t - 1.2) / 1.5);
        ctx.save(); ctx.globalAlpha = b.life; ctx.translate(b.x, b.y); ctx.rotate(b.r); ctx.fillStyle = b.c; ctx.fillRect(-b.w / 2, -b.h / 2, b.w, b.h); ctx.restore();
      }
      if (t < 2.8) requestAnimationFrame(tick); else ctx.clearRect(0, 0, pr.width, pr.height);
    };
    requestAnimationFrame(tick);
  };

  const celebrate = async (form, data) => {
    busy = true;
    const signup = form.getAttribute('action').endsWith('/signup'), done = card.querySelector('[data-face="done"]');
    done.querySelector('[data-done-initial]').textContent = (data.name || '?').trim().charAt(0).toUpperCase();
    done.querySelector('[data-done-name]').textContent = (data.name || '').trim().split(/\s+/)[0];
    done.querySelector('[data-done-text]').textContent = signup ? 'Your account is ready. Check your email to confirm your address.' : 'You’re in. Taking you there now…';
    const go = done.querySelector('[data-done-continue]'); go.href = data.next; go.textContent = data.next === '/account' ? 'My account' : 'Continue';
    const swap = () => { for (const k in faces) faces[k].hidden = true; done.hidden = false; page.classList.add('is-done'); document.title = 'Welcome — Event Ministry'; };
    if (reduce) swap();
    else {
      card.animate([
        { transform: 'perspective(1100px) rotateY(0) rotateX(0)' },
        { transform: 'perspective(1100px) rotateY(-18deg) rotateX(4deg) scale(.97)', offset: .45 },
        { transform: 'perspective(1100px) rotateY(0) rotateX(0)' }], { duration: 950, easing: 'cubic-bezier(.4,0,.2,1)' });
      await wait(430); swap(); await wait(420); confetti();
    }
    await wait(signup ? 4200 : 3000);
    location.assign(data.next);
  };

  card.addEventListener('submit', async (e) => {
    const form = e.target;
    const btn = form.querySelector('.au-submit');
    if (!btn || !window.fetch || !window.FormData) return;           // no JS support: the normal form post still works
    e.preventDefault();
    if (btn.dataset.state || busy) return;
    form.parentElement.querySelectorAll(':scope > .tk-error').forEach((n) => n.remove());
    btn.dataset.state = 'loading';
    const t0 = performance.now();
    let data;
    try {
      const res = await fetch(form.action, { method: 'POST', body: new FormData(form), credentials: 'same-origin',
        headers: { 'X-Requested-With': 'fetch', Accept: 'application/json' } });
      data = await res.json();
    } catch (_) { data = { ok: false, error: 'Something went wrong. Please try again.' }; }
    await wait(Math.max(0, 900 - (performance.now() - t0)));          // let the spinner be seen
    if (!data.ok) { delete btn.dataset.state; showError(form, data.error || 'Something went wrong. Please try again.'); return; }
    btn.dataset.state = 'done';
    await wait(reduce ? 300 : 700);
    celebrate(form, data);
  });
})();
