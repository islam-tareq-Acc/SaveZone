#!/bin/bash
#
# SaveZone Engine Wrapper with Health Monitoring
# Automatically restarts hung/unresponsive servers
#
# Usage: ./launchers/linux/run_engine.sh [OPTIONS]
#   --help       Show this help message
#   --foreground Run in foreground (for debugging)
#

set -o pipefail

# ── Configuration ────────────────────────────────────────────────────────────────

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "$SCRIPT_DIR/../.." && pwd)"
ENGINE_DIR="$PROJECT_DIR/src/engine"
export PYTHONPATH="$ENGINE_DIR${PYTHONPATH:+:$PYTHONPATH}"

# Prevent Python from writing __pycache__ directories
export PYTHONDONTWRITEBYTECODE=1
# This script brings the engine back after a planned restart, so it is the
# supervisor the engine checks for before restarting itself.
export SAVEZONE_SUPERVISED=1

HEALTH_CHECK_INTERVAL=30
HEALTH_CHECK_TIMEOUT=5
MAX_RESTARTS_PER_HOUR=5
INITIAL_RESTART_DELAY=5
MAX_RESTART_DELAY=60
SERVER_PORT="${SERVER_PORT:-18743}"
SERVER_HOST="127.0.0.1"
GRACEFUL_SHUTDOWN_TIMEOUT=10
LOG_DIR="$PROJECT_DIR"
LOG_FILE="$LOG_DIR/engine.log"
RESTART_LOG="$LOG_DIR/restart.log"
PID_FILE="$LOG_DIR/engine.pid"
LOCK_FILE="$LOG_DIR/engine.lock"
ALERT_FILE="$LOG_DIR/engine.alert"
MAX_LOG_SIZE=10485760
MAX_LOG_FILES=5

UV_BIN="${UV_BIN:-$(command -v uv 2>/dev/null || echo "$PROJECT_DIR/.venv/bin/uv")}"
PYTHON_BIN="${PYTHON_BIN:-$(command -v python3 2>/dev/null || echo "$PROJECT_DIR/.venv/bin/python")}"

# ── State Variables ───────────────────────────────────────────────────────────

declare -i SERVER_PID=0
declare -i FAILURE_COUNT=0
declare -i RESTART_COUNT=0
declare -i RESTART_DELAY="$INITIAL_RESTART_DELAY"
declare -i CONSECUTIVE_SUCCESSES=0
LAST_RESTART_HOUR=0
SHOULD_RUN=true
FOREGROUND_MODE=false

# ── Logging Functions ─────────────────────────────────────────────────────────

log() {
    local level="$1"
    shift
    local message="$*"
    local timestamp
    timestamp="$(date '+%Y-%m-%d %H:%M:%S')"
    echo "$timestamp [$level] $message" >> "$LOG_FILE"
}

log_info()  { log "INFO"  "$@"; }
log_warn()  { log "WARN"  "$@"; }
log_error() { log "ERROR" "$@"; }
log_debug() { [[ "${DEBUG:-0}" == "1" ]] && log "DEBUG" "$@"; }

# ── Portable Time Helpers ─────────────────────────────────────────────────────

iso_timestamp() {
    if [[ -x "$PROJECT_DIR/.venv/bin/python" ]]; then
        "$PROJECT_DIR/.venv/bin/python" -c 'import datetime; print(datetime.datetime.now(datetime.timezone.utc).astimezone().isoformat())' 2>/dev/null && return 0
    elif command -v python3 >/dev/null 2>&1; then
        python3 -c 'import datetime; print(datetime.datetime.now(datetime.timezone.utc).astimezone().isoformat())' 2>/dev/null && return 0
    fi
    date '+%Y-%m-%dT%H:%M:%S%z'
}

