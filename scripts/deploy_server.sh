#!/usr/bin/env bash
# ==============================================================================
# Academic Repository Harvester (ARH) — Production Server Installer & Updater
# Target Domain: repo.kkdes.co.ke
# Git Repository: https://github.com/alee24/arh.git
#
# What this script does (idempotent — safe for both fresh installs & updates):
#   1. Installs system prerequisites (Git, Apache2, Certbot, Docker or Native stack)
#   2. Clones or pulls the latest code from Git (alee24/arh.git)
#   3. Creates/preserves .env with strong random production secrets
#   4. Installs/updates the app (Docker Compose [default] or Native systemd mode)
#   5. Generates & enables the Apache2 VirtualHost config for repo.kkdes.co.ke
#   6. Issues/renews Let's Encrypt HTTPS/SSL certificates via Certbot (with auto-renew)
#   7. Runs health checks and reports status
#
# Usage:
#   sudo bash deploy_server.sh [options]
#
# Options:
#   --domain DOMAIN         Domain name (default: repo.kkdes.co.ke)
#   --email EMAIL           Email for Let's Encrypt SSL notifications (default: admin@kkdes.co.ke)
#   --repo URL              Git repository URL (default: https://github.com/alee24/arh.git)
#   --branch BRANCH         Git branch to deploy (default: main)
#   --dir PATH              Installation directory (default: /opt/arh)
#   --mode docker|native    Deployment runtime (default: docker)
#   --skip-ssl              Configure HTTP Apache vhost only (skip Certbot)
#   --self-signed           Create self-signed HTTPS cert if DNS is not pointed yet
# ==============================================================================
set -euo pipefail

DOMAIN="${ARH_DOMAIN:-repo.kkdes.co.ke}"
SSL_EMAIL="${ARH_SSL_EMAIL:-admin@kkdes.co.ke}"
GIT_REPO="${ARH_GIT_REPO:-https://github.com/Alee24/arh.git}"
GIT_BRANCH="${ARH_GIT_BRANCH:-main}"
INSTALL_DIR="${ARH_INSTALL_DIR:-/opt/arh}"
DEPLOY_MODE="${ARH_DEPLOY_MODE:-docker}"
SKIP_SSL="false"
SELF_SIGNED="false"
API_PORT="${ARH_API_PORT:-8900}"
WEB_PORT="${ARH_WEB_PORT:-8901}"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --domain) DOMAIN="$2"; shift 2 ;;
    --email) SSL_EMAIL="$2"; shift 2 ;;
    --repo) GIT_REPO="$2"; shift 2 ;;
    --branch) GIT_BRANCH="$2"; shift 2 ;;
    --dir) INSTALL_DIR="$2"; shift 2 ;;
    --mode) DEPLOY_MODE="$2"; shift 2 ;;
    --api-port) API_PORT="$2"; shift 2 ;;
    --web-port) WEB_PORT="$2"; shift 2 ;;
    --skip-ssl) SKIP_SSL="true"; shift ;;
    --self-signed) SELF_SIGNED="true"; shift ;;
    -h|--help)
      sed -n '2,28p' "$0"
      exit 0
      ;;
    *)
      echo "Unknown option: $1" >&2
      exit 1
      ;;
  esac
done

if [[ "${EUID}" -ne 0 ]]; then
  echo "Error: Please run this script with sudo or as root." >&2
  exit 1
fi

if [[ "${DEPLOY_MODE}" != "docker" && "${DEPLOY_MODE}" != "native" ]]; then
  echo "Error: --mode must be 'docker' or 'native' (got '${DEPLOY_MODE}')." >&2
  exit 1
fi

log() {
  echo ""
  echo "==> [ARH Deploy] $*"
}

