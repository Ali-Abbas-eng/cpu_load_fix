#!/usr/bin/env bash
# CPU Load Keeper - Linux installer (Ubuntu, Debian, Mint, Pop!_OS, Fedora, Arch, openSUSE, ...).
#
# One-line install:
#     curl -fsSL https://raw.githubusercontent.com/Ali-Abbas-eng/cpu_load_fix/main/install.sh | sudo bash
# Or from a downloaded copy of the repository:
#     sudo ./install.sh
#
# Installs the app to /opt/cpuloadkeeper with a private Python environment, a systemd service that
# starts at boot, a tray icon + app-menu entry for your user, and the `cpuloadkeeper` command.
# Running it again upgrades in place and keeps your data (/var/lib/cpuloadkeeper).
set -euo pipefail

REPO="${CLK_REPO:-Ali-Abbas-eng/cpu_load_fix}"
BRANCH="${CLK_BRANCH:-main}"
APP_DIR=/opt/cpuloadkeeper
DATA_DIR=/var/lib/cpuloadkeeper
UNIT=/etc/systemd/system/cpuloadkeeper.service

step() { printf '\033[36m==> %s\033[0m\n' "$*"; }
note() { printf '    %s\n' "$*"; }
die()  { printf '\033[31mInstallation failed: %s\033[0m\n' "$*" >&2; exit 1; }

# ------------------------------------------------------------------ 1. root
if [ "$(id -u)" -ne 0 ]; then
    if [ -f "${BASH_SOURCE[0]:-}" ]; then exec sudo -E bash "${BASH_SOURCE[0]}" "$@"; fi
    die "run it with sudo:  curl -fsSL https://raw.githubusercontent.com/$REPO/$BRANCH/install.sh | sudo bash"
fi
CLIENT_USER="${SUDO_USER:-$(logname 2>/dev/null || echo root)}"
CLIENT_HOME="$(getent passwd "$CLIENT_USER" | cut -d: -f6)"

# ------------------------------------------------------------------ 2. system packages
step "Installing system packages (Python, tray support)"
if command -v apt-get >/dev/null; then
    export DEBIAN_FRONTEND=noninteractive
    apt-get update -qq || true
    apt-get install -y -qq python3 python3-venv python3-pip curl ca-certificates >/dev/null
    apt-get install -y -qq python3-gi gir1.2-ayatanaappindicator3-0.1 >/dev/null 2>&1 \
        || apt-get install -y -qq python3-gi gir1.2-appindicator3-0.1 >/dev/null 2>&1 \
        || note "tray icon libraries not available - the dashboard still works"
elif command -v dnf >/dev/null; then
    dnf install -y -q python3 python3-pip curl python3-gobject libappindicator-gtk3 >/dev/null || dnf install -y -q python3 python3-pip curl >/dev/null
elif command -v pacman >/dev/null; then
    pacman -Sy --noconfirm --needed python python-pip curl python-gobject libappindicator-gtk3 >/dev/null || pacman -Sy --noconfirm --needed python curl >/dev/null
elif command -v zypper >/dev/null; then
    zypper -n -q install python3 python3-pip curl python3-gobject typelib-1_0-AyatanaAppIndicator3-0_1 >/dev/null || zypper -n -q install python3 curl >/dev/null
else
    note "unknown package manager - make sure python3 (3.10+) with venv is installed"
fi
PY="$(command -v python3 || true)"
[ -n "$PY" ] || die "python3 not found"
"$PY" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' || die "Python 3.10 or newer is required (found $("$PY" -V))"

# ------------------------------------------------------------------ 3. get the code (no git needed)
SRC=""
if [ -n "${BASH_SOURCE[0]:-}" ] && [ -f "$(dirname "${BASH_SOURCE[0]}")/cpuloadkeeper/__main__.py" ]; then
    SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
    step "Installing from $SRC"
else
    step "Downloading CPU Load Keeper ($REPO, branch $BRANCH)"
    TMP="$(mktemp -d)"
    curl -fsSL "https://codeload.github.com/$REPO/tar.gz/refs/heads/$BRANCH" | tar -xz -C "$TMP"
    SRC="$(find "$TMP" -mindepth 1 -maxdepth 1 -type d | head -n1)"
fi

# ------------------------------------------------------------------ 4. remove the previous installation, copy
[ "$SRC" != "$APP_DIR" ] || die "run the installer from the repository or the one-line command, not from $APP_DIR"
step "Removing any previous installation (your reports and settings are kept)"
if [ -d /run/systemd/system ] && systemctl cat cpuloadkeeper.service >/dev/null 2>&1; then
    systemctl disable --now cpuloadkeeper.service >/dev/null 2>&1 || true
fi
pkill -f -- "-m cpuloadkeeper" 2>/dev/null || true
sleep 2
rm -rf "$APP_DIR" "$UNIT" /usr/local/bin/cpuloadkeeper "$DATA_DIR/api.json"
step "Copying files to $APP_DIR"
mkdir -p "$APP_DIR"
tar -C "$SRC" --exclude=.git --exclude=.venv --exclude=__pycache__ --exclude=runtime -cf - . | tar -C "$APP_DIR" -xf -
chown -R root:root "$APP_DIR"
chmod -R go-w "$APP_DIR"

