/* Ticketing pages. Display-only helpers: the server recomputes every price and checks availability. */
(() => {
  'use strict';
  const form = document.getElementById('select-form');
  if (form) {
    const cur = form.dataset.currency, bp = +form.dataset.feeBp, fixed = +form.dataset.feeFixed;
    const money = (m) => cur + ' ' + (m / 100).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    const recalc = () => {
      let sub = 0;
      form.querySelectorAll('.tk-qty').forEach((q) => {
        const input = q.querySelector('input'); const max = +input.max;
        let v = parseInt(input.value, 10); if (isNaN(v) || v < 0) v = 0; if (v > max) v = max; input.value = v;
        sub += v * +q.dataset.price;
      });
      const fee = sub > 0 ? Math.floor((sub * bp + 5000) / 10000) + fixed : 0;   // same rounding as the server
      document.getElementById('t-sub').textContent = money(sub);
      const row = document.getElementById('t-fee-row'); row.hidden = fee === 0;
      document.getElementById('t-fee').textContent = money(fee);
      document.getElementById('t-total').textContent = money(sub + fee);
    };
    form.addEventListener('click', (e) => {
      const b = e.target.closest('.tk-qty__btn'); if (!b) return;
      const input = b.parentElement.querySelector('input'); input.value = (parseInt(input.value, 10) || 0) + (+b.dataset.step); recalc();
    });
    form.addEventListener('input', recalc); recalc();
  }
  const pay = document.querySelector('form[data-autosubmit]');
  if (pay) setTimeout(() => pay.submit(), 150);
})();

/* Keep the screen awake while a ticket QR is shown at the gate (progressive enhancement). */
(() => {
  if (!document.querySelector('[data-wakelock]') || !('wakeLock' in navigator)) return;
  let lock = null;
  const get = async () => { try { lock = await navigator.wakeLock.request('screen'); } catch (e) { /* denied or unsupported: ignore */ } };
  get(); document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'visible') get(); });
})();

/* Scroll reveal for ticket pages: cards and panels rise into place as they enter the screen. */
(function () {
  try {
    if (!('IntersectionObserver' in window) || matchMedia('(prefers-reduced-motion: reduce)').matches) return;
    var els = document.querySelectorAll('.tk-card, .tk-event, .tk-tickets > *');
    if (!els.length) return;
    document.documentElement.classList.add('tk-js');
    var io = new IntersectionObserver(function (es) {
      es.forEach(function (e) { if (e.isIntersecting) { e.target.classList.add('in'); io.unobserve(e.target); } });
    }, { threshold: .1, rootMargin: '0px 0px -6% 0px' });
    els.forEach(function (el, i) { el.classList.add('tk-reveal'); el.style.setProperty('--d', Math.min(i % 4, 3) * 70 + 'ms'); io.observe(el); });
  } catch (e) { /* page works without it */ }
})();
