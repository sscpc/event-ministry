# Stage 03 — Light Mode colour system ("Earth during the day")

Dark Mode is unchanged and remains the default. Light Mode is an opt-in theme on the same architecture.

## How it works
- The theme is `<html data-theme="dark|light">`, set before first paint by `assets/js/theme-init.js`.
- Dark tokens: `assets/css/tokens.css` (unchanged look). Light tokens: `assets/css/theme-light.css`, which re-maps the SAME semantic tokens (`--bg`, `--surface-*`, `--text-*`, `--brand`, `--accent`, `--border-*`, `--shadow-*`, `--glass-*`, `--grad-*`), so every component that uses a token follows the theme. No layout is duplicated.
- Switch for testing: add `?theme=light` or `?theme=dark` to the URL (remembered), or run `EMTheme.set('light')` / `EMTheme.toggle()` in the console. The visible switch button is for a later stage.
- Light Mode is never picked from the OS setting, so nobody sees a different site unless Light Mode is chosen.
- Rebuild after editing CSS/JS: `python3 tools/build_assets.py`.

## Light tokens (assets/css/theme-light.css)
| Role | Token | Value | Contrast |
|---|---|---|---|
| Primary background | `--bg` | #FFFFFF | |
| Secondary background | `--bg-2` | #F5FAFD | |
| Primary surface | `--surface-1` | #FFFFFF | |
| Secondary surface | `--surface-2` | #EDF5FA | |
| Tertiary surface | `--surface-3` | #E1EDF5 | |
| Primary text | `--text-1` | #111827 | 17.7:1 on white |
| Secondary text | `--text-2` | #475569 | 7.6:1 |
| Muted text | `--text-3` | #5B6B80 (reference #64748B deepened) | 4.9:1 on secondary surface |
| Tertiary text | `--text-4` | #5E6E83 | 4.7:1 on secondary surface |
| Brand accent (exact existing emerald) | `--brand`, `--accent` | #047A4A | 5.4:1 on white |
| Brand contrast | `--text-on-brand` | #FFFFFF | 5.4:1 on emerald |
| Hover / pressed | `--accent-deep` | #036640 | 7.1:1 |
| Decorative emerald | `--accent-bright` | #12A66A | decoration only (3.1:1) |
| Supporting sky blue | `--sky` | #38BDF8 | decoration only |
| Sky text | `--sky-text` | #0369A1 | 5.9:1 |
| Subtle sky background | `--sky-subtle` | #EAF6FF | |
| Borders | `--border-1` / `--border-2` / `--border-strong` | #DFE7ED / #C9D6DF / #7F93A4 (controls, 3.2:1) | |
| Dividers | `--divider` | #E8EEF2 | |
| Shadows | `--shadow-sm/md/lg/xl` | soft slate-tinted | |
| Glass | `--glass-1/2/3` | white at 55 / 72 / 88 % | |
| Buttons | `--btn-primary-*`, `--btn-secondary-*`, `--btn-disabled-*` | default / hover / pressed / disabled | |
| Atmosphere | `--atmos-img`, `--atmos-opacity`, `--atmos-sun`, `--atmos-horizon` | sky image + sun glow | |

## Not done in this stage (Stage 04 — component adaptation)
Components that still use fixed dark-theme colours and need their own light styling:
- White-text-on-dark components: stat tiles `.num`, category cards `.cat`, process steps `.step`/`.card` (#process), `.pillars`, `.feature-list`/`.feature-row` text, `.dashboard` metrics, `.tag`, `.topic`, event filter chips `.filter`, `.icon-badge`. (Automated scan: 12 selector groups under WCAG AA in Light, 3 in Dark.)
- Hard-coded dark overlays (`rgba(8,10,9,…)`, `#21422f`, `.glass` form fields) in `sections.css`, `refine.css`, `components.css`.
- Pages that load the CSS but do not yet load `theme-init.js`: ticketing / account (server public templates), `events.html`, `404.html`, admin. They stay dark.
- The 3D Earth hero is switched off in Light Mode; a daytime hero visual is a later decision.
