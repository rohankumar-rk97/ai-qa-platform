#!/usr/bin/env bash
set -euo pipefail
BASE="${API_BASE:-http://localhost:8000}"
curl -fsS "$BASE/health" | tee /dev/stderr | grep -qi . 
echo "health ok"
