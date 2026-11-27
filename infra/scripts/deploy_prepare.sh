#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT_DIR"

PYTHON_BIN="${PYTHON_BIN:-$ROOT_DIR/.venv/bin/python}"
ALEMBIC_BIN="${ALEMBIC_BIN:-$ROOT_DIR/.venv/bin/alembic}"

if [[ ! -x "$PYTHON_BIN" ]]; then
  echo "Python runtime not found at $PYTHON_BIN" >&2
  exit 1
fi

echo "[1/4] Applying Alembic database migrations..."
"$ALEMBIC_BIN" -c backend/alembic.ini upgrade head

echo "[2/4] Syncing official source allowlist into source_registry..."
PYTHONPATH=backend:. "$PYTHON_BIN" - <<'PY'
from app.config import get_settings
from app.db.session import get_session_factory
from ingestion.corpus_runner import sync_allowlist_registry

settings = get_settings()
factory = get_session_factory(settings.DATABASE_URL)
with factory() as session:
    rows = sync_allowlist_registry(session)
    session.commit()
    print(f"Synced {len(rows)} allowlisted official sources.")
PY

echo "[3/4] Running frontend typecheck and production build..."
(cd frontend && npm run typecheck && npm run build)

echo "[4/4] Deployment preparation complete."