detect_distro() {
  if command -v apt-get >/dev/null 2>&1; then
    PKG_MGR="apt"
    APACHE_SVC="apache2"
    APACHE_SITES_AVAIL="/etc/apache2/sites-available"
    APACHE_LOG_DIR_VAR='${APACHE_LOG_DIR}'
  elif command -v dnf >/dev/null 2>&1 || command -v yum >/dev/null 2>&1; then
    PKG_MGR="dnf"
    APACHE_SVC="httpd"
    APACHE_SITES_AVAIL="/etc/httpd/conf.d"
    APACHE_LOG_DIR_VAR="/var/log/httpd"
  else
    echo "Unsupported Linux distribution (requires apt-get or dnf/yum)." >&2
    exit 1
  fi
}

install_base_packages() {
  log "Installing base system packages (Git, curl, openssl, Apache, Certbot)..."
  if [[ "$PKG_MGR" == "apt" ]]; then
    export DEBIAN_FRONTEND=noninteractive
    apt-get update -y || true
    apt-get install -y ca-certificates curl git gnupg lsb-release openssl apache2 certbot python3-certbot-apache
    a2enmod proxy proxy_http proxy_wstunnel headers rewrite ssl deflate expires
    systemctl enable --now apache2
  else
    dnf install -y ca-certificates curl git openssl httpd mod_ssl certbot python3-certbot-apache
    systemctl enable --now httpd
    if command -v setsebool >/dev/null 2>&1; then
      setsebool -P httpd_can_network_connect 1 || true
    fi
  fi
}

install_docker_if_missing() {
  if command -v docker >/dev/null 2>&1 && docker compose version >/dev/null 2>&1; then
    log "Docker & Docker Compose plugin already installed."
    systemctl enable --now docker || true
    return
  fi
  log "Installing Docker Engine & Docker Compose plugin..."
  if [[ "$PKG_MGR" == "apt" ]]; then
    install -m 0755 -d /etc/apt/keyrings
    if [[ ! -f /etc/apt/keyrings/docker.asc ]]; then
      curl -fsSL "https://download.docker.com/linux/$(. /etc/os-release && echo "$ID")/gpg" -o /etc/apt/keyrings/docker.asc
      chmod a+r /etc/apt/keyrings/docker.asc
    fi
    . /etc/os-release
    echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/${ID} ${VERSION_CODENAME} stable" \
      > /etc/apt/sources.list.d/docker.list
    apt-get update -y
    apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
  else
    dnf install -y dnf-plugins-core
    dnf config-manager --add-repo https://download.docker.com/linux/centos/docker-ce.repo || true
    dnf install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
  fi
  systemctl enable --now docker
}

sync_git_repository() {
  log "Syncing repository ${GIT_REPO} (branch: ${GIT_BRANCH}) into ${INSTALL_DIR}..."
  if [[ -d "${INSTALL_DIR}/.git" ]]; then
    cd "${INSTALL_DIR}"
    git remote set-url origin "${GIT_REPO}"
    git fetch --prune origin
    if git show-ref --verify --quiet "refs/remotes/origin/${GIT_BRANCH}"; then
      git checkout -B "${GIT_BRANCH}" "origin/${GIT_BRANCH}"
      git reset --hard "origin/${GIT_BRANCH}"
    else
      # Fallback to default remote HEAD if branch name differs (e.g. master vs main)
      DEFAULT_BRANCH="$(git remote show origin | awk '/HEAD branch/ {print $NF}')"
      echo "Branch '${GIT_BRANCH}' not found on origin; deploying default branch '${DEFAULT_BRANCH}'."
      git checkout -B "${DEFAULT_BRANCH}" "origin/${DEFAULT_BRANCH}"
      git reset --hard "origin/${DEFAULT_BRANCH}"
    fi
  else
    mkdir -p "$(dirname "${INSTALL_DIR}")"
    if ! git clone --branch "${GIT_BRANCH}" "${GIT_REPO}" "${INSTALL_DIR}" 2>/dev/null; then
      git clone "${GIT_REPO}" "${INSTALL_DIR}"
    fi
    cd "${INSTALL_DIR}"
  fi
  mkdir -p "${INSTALL_DIR}/datasets" "${INSTALL_DIR}/logs"
  chmod +x "${INSTALL_DIR}/scripts/"*.sh || true
  echo "Deployed commit: $(git rev-parse --short HEAD) — $(git log -1 --pretty=%s)"
}

