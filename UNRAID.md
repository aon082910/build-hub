# Running BuildHub on Unraid

Everything below was built and verified against a real Docker daemon: the image
builds, runs as `nobody:users`, launches Chromium unprivileged, crawls live sites,
and its data survives container recreation.

---

## What you get

One container running the web UI **and** the crawl scheduler. It stores everything --
database, downloaded images, browser login profile, and the editable YAML config --
under a single `/config` mount you point at appdata.

| | |
|---|---|
| Image size | **~4.2 GB** |
| Memory | ~400 MB idle, ~1.2 GB while a browser-rendered site is crawling |
| Appdata | ~16 MB after a small crawl; grows mostly with downloaded images |
| Ports | one, default `8000` |
| Volumes | one, `/config` -> `/mnt/user/appdata/buildhub` |
| Database | SQLite, inside `/config` -- no second container needed |

The image is large because four of the working adapters (Banggood, eBay, AliExpress
detail pages, Chinavasion) render their listings in JavaScript and need a real
Chromium. It is built on Microsoft's official Playwright image rather than
`python:slim` -- Chromium pulls in around 90 system libraries, and hand-assembling
those on a slim base is a brittle apt incantation that breaks on Debian point
releases.

---

## Get the image

The image is published, so you do not need to build anything:

```bash
docker pull allornothing/build-hub:latest
```

It is around 4.2 GB, so give the pull a few minutes on a normal connection.

<details>
<summary>Building it yourself instead</summary>

Clone the repo onto a share and build on the Unraid box:

```bash
git clone https://github.com/aon082910/build-hub.git /mnt/user/isos/build-hub
```

```bash
cd /mnt/user/isos/build-hub && docker build -t allornothing/build-hub:latest .
```

Roughly 3-5 minutes, most of it pulling the Playwright base layer. Tagging it with
the same name means the template and compose file work unchanged.

</details>

---

## Add the container

**Easiest: Community Applications.** Open the **Apps** tab and search for
**build-hub**. Everything below is already filled in. After the first start, follow
**First login** below.
The manual routes are below for anyone not using CA.

**Option A -- the template (recommended).** On the Unraid box:

```bash
wget -O /boot/config/plugins/dockerMan/templates-user/my-build-hub.xml \
  https://raw.githubusercontent.com/aon082910/AoN-Unraid-Apps/main/Build-Hub/build-hub.xml
```

Then
**Docker -> Add Container** and pick **build-hub** from the template dropdown. Every
setting below is already filled in and described in the form.

**Option B -- by hand.** Docker -> Add Container, then:

| Field | Value |
|---|---|
| Name | `BuildHub` |
| Repository | `allornothing/build-hub:latest` |
| Network Type | `Bridge` |
| Port | Container `8000` -> Host `8000` |
| Path | Container `/config` -> Host `/mnt/user/appdata/buildhub` (Read/Write) |
| Extra Parameters | `--shm-size=1g` |

Add these variables:

| Variable | Value | Why |
|---|---|---|
| `AUTH_USERNAME` | `aon0829` | First account. See **First login** below |
| `TRUSTED_PROXIES` | *(empty)* | The Cloudflare tunnel or reverse proxy container whose `X-Forwarded-*` headers should count. **Set it behind a tunnel or proxy** (AoN Sign-In S-RATE-4): 50 failed sign-ins in 15 minutes from one client address block that address for every user name, and with it empty every visitor has the proxy's address, so 50 wrong tries by anyone lock everyone out for up to 15 minutes. List the address the tunnel's or proxy's requests arrive from (look at `client=` in a sign-in log line); the proxy must send `X-Forwarded-For`. |
| `TZ` | `America/New_York` | The crawl schedule is interpreted in this zone |
| `PUID` | `99` | Unraid's `nobody` -- keeps appdata editable from the host |
| `PGID` | `100` | Unraid's `users` |
| `BUILDHUB_MODE` | `serve` | Web UI and scheduler in one process |

Start it, then open `http://<tower-ip>:8000`.

---

## First login

Every page, the JSON API (`/api/*`), the CSV exports and the images need a sign-in.
Only `/healthz` (the Docker health check) is open. No password ships with the app.

1. Open **Docker -> BuildHub -> Logs**. On start the container prints a block like:

   ```
   ================================================================
     Build-Hub first login
     Username:   aon0829
     Setup code: ABCD-EFGH-JKMN-PQRS
   ```

   The code is printed to the log only, never on a web page.
