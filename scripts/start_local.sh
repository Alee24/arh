#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

# Store venv, node_modules, and npm cache outside ~/Desktop so macOS iCloud Drive
# never syncs or evicts them into slow "dataless" cloud stubs.
RUNTIME_DIR="${HOME}/.arh-runtime"
VENV_DIR="${RUNTIME_DIR}/venv"
NPM_CACHE_DIR="${RUNTIME_DIR}/npm-cache"
NODE_MODULES_DIR="${RUNTIME_DIR}/node_modules"
mkdir -p "$RUNTIME_DIR" "$NPM_CACHE_DIR" "$NODE_MODULES_DIR"

if [ ! -f ".env" ]; then
  SECRET_KEY=$(python3 -c 'import secrets; print(secrets.token_hex(32))')
  DB_PASS=$(python3 -c 'import secrets; print(secrets.token_hex(24))')
  sed -e "s/CHANGE_ME_GENERATE_A_STRONG_64_CHAR_HEX_SECRET_KEY/$SECRET_KEY/g" \
      -e "s/CHANGE_ME_STRONG_DB_PASSWORD/$DB_PASS/g" .env.example > .env
  echo "[ARH] Generated .env with random secrets."
fi

# 1. Backend Python virtual environment (local SSD, non-iCloud)
echo "[1/4] Checking Python virtual environment at ${VENV_DIR}..."
if [ ! -x "${VENV_DIR}/bin/python" ]; then
  echo "[ARH] Creating local Python virtual environment..."
  python3 -m venv "$VENV_DIR"
fi

if [ ! -x "${VENV_DIR}/bin/uvicorn" ] || [ ! -x "${VENV_DIR}/bin/alembic" ]; then
  echo "[ARH] Installing backend Python dependencies..."
  "${VENV_DIR}/bin/pip" install --upgrade pip
  "${VENV_DIR}/bin/pip" install -r backend/requirements.txt
else
  echo "[ARH] Backend dependencies already installed."
fi

# Use local SQLite when PostgreSQL is not running locally
export DATABASE_URL="${LOCAL_DATABASE_URL:-sqlite:///${ROOT_DIR}/arh_local.db}"
export ARH_DATA_DIR="${ROOT_DIR}/datasets"
export ARH_LOGS_DIR="${ROOT_DIR}/logs"
export ARH_ENV="development"
export ARH_USE_LOCAL_WORKER="true"

echo "[2/4] Running database migrations and initialization..."
"${VENV_DIR}/bin/alembic" -c backend/alembic.ini upgrade head
"${VENV_DIR}/bin/python" scripts/init_db.py

# 2. Frontend dependencies (symlinked outside iCloud Desktop)
echo "[3/4] Checking frontend dependencies..."
if [ -d "frontend/node_modules" ] && [ ! -L "frontend/node_modules" ]; then
  rm -rf "frontend/node_modules"
fi
ln -sfn "$NODE_MODULES_DIR" "frontend/node_modules"

if [ ! -x "frontend/node_modules/.bin/vite" ]; then
  echo "[ARH] Installing frontend npm dependencies..."
  (cd frontend && npm install --cache "$NPM_CACHE_DIR" --no-audit --no-fund --loglevel=info)
else
  echo "[ARH] Frontend dependencies already installed."
fi

cleanup() {
  echo ""
  echo "[ARH] Shutting down backend and frontend..."
  kill "${BACKEND_PID:-}" "${FRONTEND_PID:-}" 2>/dev/null || true
}
trap cleanup EXIT INT TERM

# On macOS, ensure iCloud Desktop hasn't evicted project files into slow "dataless" stubs
if command -v brctl >/dev/null 2>&1; then
  brctl download "$ROOT_DIR" >/dev/null 2>&1 || true
fi

# Cleanly stop any previous local ARH servers on ports 8000 / 8080
for port in 8000 8080; do
  PIDS=$(lsof -tiTCP:${port} -sTCP:LISTEN 2>/dev/null || true)
  if [ -n "$PIDS" ]; then
    echo "[ARH] Stopping previous process on port ${port}..."
    kill $PIDS 2>/dev/null || true
    sleep 1
  fi
done

echo "[4/4] Starting FastAPI backend (http://localhost:8000) and Vite UI (http://localhost:8080)..."
"${VENV_DIR}/bin/uvicorn" backend.app.main:app --host 127.0.0.1 --port 8000 &
BACKEND_PID=$!

# Wait until FastAPI backend is actually accepting connections before launching UI
for i in $(seq 1 30); do
  if curl -fsS http://127.0.0.1:8000/api/health >/dev/null 2>&1; then
    echo "[ARH] Backend health check OK!"
    break
  fi
  sleep 1
done

(cd frontend && ./node_modules/.bin/vite --host 127.0.0.1 --port 8080 --strictPort) &
FRONTEND_PID=$!

echo ""
echo "=========================================================="
echo " Academic Repository Harvester (ARH) is running!"
echo " Web UI:   http://localhost:8080"
echo " API Docs: http://localhost:8000/docs"
echo " Press Ctrl+C to stop both servers."
echo "=========================================================="

wait
