/* ==========================================================================
   EVENT MINISTRY — THEME INIT  (assets/js/theme-init.js)
   Loaded synchronously in <head>, BEFORE the stylesheet, so the right theme is on <html> before first paint (no flash).
   Dark is the official default. Light is opt-in: it is never chosen from the operating-system setting.
     - ?theme=light | ?theme=dark   choose a theme (remembered in localStorage under "em-theme")
     - window.EMTheme.set('light'|'dark')   .get()   .toggle()     (for the theme switch added in a later stage)
   The theme is the data-theme attribute on <html>; every colour lives in assets/css/tokens.css (dark)
   and assets/css/theme-light.css (light).
   ========================================================================== */
(function () {
  'use strict';
  var KEY = 'em-theme', root = document.documentElement;
  var BAR = { dark: '#080A09', light: '#FFFFFF' };            /* browser address-bar colour on phones */

  function read() {
    var t = null;
    try {
      var q = /[?&]theme=(light|dark)(?:&|#|$)/.exec(location.search);
      if (q) { t = q[1]; localStorage.setItem(KEY, t); } else { t = localStorage.getItem(KEY); }
    } catch (e) { /* storage blocked: fall through to the default */ }
    return t === 'light' ? 'light' : 'dark';
  }

  function apply(t) {
    root.setAttribute('data-theme', t);
    var m = document.querySelector('meta[name="theme-color"]');
    if (m) m.setAttribute('content', BAR[t]);
  }

  var current = read();
  apply(current);

  window.EMTheme = {
    get: function () { return current; },
    set: function (t) {
      t = t === 'light' ? 'light' : 'dark';
      if (t === current) return t;
      current = t;
      try { localStorage.setItem(KEY, t); } catch (e) {}
      apply(t);
      document.dispatchEvent(new CustomEvent('em:themechange', { detail: { theme: t } }));
      return t;
    },
    toggle: function () { return this.set(current === 'light' ? 'dark' : 'light'); }
  };

  /* the <meta name="theme-color"> tag is parsed after this script runs, so set it once the document is ready */
  document.addEventListener('DOMContentLoaded', function () { apply(current); });
})();
