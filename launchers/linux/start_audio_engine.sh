#!/usr/bin/env bash

# YouTube Audio Engine - Professional UV-Only Installer & Launcher
# Works on Mac and Linux

set -o pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PROJECT_DIR="$(cd "$SCRIPT_DIR/../.." && pwd)"
ENGINE_DIR="$PROJECT_DIR/src/engine"
export PYTHONPATH="$ENGINE_DIR${PYTHONPATH:+:$PYTHONPATH}"

# Prevent Python from creating __pycache__ (Chrome doesn't allow _ folders in extensions)
export PYTHONDONTWRITEBYTECODE=1
# Cleanup any stale bytecode caches inside the extension folder only (safe even if launched elsewhere).
find "$PROJECT_DIR" -name "__pycache__" -type d -prune -exec rm -rf {} + 2>/dev/null

# OS Detection
OS_TYPE="$(uname)"
PLIST_PATH="$HOME/Library/LaunchAgents/com.youtube-audio-engine.plist"
SYSTEMD_DIR="$HOME/.config/systemd/user"
SERVICE_PATH="$SYSTEMD_DIR/youtube-audio-engine.service"

BOOTSTRAP_UV=false
NO_SYNC=false

HOST_NAME="com.savezone.launcher"
EXTENSION_ID="mbjggcpmibennbgaghcfianjiohopfkd"

die() {
    echo "❌ $*" >&2
    exit 1
}

info() {
    echo "ℹ️  $*"
}

have() {
    command -v "$1" >/dev/null 2>&1
}

show_help() {
    echo "Usage: ./launchers/linux/start_audio_engine.sh [OPTION]"
    echo ""
    echo "Options:"
    echo "  (none)      Start the engine in the foreground (manual)"
    echo "  --install   Register as a background service (systemd on Linux when available)"
    echo "  --uninstall Remove the background service"
    echo "  --install-host   Register the native host so the popup's Start engine button works"
    echo "  --uninstall-host Remove the native host registration"
    echo "  --doctor    Validate prerequisites and show status"
    echo "  --bootstrap-uv  Install uv automatically (requires curl + network)"
    echo "  --no-sync   Do not run 'uv sync' automatically (requires existing .venv)"
    echo "  --help      Show this help message"
}

port_in_use() {
    local port="${1:-18743}"
    if command -v lsof >/dev/null 2>&1; then
        lsof -nP -iTCP:"$port" -sTCP:LISTEN >/dev/null 2>&1
        return $?
    fi
    # Fallback (best-effort): try netstat if available.
    if command -v netstat >/dev/null 2>&1; then
        netstat -an 2>/dev/null | grep -E "[\\.:]${port}[[:space:]].*LISTEN" >/dev/null 2>&1
        return $?
    fi
    return 1
}

port_listeners() {
    local port="${1:-18743}"
    if command -v lsof >/dev/null 2>&1; then
        lsof -nP -iTCP:"$port" -sTCP:LISTEN 2>/dev/null || true
        return 0
    fi
    return 0
}

ensure_python() {
    if ! have python3; then
        die "Python 3 is not installed. Install Python 3, then re-run."
    fi
}

ensure_uv() {
    if have uv; then
        return 0
    fi

    if ! $BOOTSTRAP_UV; then
        die "uv is not installed. Install uv, or re-run with --bootstrap-uv."
    fi

    if ! have curl; then
        die "curl is required to bootstrap uv automatically. Install curl, then re-run."
    fi

    echo "💡 uv not found. Bootstrapping uv..."
    curl -LsSf https://astral.sh/uv/install.sh | sh
    export PATH="$HOME/.local/bin:$PATH"

    if ! have uv; then
        die "uv bootstrap did not place uv on PATH. Ensure $HOME/.local/bin is in PATH, then re-run."
    fi
}