configure_env_file() {
  cd "${INSTALL_DIR}"
  if [[ ! -f ".env" ]]; then
    log "Generating production .env with strong random secrets..."
    local secret_key db_pass
    secret_key="$(openssl rand -hex 32)"
    db_pass="$(openssl rand -hex 24)"
    cp .env.example .env
    sed -i "s|CHANGE_ME_GENERATE_A_STRONG_64_CHAR_HEX_SECRET_KEY|${secret_key}|g" .env
    sed -i "s|CHANGE_ME_STRONG_DB_PASSWORD|${db_pass}|g" .env
    sed -i "s|^ARH_ALLOWED_ORIGINS=.*|ARH_ALLOWED_ORIGINS=https://${DOMAIN},http://${DOMAIN}|g" .env
    {
      echo ""
      echo "# Server reverse-proxy bindings (keep internal behind Apache HTTPS)"
      echo "ARH_BIND_HOST=127.0.0.1"
      echo "ARH_API_PORT=${API_PORT}"
      echo "ARH_WEB_PORT=${WEB_PORT}"
    } >> .env
    chmod 600 .env
  else
    log "Preserving existing .env and ensuring domain CORS & loopback bindings..."
    if grep -q '^ARH_ALLOWED_ORIGINS=' .env; then
      if ! grep -q "https://${DOMAIN}" .env; then
        sed -i "s|^ARH_ALLOWED_ORIGINS=\(.*\)|ARH_ALLOWED_ORIGINS=\1,https://${DOMAIN}|g" .env
      fi
    else
      echo "ARH_ALLOWED_ORIGINS=https://${DOMAIN},http://${DOMAIN}" >> .env
    fi
    grep -q '^ARH_BIND_HOST=' .env && sed -i "s|^ARH_BIND_HOST=.*|ARH_BIND_HOST=127.0.0.1|g" .env || echo "ARH_BIND_HOST=127.0.0.1" >> .env
    grep -q '^ARH_API_PORT=' .env && sed -i "s|^ARH_API_PORT=.*|ARH_API_PORT=${API_PORT}|g" .env || echo "ARH_API_PORT=${API_PORT}" >> .env
    grep -q '^ARH_WEB_PORT=' .env && sed -i "s|^ARH_WEB_PORT=.*|ARH_WEB_PORT=${WEB_PORT}|g" .env || echo "ARH_WEB_PORT=${WEB_PORT}" >> .env
    chmod 600 .env
  fi
}

read_env_var() {
  local key="$1"
  local file="${2:-${INSTALL_DIR}/.env}"
  awk -F= -v k="$key" '$1 == k {sub(/^[^=]*=/, ""); gsub(/^["'\'']|["'\'']$/, ""); print; exit}' "$file" 2>/dev/null || true
}

deploy_docker_mode() {
  install_docker_if_missing
  cd "${INSTALL_DIR}"

  # Read ports from .env safely (without bash-sourcing unquoted values with spaces)
  local env_api env_web
  env_api="$(read_env_var ARH_API_PORT)"
  env_web="$(read_env_var ARH_WEB_PORT)"
  API_PORT="${env_api:-${API_PORT}}"
  WEB_PORT="${env_web:-${WEB_PORT}}"

  log "Building ARH Docker images cleanly (backend, then frontend)..."
  DOCKER_BUILDKIT=1 docker compose build backend
  DOCKER_BUILDKIT=1 docker compose build frontend

  log "Starting ARH Docker Compose stack on 127.0.0.1:${API_PORT} (API) & 127.0.0.1:${WEB_PORT} (Web)..."
  docker compose up -d --no-build --remove-orphans

  log "Waiting for backend API health check on http://127.0.0.1:${API_PORT}/api/health ..."
  local ok="false"
  for _ in $(seq 1 45); do
    if curl -fsS "http://127.0.0.1:${API_PORT}/api/health" >/dev/null 2>&1; then
      ok="true"
      break
    fi
    sleep 2
  done
  if [[ "$ok" != "true" ]]; then
    echo "Warning: Backend health check did not pass within 90s. Inspect logs with: docker compose logs -f backend" >&2
  else
    echo "Backend is healthy!"
  fi
}

