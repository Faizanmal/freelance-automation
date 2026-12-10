# Deploy: VPS backend + Vercel frontend

**Reported public topology and repository deployment configuration**

| Piece | Host |
|-------|------|
| Frontend | **Vercel** only |
| API + Celery worker + beat | **VPS** (reported by operator) |
| Postgres + Redis | **Compose has local services; production placement is unverified** |
| TLS / reverse proxy | **Caddy** on the VPS (`Caddyfile.api`) |

```
User → Vercel (Next.js)
         │  NEXT_PUBLIC_API_URL=https://api.yourdomain.com/api/v1
         ▼
   VPS (provider and size maintained by operator)
     Caddy → api
     worker + beat
     Postgres + Redis (placement to confirm)
```

Provider, region, host sizing, firewall, backups, and costs are not recorded in this repository. Confirm them against the actual VPS before using provider-specific recovery instructions. Cloud Run, Supabase, and Upstash are not part of the observed deployment path.

---

## 1. Provision or verify the VPS

1. Record the VPS provider, region, operating system, CPU, memory, and disk capacity.
2. Restrict SSH to the operator's trusted access path and allow required HTTP/HTTPS traffic.
3. Point the API DNS name at the VPS and confirm the recovery console and access owner.
4. Record firewall, backup, restore, and rollback procedures for this provider.

---

## 2. Install Docker on the VPS

```bash
sudo apt-get update
sudo apt-get install -y ca-certificates curl git
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker $USER
# log out / back in
```

Clone the repo (or upload a release):

```bash
git clone YOUR_REPO_URL signaldesk
cd signaldesk
```

---

## 3. Configure `.env`

```bash
cp .env.production.example .env
nano .env
```

Required for this topology:

| Variable | Example |
|----------|---------|
| `POSTGRES_PASSWORD` | long random |
| `JWT_SECRET_KEY` | ≥32 random chars |
| `TOTP_ENCRYPTION_KEY` | Fernet key; back it up securely and retain it to decrypt stored authenticator secrets |
| `WEBHOOK_SECRET` | Random secret sent as the email provider webhook's `X-Webhook-Secret` header |
| `PUBLIC_DOMAIN` | `api.yourdomain.com` |
| `PUBLIC_API_URL` | `https://api.yourdomain.com/api/v1` |
| `PUBLIC_APP_URL` | `https://your-app.vercel.app` |
| `CORS_ORIGINS` | `https://your-app.vercel.app` |
| `TAVILY_API_KEY` | preferred primary for freelance/jobs/companies |
| `SERPAPI_API_KEY` | fallback (+ Google Jobs / Maps) |
| `EMAIL_SMTP_*` / `EMAIL_FROM` | for verify / digest |

Compose sets `DATABASE_URL` and `REDIS_URL` to the local `db` / `redis` services — you do **not** need Supabase/Upstash URLs.

---

## 4. Start backend stack (no frontend container)

Default compose uses **API-only Caddy** and does **not** start the Next.js container:

```bash
docker compose up -d --build
```

Services: `caddy`, `db`, `redis`, `api`, `worker`, `beat`, `db-backup`, `adminer` (localhost only).

The API runs discovery hunts using `SCRAPE_INTERVAL_MINUTES` and `SCRAPE_SOURCES`.
For startup-only hunts, set `SCRAPE_INTERVAL_MINUTES=0` and `SCRAPE_ON_STARTUP=true`.
Celery beat schedules digests, notification retries, stale-listing cleanup, and worker maintenance.

Check:

```bash
curl -sS https://api.yourdomain.com/api/v1/health/ready
docker compose ps
docker compose logs -f worker beat
```

Optional: same-host UI (not the locked path):

```bash
CADDYFILE=./Caddyfile docker compose --profile frontend up -d --build
```

---

## 5. Vercel (frontend only)

1. Import repo → **Root Directory:** `frontend`
2. Add the public app domain in Vercel and configure DNS exactly as Vercel specifies. Select one canonical HTTPS hostname (for example, `app.example.com` or `example.com`).
3. Set the Vercel **Production** environment variables and redeploy (these are read at build time):
   - `NEXT_PUBLIC_APP_URL=https://<canonical-app-domain>`
   - `NEXT_PUBLIC_API_URL=https://<api-domain>/api/v1`
   - Set `NEXT_PUBLIC_PLAUSIBLE_DOMAIN` only if Plausible analytics is configured and disclosed in the Privacy Policy.
4. On the API host set `PUBLIC_APP_URL` to the same canonical origin and include that exact origin in `CORS_ORIGINS`. Keep any Vercel preview origins only if they are intentionally allowed.
5. Update Google and GitHub OAuth provider consoles and `GOOGLE_REDIRECT_URI` / `GITHUB_REDIRECT_URI` to `https://<canonical-app-domain>/auth/callback/google` and `/auth/callback/github`. The origins and paths must match exactly.
6. Verify DNS, TLS, canonical metadata, `robots.txt`, sitemap origin, API CORS, and OAuth sign-in on the custom domain. Restart API if you changed CORS:
   `docker compose up -d api`

### Email delivery

Choose one verified sending path: Resend (`RESEND_API_KEY`) or SMTP (`EMAIL_SMTP_HOST`, `EMAIL_SMTP_PORT`, `EMAIL_USERNAME`, `EMAIL_PASSWORD`). Set `EMAIL_FROM` to an address on a domain you control. In that mail provider, verify the sender domain and publish the exact SPF, DKIM, and DMARC DNS records it supplies; do not copy sample record values from another provider. Configure the provider's delivery webhook, if used, at `https://<api-domain>/api/v1/notifications/webhook/<provider>` and set the matching `WEBHOOK_SECRET` (sent as `X-Webhook-Secret`).