ensure_engine_ready() {
    ensure_python

    # Prefer pre-built local venv (no network, no uv required).
    if [[ -x "$PROJECT_DIR/.venv/bin/python" ]]; then
        return 0
    fi

    if $NO_SYNC; then
        die "Missing $PROJECT_DIR/.venv. Run 'uv sync --no-dev' once (or re-run without --no-sync)."
    fi

    ensure_uv

    echo "📦 Preparing local environment (uv sync)..."
    uv sync --no-dev

    if [[ ! -x "$PROJECT_DIR/.venv/bin/python" ]]; then
        die "Environment setup failed (missing $PROJECT_DIR/.venv/bin/python). Check output above."
    fi
}

stop_running_engine_best_effort() {
    local lock_file="$PROJECT_DIR/engine.lock"
    local pid_file="$PROJECT_DIR/engine.pid"

    local pid=""
    if [[ -f "$lock_file" ]]; then
        pid="$(cat "$lock_file" 2>/dev/null || true)"
    elif [[ -f "$pid_file" ]]; then
        pid="$(cat "$pid_file" 2>/dev/null || true)"
    fi

    if [[ -n "$pid" ]] && kill -0 "$pid" 2>/dev/null; then
        kill -TERM "$pid" 2>/dev/null || true
        sleep 1
        kill -KILL "$pid" 2>/dev/null || true
    fi
}

linux_install_via_systemd() {
    mkdir -p "$SYSTEMD_DIR"
    cat <<EOF > "$SERVICE_PATH"
[Unit]
Description=YouTube Audio Engine
After=network.target

[Service]
Environment=PYTHONDONTWRITEBYTECODE=1
Environment=ENGINE_MODE=service
ExecStart=/bin/bash "$PROJECT_DIR/launchers/linux/run_engine.sh"
Restart=on-failure
RestartSec=5
RestartPreventExitStatus=1 2
WorkingDirectory=$PROJECT_DIR

[Install]
WantedBy=default.target
EOF

    systemctl --user daemon-reload
    systemctl --user enable youtube-audio-engine
    systemctl --user start youtube-audio-engine
}

linux_uninstall_via_systemd() {
    systemctl --user stop youtube-audio-engine 2>/dev/null || true
    systemctl --user disable youtube-audio-engine 2>/dev/null || true
    rm "$SERVICE_PATH" 2>/dev/null || true
    systemctl --user daemon-reload 2>/dev/null || true
}

linux_install_via_crontab() {
    local tag="# savezone-youtube-audio-engine"
    local cron_line="@reboot /bin/bash \"$PROJECT_DIR/launchers/linux/run_engine.sh\" >/dev/null 2>&1 $tag"

    if ! command -v crontab >/dev/null 2>&1; then
        return 1
    fi

    local existing
    existing="$(crontab -l 2>/dev/null || true)"
    if echo "$existing" | grep -Fq "$tag"; then
        echo "ℹ️  Cron @reboot entry is already installed."
        return 0
    fi

    (echo "$existing"; echo "$cron_line") | crontab -
    # Start now as well.
    /bin/bash "$PROJECT_DIR/launchers/linux/run_engine.sh" >/dev/null 2>&1 || true
    return 0
}

linux_uninstall_via_crontab() {
    local tag="# savezone-youtube-audio-engine"
    if ! command -v crontab >/dev/null 2>&1; then
        return 1
    fi

    local existing
    existing="$(crontab -l 2>/dev/null || true)"
    if ! echo "$existing" | grep -Fq "$tag"; then
        return 1
    fi

    echo "$existing" | grep -Fv "$tag" | crontab -
    stop_running_engine_best_effort
    return 0
}

