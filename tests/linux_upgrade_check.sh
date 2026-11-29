#!/usr/bin/env bash
# In a systemd container: install the OLD version (/old), then the NEW one (/src) over it, and check that the
# previous installation was replaced cleanly and the service works.
#   docker run -d --privileged --cgroupns=host -v /sys/fs/cgroup:/sys/fs/cgroup:rw -v <old>:/old:ro -v <new>:/src:ro \
#       jrei/systemd-ubuntu:24.04 ; docker exec <ctr> bash /src/tests/linux_upgrade_check.sh
set -u
copy() { rm -rf "$2"; mkdir -p "$2"; tar -C "$1" --exclude=.venv --exclude=.git --exclude=__pycache__ -cf - . | tar -C "$2" -xf -; }
copy /old /tmp/old && copy /src /tmp/new
echo "=== install OLD version"; bash /tmp/old/install.sh 2>&1 | tail -3
touch /opt/cpuloadkeeper/LEFTOVER_FROM_OLD_VERSION
OLD_SID=$(cpuloadkeeper status 2>/dev/null | grep -o '"session_id": "[a-f0-9]*"')
echo "old service session: $OLD_SID"
echo "=== install NEW version over it"; bash /tmp/new/install.sh 2>&1 | grep -E '==>|Ran |installed|failed|    ' | head -30
echo "=== checks"
[ -e /opt/cpuloadkeeper/LEFTOVER_FROM_OLD_VERSION ] && echo "FAIL: old files left behind" || echo "ok: old installation removed"
echo "service: $(systemctl is-active cpuloadkeeper), enabled: $(systemctl is-enabled cpuloadkeeper)"
cpuloadkeeper status | grep -E '"level_name"|"session_id"'
echo "previous power-up as seen by the new version:"; cpuloadkeeper status | grep -A2 '"previous_powerup"' | grep label
ls /etc/polkit-1/rules.d/50-cpuloadkeeper.rules 2>/dev/null || echo "(no polkit rules.d in this image)"
echo "=== stop, then 'cpuloadkeeper start' brings it back"
systemctl stop cpuloadkeeper; sleep 1; cpuloadkeeper start | tail -1
echo "=== doctor"; cpuloadkeeper doctor | head -4