deploy_native_mode() {
  log "Installing native runtime packages (Python 3, PostgreSQL, Redis, Node.js, Tesseract)..."
  if [[ "$PKG_MGR" == "apt" ]]; then
    apt-get install -y python3 python3-venv python3-dev build-essential libpq-dev libxml2-dev libxslt1-dev \
      postgresql postgresql-contrib redis-server tesseract-ocr tesseract-ocr-eng
    if ! command -v node >/dev/null 2>&1 || [[ "$(node -v | tr -d 'v' | cut -d. -f1)" -lt 20 ]]; then
      curl -fsSL https://deb.nodesource.com/setup_22.x | bash -
      apt-get install -y nodejs
    fi
    systemctl enable --now postgresql redis-server
  else
    dnf install -y python3 python3-devel gcc libpq-devel libxml2-devel libxslt-devel \
      postgresql-server redis tesseract nodejs npm
    systemctl enable --now postgresql redis
  fi

  id -u arh >/dev/null 2>&1 || useradd --system --home-dir "${INSTALL_DIR}" --shell /usr/sbin/nologin arh
  chown -R arh:arh "${INSTALL_DIR}"

  # Read DB credentials from .env safely without bash-sourcing values with spaces
  local db_user db_name db_pass
  db_user="$(read_env_var POSTGRES_USER)"
  db_user="${db_user:-arh_user}"
  db_name="$(read_env_var POSTGRES_DB)"
  db_name="${db_name:-arh}"
  db_pass="$(read_env_var POSTGRES_PASSWORD)"
  sed -i "s|@postgres:5432/|@127.0.0.1:5432/|g" "${INSTALL_DIR}/.env"
  sed -i "s|redis://redis:6379|redis://127.0.0.1:6379|g" "${INSTALL_DIR}/.env"
  sed -i "s|^ARH_DATA_DIR=.*|ARH_DATA_DIR=${INSTALL_DIR}/datasets|g" "${INSTALL_DIR}/.env"
  sed -i "s|^ARH_LOGS_DIR=.*|ARH_LOGS_DIR=${INSTALL_DIR}/logs|g" "${INSTALL_DIR}/.env"

  su - postgres -c "psql -tc \"SELECT 1 FROM pg_roles WHERE rolname='${db_user}'\" | grep -q 1 || psql -c \"CREATE USER ${db_user} WITH PASSWORD '${db_pass}';\""
  su - postgres -c "psql -tc \"SELECT 1 FROM pg_database WHERE datname='${db_name}'\" | grep -q 1 || psql -c \"CREATE DATABASE ${db_name} OWNER ${db_user};\""

  log "Installing Python backend virtual environment & running migrations..."
  if [[ ! -x "${INSTALL_DIR}/.venv/bin/python" ]]; then
    python3 -m venv "${INSTALL_DIR}/.venv"
  fi
  "${INSTALL_DIR}/.venv/bin/pip" install --upgrade pip
  "${INSTALL_DIR}/.venv/bin/pip" install -r "${INSTALL_DIR}/backend/requirements.txt"

  cd "${INSTALL_DIR}"
  local db_url
  db_url="$(read_env_var DATABASE_URL)"
  DATABASE_URL="${db_url}" "${INSTALL_DIR}/.venv/bin/alembic" -c backend/alembic.ini upgrade head
  DATABASE_URL="${db_url}" "${INSTALL_DIR}/.venv/bin/python" scripts/init_db.py

  log "Building production React frontend bundle..."
  (cd "${INSTALL_DIR}/frontend" && npm install --no-audit --no-fund && npm run build)
  chown -R arh:arh "${INSTALL_DIR}"

  log "Configuring systemd services (arh-backend, arh-worker, arh-beat)..."
  cat > /etc/systemd/system/arh-backend.service <<EOF
[Unit]
Description=Academic Repository Harvester (FastAPI Backend)
After=network.target postgresql.service redis-server.service

[Service]
Type=simple
User=arh
Group=arh
WorkingDirectory=${INSTALL_DIR}
EnvironmentFile=${INSTALL_DIR}/.env
Environment=PYTHONPATH=${INSTALL_DIR}
ExecStart=${INSTALL_DIR}/.venv/bin/uvicorn backend.app.main:app --host 127.0.0.1 --port ${API_PORT} --workers 2
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF

  cat > /etc/systemd/system/arh-worker.service <<EOF
[Unit]
Description=Academic Repository Harvester (Celery Worker)
After=network.target postgresql.service redis-server.service arh-backend.service

[Service]
Type=simple
User=arh
Group=arh
WorkingDirectory=${INSTALL_DIR}
EnvironmentFile=${INSTALL_DIR}/.env
Environment=PYTHONPATH=${INSTALL_DIR}
ExecStart=${INSTALL_DIR}/.venv/bin/celery -A workers.celery_app:celery_app worker --loglevel=info --concurrency=4
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF

  cat > /etc/systemd/system/arh-beat.service <<EOF
[Unit]
Description=Academic Repository Harvester (Celery Beat Scheduler)
After=network.target redis-server.service arh-worker.service

[Service]
Type=simple
User=arh
Group=arh
WorkingDirectory=${INSTALL_DIR}
EnvironmentFile=${INSTALL_DIR}/.env
Environment=PYTHONPATH=${INSTALL_DIR}
ExecStart=${INSTALL_DIR}/.venv/bin/celery -A workers.celery_app:celery_app beat --loglevel=info
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF

  systemctl daemon-reload
  systemctl enable --now arh-backend arh-worker arh-beat
  systemctl restart arh-backend arh-worker arh-beat
}