linux_install_via_xdg_autostart() {
    local autostart_dir="$HOME/.config/autostart"
    local desktop_file="$autostart_dir/youtube-audio-engine.desktop"
    local wrapper_dir="$HOME/.local/share/youtube-audio-engine"
    local wrapper_sh="$wrapper_dir/autostart.sh"

    mkdir -p "$autostart_dir" "$wrapper_dir"

    cat <<EOF > "$wrapper_sh"
#!/usr/bin/env bash
cd "$PROJECT_DIR" || exit 1
exec /bin/bash "$PROJECT_DIR/launchers/linux/run_engine.sh"
EOF
    chmod +x "$wrapper_sh" 2>/dev/null || true

    cat <<EOF > "$desktop_file"
[Desktop Entry]
Type=Application
Name=YouTube Audio Engine
Exec=$wrapper_sh
X-GNOME-Autostart-enabled=true
NoDisplay=true
EOF

    # Start now as well.
    /bin/bash "$PROJECT_DIR/launchers/linux/run_engine.sh" >/dev/null 2>&1 || true
    return 0
}

linux_uninstall_via_xdg_autostart() {
    local desktop_file="$HOME/.config/autostart/youtube-audio-engine.desktop"
    local wrapper_sh="$HOME/.local/share/youtube-audio-engine/autostart.sh"

    if [[ -f "$desktop_file" || -f "$wrapper_sh" ]]; then
        rm -f "$desktop_file" "$wrapper_sh" 2>/dev/null || true
        stop_running_engine_best_effort
        return 0
    fi
    return 1
}

linux_has_cron_install() {
    local tag="# savezone-youtube-audio-engine"
    command -v crontab >/dev/null 2>&1 || return 1
    local existing
    existing="$(crontab -l 2>/dev/null || true)"
    [[ -n "$existing" ]] && echo "$existing" | grep -Fq "$tag"
}

linux_has_xdg_install() {
    [[ -f "$HOME/.config/autostart/youtube-audio-engine.desktop" || -f "$HOME/.local/share/youtube-audio-engine/autostart.sh" ]]
}

linux_any_install_present() {
    [[ -f "$SERVICE_PATH" ]] || linux_has_cron_install || linux_has_xdg_install
}

doctor() {
    echo "------------------------------------------"
    echo "🩺 YouTube Audio Engine - Doctor"
    echo "------------------------------------------"
    echo "Project: $PROJECT_DIR"
    echo "OS: $OS_TYPE"
    echo ""

    if have bash; then echo "✅ bash"; else echo "❌ bash (required)"; fi
    if have python3; then echo "✅ python3"; else echo "❌ python3 (required)"; fi
    if have uv; then echo "✅ uv"; else echo "⚠️  uv (recommended; required for auto setup)"; fi
    if have curl; then echo "✅ curl"; else echo "⚠️  curl (needed only for --bootstrap-uv)"; fi
    if port_in_use 18743; then
        echo "⚠️  Port 18743 is in use"
    else
        echo "✅ Port 18743 free"
    fi

    if [[ "$OS_TYPE" == "Linux" ]]; then
        if command -v systemctl >/dev/null 2>&1 && systemctl --user show-environment >/dev/null 2>&1; then
            echo "✅ systemd --user available"
        else
            echo "⚠️  systemd --user not available (will use cron/XDG fallback)"
        fi
        if have crontab; then echo "✅ crontab"; else echo "⚠️  crontab (optional fallback)"; fi
        if [[ -d "$HOME/.config" ]]; then echo "✅ XDG config dir"; else echo "⚠️  XDG config dir missing"; fi
    fi

    echo ""
    if [[ "$OS_TYPE" == "Darwin" ]]; then
        if [[ -f "$PLIST_PATH" ]]; then
            echo "Installed: launchd plist present ($PLIST_PATH)"
        else
            echo "Installed: not installed"
        fi
    elif [[ "$OS_TYPE" == "Linux" ]]; then
        if linux_any_install_present; then
            echo "Installed: yes (systemd/cron/XDG)"
        else
            echo "Installed: not installed"
        fi
    fi
    echo "------------------------------------------"
}