iso_timestamp_hour_ago() {
    if [[ -x "$PROJECT_DIR/.venv/bin/python" ]]; then
        "$PROJECT_DIR/.venv/bin/python" -c 'import datetime; now=datetime.datetime.now(datetime.timezone.utc).astimezone(); print((now-datetime.timedelta(hours=1)).isoformat())' 2>/dev/null && return 0
    elif command -v python3 >/dev/null 2>&1; then
        python3 -c 'import datetime; now=datetime.datetime.now(datetime.timezone.utc).astimezone(); print((now-datetime.timedelta(hours=1)).isoformat())' 2>/dev/null && return 0
    fi
    if date -v-1H '+%Y-%m-%dT%H:%M:%S%z' >/dev/null 2>&1; then
        date -v-1H '+%Y-%m-%dT%H:%M:%S%z'
        return 0
    fi
    if date -d '1 hour ago' '+%Y-%m-%dT%H:%M:%S%z' >/dev/null 2>&1; then
        date -d '1 hour ago' '+%Y-%m-%dT%H:%M:%S%z'
        return 0
    fi
    iso_timestamp
}

# ── Log Rotation ──────────────────────────────────────────────────────────────

rotate_logs() {
    if [[ ! -f "$LOG_FILE" ]]; then return; fi
    
    local size
    size=$(stat -f%z "$LOG_FILE" 2>/dev/null || stat -c%s "$LOG_FILE" 2>/dev/null || echo 0)
    
    if (( size >= MAX_LOG_SIZE )); then
        local base_name
        base_name="$(basename "$LOG_FILE")"
        local dir_name
        dir_name="$(dirname "$LOG_FILE")"
        
        for (( i=MAX_LOG_FILES; i>=1; i-- )); do
            if [[ -f "${dir_name}/${base_name}.${i}" ]]; then
                if (( i == MAX_LOG_FILES )); then
                    rm -f "${dir_name}/${base_name}.${i}"
                else
                    mv "${dir_name}/${base_name}.${i}" "${dir_name}/${base_name}.$((i+1))"
                fi
            fi
        done
        
        mv "$LOG_FILE" "${dir_name}/${base_name}.1"
        touch "$LOG_FILE"
        log_info "Log rotated (size: $((size/1024))KB)"
    fi
}

# ── Process Management ────────────────────────────────────────────────────────

port_in_use() {
    local port="${1:-18743}"
    if command -v lsof >/dev/null 2>&1; then
        lsof -nP -iTCP:"$port" -sTCP:LISTEN >/dev/null 2>&1
        return $?
    fi
    if command -v ss >/dev/null 2>&1; then
        ss -ltn 2>/dev/null | awk '{print $4}' | grep -E "[:\\.]${port}$" >/dev/null 2>&1
        return $?
    fi
    if command -v netstat >/dev/null 2>&1; then
        netstat -an 2>/dev/null | grep -E "[\\.:]${port}[[:space:]].*LISTEN" >/dev/null 2>&1
        return $?
    fi
    return 1
}

cleanup() {
    log_info "Shutdown initiated..."
    SHOULD_RUN=false
    
    if (( SERVER_PID > 0 )) && kill -0 "$SERVER_PID" 2>/dev/null; then
        log_info "Stopping server (PID: $SERVER_PID)..."
        kill -TERM "$SERVER_PID" 2>/dev/null
        
        local waited=0
        while kill -0 "$SERVER_PID" 2>/dev/null && (( waited < GRACEFUL_SHUTDOWN_TIMEOUT )); do
            sleep 1
            (( waited++ ))
        done
        
        if kill -0 "$SERVER_PID" 2>/dev/null; then
            log_warn "Server did not stop gracefully, forcing..."
            kill -KILL "$SERVER_PID" 2>/dev/null
        else
            log_info "Server stopped gracefully"
        fi
    elif [[ -f "$PID_FILE" ]]; then
        local stale_pid
        stale_pid=$(cat "$PID_FILE" 2>/dev/null)
        if [[ -n "$stale_pid" ]] && kill -0 "$stale_pid" 2>/dev/null; then
            log_info "Stopping stale server (PID: $stale_pid)..."
            kill -TERM "$stale_pid" 2>/dev/null
            sleep 1
            kill -KILL "$stale_pid" 2>/dev/null
        fi
    fi
    
    rm -f "$PID_FILE" "$LOCK_FILE"
    log_info "Engine shutdown complete"
}

trap cleanup SIGTERM SIGINT SIGHUP
trap 'log_info "Received SIGUSR1, initiating restart..."; force_restart' SIGUSR1

