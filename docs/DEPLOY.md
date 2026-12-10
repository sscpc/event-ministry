# Deploying the full site (tickets, payments, admin)

## Why /tickets and /admin show "404" on Vercel
Vercel serves static files. The home page, About, Events and other marketing pages are static, so they work there. Tickets, checkout, order pages, the admin dashboard, finance, payment notifications and the database are a **Python (Flask) application**. Vercel's static hosting does not run it, so those addresses return 404.

Vercel's serverless functions are also unsuitable for this app: they have no permanent disk, and the database, signing key, uploads and backups need one.

## What to do
Run the whole app (not just the static files) on a host that runs Python and keeps a persistent disk:
- a small VPS (any provider) with nginx + HTTPS, or
- a container host with a persistent volume (Render, Railway, Fly.io, etc.). This folder contains a `Dockerfile`, a `Procfile` and `requirements.txt` for that.

Flask serves the marketing pages too, so the site is then on one address. If you want to keep your Vercel address for the marketing pages, point the ticket buttons at the app's address instead.

### Steps (container host)
1. Create a web service from this folder (Dockerfile). Add a **persistent disk mounted at `/data`**.
2. Set environment variables (see `.env.example`). Minimum: `EM_BASE_URL=https://your-domain`, `EM_ALLOWED_HOSTS=your-domain`, `EM_TRUST_PROXY=1`, and `EM_BACKUP_PASSPHRASE`. Add the payment and SMTP values when you have them. Never commit them to GitHub.
3. Open the service's shell and create your account (see below).
4. Visit `https://your-domain/admin/login`.

## Signing in as the super administrator
There is no default account. Create yours once:
```
python3 -m flask --app server create-admin
```
It asks for your email, name and password (12+ characters, upper and lower case, and a number). The role defaults to **Super administrator**. Then sign in at `/admin/login`.

No interactive shell? Set `EM_ADMIN_PASSWORD` for one run, run `python3 -m flask --app server create-admin --email you@domain --name "Your Name"`, then **delete the variable**.

If you forget the password, use "Forgot password" on the sign-in page (needs SMTP set up). `create-admin` refuses an email that already exists.

## Checks after deploying
- `/` opens the site, `/tickets` opens the ticket list, `/admin/login` opens the sign-in page.
- Admin > Security shows the checklist. `python3 -m flask --app server security-check` prints the same.
