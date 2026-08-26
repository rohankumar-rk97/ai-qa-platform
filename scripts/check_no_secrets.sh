#!/usr/bin/env bash
set -euo pipefail
# Fail if likely secret files are tracked or staged.
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
patterns=('*.pem' '*.p12' '.env' 'credentials.json' '**/secrets.yaml')
found=0
for pattern in "${patterns[@]}"; do
  if git ls-files --error-unmatch $pattern >/dev/null 2>&1; then
    echo "Tracked secret-like path matching: $pattern"
    found=1
  fi
done
if [[ -f .env ]]; then
  if git check-ignore -q .env; then
    echo ".env present and ignored (ok)"
  else
    echo ".env is not gitignored"
    found=1
  fi
fi
exit "$found"