configure_apache_http_vhost() {
  log "Creating Apache VirtualHost configuration for ${DOMAIN}..."
  mkdir -p /var/www/html/.well-known/acme-challenge
  local conf_file="${APACHE_SITES_AVAIL}/${DOMAIN}.conf"

  if [[ "${DEPLOY_MODE}" == "docker" ]]; then
    cat > "${conf_file}" <<EOF
<VirtualHost *:80>
    ServerName ${DOMAIN}
    ServerAdmin ${SSL_EMAIL}

    Alias /.well-known/acme-challenge/ /var/www/html/.well-known/acme-challenge/
    <Directory "/var/www/html/.well-known/acme-challenge/">
        Options None
        AllowOverride None
        Require all granted
    </Directory>

    ProxyPreserveHost On
    ProxyRequests Off
    ProxyTimeout 600

    ProxyPass /.well-known/acme-challenge/ !
    ProxyPass /api/ http://127.0.0.1:${API_PORT}/api/ retry=0 timeout=600
    ProxyPassReverse /api/ http://127.0.0.1:${API_PORT}/api/
    ProxyPass /docs http://127.0.0.1:${API_PORT}/docs
    ProxyPassReverse /docs http://127.0.0.1:${API_PORT}/docs
    ProxyPass /openapi.json http://127.0.0.1:${API_PORT}/openapi.json
    ProxyPassReverse /openapi.json http://127.0.0.1:${API_PORT}/openapi.json
    ProxyPass / http://127.0.0.1:${WEB_PORT}/ retry=0 timeout=600
    ProxyPassReverse / http://127.0.0.1:${WEB_PORT}/

    Header always set X-Content-Type-Options "nosniff"
    Header always set X-Frame-Options "SAMEORIGIN"
    Header always set Referrer-Policy "strict-origin-when-cross-origin"

    ErrorLog ${APACHE_LOG_DIR_VAR}/${DOMAIN}-error.log
    CustomLog ${APACHE_LOG_DIR_VAR}/${DOMAIN}-access.log combined
</VirtualHost>
EOF
  else
    cat > "${conf_file}" <<EOF
<VirtualHost *:80>
    ServerName ${DOMAIN}
    ServerAdmin ${SSL_EMAIL}
    DocumentRoot ${INSTALL_DIR}/frontend/dist

    Alias /.well-known/acme-challenge/ /var/www/html/.well-known/acme-challenge/
    <Directory "/var/www/html/.well-known/acme-challenge/">
        Options None
        AllowOverride None
        Require all granted
    </Directory>

    <Directory "${INSTALL_DIR}/frontend/dist">
        Options -Indexes +FollowSymLinks
        AllowOverride None
        Require all granted
        RewriteEngine On
        RewriteCond %{REQUEST_URI} !^/api/
        RewriteCond %{REQUEST_URI} !^/docs
        RewriteCond %{REQUEST_URI} !^/openapi\.json
        RewriteCond %{REQUEST_URI} !^/\.well-known/
        RewriteCond %{REQUEST_FILENAME} !-f
        RewriteCond %{REQUEST_FILENAME} !-d
        RewriteRule ^ /index.html [L]
    </Directory>

    ProxyPreserveHost On
    ProxyRequests Off
    ProxyTimeout 600

    ProxyPass /.well-known/acme-challenge/ !
    ProxyPass /api/ http://127.0.0.1:${API_PORT}/api/ retry=0 timeout=600
    ProxyPassReverse /api/ http://127.0.0.1:${API_PORT}/api/
    ProxyPass /docs http://127.0.0.1:${API_PORT}/docs
    ProxyPassReverse /docs http://127.0.0.1:${API_PORT}/docs
    ProxyPass /openapi.json http://127.0.0.1:${API_PORT}/openapi.json
    ProxyPassReverse /openapi.json http://127.0.0.1:${API_PORT}/openapi.json

    Header always set X-Content-Type-Options "nosniff"
    Header always set X-Frame-Options "SAMEORIGIN"
    Header always set Referrer-Policy "strict-origin-when-cross-origin"

    ErrorLog ${APACHE_LOG_DIR_VAR}/${DOMAIN}-error.log
    CustomLog ${APACHE_LOG_DIR_VAR}/${DOMAIN}-access.log combined
</VirtualHost>
EOF
  fi

  if [[ "$PKG_MGR" == "apt" ]]; then
    a2ensite "${DOMAIN}.conf"
    apache2ctl configtest
    systemctl reload apache2
  else
    httpd -t
    systemctl reload httpd
  fi
}