install_service() {
    cd "$PROJECT_DIR" || exit 1

    # Existence Check
    if [ "$OS_TYPE" == "Darwin" ] && [ -f "$PLIST_PATH" ]; then
        echo "ℹ️  Service is already installed on this Mac."
        exit 0
    elif [ "$OS_TYPE" == "Linux" ] && linux_any_install_present; then
        echo "ℹ️  Service is already installed on this Linux system."
        exit 0
    fi

    echo "🔧 Installing Resident Service..."
    ensure_engine_ready
    
    if [ "$OS_TYPE" == "Darwin" ]; then
        # macOS launchd logic
        mkdir -p "$HOME/Library/LaunchAgents"
        cat <<EOF > "$PLIST_PATH"
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>com.youtube-audio-engine</string>
    <key>ProgramArguments</key>
    <array>
        <string>/bin/bash</string>
        <string>$PROJECT_DIR/launchers/linux/run_engine.sh</string>
    </array>
    <key>RunAtLoad</key>
    <true/>
    <key>KeepAlive</key>
    <true/>
    <key>WorkingDirectory</key>
    <string>$PROJECT_DIR</string>
    <key>StandardOutPath</key>
    <string>$PROJECT_DIR/engine.log</string>
    <key>StandardErrorPath</key>
    <string>$PROJECT_DIR/engine.log</string>
    <key>EnvironmentVariables</key>
    <dict>
        <key>PYTHONDONTWRITEBYTECODE</key>
        <string>1</string>
        <key>ENGINE_MODE</key>
        <string>service</string>
    </dict>
</dict>
</plist>
EOF
        launchctl unload "$PLIST_PATH" 2>/dev/null || true
        launchctl load "$PLIST_PATH"
    elif [ "$OS_TYPE" == "Linux" ]; then
        if command -v systemctl >/dev/null 2>&1 && systemctl --user show-environment >/dev/null 2>&1; then
            linux_install_via_systemd
        else
            echo "⚠️  systemd user services not available; installing a portable user autostart instead."
            echo "    Preferred order: cron @reboot (servers) → XDG autostart (desktops)."
            if linux_install_via_crontab; then
                :
            elif linux_install_via_xdg_autostart; then
                :
            else
                echo "❌ Could not find a supported non-systemd autostart mechanism."
                echo "Start manually with: ./launchers/linux/run_engine.sh"
                exit 1
            fi
        fi
    else
        echo "❌ Unsupported OS for auto-install: $OS_TYPE"
        exit 1
    fi
    
    echo "✅ Service registered and started!"
    echo "🏠 You can now close this terminal. The engine will run invisibly in the background."
    echo "💡 To stop it, run: ./launchers/linux/start_audio_engine.sh --uninstall"
}

uninstall_service() {
    cd "$PROJECT_DIR" || exit 1

    # Existence Check
    if [ "$OS_TYPE" == "Darwin" ] && [ ! -f "$PLIST_PATH" ]; then
        echo "ℹ️  No service found to uninstall."
        exit 0
    elif [ "$OS_TYPE" == "Linux" ] && ! linux_any_install_present; then
        echo "ℹ️  No service found to uninstall."
        exit 0
    fi

    echo "🗑️ Removing Resident Service..."
    if [ "$OS_TYPE" == "Darwin" ]; then
        launchctl unload "$PLIST_PATH" 2>/dev/null || true
        rm -f "$PLIST_PATH" 2>/dev/null || true
    elif [ "$OS_TYPE" == "Linux" ]; then
        if command -v systemctl >/dev/null 2>&1 && [[ -f "$SERVICE_PATH" ]]; then
            linux_uninstall_via_systemd
        elif linux_uninstall_via_crontab; then
            :
        elif linux_uninstall_via_xdg_autostart; then
            :
        else
            echo "ℹ️  No service found to uninstall."
            exit 0
        fi
    fi
    echo "✅ Service removed and stopped."
}

host_manifest_dirs() {
    if [[ "$OS_TYPE" == "Darwin" ]]; then
        echo "$HOME/Library/Application Support/Google/Chrome/NativeMessagingHosts"
        echo "$HOME/Library/Application Support/Chromium/NativeMessagingHosts"
        echo "$HOME/Library/Application Support/BraveSoftware/Brave-Browser/NativeMessagingHosts"
        echo "$HOME/Library/Application Support/Microsoft Edge/NativeMessagingHosts"
    else
        echo "$HOME/.config/google-chrome/NativeMessagingHosts"
        echo "$HOME/.config/chromium/NativeMessagingHosts"
        echo "$HOME/.config/BraveSoftware/Brave-Browser/NativeMessagingHosts"
        echo "$HOME/.config/microsoft-edge/NativeMessagingHosts"
    fi
}

