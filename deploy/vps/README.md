# Sydney VPS deployment

This profile runs PostgreSQL with pgvector, the FastAPI API, RQ worker, Redis,
and HTTPS proxy on a long-lived VPS. The Next.js frontend and private offsite
database backups remain on Vercel.

## 1. Prepare DNS and the server

Create an `A` record such as `api.example.com` pointing to the VPS IPv4
address. On Ubuntu, install Docker and allow only SSH, HTTP, and HTTPS:

```bash
sudo apt-get update
sudo apt-get install -y ca-certificates chrony curl git ufw
sudo systemctl enable --now chrony
chronyc waitsync 10 0.1
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker "$USER"
sudo ufw allow OpenSSH
sudo ufw allow 80/tcp
sudo ufw allow 443/tcp
sudo ufw allow 443/udp
sudo ufw --force enable
```

Sign out and reconnect after adding the user to the Docker group.

## 2. Configure EquityLens

```bash
git clone https://github.com/Linon419/equitylens.git
cd equitylens
cp deploy/vps/.env.example deploy/vps/.env
chmod 600 deploy/vps/.env
```

Fill every value in `deploy/vps/.env`. Generate a dedicated database password,
use the Vercel Blob token, Google client ID, OpenAI/DeepSeek credentials, and
application secrets. `DATABASE_URL` should use the internal `postgres` hostname,
and `GUEST_SIGNING_SECRET` must match the value configured in Vercel.

Use `REVERSE_PROXY_MODE=caddy` on a clean server where this Compose project owns
ports 80 and 443. Use `REVERSE_PROXY_MODE=external` when 1Panel, Nginx, or
another host proxy already owns HTTPS. The API runs in one of two slots, bound
only to `127.0.0.1`: blue on `API_BLUE_PORT` (default `18001`) and green on
`API_GREEN_PORT` (default `18002`).

## 3. Start the API and worker

In `caddy` mode, Caddy obtains and renews the TLS certificate automatically, so
skip to the deploy command. In `external` mode, connect the host proxy first.
PostgreSQL and Redis have no public ports.

Each deploy writes `deploy/vps/state/upstream.conf`, which sets
`$equitylens_api_upstream` to the active slot and adds an `X-EquityLens-Slot`
response header. Include it in the `server` block of the API domain, and set
`EXTERNAL_RELOAD_CMD` to install the file and reload the proxy. For 1Panel, whose
site config already includes `proxy/*.conf`:

```dotenv
EXTERNAL_RELOAD_CMD=cp /opt/equitylens/deploy/vps/state/upstream.conf /opt/1panel/www/sites/api.example.com/proxy/00-upstream.conf && docker exec OPENRESTY_CONTAINER nginx -t && docker exec OPENRESTY_CONTAINER nginx -s reload
```

Then point the location at the variable. Disable proxy buffering and use long
read/send timeouts for research-chat SSE streams. Do not put `add_header` inside
the location, because Nginx would then drop the slot header:

```nginx
location / {
    proxy_pass $equitylens_api_upstream;
    proxy_http_version 1.1;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_buffering off;
    proxy_cache off;
    proxy_read_timeout 600s;
    proxy_send_timeout 600s;
}
```

Deploy to the inactive slot and switch traffic to it:

```bash
chmod +x deploy/vps/deploy.sh
./deploy/vps/deploy.sh
```

The script reports success only after `https://API_DOMAIN` answers from the new
slot. If that check fails, it switches back to the previous slot.

Useful operations:

```bash
./deploy/vps/deploy.sh --status
./deploy/vps/deploy.sh --rollback
docker compose --env-file deploy/vps/.env -f deploy/vps/docker-compose.yml --profile blue logs -f api-blue worker-blue
docker compose --env-file deploy/vps/.env -f deploy/vps/docker-compose.yml --profile blue restart api-blue worker-blue
```

### Moving from the single `api` / `worker` setup

The first blue/green deploy leaves the old `api` and `worker` containers running
on port 18000, and `--rollback` has no previous slot yet. After the switch is
verified, stop them with `docker stop equitylens-vps-api-1
equitylens-vps-worker-1`. To go back, start them again and point the host proxy
at `http://127.0.0.1:18000`.

## 4. Back up PostgreSQL

Run a verified local dump and upload it to the configured private Vercel Blob
store:

```bash
chmod +x deploy/vps/backup-postgres.sh
sudo deploy/vps/backup-postgres.sh
```

Local dumps are retained for seven days under
`/var/backups/equitylens/postgres`. Private offsite dumps are retained for 30
days under `database-backups/`. Schedule the script daily with root's crontab:

```cron
20 3 * * * /opt/equitylens/deploy/vps/backup-postgres.sh >> /var/log/equitylens-backup.log 2>&1
```

## 5. Connect Vercel

Set these Production and Preview values in the Vercel web project:

```dotenv
BACKEND_URL=https://api.example.com
NEXT_PUBLIC_GOOGLE_CLIENT_ID=replace-with-google-client-id
GUEST_SIGNING_SECRET=replace-with-the-same-vps-value
COOKIE_SECURE=true
```

Redeploy the Vercel frontend. Browser requests remain same-origin through the
Next.js BFF; the BFF calls the VPS over HTTPS.

## 6. Verify

```bash
curl https://api.example.com/api/v1/health/live
curl https://api.example.com/api/v1/health/ready
curl https://equitylens-nu.vercel.app/api/health
```

Open a company page and verify company data, graph refresh, chat streaming, and
Google sign-in. The API and worker containers should remain warm between visits.
