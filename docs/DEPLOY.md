# Deploying the platform (free, always-on, HTTPS)

This guide takes the whole stack live on a **single free VM** using Docker
Compose, with automatic HTTPS via [Caddy](https://caddyserver.com) and a free
domain from [DuckDNS](https://www.duckdns.org). Total cost: **$0**.

Everything runs in containers on one internal network; only Caddy's ports
`80`/`443` are exposed to the internet. Caddy terminates TLS and routes:

| URL | Goes to |
|---|---|
| `https://APP_DOMAIN/` | Next.js frontend |
| `https://APP_DOMAIN/api/*` | FastAPI (REST + WebSocket) |
| `https://APP_DOMAIN/MINIO_BUCKET/*` | Private MinIO objects via signed URLs |
| `https://APP_DOMAIN/grafana/*` | Grafana (its own login) |

Files added for deployment: `docker/docker-compose.prod.yml`,
`docker/caddy/Caddyfile`, `docker/prometheus/prometheus.prod.yml`,
`frontend/Dockerfile`, and `.env.prod.example`.

---

## 1. Get a free always-on VM

[Oracle Cloud **Always Free**](https://www.oracle.com/cloud/free/) gives an Arm
Ampere VM with up to 4 cores / 24 GB RAM at no cost — more than enough for this
stack. (Any VM with ~4 GB RAM and a public IP works: Hetzner, a spare box, etc.)

1. Create an **Ubuntu 22.04/24.04** Arm (or x86) instance with a public IPv4.
2. In the instance's **VCN security list / NSG**, allow inbound **TCP 80 and
   443** from `0.0.0.0/0` (and keep 22 for SSH).
3. On the VM itself, open the same ports in the host firewall:
   ```bash
   sudo iptables -I INPUT -p tcp --dport 80 -j ACCEPT
   sudo iptables -I INPUT -p tcp --dport 443 -j ACCEPT
   sudo netfilter-persistent save   # persist across reboots (Ubuntu)
   ```

## 2. Install Docker

```bash
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker "$USER" && newgrp docker   # run docker without sudo
```

## 3. Point a free domain at the VM

1. Sign in at [duckdns.org](https://www.duckdns.org), create a subdomain (e.g.
   `my-workflow-app`), and set its IP to your VM's **public IPv4**. You now own
   `my-workflow-app.duckdns.org`.
2. Verify it resolves: `dig +short my-workflow-app.duckdns.org` → your IP.

## 4. Clone and configure

```bash
git clone <your-repo-url> real-time && cd real-time
cp .env.prod.example .env.prod
```

Edit `.env.prod` and set at least:

- `APP_DOMAIN` → `my-workflow-app.duckdns.org`
- `CADDY_EMAIL` → your email (Let's Encrypt notices)
- `JWT_SECRET_KEY` → `openssl rand -hex 32`
- `POSTGRES_PASSWORD`, `RABBITMQ_PASSWORD`, `MINIO_ROOT_PASSWORD`,
  `GRAFANA_ADMIN_PASSWORD` → strong values

> `.env.prod` is git-ignored. Never commit it.

## 5. Launch

```bash
docker compose -f docker/docker-compose.prod.yml --env-file .env.prod up -d --build
```

The `api` service runs `alembic upgrade head` automatically before serving, so
the schema is created/updated on every deploy. First boot takes a few minutes
(image builds + Caddy fetching certificates).

Check status and logs:

```bash
docker compose -f docker/docker-compose.prod.yml --env-file .env.prod ps
docker compose -f docker/docker-compose.prod.yml --env-file .env.prod logs -f caddy api
```

Then open `https://my-workflow-app.duckdns.org` — you should get a valid
certificate (green padlock).

## 6. Create a demo account

So reviewers can log in immediately (register defaults new users to `editor`):

```bash
curl -X POST https://my-workflow-app.duckdns.org/api/auth/register \
  -H 'Content-Type: application/json' \
  -d '{"email":"demo@demo.dev","password":"demo1234"}'
```

Put these credentials on your resume / login screen.

## 7. View the Grafana dashboard

- `https://my-workflow-app.duckdns.org/grafana/` — log in with
  `GRAFANA_ADMIN_USER` / `GRAFANA_ADMIN_PASSWORD`.
- The **"Workflow Platform — Operational"** dashboard is auto-provisioned
  (request latency, run status, node latency by type, queue depth).

---

## Updating after code changes

```bash
git pull
docker compose -f docker/docker-compose.prod.yml --env-file .env.prod up -d --build
```

Because `NEXT_PUBLIC_API_URL` is baked into the frontend at build time,
`--build` is required after changing `APP_DOMAIN`.

## File Upload / OCR

File uploads work through short-lived signed URLs at
`https://APP_DOMAIN/MINIO_BUCKET/...`. Caddy forwards only that bucket path to
MinIO. The MinIO API and administration console are not otherwise exposed, and
objects cannot be fetched without a valid signature. No second domain or paid
object-storage service is required.

## Troubleshooting

- **No certificate / site won't load:** confirm ports 80/443 are open in *both*
  the cloud security list and the host firewall, and that `APP_DOMAIN` resolves
  to this VM. Watch `docker compose ... logs -f caddy`.
- **Prometheus targets DOWN:** `https://APP_DOMAIN/grafana/` → Explore, or check
  `docker compose ... logs prometheus`. The API target is `api:8000`; workers
  are discovered by DNS on `:9808`.
- **Low on RAM:** lower `WORKER_REPLICAS` to `1` in `.env.prod` and redeploy.