install_native_host() {
    chmod +x "$PROJECT_DIR/launchers/linux/native_host.sh" 2>/dev/null || true
    local installed=0
    while IFS= read -r dir; do
        local parent
        parent="$(dirname "$dir")"
        [[ -d "$parent" ]] || continue
        mkdir -p "$dir"
        cat > "$dir/$HOST_NAME.json" <<EOF
{
  "name": "$HOST_NAME",
  "description": "Starts the SaveZone local engine in the background",
  "path": "$PROJECT_DIR/launchers/linux/native_host.sh",
  "type": "stdio",
  "allowed_origins": ["chrome-extension://$EXTENSION_ID/"]
}
EOF
        installed=$((installed + 1))
        echo "✅ Native host registered for $(basename "$parent")"
    done < <(host_manifest_dirs)
    if [[ "$installed" -eq 0 ]]; then
        echo "ℹ️  No Chromium browser profile found. Load the extension in your browser once, then run this again."
    else
        echo "✅ The popup's Start engine button now works without a terminal."
    fi
}

uninstall_native_host() {
    while IFS= read -r dir; do
        rm -f "$dir/$HOST_NAME.json" 2>/dev/null || true
    done < <(host_manifest_dirs)
    echo "✅ Native host registration removed."
}

ACTION="start"
while [[ $# -gt 0 ]]; do
    case "$1" in
        --install)
            ACTION="install"
            ;;
        --uninstall)
            ACTION="uninstall"
            ;;
        --install-host)
            ACTION="install-host"
            ;;
        --uninstall-host)
            ACTION="uninstall-host"
            ;;
        --doctor)
            ACTION="doctor"
            ;;
        --bootstrap-uv)
            BOOTSTRAP_UV=true
            ;;
        --no-sync)
            NO_SYNC=true
            ;;
        --help|-h|--h)
            ACTION="help"
            ;;
        *)
            show_help
            die "Unknown option: $1"
            ;;
    esac
    shift
done

case "$ACTION" in
    install)
        install_service
        exit 0
        ;;
    uninstall)
        uninstall_service
        exit 0
        ;;
    install-host)
        install_native_host
        exit 0
        ;;
    uninstall-host)
        uninstall_native_host
        exit 0
        ;;
    doctor)
        doctor
        exit 0
        ;;
    help)
        show_help
        exit 0
        ;;
esac

# Regular Foreground Launch
echo "------------------------------------------"
echo "🚀 YouTube Audio Engine (UV Mode)"
echo "------------------------------------------"

cd "$PROJECT_DIR" || exit 1

ensure_engine_ready

# 2.5 Check if port is already in use before syncing dependencies / starting
if port_in_use 18743; then
    echo "❌ Port 18743 is already in use."
    echo "This usually means the engine (or another server) is already running."
    echo ""
    echo "Listening process(es):"
    port_listeners 18743
    echo ""
    echo "Tip: Stop the existing process/service, then re-run ./launchers/linux/start_audio_engine.sh"
    exit 1
fi

# 4. Launch the engine directly (Ctrl+C will kill everything)
echo "✅ Everything is ready!"
echo "📡 Starting server on http://127.0.0.1:18743"
echo "💡 Pro-tip: Run './launchers/linux/start_audio_engine.sh --install' to run permanently in background."
echo "------------------------------------------"
echo ""

# Run uvicorn directly - Ctrl+C kills everything naturally
# Keep terminal output quiet by default (no per-request access logs).
exec "$PROJECT_DIR/.venv/bin/python" -m uvicorn server:app --app-dir "$PROJECT_DIR/src/engine" --host 127.0.0.1 --port 18743 --no-access-log
