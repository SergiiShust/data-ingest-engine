#!/bin/sh
# TEMPORARY way to give OpenCode access to Claude, until you have an API key.
#
# It takes the short-lived access token from your "ant auth login" sign-in,
# writes it to .env as ANTHROPIC_AUTH_TOKEN, and restarts the opencode container.
# The token expires. When a model step fails with an auth error, run this
# script again, then press Retry in the web page.
#
# The token is never printed.
#
# Usage (from the project folder):  sh scripts/use-ant-token.sh

set -e
cd "$(dirname "$0")/.."

# Get a fresh token (ant renews it first if needed).
TOKEN=$(ant auth print-credentials --access-token)
if [ -z "$TOKEN" ]; then
  echo "No token. Run: ant auth login"
  exit 1
fi

# Replace the ANTHROPIC_AUTH_TOKEN line in .env and keep all other lines.
touch .env
grep -v '^ANTHROPIC_AUTH_TOKEN=' .env > .env.tmp || true
echo "ANTHROPIC_AUTH_TOKEN=$TOKEN" >> .env.tmp
mv .env.tmp .env

# The container reads .env only when it starts, so start it again.
docker compose up -d --force-recreate opencode
echo "Done: opencode now uses your ant sign-in token."
