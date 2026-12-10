# Publishing changes from admin to the website

## If the app serves your website
Nothing extra. Text and photo changes go live when you press **Publish** on Admin > Pages & text. Events, announcements and promotions are live as soon as you save them.

## If your website is on Vercel (or another static host)
The website pages are copies, so they must be re-sent after you change something. Admin > **Publish to website** does it in one click:

1. It builds the published version of every page (drafts and private data are never included) and collects the images those pages use.
2. It saves them to the GitHub repository that Vercel deploys, in a single commit. Only files that changed are uploaded.
3. Vercel sees the new commit and updates the site in about a minute.

The page also shows whether the live site is **Up to date** or has **Changes waiting**, who published last, and a link to the commit.

### One-time setup (on the server running the app)
Set these environment variables (see `.env.example`). Never put them in the repository.
- `EM_PUBLISH_GITHUB_REPO` = `owner/repository` that Vercel deploys
- `EM_PUBLISH_GITHUB_BRANCH` = usually `main`
- `EM_PUBLISH_PATH` = folder inside the repository, empty for the root
- `EM_PUBLISH_GITHUB_TOKEN` = a GitHub **fine-grained token** limited to that ONE repository with **Contents: Read and write**. Nothing else.
- `EM_STATIC_APP_URL` = the public address of this app, only if ticket pages are on a different address than the website (see `docs/VERCEL.md`)
- `EM_BASE_URL` = your public website address (used for links in search results)

### Good to know
- The home page file (`index.html`) in the repository is replaced by the published version each time, so keep the app and the repository on the same version of the site's code.
- If publishing fails, the message says why (for example the token expired). The site stays as it was.
- No GitHub? Use **Download site (.zip)** and upload the files to any host.
