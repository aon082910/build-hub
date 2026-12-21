# Build-Hub

Parts search and AI-assisted bill of materials for electronics and 3D-printer builds. Paste a parts list, or describe what you're building and let AI draft one, and Build-Hub finds the cheapest source for each line with a real purchase link. It prices on landed cost (unit price × minimum order + shipping), not a misleading unit price.

Why it's handy:

- **Searches many sources.** Marketplaces like AliExpress and eBay, plus distributors like LCSC, Mouser, Digi-Key and Octopart, into one local catalog.
- **Honest pricing.** The cheapest option is the cheapest after minimums and shipping.
- **Draft a BOM with AI**, or upload your own catalog.

Image: [allornothing/build-hub](https://hub.docker.com/r/allornothing/build-hub) · Source: [aon082910/build-hub](https://github.com/aon082910/build-hub)

## Install

**Unraid:** search **build-hub** in Apps and keep `--shm-size=1g` in Extra Parameters. Without it the built-in browser crashes quietly and some sites return nothing. The full guide is in `UNRAID.md`.

**Docker** (PC or server with an Intel or AMD processor, or a Raspberry Pi 4 or 5 with a 64-bit system):

```bash
docker run -d --name build-hub -p 8000:8000 --shm-size=1g \
  -v ./appdata:/config \
  allornothing/build-hub:latest
```

Open `http://127.0.0.1:8000`.

## First login

Every page and the JSON API need a sign-in; only `/healthz` is open. No password ships with the app.

1. Start the container and open its log (Unraid: **Docker > BuildHub > Logs**, or `docker logs build-hub`). It prints a one-time **setup code** like `ABCD-EFGH-JKMN-PQRS` for the account `aon0829`. The code is never shown on a web page.
2. From your LAN (not through a Cloudflare tunnel), open `http://<server>:8000/setup`.
3. Enter the code and choose a password of at least 12 characters. You are signed in.

Forgot the password? Run `docker exec BuildHub buildhub reset-password` (Docker: `docker exec build-hub buildhub reset-password`). Within a minute the log shows a new setup code; repeat steps 2 and 3. Restarting the container also prints one.

Sign-in follows the AoN Sign-In Spec 2.1.0 (argon2id passwords, HttpOnly session cookie, 10 tries per 15 minutes).

**API tokens for scripts.** On **Account > API tokens** an admin makes tokens for scripts (AoN Sign-In S-TOK-1): a *read* token (GET only) or a *full* token (also changes the catalog, like the old `BUILDHUB_ADMIN_TOKEN`). A token starts with `bh_`, is shown once, is stored only as a hash, shows its last use and is revoked on the same page. Send `Authorization: Bearer bh_...`. Neither kind opens the account pages. The old `BUILDHUB_ADMIN_TOKEN` variable keeps working until **2027-04-01** (the log and the token page say so, and its "Make a new token" button makes a full token and keeps the old one working); from that date it is refused even if still set.

**Second step (optional).** On **Account > Sign-in security**, turn on a code from an authenticator app (Aegis, 2FAS, Google Authenticator, 1Password). You get 10 backup codes, shown once; each works once in place of a code. After that, a right password asks for the code before you are signed in, and wrong codes count toward the same 10-tries limit. Turning it off or making new backup codes needs the password and a code. The secret is encrypted with the key file `signin.key` next to the database (`/config/db/signin.key` in Docker): back it up together with the database. Without it, sign in with a backup code and set the second step up again, or run `reset-password`. The machine token (`BUILDHUB_ADMIN_TOKEN`) is not affected.

**Single sign-on (optional, off by default).** Set `OIDC_ISSUER`, `OIDC_CLIENT_ID`, `OIDC_CLIENT_SECRET` and `OIDC_REDIRECT_URL` (make a client for Build-Hub at your provider, for example Authelia, with the callback `/auth/oidc/callback`). Single sign-on never makes accounts: sign in with your password, turn the second step on, then link it on **Sign-in security** with your password and a current authenticator code. After that **Sign in with single sign-on** works; Build-Hub still asks for its own code unless `OIDC_PROVIDER_2FA=true`.

`reset-password` also removes the second step, the backup codes and the single sign-on link.

| Setting | Default | What it's for |
|---|---|---|
| Port | `8000` | Web UI |
| `/config` | `/mnt/user/appdata/build-hub` | Database and settings |
| `AUTH_USERNAME` | `aon0829` | Name of the first account (used only on a fresh install) |
| `TRUSTED_PROXIES` | none | IPs or CIDRs of reverse proxies whose `X-Forwarded-*` headers count. **Set it behind a tunnel or proxy** (AoN Sign-In S-RATE-4): 50 failed sign-ins in 15 minutes from one client address block that address for every user name, and with it empty every visitor has the proxy's address, so 50 wrong tries by anyone lock everyone out for up to 15 minutes. List the address the tunnel's or proxy's requests arrive from (look at `client=` in a sign-in log line); the proxy must send `X-Forwarded-For`. |
| `CORS_ORIGINS` | none | Extra origins allowed to send changes, comma-separated. Rarely needed |
| `BUILDHUB_ADMIN_TOKEN` | none | **Old token, stops working on 2027-04-01.** Optional token for scripts: `Authorization: Bearer <token>` on any route, including `/api/*`. Make an API token on **Account > API tokens** instead (see "API tokens for scripts"); from 2027-04-01 this variable has no effect |
| `OIDC_ISSUER`, `OIDC_CLIENT_ID`, `OIDC_REDIRECT_URL` | none | Single sign-on provider, client and `https://<address>/auth/oidc/callback`. Off until all three are set |
| `OIDC_CLIENT_SECRET` | none | The client's secret (set it in the container template) |
| `OIDC_PROVIDER_2FA` | `false` | `true` only when the provider client always asks for its own second factor; then single sign-on skips Build-Hub's code |
| `AI_PROVIDER` | `none` | Turns on AI-drafted BOMs (with `AI_API_KEY` or Ollama) |
| Distributor keys | none | Optional Octopart, Mouser, Digi-Key and eBay API keys |

## Before you crawl

Taobao, Tmall and 1688 need a logged-in session, and many sites will block fast scrapers or forbid it in their terms. The defaults are slow on purpose. Check each site's terms first.

## Help

[Open an issue](https://github.com/aon082910/build-hub/issues). Build-Hub grew out of Shopping Hub's engine. See `LICENSE` for the license.