# ── Single Instance Lock ───────────────────────────────────────────────────────

acquire_lock() {
    if [[ -f "$LOCK_FILE" ]]; then
        local lock_pid
        lock_pid=$(cat "$LOCK_FILE" 2>/dev/null)
        
        if [[ -n "$lock_pid" ]] && kill -0 "$lock_pid" 2>/dev/null; then
            log_error "Another instance is running (PID: $lock_pid)"
            echo "Error: Another instance is running (PID: $lock_pid)"
            exit 2
        fi
        
        log_warn "Stale lock file found, removing..."
        rm -f "$LOCK_FILE"
    fi
    
    echo $$ > "$LOCK_FILE"
    chmod 644 "$LOCK_FILE" 2>/dev/null
}

release_lock() {
    rm -f "$LOCK_FILE"
}

# ── Orphan Cleanup ──────────────────────────────────────────────────────────────

cleanup_orphans() {
    log_info "Checking for orphaned uvicorn processes..."
    
    if ! command -v pgrep >/dev/null 2>&1; then
        log_info "pgrep not available; skipping orphan cleanup"
        return 0
    fi

    local orphans=0
    while IFS= read -r pid; do
        if [[ -n "$pid" ]] && (( pid != $$ )); then
            log_warn "Killing orphaned process (PID: $pid)"
            kill -TERM "$pid" 2>/dev/null
            sleep 1
            kill -KILL "$pid" 2>/dev/null
            (( orphans++ ))
        fi
    done < <(pgrep -f "uvicorn.*server:app.*${SERVER_PORT}" 2>/dev/null | grep -v $$)
    
    if (( orphans > 0 )); then
        log_info "Cleaned up $orphans orphaned process(es)"
    fi
}

# ── Server Lifecycle ────────────────────────────────────────────────────────────

start_server() {
    log_info "Starting server on ${SERVER_HOST}:${SERVER_PORT}..."
    
    local start_time
    start_time=$(date +%s)
    
    cd "$PROJECT_DIR"

    # Default to quiet logs: don't print a line for every request.
    # Set ACCESS_LOG=1 to re-enable access logs for debugging.
    local access_log_flag="--no-access-log"
    if [[ "${ACCESS_LOG:-0}" == "1" ]]; then
        access_log_flag="--access-log"
    fi
    
    # A restarted engine can still be closing its socket when the new one
    # starts. Failing on the first bind turns a planned restart into a dead
    # engine, so wait for the port and retry the start itself.
    local attempt
    for attempt in 1 2 3 4 5; do
        if port_in_use "$SERVER_PORT"; then
            log_warn "Port ${SERVER_PORT} still held; waiting for it to be released (attempt ${attempt})"
            sleep 2
            continue
        fi
        if start_server_once; then
            return 0
        fi
        log_warn "Server exited right after starting (attempt ${attempt})"
        sleep 2
    done
    SERVER_PID=0
    rm -f "$PID_FILE"
    log_error "Server would not stay up on port ${SERVER_PORT}"
    return 1
}

# Install a recorded downloader update before the engine starts, in a process
# that has not imported yt-dlp: that is what keeps an old core in memory from
# ever meeting new files on disk.
preflight_install() {
    local py="$PROJECT_DIR/.venv/bin/python"
    [ -x "$py" ] || py="$PYTHON_BIN"
    [ -x "$py" ] || return 0
    ( cd "$PROJECT_DIR" && "$py" -B "$ENGINE_DIR/preflight_install.py" ) >> "$LOG_FILE" 2>&1 || true
}

