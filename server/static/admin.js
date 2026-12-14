/* Admin helpers (no inline scripts: CSP forbids them). */
(() => {
  'use strict';
  document.querySelectorAll('select[data-autosubmit]').forEach((s) => s.addEventListener('change', () => s.form.submit()));
  document.querySelectorAll('form[data-confirm]').forEach((f) => f.addEventListener('submit', (e) => { if (!confirm(f.dataset.confirm)) e.preventDefault(); }));

  const form = document.getElementById('sc-form');
  if (!form) return;
  const csrf = document.querySelector('meta[name=csrf]').content;
  const out = document.getElementById('sc-result'), code = document.getElementById('sc-code');
  const show = (res) => {
    const t = res.ticket, ok = res.result === 'admitted' || res.result === 'valid';
    out.hidden = false; out.className = 'ad-scanres ' + (ok ? 'ok' : 'bad');
    out.textContent = '';
    const h = document.createElement('div'); h.textContent = (ok ? '✓ ' : '✗ ') + (res.message || res.result.replace('_', ' ')); out.appendChild(h);
    if (t) { const d = document.createElement('small'); d.textContent = `${t.ticket_number} · ${t.category} · ${t.event}${t.attendee ? ' · ' + t.attendee : ''}${t.redeemed_at ? ' · used ' + t.redeemed_at + ' UTC' : ''}`; out.appendChild(d); }
  };
  let busy = false;
  const verify = async (value) => {
    if (busy || !value.trim()) return; busy = true;
    const body = new URLSearchParams({ code: value.trim(), mode: document.getElementById('sc-mode').value, event: document.getElementById('sc-event').value, gate: document.getElementById('sc-gate').value });
    try {
      const r = await fetch('/admin/scan/verify', { method: 'POST', headers: { 'X-CSRF-Token': csrf, 'Accept': 'application/json' }, body });
      if (!r.ok) throw new Error(r.status); show(await r.json());
    } catch (e) { out.hidden = false; out.className = 'ad-scanres bad'; out.textContent = 'Could not verify (' + e.message + '). Do not admit until it works.'; }
    busy = false; code.value = ''; code.focus();
  };
  form.addEventListener('submit', (e) => { e.preventDefault(); verify(code.value); });
  if ('BarcodeDetector' in window && navigator.mediaDevices) {
    const cam = document.getElementById('sc-cam'), video = document.getElementById('sc-video'); cam.hidden = false;
    cam.addEventListener('click', async () => {
      const det = new BarcodeDetector({ formats: ['qr_code'] });
      try { video.srcObject = await navigator.mediaDevices.getUserMedia({ video: { facingMode: 'environment' } }); video.hidden = false; await video.play(); }
      catch (err) { const out = document.getElementById('sc-result'); out.hidden = false; out.className = 'ad-scanres bad'; out.textContent = 'The camera is blocked or unavailable. Allow camera access in your browser settings, or type the ticket number instead.'; return; }
      let last = '';
      const tick = async () => { try { const c = await det.detect(video); if (c[0] && c[0].rawValue !== last) { last = c[0].rawValue; await verify(last); setTimeout(() => { last = ''; }, 3000); } } catch (e) {} requestAnimationFrame(tick); };
      tick();
    });
  }
})();