configure_ssl() {
  if [[ "${SKIP_SSL}" == "true" ]]; then
    log "Skipping SSL configuration (--skip-ssl specified)."
    return
  fi

  if [[ "${SELF_SIGNED}" == "true" ]]; then
    log "Generating self-signed SSL certificate for ${DOMAIN}..."
    mkdir -p /etc/ssl/arh
    openssl req -x509 -nodes -days 365 -newkey rsa:2048 \
      -keyout "/etc/ssl/arh/${DOMAIN}.key" \
      -out "/etc/ssl/arh/${DOMAIN}.crt" \
      -subj "/CN=${DOMAIN}"
    write_ssl_vhost "/etc/ssl/arh/${DOMAIN}.crt" "/etc/ssl/arh/${DOMAIN}.key"
    return
  fi

  log "Issuing / renewing Let's Encrypt SSL certificate for ${DOMAIN} via Certbot..."
  if certbot --apache \
      --non-interactive \
      --agree-tos \
      --email "${SSL_EMAIL}" \
      --redirect \
      --hsts \
      -d "${DOMAIN}"; then
    log "Let's Encrypt SSL certificate active for https://${DOMAIN}!"
    # Ensure X-Forwarded-Proto header is set on SSL vhost created by Certbot
    local ssl_conf="${APACHE_SITES_AVAIL}/${DOMAIN}-le-ssl.conf"
    if [[ -f "${ssl_conf}" ]] && ! grep -q "X-Forwarded-Proto" "${ssl_conf}"; then
      sed -i '/ProxyPreserveHost On/a\    RequestHeader set X-Forwarded-Proto "https"' "${ssl_conf}"
    fi
    if [[ "$PKG_MGR" == "apt" ]]; then
      apache2ctl configtest && systemctl reload apache2
    else
      httpd -t && systemctl reload httpd
    fi
    systemctl enable --now certbot.timer 2>/dev/null || true
  else
    echo ""
    echo "WARNING: Certbot could not obtain a Let's Encrypt certificate for ${DOMAIN}." >&2
    echo "Make sure DNS A/AAAA record for ${DOMAIN} points to this server and ports 80/443 are open." >&2
    echo "You can re-run just SSL later with:" >&2
    echo "  sudo certbot --apache -d ${DOMAIN} --email ${SSL_EMAIL} --redirect" >&2
  fi
}