Before signup opens, verify receipt and correct links for account verification and password reset, then test a digest to an opted-in account. Check SPF/DKIM/DMARC alignment, bounce/complaint handling, and that no test messages reach real users unexpectedly.

Keep `PUBLIC_SIGNUP_ENABLED=false` until the public operator, legal/privacy, support, and mail-delivery gates below are complete. Keep Stripe and marketplace payment flags off until their separate commercial approval and reconciliation gates pass.

---

## Env matrix

| Where | Vars |
|-------|------|
| VPS `.env` | `POSTGRES_PASSWORD`, `JWT_SECRET_KEY`, `TOTP_ENCRYPTION_KEY`, `WEBHOOK_SECRET`, `PUBLIC_DOMAIN`, `CORS_ORIGINS`, `PUBLIC_APP_URL`, `PUBLIC_API_URL`, SerpAPI, SMTP, Stripe |
| Vercel | `NEXT_PUBLIC_APP_URL=https://<canonical-app-domain>`, `NEXT_PUBLIC_API_URL=https://<api-domain>/api/v1`, optional disclosed analytics configuration |

Stripe webhook: `https://api.yourdomain.com/api/v1/billing/webhook`

---

## Backups

- `db-backup` service writes dumps under the compose volume; set `S3_BACKUP_BUCKET` (+ AWS keys) for off-box copies.
- The backup job only publishes a dump after `pg_dump` succeeds and the compressed archive passes `gzip -t`; a failed dump exits nonzero.
- Configure provider-supported snapshots plus encrypted off-host backups and test restore.
- Rehearse restore using a recent backup in an isolated database, never over the live database. A local disposable-database rehearsal does not verify production backup retrieval or recovery.

---

## Verify

1. `GET /api/v1/health/ready` → database + redis ok  
2. Vercel app loads; register → verify email  
3. Hunt Rules → refresh → Leads  
4. `docker logs` on `worker` / `beat` show Celery running  

GitHub uptime: set `UPTIME_URL` to `https://api.yourdomain.com/api/v1/health/live`.

---

## Market entry checklist

Use this when opening **public Free + Pro** after a pause or first paid launch.

### 1. Unpause backend

```bash
cd signaldesk   # repo root on the VPS
docker compose up -d --build
docker compose ps
curl -sS https://api.yourdomain.com/api/v1/health/live
curl -sS https://api.yourdomain.com/api/v1/health/ready
```

Confirm `api`, `worker`, `beat`, `db`, `redis`, and `caddy` are healthy.

### 2. Secrets required for a usable product

| Area | Vars |
|------|------|
| Auth / CORS | `JWT_SECRET_KEY`, `PUBLIC_*`, `CORS_ORIGINS` |
| Hunters | `TAVILY_API_KEY` and/or `SERPAPI_API_KEY` |
| Mail | `EMAIL_SMTP_HOST`, `EMAIL_SMTP_PORT`, `EMAIL_USERNAME`, `EMAIL_PASSWORD`, `EMAIL_FROM` |
| Paid Pro | `STRIPE_SECRET_KEY`, `STRIPE_PRICE_PRO`, `STRIPE_WEBHOOK_SECRET`, success/cancel URLs |

Without SMTP, verify + digests fail closed in production. Without hunter keys, Leads stay empty.

### 3. Stripe live

1. Create Pro price in Stripe Dashboard → copy price id into `STRIPE_PRICE_PRO`
2. Webhook endpoint: `https://api.yourdomain.com/api/v1/billing/webhook`  
   Events: `checkout.session.completed`, `customer.subscription.created`, `customer.subscription.updated`, `customer.subscription.deleted`
3. Paste signing secret into `STRIPE_WEBHOOK_SECRET`
4. `docker compose up -d api` after env change
5. On Vercel `/pricing`: signed-in user → **Upgrade** → Checkout completes → `/billing/me` shows Pro
6. Confirm `dev-activate-pro` is unavailable in production (`404` / no button when Stripe is on)

### 4. Product smoke (after backend is up)

1. Register → verify email (real SMTP)
2. Hunt Rules → save keywords / digest schedule (Free digest max **5**)
3. Desk → **Refresh inventory** (counts against **3** Free manual hunts/day)
4. Leads show ranked fits; open original URL
5. Optional: wait for digest window or trigger digest worker path
6. Hit Free daily hunt cap → API returns upgrade message → Pricing checkout works

### 5. Public trust

- Terms / Privacy pages live; support email reachable (`support@signaldesk.com` or your domain)
- Nav/footer show Desk · Leads · Hunt Rules · Pricing · Help (not legacy Jobs/Alerts/Roadmap)

### 6. Uptime

Set GitHub secret `UPTIME_URL` → `https://api.yourdomain.com/api/v1/health/live`; the workflow fails when it is missing or the endpoint is unhealthy.

---

## Troubleshooting

| Symptom | Fix |
|---------|-----|
| CORS | `CORS_ORIGINS` exact Vercel origin (no trailing slash) |
| TLS fail | DNS A record to VPS; ports 80/443 open; `PUBLIC_DOMAIN` matches |
| Frontend API 404 | `NEXT_PUBLIC_API_URL` ends with `/api/v1` |
| OOM / killed containers | Check VPS memory and container usage, then resize the host if needed |
| Celery idle | `worker` + `beat` healthy; Redis up |