/* Stage 10: shell behaviour, confirmation dialog, chart tooltips, sortable tables, loading buttons. No inline scripts (CSP). */
(() => {
  'use strict';
  const side = document.getElementById('ad-side'), scrim = document.getElementById('ad-scrim'), burger = document.getElementById('ad-burger');
  const setNav = (open) => { if (!side) return; side.classList.toggle('open', open); scrim.hidden = !open; burger.setAttribute('aria-expanded', String(open)); };
  if (burger) { burger.addEventListener('click', () => setNav(!side.classList.contains('open'))); scrim.addEventListener('click', () => setNav(false)); document.addEventListener('keydown', (e) => { if (e.key === 'Escape') setNav(false); }); }

  // Confirmation dialog replaces window.confirm (consistent styling, keyboard friendly). Falls back to confirm() if <dialog> is missing.
  const dlg = document.getElementById('ad-dialog');
  document.querySelectorAll('form[data-confirm]').forEach((f) => {
    f.addEventListener('submit', (e) => {
      if (f.dataset.ok === '1') return;
      e.preventDefault(); e.stopImmediatePropagation();
      const needTyped = f.dataset.typed;
      const go = () => { f.dataset.ok = '1'; (f.requestSubmit ? f.requestSubmit() : f.submit()); };
      if (!dlg || !dlg.showModal) { if (confirm(f.dataset.confirm)) go(); return; }
      dlg.querySelector('#ad-dlg-msg').textContent = f.dataset.confirm;
      dlg.querySelector('#ad-dlg-yes').textContent = f.dataset.yes || 'Confirm';
      dlg.returnValue = ''; dlg.showModal();
      dlg.addEventListener('close', () => { if (dlg.returnValue === 'yes') go(); }, { once: true });
    }, true);
  });

  // Loading state on submit (prevents double posts).
  document.querySelectorAll('form').forEach((f) => f.addEventListener('submit', () => {
    if (f.dataset.confirm && f.dataset.ok !== '1') return;
    const b = f.querySelector('button:not([type=button]):not(.ad-btn--ghost), button.ad-btn:not([type=button])');
    if (b && !f.hasAttribute('data-noload')) setTimeout(() => { b.classList.add('is-loading'); b.setAttribute('aria-busy', 'true'); }, 0);
  }));
  window.addEventListener('pageshow', () => document.querySelectorAll('.is-loading').forEach((b) => b.classList.remove('is-loading')));

  // Chart tooltips from data-tip (hover, focus, touch).
  const tip = document.getElementById('ad-tip');
  if (tip) {
    const show = (el, x, y) => { tip.textContent = el.dataset.tip; tip.hidden = false; tip.style.left = Math.min(x + 12, innerWidth - 220) + 'px'; tip.style.top = (y + 14) + 'px'; };
    document.addEventListener('pointerover', (e) => { const t = e.target.closest('[data-tip]'); if (t) show(t, e.clientX, e.clientY); });
    document.addEventListener('pointermove', (e) => { if (!tip.hidden && e.target.closest('[data-tip]')) show(e.target.closest('[data-tip]'), e.clientX, e.clientY); });
    document.addEventListener('pointerout', (e) => { if (e.target.closest('[data-tip]')) tip.hidden = true; });
    document.addEventListener('focusin', (e) => { const t = e.target.closest('[data-tip]'); if (t) { const r = t.getBoundingClientRect(); show(t, r.left, r.top); } });
    document.addEventListener('focusout', () => { tip.hidden = true; });
  }

  // Sortable tables: click a header with data-sort (text|num).
  document.querySelectorAll('table.ad-sortable').forEach((tb) => {
    tb.querySelectorAll('th[data-sort]').forEach((th, _i) => {
      th.tabIndex = 0;
      const sort = () => {
        const idx = [...th.parentNode.children].indexOf(th), num = th.dataset.sort === 'num', dir = th.dataset.dir === 'asc' ? -1 : 1;
        th.parentNode.querySelectorAll('th').forEach((x) => { delete x.dataset.dir; x.removeAttribute('aria-sort'); });
        th.dataset.dir = dir === 1 ? 'asc' : 'desc'; th.setAttribute('aria-sort', dir === 1 ? 'ascending' : 'descending');
        const body = tb.tBodies[0], rows = [...body.rows];
        const val = (r) => { const c = r.cells[idx]; const t = (c.dataset.v || c.textContent).trim(); return num ? parseFloat(t.replace(/[^0-9.\-]/g, '')) || 0 : t.toLowerCase(); };
        rows.sort((a, b) => (val(a) > val(b) ? 1 : val(a) < val(b) ? -1 : 0) * dir).forEach((r) => body.appendChild(r));
      };
      th.addEventListener('click', sort); th.addEventListener('keydown', (e) => { if (e.key === 'Enter') sort(); });
    });
  });

  // Live character counters on fields that declare maxlength + data-count.
  document.querySelectorAll('[data-count]').forEach((el) => {
    const out = document.createElement('div'); out.className = 'ad-count'; el.after(out);
    const upd = () => { out.textContent = `${el.value.length} / ${el.maxLength}`; }; el.addEventListener('input', upd); upd();
  });
  // Auto-submit filter selects marked data-autosubmit is handled above in the original block.
})();