start_server_once() {
    local start_time
    start_time=$(date +%s)

    cd "$PROJECT_DIR"

    local access_log_flag="--no-access-log"
    if [[ "${ACCESS_LOG:-0}" == "1" ]]; then
        access_log_flag="--access-log"
    fi

    if [[ -x "$PROJECT_DIR/.venv/bin/python" ]]; then
        preflight_install
        "$PROJECT_DIR/.venv/bin/python" -m uvicorn server:app --app-dir "$ENGINE_DIR" \
            --host "$SERVER_HOST" \
            --port "$SERVER_PORT" \
            $access_log_flag \
            >> "$LOG_FILE" 2>&1 &
    else
        if command -v uv >/dev/null 2>&1; then
            preflight_install
            uv run --project "$PROJECT_DIR" uvicorn server:app --app-dir "$ENGINE_DIR" \
                --host "$SERVER_HOST" \
                --port "$SERVER_PORT" \
                $access_log_flag \
                >> "$LOG_FILE" 2>&1 &
        else
            log_error "No runnable environment found (missing .venv and uv)"
            echo "Error: Missing runnable environment. Run: uv sync --no-dev"
            return 1
        fi
    fi
    
    SERVER_PID=$!
    echo "$SERVER_PID" > "$PID_FILE"
    
    sleep 2
    
    if ! kill -0 "$SERVER_PID" 2>/dev/null; then
        log_error "Failed to start server"
        SERVER_PID=0
        rm -f "$PID_FILE"
        return 1
    fi
    
    local elapsed=$(( $(date +%s) - start_time ))
    log_info "Server started (PID: $SERVER_PID, elapsed: ${elapsed}s)"
    return 0
}

stop_server() {
    log_info "Stopping server (PID: $SERVER_PID)..."
    
    if (( SERVER_PID > 0 )) && kill -0 "$SERVER_PID" 2>/dev/null; then
        kill -TERM "$SERVER_PID" 2>/dev/null
        
        local waited=0
        while kill -0 "$SERVER_PID" 2>/dev/null && (( waited < GRACEFUL_SHUTDOWN_TIMEOUT )); do
            sleep 1
            (( waited++ ))
        done
        
        if kill -0 "$SERVER_PID" 2>/dev/null; then
            kill -KILL "$SERVER_PID" 2>/dev/null
        fi
    fi
    
    SERVER_PID=0
    rm -f "$PID_FILE"
}

# ── Health Monitoring ─────────────────────────────────────────────────────────

