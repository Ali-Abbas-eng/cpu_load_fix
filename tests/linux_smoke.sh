#!/usr/bin/env bash
# Linux smoke test in a throw-away container (no systemd):
#   docker run --rm -v "$PWD:/src:ro" ubuntu:24.04 bash /src/tests/linux_smoke.sh
set -euo pipefail
echo "--- CRLF check"; ! grep -l $'\r' /src/install.sh /src/uninstall.sh /src/service/linux/cpuloadkeeper.service
mkdir -p /tmp/clk && tar -C /src --exclude=.venv --exclude=.git --exclude=__pycache__ -cf - . | tar -C /tmp/clk -xf -
apt-get update -qq >/dev/null && apt-get install -y -qq procps >/dev/null
echo "--- installer"; bash /tmp/clk/install.sh
echo "--- unit tests"; cd /opt/cpuloadkeeper && .venv/bin/python -m unittest discover -s tests -t . 2>&1 | tail -3
echo "--- service"
cpuloadkeeper service > /tmp/svc.log 2>&1 &
SVC=$!
sleep 12
cpuloadkeeper status | head -30
echo "--- worker scheduling policy (5 = SCHED_IDLE)"
for p in $(pgrep -f "multiprocessing.spawn" || true); do echo "pid $p policy $(.venv/bin/python -c "import os;print(os.sched_getscheduler($p))") affinity $(.venv/bin/python -c "import os;print(os.sched_getaffinity($p))")"; done
echo "--- evidence about previous boot"; .venv/bin/python -c "
from datetime import datetime, timezone, timedelta
from cpuloadkeeper import osinfo
for e in osinfo.previous_boot_evidence(datetime.now(timezone.utc)-timedelta(days=1)): print(e['kind'], '-', e['text'])"
kill -TERM $SVC; sleep 3
echo "--- last events"; tail -n 2 /var/lib/cpuloadkeeper/events.jsonl | cut -c1-200
cat /tmp/svc.log | tail -3
