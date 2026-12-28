#!/bin/bash
# Starting Open WebUI with auto-mapped Microsoft → OIDC envs
set -euo pipefail

source "$(dirname "${BASH_SOURCE[0]}")/replace_container.sh"

# ---- Load env vars from file ----
ENV_FILE=".env.openwebui"

if [ ! -f "$ENV_FILE" ]; then
  echo "❌ Missing $ENV_FILE"
  exit 1
fi

echo "📂 Loading environment variables from $ENV_FILE..."
env_args=()
while IFS= read -r line || [ -n "$line" ]; do
  line="${line%$'\r'}"
  line="${line#"${line%%[![:space:]]*}"}"
  [[ -z "$line" || "$line" == \#* ]] && continue
  key="${line%%=*}"
  if [[ ! "$key" =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]]; then
    echo "❌ Invalid variable name in $ENV_FILE"
    exit 1
  fi
  if [[ "$line" == *=* ]]; then
    value="${line#*=}"
    if [[ "$value" =~ ^\"(.*)\"$ || "$value" =~ ^\'(.*)\'$ ]]; then
      value="${BASH_REMATCH[1]}"
    fi
    export "$key=$value"
  fi
  # Name only: Docker reads the value from the environment, so secrets stay out of `ps`.
  env_args+=(-e "$key")
done < "$ENV_FILE"

# ---- Convert Microsoft vars to OIDC if needed ----
if [ -n "${MICROSOFT_CLIENT_ID:-}" ] && [ -n "${MICROSOFT_CLIENT_SECRET:-}" ] && [ -n "${MICROSOFT_CLIENT_TENANT_ID:-}" ]; then
  [ -z "${OAUTH_CLIENT_ID:-}" ] && export OAUTH_CLIENT_ID="$MICROSOFT_CLIENT_ID"
  [ -z "${OAUTH_CLIENT_SECRET:-}" ] && export OAUTH_CLIENT_SECRET="$MICROSOFT_CLIENT_SECRET"
  [ -z "${OPENID_PROVIDER_URL:-}" ] && export OPENID_PROVIDER_URL="https://login.microsoftonline.com/${MICROSOFT_CLIENT_TENANT_ID}/v2.0/.well-known/openid-configuration"
fi

# ---- Sanity check for required vars ----
for var in OAUTH_CLIENT_ID OAUTH_CLIENT_SECRET OPENID_PROVIDER_URL; do
  if [ -z "${!var:-}" ]; then
    echo "❌ Missing required environment variable: $var"
    exit 1
  fi
  export "${var?}"
  env_args+=(-e "$var")
done

# ---- Run Open WebUI ----
echo "🚀 Starting Open WebUI with OIDC..."

replace_container open-webui ghcr.io/open-webui/open-webui:main \
  -p 3000:8080 \
  "${env_args[@]}" \
  --add-host=host.docker.internal:host-gateway \
  -v open-webui:/app/backend/data \
  --restart always

echo "✅ Open WebUI is now running at http://localhost:3000"