check_health() {
    local response
    local http_code

    local url="http://${SERVER_HOST}:${SERVER_PORT}/ping"
    if command -v curl >/dev/null 2>&1; then
        http_code=$(curl -s -o /dev/null -w "%{http_code}" \
            --connect-timeout "$HEALTH_CHECK_TIMEOUT" \
            --max-time "$HEALTH_CHECK_TIMEOUT" \
            "$url" 2>/dev/null || echo "000")
    elif [[ -x "$PROJECT_DIR/.venv/bin/python" ]]; then
        http_code=$("$PROJECT_DIR/.venv/bin/python" -c 'import sys, urllib.request, urllib.error
url=sys.argv[1]
timeout=float(sys.argv[2])
try:
    with urllib.request.urlopen(url, timeout=timeout) as r:
        print(getattr(r, "status", 200))
except urllib.error.HTTPError as e:
    print(e.code)
except Exception:
    print("000")' "$url" "$HEALTH_CHECK_TIMEOUT" 2>/dev/null || echo "000")
    elif command -v python3 >/dev/null 2>&1; then
        http_code=$(python3 -c 'import sys, urllib.request, urllib.error
url=sys.argv[1]
timeout=float(sys.argv[2])
try:
    with urllib.request.urlopen(url, timeout=timeout) as r:
        print(getattr(r, "status", 200))
except urllib.error.HTTPError as e:
    print(e.code)
except Exception:
    print("000")' "$url" "$HEALTH_CHECK_TIMEOUT" 2>/dev/null || echo "000")
    else
        # If we cannot health check, don't flap/restart.
        log_warn "Health check skipped (no curl/python3 available)"
        return 0
    fi
    
    if [[ "$http_code" == "200" ]]; then
        return 0
    else
        log_warn "Health check failed (HTTP: $http_code)"
        return 1
    fi
}

# ── Alert System ───────────────────────────────────────────────────────────────

create_alert() {
    local reason="$1"
    local restart_count="${2:-0}"
    
    cat > "$ALERT_FILE" << EOF
{
    "timestamp": "$(iso_timestamp)",
    "reason": "$reason",
    "restart_count": $restart_count,
    "hour_started": "$(iso_timestamp_hour_ago)",
    "message": "Engine is experiencing issues. Check engine.log for details."
}
EOF
    log_warn "Alert created: $reason"
}

clear_alert() {
    if [[ -f "$ALERT_FILE" ]]; then
        rm -f "$ALERT_FILE"
        log_info "Alert cleared - server stabilized"
    fi
}

# ── Restart Logic ──────────────────────────────────────────────────────────────

# The engine drops this marker just before it exits with the restart code, so
# the wrapper can tell "it asked to come back on a new downloader" apart from
# "it crashed". A planned restart gets no backoff and does not count against
# the hourly limit.
restart_marker() {
    # Ask Python where the engine writes it: the launcher and the engine must
    # agree on one path, and platform_paths owns that answer.
    "$PYTHON_BIN" -c "import sys; sys.path.insert(0, '$ENGINE_DIR'); import engine_restart, platform_paths; print(engine_restart.marker_path(platform_paths.state_dir()))" 2>/dev/null \
        || echo "$PROJECT_DIR/engine.restart"
}

restart_server() {
    local reason="${1:-health_check_failed}"
    local marker
    marker=$(restart_marker)
    local planned=""
    if [[ -f "$marker" ]]; then
        planned=$(cat "$marker" 2>/dev/null)
        rm -f "$marker"
        reason="self_restart: ${planned:-requested}"
        RESTART_DELAY=1
        log_info "Engine asked to restart itself ($reason); no backoff, not counted as a failure"
    else
        (( RESTART_COUNT++ ))
    fi
    
    local timestamp
    timestamp=$(date '+%Y-%m-%d %H:%M:%S')
    echo "$timestamp - Restart #$RESTART_COUNT (reason: $reason, delay: ${RESTART_DELAY}s)" >> "$RESTART_LOG"
    
    log_warn "Restarting server (reason: $reason, attempt: $RESTART_COUNT, delay: ${RESTART_DELAY}s)"
    
    stop_server
    
    if (( RESTART_DELAY < MAX_RESTART_DELAY )); then
        RESTART_DELAY=$(( RESTART_DELAY * 2 ))
        (( RESTART_DELAY > MAX_RESTART_DELAY )) && RESTART_DELAY=$MAX_RESTART_DELAY
    fi
    
    sleep "$RESTART_DELAY"
    
    if ! start_server; then
        log_error "Failed to restart server"
        (( RESTART_COUNT >= MAX_RESTARTS_PER_HOUR )) && {
            log_error "Restart limit exceeded, giving up"
            create_alert "restart_limit_exceeded" "$RESTART_COUNT"
            exit 4
        }
    fi
}

force_restart() {
    RESTART_DELAY=$INITIAL_RESTART_DELAY
    restart_server "manual_restart"
}

# ── Main Loop ─────────────────────────────────────────────────────────────────

main_loop() {
    log_info "Entering health monitoring loop..."
    
    while $SHOULD_RUN; do
        # Tick every second and look for a dead child on each tick: a planned
        # restart should come back in about a second, not after a full health
        # interval. The health probe itself still runs on its own interval.
        local waited=0
        while (( waited < HEALTH_CHECK_INTERVAL )); do
            sleep 1
            (( waited++ ))
            if (( SERVER_PID > 0 )) && ! kill -0 "$SERVER_PID" 2>/dev/null; then
                break
            fi
        done
        
        if ! $SHOULD_RUN; then break; fi
        
        if (( SERVER_PID == 0 )); then
            log_warn "No server process is running; starting one"
            RESTART_DELAY=$INITIAL_RESTART_DELAY
            restart_server "no_process"
            continue
        fi
        
        if (( SERVER_PID > 0 )) && ! kill -0 "$SERVER_PID" 2>/dev/null; then
            if [[ -f "$(restart_marker)" ]]; then
                # Planned: the engine finished an update and wants a new process.
                restart_server "self_restart"
            else
                log_warn "Server process died unexpectedly"
                RESTART_DELAY=$INITIAL_RESTART_DELAY
                restart_server "process_died"
            fi
            continue
        fi
        
        if check_health; then
            (( FAILURE_COUNT = 0 ))
            (( CONSECUTIVE_SUCCESSES++ ))
            log_debug "Health check passed (consecutive: $CONSECUTIVE_SUCCESSES)"
            
            if (( CONSECUTIVE_SUCCESSES >= 3 )); then
                clear_alert
                
                if (( RESTART_COUNT >= MAX_RESTARTS_PER_HOUR / 2 )); then
                    RESTART_COUNT=0
                    RESTART_DELAY=$INITIAL_RESTART_DELAY
                    log_info "Restart counter reset after stability"
                fi
            fi
        else
            (( FAILURE_COUNT++ ))
            CONSECUTIVE_SUCCESSES=0
            log_warn "Health check failed (attempt $FAILURE_COUNT/$MAX_RESTARTS_PER_HOUR)"
            
            if (( FAILURE_COUNT >= 3 )); then
                RESTART_DELAY=$INITIAL_RESTART_DELAY
                restart_server "health_check_failed"
            fi
        fi
        
        rotate_logs
    done
}

# ── Startup ────────────────────────────────────────────────────────────────────

show_help() {
    cat << EOF
SaveZone Engine Wrapper with Health Monitoring

Usage: ./launchers/linux/run_engine.sh [OPTIONS]

Options:
  --help       Show this help message
  --foreground Run in foreground (for debugging)

Environment Variables:
  HEALTH_CHECK_INTERVAL    Seconds between health checks (default: 30)
  HEALTH_CHECK_TIMEOUT     Seconds to wait for ping response (default: 5)
  MAX_RESTARTS_PER_HOUR    Max restarts before giving up (default: 5)
  SERVER_PORT              Server port (default: 18743)
  SERVER_HOST              Server host (default: 127.0.0.1)
  DEBUG                    Set to 1 for debug logging

Exit Codes:
  0   Clean exit
  1   Port already in use
  2   Already running (lock file exists)
  3   Failed to start server
  4   Restart limit exceeded
EOF
}

parse_args() {
    while [[ $# -gt 0 ]]; do
        case "$1" in
            --help|-h)
                show_help
                exit 0
                ;;
            --foreground|-f)
                FOREGROUND_MODE=true
                ;;
            *)
                echo "Unknown option: $1"
                show_help
                exit 1
                ;;
        esac
        shift
    done
}

init() {
    mkdir -p "$LOG_DIR" 2>/dev/null
    
    rotate_logs
    
    log_info "=========================================="
    log_info "SaveZone Engine Wrapper v1.0"
    log_info "=========================================="
    log_info "Config: interval=${HEALTH_CHECK_INTERVAL}s, timeout=${HEALTH_CHECK_TIMEOUT}s, max_restarts=${MAX_RESTARTS_PER_HOUR}/hour"
    
    acquire_lock
    cleanup_orphans

    if port_in_use "$SERVER_PORT"; then
        log_error "Port already in use (${SERVER_HOST}:${SERVER_PORT})"
        echo "Error: Port already in use (${SERVER_HOST}:${SERVER_PORT})"
        exit 1
    fi
    
    if ! start_server; then
        log_error "Failed to start server"
        release_lock
        exit 3
    fi
    
    log_info "Engine ready"
}

# ── Entry Point ────────────────────────────────────────────────────────────────

parse_args "$@"

# When invoked by a service manager (launchd plist sets ENGINE_MODE=service),
# we must stay in the foreground so the supervisor can track the real process.
if [[ "${ENGINE_MODE:-}" == "service" ]]; then
    FOREGROUND_MODE=true
fi
init

if $FOREGROUND_MODE; then
    log_info "Running in foreground mode"
    main_loop
else
    log_info "Running in background mode"
    (
        main_loop
        release_lock
    ) &

    wrapper_pid=$!
    # Keep the lock file pointing at the actual long-lived wrapper PID (not the parent that exits).
    echo "$wrapper_pid" > "$LOCK_FILE" 2>/dev/null || true

    disown "$wrapper_pid" 2>/dev/null || disown
    echo "Engine started in background (wrapper PID: $wrapper_pid, server PID: $SERVER_PID)"
    exit 0
fi