2. From your LAN, open `http://<tower-ip>:8000/setup`. First login is refused
   through a Cloudflare tunnel or any proxy not listed in `TRUSTED_PROXIES`: that
   traffic arrives from 127.0.0.1 or the Docker bridge but is not local.
3. Enter the code (case, spaces and dashes do not matter) and a password of at
   least 12 characters, twice. You are signed in. The session lasts up to 30 days.

After 5 wrong codes the container prints a new one. Sign-in and setup allow 10
failures per 15 minutes per address and username.

**Forgot the password.** In the Unraid terminal:

```bash
docker exec BuildHub buildhub reset-password
```

This clears the password and signs out every session. Within a minute (the next
health check) the log shows a new setup code; repeat steps 2 and 3. Restarting the
container also prints one. Nothing resets a password over the web.

**Change the password.** Signed in, open **Account** in the top bar.

**Scripts.** Make an API token on **Account > API tokens** (AoN Sign-In S-TOK-1): a *read*
token reads (GET), a *full* token can also change the catalog. It starts with `bh_`, is shown once,
and is revoked on the same page. Send it as `curl -H "Authorization: Bearer bh_..." ...`. Neither kind
opens the account pages.

**The old `BUILDHUB_ADMIN_TOKEN` stops working on 2027-04-01** (AoN Sign-In S-TOK-2). Until then it
works as before (Bearer, or the HTTP Basic password with any username), the log names the variable and
the date at every start and when it is used (once a day), and the token page lists it as "old token,
stops working on 2027-04-01" with a **Make a new token** button. That button makes a full-access token
and keeps the old one working, so you can change your scripts one at a time. From that date the token
is refused even if the variable is still set; remove the variable. A browser no longer shows a Basic
password dialog; people sign in at `/login`.

**Updating from 1.1.x.** Back up the host folder mapped to `/config` first (at
least `db/`; template default `/mnt/user/appdata/build-hub`, older guides use
`/mnt/user/appdata/buildhub`). The update adds two tables (`users`, `auth_sessions`) and changes nothing
else; the catalog, watches, crawl history and settings stay. 1.1.x ignores the new
tables, so rolling back works. Then add `AUTH_USERNAME` (`aon0829`) and, if you use
a reverse proxy container, `TRUSTED_PROXIES` to the template, start the container
and follow First login. Since 1.2.0 browsing, search and `/api/*` need a sign-in
too (or the token), and opening `/admin` from the server itself no longer works
without one.

---

## The two settings that will bite you

### 1. `TRUSTED_PROXIES` -- set it behind a tunnel or proxy

Forwarding headers (`X-Forwarded-For`, `Cf-Connecting-IP`, ...) count only when
they come from an address in this list. A Cloudflare tunnel on the server makes
internet traffic arrive from 127.0.0.1 or the Docker bridge. A request from a listed
proxy that has a forwarding header but no usable `X-Forwarded-For` is never local, so
listing the tunnel does not make the internet look local. Since AoN Sign-In 2.1
(S-RATE-4) 50 failed sign-ins in 15 minutes from one client address block that address
for every user name: with the list empty every visitor has the proxy's address, so 50
wrong tries by anyone lock everyone out for up to 15 minutes. List the address the
tunnel's requests arrive from (the `client=` value in a sign-in log line, for example
the Docker bridge gateway) or, for a reverse proxy container (SWAG, Nginx Proxy
Manager), its address or network, for example `172.18.0.0/16`.

The proxy or tunnel must keep the public `Host` header (cloudflared does unless an
"HTTP Host Header" override is set), or every sign-in and form fails with 403.

### 2. `--shm-size=1g` -- or browser-rendered sites go blank

Docker gives `/dev/shm` 64 MB by default. Chromium needs far more on heavy pages and
crashes when it runs out. The symptom is nasty because it is not an error: Banggood
and eBay simply return **zero listings**, which looks exactly like a broken selector.
Put `--shm-size=1g` in Extra Parameters and it goes away.

---

## First run

The container seeds `/config` on first start and says so:

```
[buildhub] seeded config.yaml into /config (edit it there; the image copy is ignored)
[buildhub] running as buildhub (99:100), TZ=America/New_York
Database ready. 16 sites seeded.
[buildhub] mode=serve (web UI + scheduler) on port 8000
[buildhub] scheduled full_crawl       0 3 * * *
[buildhub] scheduled refresh_prices   0 */6 * * *
```

(The `useradd warning: uid 99 outside of the UID_MIN 1000` line above it is normal --
Unraid's `nobody` is genuinely below the usual range.)

Your appdata now looks like this:

```
/mnt/user/appdata/buildhub/
├── config.yaml          which sites to crawl, keywords, schedule, matching weights
├── providers.yaml       API presets for Taobao / Tmall / 1688
├── duty.yaml            import duty rates (shipped disabled -- see below)
├── freight.yaml         shipping weight and volumetric rates
├── .env                 optional; container variables override anything here
├── db/buildhub.db      the catalog
├── media/               downloaded product images
├── fixtures/            saved HTML snapshots used by the offline tests
└── browser_profile/     saved logins for the domestic-China sites
```

**Edit the YAML files here, not in the image.** They survive rebuilds and upgrades.

To see the UI populated without waiting for a crawl:

```bash
docker exec -u 99:100 BuildHub python -m buildhub.cli demo-seed
```

Then a real crawl:

```bash
docker exec -u 99:100 BuildHub python -m buildhub.cli crawl --sites dhgate,banggood --keyword "usb c hub" --pages 2
```

That exact command was run inside the container during testing: 81 listings, zero
errors, Chromium included.

---

## Running the CLI

Everything works through `docker exec`. Use `-u 99:100` so anything it writes stays
owned correctly:

```bash
docker exec -u 99:100 BuildHub python -m buildhub.cli health
```

```bash
docker exec -u 99:100 BuildHub python -m buildhub.cli selftest --site dhgate
```

```bash
docker exec -u 99:100 BuildHub python -m buildhub.cli stats
```

`health` is the one worth scheduling. It compares each site's recent yield against
its own history, so it distinguishes *broken* (worked last week, zero today) from
*idle* (never worked), and exits non-zero when something needs attention -- which
makes it a clean **User Scripts** cron job.

---

## Scheduled crawling

`BUILDHUB_MODE=serve` runs the scheduler inside the web container. Five jobs are
registered at boot; timings live in `config.yaml` under `schedule:` and are read in
your `TZ`:

```yaml
schedule:
  full_crawl: "0 3 * * *"        # 03:00 daily
  refresh_prices: "0 */6 * * *"  # every 6 hours
  fx_rates: "30 2 * * *"
  rematch: "0 5 * * 0"           # Sundays
  health_check: "0 7 * * *"
```

Edit, then restart the container.

A full sweep of the default keyword list across all enabled sites takes roughly 20-40
minutes, and it is deliberately slow -- the per-host rate limiter spaces requests
2.5-6 s apart. Do not tighten it. You will get your home IP blocked by the same sites
you are trying to buy from.

To split the UI and the crawler into separate containers (handy if you want to
restart the UI without interrupting a crawl), run a second container from the same
image with `BUILDHUB_MODE=schedule` and no port mapping, and set the first to
`BUILDHUB_MODE=web`. Point both at the same `/config`.

---

## Optional variables

None of these are required to boot; the app skips whatever capability is missing.

| Variable | Effect if unset |
|---|---|
| `TRANSLATE_PROVIDER` + `ANTHROPIC_API_KEY` | Chinese listings are not translated, so they cannot be title-matched and mostly stay on their own product pages. `claude`, `deepl`, `google_free` or `none` |
| `EBAY_CLIENT_ID` / `EBAY_CLIENT_SECRET` | eBay falls back to browser scraping -- works, just slower. Free keys at developer.ebay.com |
| `BUILDHUB_PROXY` | Crawls come from your home IP. Fine for light use; a residential proxy is strongly recommended for sustained crawling. One URL, or several comma-separated for round-robin |
| `CN_PROVIDER_KEY` | Taobao / Tmall / 1688 stay unavailable without a browser login. See below |
| `OCTOPART_CLIENT_ID` / `SECRET` | Electronic-component part-number lookup (Mouser/Digi-Key/LCSC pricing via the Octopart aggregator) is skipped |
| `MOUSER_API_KEY` | Direct Mouser search is skipped (Octopart may still surface Mouser pricing) |
| `DIGIKEY_CLIENT_ID` / `SECRET` | Direct Digi-Key search is skipped (Octopart may still surface Digi-Key pricing) |
| `AI_PROVIDER` (+ `AI_API_KEY` or `OLLAMA_BASE_URL`) | AI-generated BOMs (`/bom/generate`, `generate-bom` on the CLI) are disabled and report themselves as such. `none` (default), `anthropic`, or `ollama` |

Translations are cached by content hash, so a repeat crawl of the same listings costs
nothing.

---

## Taobao, Tmall and 1688 in a container

These three need either a one-time interactive browser login or an API key, and the
login is genuinely awkward in a container because it wants a visible browser window.

**Recommended:** get an API key and set `CN_PROVIDER_KEY` (presets are in
`providers.yaml`). No login, no browser, works unattended -- which is what you want on
a server anyway. Verify it before enabling the sites:

```bash
docker exec BuildHub python -m buildhub.cli provider-probe --preset otapi --keyword "usb hub"
```

**Alternative:** do the browser login on a desktop with the project checked out
normally, then copy the resulting `data/browser_profile/` into
`/mnt/user/appdata/buildhub/browser_profile/`. The cookies are portable. Expect to
redo it every few weeks.

Until you have done one or the other, leave those three `enabled: false` in
`config.yaml`, otherwise every crawl wastes minutes failing on them.

---

## Backup

Back up `/mnt/user/appdata/buildhub` -- that is the entire application state. The CA
Appdata Backup plugin covers it with no special configuration. `media/` is the bulk of
it and is regenerable by re-crawling, so exclude it if you want a small backup.

---

## Updating

```bash
docker pull allornothing/build-hub:latest
```

Then **Docker -> BuildHub -> Force Update**, or stop and start it.

Your YAML files in `/config` are never overwritten. A pristine copy of the defaults
lives at `/defaults` inside the image, so after an upgrade you can see what changed:

```bash
docker exec BuildHub diff /defaults/config.yaml /config/config.yaml
```

Settings added by an upgrade show as missing from your copy. Add them by hand.

---

## Troubleshooting

**Admin sends me to a sign-in page.** Expected since 1.2.0. See **First login**.
No code in the log: the account already has a password; use
`docker exec BuildHub buildhub reset-password` if you lost it.

**/setup says first login works only from the LAN.** You are coming through the
tunnel or a proxy not in `TRUSTED_PROXIES`. Open it by the server's LAN address.

**Every form or sign-in returns 403 "Cross-site request refused".** A proxy or
tunnel rewrites the `Host` header. Remove the override, or list the proxy in
`TRUSTED_PROXIES` so its `X-Forwarded-Host` counts.

**Banggood or eBay return zero listings.** Almost always a missing `--shm-size=1g` in
Extra Parameters.

**Permission denied writing to appdata.** Check `PUID=99` / `PGID=100` and that the
share is not read-only. The entrypoint chowns `/config` at start and warns in the log
if it cannot.

**A site that used to work now finds nothing.** Run `health` (above) to confirm, then
`selftest --site <key>` to see the live failure. These sites change their markup
without notice; that is why both commands exist.

**Everything fails with CERTIFICATE_VERIFY_FAILED.** Something on your network is
intercepting TLS -- antivirus HTTPS scanning is the usual culprit:

```bash
docker exec BuildHub python -m buildhub.cli trust-setup
```

It probes a live certificate and reports which authority actually signed it.

**Container restarts in a loop.** `docker logs BuildHub`. The entrypoint prints each
step as it happens, so the failing stage is normally the last line.

**Is it alive?** `http://<tower-ip>:8000/healthz` returns 200 when it is. That is also
the container's own HEALTHCHECK, so Unraid's Docker tab shows it as healthy.

---

## Notes on what it will not do

Duty ships **disabled with an empty rate table**, because rates depend on HTS
classification and change. Enable it in `duty.yaml` only if you have real numbers for
the goods you actually import -- a plausible-looking wrong duty rate is worse than
none.

Three adapters (LCSC, Tomtop, Global Sources) ship **disabled** with the reason
recorded in `config.yaml`. Global Sources in particular was ingesting navigation links
as products, which is worse than returning nothing.

And the tool will not make importing cheaper than it is. The eBay baseline exists
precisely because buying domestically sometimes wins, and the break-even page will
tell you when.
