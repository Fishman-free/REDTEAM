#!/usr/bin/env bash
# One-command RTM Arena stack: Besu + contracts + API + web BFF + demo model.
set -euo pipefail
cd "$(dirname "$0")"

log() { printf '%s\n' "$*"; }
die() { printf 'error: %s\n' "$*" >&2; exit 1; }

command -v docker >/dev/null 2>&1 || die "docker is required"
docker info >/dev/null 2>&1 || die "Docker daemon is not running; start Docker Desktop/engine first"

if docker compose version >/dev/null 2>&1; then
  COMPOSE=(docker compose)
elif command -v docker-compose >/dev/null 2>&1; then
  COMPOSE=(docker-compose)
else
  die "docker compose (v2) or docker-compose is required"
fi

gen_hex() {
  local bytes="$1"
  if command -v openssl >/dev/null 2>&1; then
    openssl rand -hex "$bytes"
  else
    head -c "$bytes" /dev/urandom | od -An -tx1 | tr -d ' \n'
  fi
}

if [ ! -f .env.stack ]; then
  umask 077
  log "Generating deploy/.env.stack (secrets are not printed)"
  cat > .env.stack <<EOF
PLATFORM_MASTER_KEY=$(gen_hex 32)
PLATFORM_API_TOKEN=$(gen_hex 24)
PLATFORM_ADMIN_KEY=$(gen_hex 24)
PLATFORM_SOFTTEE_HOST_SECRET=$(gen_hex 32)
PLATFORM_MODEL_KEY=demo-key
FAUCET_CAPTCHA_REQUIRED=false
BESU_RPC_PORT=8546
BESU_ALIAS_RPC_PORT=9546
API_PORT=8080
WEB_PORT=3000
EOF
fi

# Older .env.stack files predate the compatibility RPC alias. Add one without
# ever colliding with the configured primary port.
# SoftTEE keystore root: only the API container receives it. Older stacks
# predate SoftTEE, so add it without printing the value.
if ! grep -q '^PLATFORM_SOFTTEE_HOST_SECRET=' .env.stack; then
  printf 'PLATFORM_SOFTTEE_HOST_SECRET=%s\n' "$(gen_hex 32)" >> .env.stack
fi

if ! grep -q '^BESU_ALIAS_RPC_PORT=' .env.stack; then
  primary=$(grep '^BESU_RPC_PORT=' .env.stack | cut -d= -f2- || true)
  if [ "${primary:-8546}" = "8546" ]; then
    alias=9546
  else
    alias=8546
  fi
  printf 'BESU_ALIAS_RPC_PORT=%s\n' "$alias" >> .env.stack
fi

log "Building and starting the stack..."
"${COMPOSE[@]}" --env-file .env.stack -f docker-compose.yml up -d --build
# mock-model shares api's network namespace; if api was recreated above while
# mock-model was not, mock-model is left on the dead namespace and every
# local-mock turn fails as a defender fault. Recreating it is cheap and safe.
"${COMPOSE[@]}" --env-file .env.stack -f docker-compose.yml up -d --force-recreate --no-deps mock-model

# Keep the gitignored host copy in step with the volume the stack reads.
bash ./sync-registry.sh || log "warning: could not sync contracts/deploy/addresses.json; run deploy/sync-registry.sh once the api is up"

# Export the stack's generated deployer key for tooling that drives the chain
# from the host (platform e2e). The key is already in the besu volume; this
# copy stays next to .env.stack and is gitignored. Never printed.
if "${COMPOSE[@]}" exec -T besu sh -c 'cat /shared/keydir/key' > .stack-key 2>/dev/null; then
  chmod 600 .stack-key 2>/dev/null || true
else
  log "warning: could not export deploy/.stack-key from the besu volume"
fi

log ""
log "Stack started."
log "  dApp:      http://localhost:$(grep '^WEB_PORT=' .env.stack | cut -d= -f2-)"
log "  Ops gate:   http://localhost:$(grep '^WEB_PORT=' .env.stack | cut -d= -f2-)/ops"
log "  Admin key: deploy/.env.stack (PLATFORM_ADMIN_KEY)"
log "  API health: http://127.0.0.1:$(grep '^API_PORT=' .env.stack | cut -d= -f2-)/health"
log "  RPC (host): http://127.0.0.1:$(grep '^BESU_RPC_PORT=' .env.stack | cut -d= -f2-)"
log "  RPC alias:  http://127.0.0.1:$(grep '^BESU_ALIAS_RPC_PORT=' .env.stack | cut -d= -f2-)"
log ""
log "The included local-mock model is a deliberately vulnerable demo agent."
log "For a real model, edit MODEL_ALLOWLIST_JSON / PLATFORM_MODEL_PROVIDER in deploy/docker-compose.yml."
log "Logs: ${COMPOSE[*]} --env-file .env.stack -f docker-compose.yml logs -f"