write_ssl_vhost() {
  local cert_file="$1"
  local key_file="$2"
  local ssl_conf="${APACHE_SITES_AVAIL}/${DOMAIN}-ssl.conf"

  cat > "${ssl_conf}" <<EOF
<VirtualHost *:443>
    ServerName ${DOMAIN}
    ServerAdmin ${SSL_EMAIL}

    SSLEngine on
    SSLCertificateFile ${cert_file}
    SSLCertificateKeyFile ${key_file}
    SSLProtocol all -SSLv3 -TLSv1 -TLSv1.1

    ProxyPreserveHost On
    ProxyRequests Off
    ProxyTimeout 600
    RequestHeader set X-Forwarded-Proto "https"

    ProxyPass /api/ http://127.0.0.1:${API_PORT}/api/ retry=0 timeout=600
    ProxyPassReverse /api/ http://127.0.0.1:${API_PORT}/api/
    ProxyPass /docs http://127.0.0.1:${API_PORT}/docs
    ProxyPassReverse /docs http://127.0.0.1:${API_PORT}/docs
    ProxyPass /openapi.json http://127.0.0.1:${API_PORT}/openapi.json
    ProxyPassReverse /openapi.json http://127.0.0.1:${API_PORT}/openapi.json
    ProxyPass / http://127.0.0.1:${WEB_PORT}/ retry=0 timeout=600
    ProxyPassReverse / http://127.0.0.1:${WEB_PORT}/

    Header always set Strict-Transport-Security "max-age=31536000; includeSubDomains"
    Header always set X-Content-Type-Options "nosniff"
    Header always set X-Frame-Options "SAMEORIGIN"
    Header always set Referrer-Policy "strict-origin-when-cross-origin"

    ErrorLog ${APACHE_LOG_DIR_VAR}/${DOMAIN}-ssl-error.log
    CustomLog ${APACHE_LOG_DIR_VAR}/${DOMAIN}-ssl-access.log combined
</VirtualHost>
EOF

  if [[ "$PKG_MGR" == "apt" ]]; then
    a2ensite "${DOMAIN}-ssl.conf"
    apache2ctl configtest && systemctl reload apache2
  else
    httpd -t && systemctl reload httpd
  fi
}

main() {
  detect_distro
  install_base_packages
  sync_git_repository
  configure_env_file

  if [[ "${DEPLOY_MODE}" == "docker" ]]; then
    deploy_docker_mode
  else
    deploy_native_mode
  fi

  configure_apache_http_vhost
  configure_ssl

  echo ""
  echo "=================================================================="
  echo " Academic Repository Harvester (ARH) deployed on ${DOMAIN}"
  echo "=================================================================="
  echo " Install dir : ${INSTALL_DIR}"
  echo " Mode        : ${DEPLOY_MODE}"
  echo " Git repo    : ${GIT_REPO} (${GIT_BRANCH})"
  echo " Web URL     : https://${DOMAIN}"
  echo " API Health  : https://${DOMAIN}/api/health"
  echo " API Docs    : https://${DOMAIN}/docs"
  echo ""
  echo " To pull future updates and redeploy, simply re-run:"
  echo "   sudo ${INSTALL_DIR}/scripts/deploy_server.sh --mode ${DEPLOY_MODE}"
  echo "=================================================================="
}

main "$@"
