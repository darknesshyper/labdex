#!/usr/bin/env bash
# Packs labdex.tar.gz for installs without Docker: the backend, the built UI and the setup
# script in install/lxc. The release workflow attaches it to every release.
# Needs Node.js and uv. Run: install/bundle.sh
set -euo pipefail
cd "$(dirname "$0")/.."

(cd frontend && npm ci && npm run build)
(cd backend && uv export --quiet --frozen --no-dev --no-emit-project --output-file requirements.txt)
tar -czf labdex.tar.gz --owner=0 --group=0 --mode=go=rX --exclude=__pycache__ \
  --transform='s,^,labdex/,' \
  backend/app backend/migrations backend/alembic.ini backend/pyproject.toml \
  backend/requirements.txt frontend/build demo install/lxc config.example.yaml LICENSE