# ------------------------------------------------------------------ 5. Python environment
step "Setting up the Python environment (this can take a minute)"
[ -x "$APP_DIR/.venv/bin/python" ] || "$PY" -m venv --system-site-packages "$APP_DIR/.venv" || die "could not create the Python environment (install python3-venv)"
VPY="$APP_DIR/.venv/bin/python"
"$VPY" -m pip install --disable-pip-version-check -q --upgrade pip >/dev/null 2>&1 || true
"$VPY" -m pip install --disable-pip-version-check -q -r "$APP_DIR/requirements.txt" || die "installing Python packages failed (is the internet connection working?)"
SITE="$("$VPY" -c "import sysconfig;print(sysconfig.get_paths()['purelib'])")"
echo "$APP_DIR" > "$SITE/cpuloadkeeper.pth"
"$VPY" -c "from cpuloadkeeper.tray import make_icon; make_icon('', (0,95,184), 0, 256).save('$APP_DIR/cpuloadkeeper.png')" 2>/dev/null || true
step "Checking the installation"
SELFTEST="$(mktemp -d)"
if ! (cd "$APP_DIR" && CPULOADKEEPER_DATA="$SELFTEST" "$VPY" -m unittest discover -s tests -t . >"$SELFTEST.log" 2>&1); then
    tail -n 25 "$SELFTEST.log"
    die "the self-test failed (details above)"
fi
note "$(grep '^Ran ' "$SELFTEST.log")"
rm -rf "$SELFTEST" "$SELFTEST.log"

# ------------------------------------------------------------------ 6. data folder (readable by your user)
step "Preparing the data folder $DATA_DIR"
mkdir -p "$DATA_DIR"
CLIENT_GID="$(id -g "$CLIENT_USER")"
printf '{"client_user": "%s", "install_dir": "%s"}\n' "$CLIENT_USER" "$APP_DIR" > "$DATA_DIR/install.json"
chown root:"$CLIENT_GID" "$DATA_DIR"
chmod 0750 "$DATA_DIR"

# ------------------------------------------------------------------ 7. command, service
cat > /usr/local/bin/cpuloadkeeper <<EOF
#!/bin/sh
exec "$VPY" -m cpuloadkeeper "\$@"
EOF
chmod 0755 /usr/local/bin/cpuloadkeeper

HAVE_SYSTEMD=0
if [ -d /run/systemd/system ]; then HAVE_SYSTEMD=1; fi
if [ "$HAVE_SYSTEMD" = 1 ]; then
    step "Installing the systemd service (starts at every boot)"
    sed "s|@APP_DIR@|$APP_DIR|g" "$APP_DIR/service/linux/cpuloadkeeper.service" > "$UNIT"
    systemctl daemon-reload
    systemctl enable --now cpuloadkeeper.service >/dev/null
    # let the signed-in user start/stop/restart the service from the tray and dashboard without a password
    if [ -d /etc/polkit-1/rules.d ]; then
        cat > /etc/polkit-1/rules.d/50-cpuloadkeeper.rules <<'EOF'
polkit.addRule(function(action, subject) {
    if (action.id == "org.freedesktop.systemd1.manage-units" &&
        action.lookup("unit") == "cpuloadkeeper.service" &&
        ["start", "stop", "restart"].indexOf(action.lookup("verb")) >= 0 &&
        subject.local && subject.active) {
        return polkit.Result.YES;
    }
});
EOF
    fi
    if ! journalctl --list-boots >/dev/null 2>&1 || [ ! -d /var/log/journal ]; then
        mkdir -p /var/log/journal && systemctl restart systemd-journald 2>/dev/null || true
        note "enabled the persistent system journal (used to tell freezes from normal shutdowns)"
    fi
else
    note "systemd is not running here - start the service manually:  sudo cpuloadkeeper service"
fi

# ------------------------------------------------------------------ 8. tray + app menu for the user
if [ "$CLIENT_USER" != root ] && [ -n "$CLIENT_HOME" ]; then
    step "Adding the tray icon and app-menu entry for $CLIENT_USER"
    for d in "$CLIENT_HOME/.config/autostart" "$CLIENT_HOME/.local/share/applications"; do
        install -d -o "$CLIENT_USER" -g "$CLIENT_GID" "$d"
    done
    cat > "$CLIENT_HOME/.config/autostart/cpuloadkeeper-tray.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=CPU Load Keeper (tray)
Exec=/usr/local/bin/cpuloadkeeper tray
Icon=$APP_DIR/cpuloadkeeper.png
X-GNOME-Autostart-enabled=true
NoDisplay=true
EOF
    cat > "$CLIENT_HOME/.local/share/applications/cpuloadkeeper.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=CPU Load Keeper
Comment=Freeze protection dashboard
Exec=/usr/local/bin/cpuloadkeeper dashboard
Icon=$APP_DIR/cpuloadkeeper.png
Categories=System;Monitor;
EOF
    chown "$CLIENT_USER:$CLIENT_GID" "$CLIENT_HOME/.config/autostart/cpuloadkeeper-tray.desktop" "$CLIENT_HOME/.local/share/applications/cpuloadkeeper.desktop"
fi

# ------------------------------------------------------------------ 9. wait for the service
if [ "$HAVE_SYSTEMD" = 1 ]; then
    step "Waiting for the service to come up"
    for _ in $(seq 1 80); do
        if "$VPY" -m cpuloadkeeper status >/dev/null 2>&1; then OK=1; break; fi
        sleep 0.75
    done
    if [ "${OK:-0}" != 1 ]; then
        echo "The service did not answer. Details:"
        "$VPY" -m cpuloadkeeper doctor || true
        die "the service did not start correctly (see the details above)"
    fi
fi

echo
printf '\033[32mCPU Load Keeper is installed.\033[0m\n'
echo "  * Protection starts automatically at every boot (systemd service 'cpuloadkeeper')."
echo "  * Open the dashboard:  cpuloadkeeper dashboard   (or 'CPU Load Keeper' in the app menu)"
echo "  * The tray icon starts at your next sign-in (or now:  cpuloadkeeper tray &)"
echo "  * Uninstall:  sudo $APP_DIR/uninstall.sh"
