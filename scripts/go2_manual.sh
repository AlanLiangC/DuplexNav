#!/bin/bash
# Launch or reopen the Mac portal. This does not start a robot session.
set -euo pipefail
cd "$(dirname "$0")/.."
exec /usr/bin/python3 deploy/go2/portal/server.py
