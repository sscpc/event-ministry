# Event Ministry website — Stage 02 (Design System)

Open `index.html` in a browser (no build step). `design-system.html` is the living style guide.

## Structure
- `index.html` — the website (same sections and order as the original template)
- `design-system.html` — colours, type, components, glass, shadows, gradients, spacing, breakpoints
- `assets/css/tokens.css` — every design token (single source of truth)
- `assets/css/base.css` — reset, typography, heading hierarchy, accessibility
- `assets/css/components.css` — glass, icons, buttons, navigation, cards, dashboard, ticket, steps, CTA, footer
- `assets/css/layout.css` — background scene (starfield + planet), hero, sections, responsive layout
- `assets/css/styleguide.css` — style guide page only
- `assets/js/main.js` — reveal, planet parallax, starfield, header state, mobile menu, active section
- `assets/img/` — `logo-full.svg`, `logo-mark.svg`, `favicon.svg`, `apple-touch-icon.png`
- `archive/event-ministry-preview.html` — your original template, untouched
- `docs/qa/` — desktop, tablet and mobile test screenshots

## Rules
- Never hard-code a colour, size, radius or shadow in a component; use a token.
- Breakpoints: 380 / 560 / 720 / 980 / 1280 px (see tokens.css).
- Text on brand green is black. Minimum text size is 12px.
