# Server Deployment Guide (`repo.kkdes.co.ke`)

ARH includes an automated, idempotent production installer and updater script at [scripts/deploy_server.sh](file:///Users/alex/Desktop/ARH/scripts/deploy_server.sh) configured for:

- **Domain**: `repo.kkdes.co.ke`
- **Git Repository**: `https://github.com/alee24/arh.git`
- **Web Server**: Apache2 reverse proxy with long timeouts (`600s`) for academic PDFs and dataset ZIP exports
- **SSL/TLS**: Automated Let's Encrypt issuance, HTTPS redirect, HSTS, and `certbot.timer` auto-renewal

## Prerequisites

1. A Linux server (Ubuntu/Debian or RHEL/Rocky/AlmaLinux) with `sudo`/root SSH access.
2. DNS `A` record for `repo.kkdes.co.ke` pointing to the server's public IP address.
3. Firewall ports `80` (HTTP/ACME) and `443` (HTTPS) open (e.g., `sudo ufw allow "Apache Full"`).

## 1. First-Time Installation (Docker Mode — Recommended)

SSH into your server and run:

```bash
curl -fsSL https://raw.githubusercontent.com/alee24/arh/main/scripts/deploy_server.sh -o deploy_server.sh
sudo bash deploy_server.sh --domain repo.kkdes.co.ke --email admin@kkdes.co.ke
```

Or if `alee24/arh.git` is a private GitHub repository, clone with your SSH key or token first:

```bash
git clone git@github.com:alee24/arh.git /opt/arh
sudo bash /opt/arh/scripts/deploy_server.sh --repo git@github.com:alee24/arh.git --domain repo.kkdes.co.ke --email admin@kkdes.co.ke
```

## 2. Native Mode (Without Docker)

If you prefer running PostgreSQL, Redis, Uvicorn, Celery, and the built React `dist/` bundle directly on the host via `systemd` + Apache:

```bash
sudo bash /opt/arh/scripts/deploy_server.sh --mode native --domain repo.kkdes.co.ke --email admin@kkdes.co.ke
```

## 3. Pulling Updates & Redeploying

Whenever you push new commits to `alee24/arh.git`, simply re-run the same script on the server — it pulls the latest code, preserves your `.env` secrets and `datasets/`, applies database migrations, rebuilds containers/assets, and reloads Apache:

```bash
sudo /opt/arh/scripts/deploy_server.sh
```

## 4. Verification Commands

```bash
# Check HTTPS health endpoint
curl -fsS https://repo.kkdes.co.ke/api/health

# Check Docker stack status (docker mode)
cd /opt/arh && docker compose ps

# Check systemd services (native mode)
sudo systemctl status arh-backend arh-worker arh-beat apache2

# Check Apache & SSL renewal dry run
sudo apache2ctl -S
sudo certbot renew --dry-run
```
