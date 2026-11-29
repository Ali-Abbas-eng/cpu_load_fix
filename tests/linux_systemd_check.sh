#!/usr/bin/env bash
# Run inside a systemd container after install.sh: checks the unit, restart-on-75 and stay-stopped-on-0.
set -u
cpuloadkeeper_status() { /usr/local/bin/cpuloadkeeper status 2>/dev/null | grep -o '"session_id": "[a-f0-9]*"'; }
sleep 6
echo "enabled: $(systemctl is-enabled cpuloadkeeper)  active: $(systemctl is-active cpuloadkeeper)"
A=$(cpuloadkeeper_status); echo "session A $A"
echo "--- restart request (exit 75) -> systemd restarts it"
/opt/cpuloadkeeper/.venv/bin/python -c "from cpuloadkeeper.client import call; print(call('POST','/api/service/restart',{}))"
sleep 9
B=$(cpuloadkeeper_status); echo "session B $B  active: $(systemctl is-active cpuloadkeeper)"
echo "--- systemctl stop -> SIGTERM -> clean marker"
systemctl stop cpuloadkeeper; sleep 2
tail -n1 /var/lib/cpuloadkeeper/events.jsonl | cut -c1-120
systemctl start cpuloadkeeper; sleep 8
echo "--- user stops protection (exit 0) -> stays stopped"
/opt/cpuloadkeeper/.venv/bin/python -c "from cpuloadkeeper.client import call; print(call('POST','/api/service/stop',{}))"
sleep 8
echo "active after user stop: $(systemctl is-active cpuloadkeeper)"
grep -o '"type": "session_end"[^}]*"reason": "[a-z_]*"' /var/lib/cpuloadkeeper/events.jsonl | tail -3
ls -l /var/lib/cpuloadkeeper/api.json
