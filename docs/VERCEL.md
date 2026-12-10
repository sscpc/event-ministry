# Using Vercel for the website pages

Vercel hosts the static pages (home, about, events, services, contact). Ticket sales, order look-up, the privacy / terms / refund pages and the admin dashboard are the Python app (see `DEPLOY.md`) and cannot run on Vercel. Until that app is running somewhere, those footer and menu links show a friendly "not available at this address yet" page.

## 1. Make the page addresses work (already included)
`vercel.json` lets `/about`, `/events`, `/services` and `/contact` open (and be reloaded or shared) instead of showing 404.

## 2. Connect the ticketing app (when it is deployed)
Pick ONE way:

**A. Keep one address (recommended).** Replace `vercel.json` with `vercel.with-backend.example.json` (rename it to `vercel.json`) and change every `YOUR-APP-ADDRESS` to the address of your running app, for example `tickets-app.onrender.com`. Vercel then forwards `/tickets`, `/orders`, `/privacy`, `/terms`, `/refund-policy`, `/admin` and the payment notifications to the app, and visitors stay on your Vercel address. Also set `EM_BASE_URL` in the app to your public Vercel address.

**B. Separate address.** In `index.html` set `<meta name="em-app-url" content="https://your-app-address">`. The Buy tickets, Find my tickets, Privacy, Terms and Refunds links then open the app directly.

## 3. Check
Open `/tickets` and `/privacy` on your site. They should show the ticket list and the privacy page.
