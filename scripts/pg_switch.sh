#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
STATE_DIR="$REPO_ROOT/.dev"
STATE_FILE="$STATE_DIR/.brew_was_running"
DEFAULT_ENV_FILE="$REPO_ROOT/.env"
BREW_SERVICE_NAME="${BREW_SERVICE_NAME:-postgresql@16}"
DOCKER_BIN="${DOCKER_BIN:-docker}"
COLIMA_BIN="${COLIMA_BIN:-colima}"
PSQL_BIN="${PSQL_BIN:-psql}"

log_info() {
  printf '[INFO] %s\n' "$*"
}

log_warn() {
  printf '[WARN] %s\n' "$*" >&2
}

log_error() {
  printf '[ERROR] %s\n' "$*" >&2
}

fail() {
  log_error "$1"
  exit "${2:-1}"
}

command_exists() {
  command -v "$1" >/dev/null 2>&1
}

ensure_state_dir() {
  mkdir -p "$STATE_DIR"
}

brew_service_status() {
  if ! command_exists brew; then
    echo "missing"
    return
  fi
  local status
  status=$(brew services list 2>/dev/null | awk -v svc="$BREW_SERVICE_NAME" '$1 == svc {print $2}')
  if [[ -z "$status" ]]; then
    echo "absent"
  else
    echo "$status"
  fi
}

stop_brew_postgres() {
  if ! command_exists brew; then
    log_warn "Homebrew not found; cannot stop $BREW_SERVICE_NAME."
    return
  fi
  local status
  status=$(brew_service_status)
  if [[ "$status" != "started" ]]; then
    log_info "Homebrew $BREW_SERVICE_NAME service already $status."
    return
  fi
  log_info "Stopping Homebrew service $BREW_SERVICE_NAME to free :5432..."
  if ! brew services stop "$BREW_SERVICE_NAME" >/dev/null; then
    fail "Failed to stop Homebrew service $BREW_SERVICE_NAME."
  fi
  log_info "Homebrew service $BREW_SERVICE_NAME stopped."
}

start_brew_postgres() {
  if ! command_exists brew; then
    log_warn "Homebrew not found; cannot start $BREW_SERVICE_NAME."
    return
  fi
  log_info "Starting Homebrew service $BREW_SERVICE_NAME..."
  if ! brew services start "$BREW_SERVICE_NAME" >/dev/null; then
    fail "Failed to start Homebrew service $BREW_SERVICE_NAME."
  fi
  log_info "Homebrew service $BREW_SERVICE_NAME started."
}

ensure_docker_running() {
  if ! command_exists "$DOCKER_BIN"; then
    fail "Docker CLI ($DOCKER_BIN) not found. Install Docker Desktop or Colima."
  fi
  if "$DOCKER_BIN" info >/dev/null 2>&1; then
    log_info "Docker daemon is reachable."
    return
  fi
  if command_exists "$COLIMA_BIN"; then
    log_warn "Docker daemon unavailable; attempting '$COLIMA_BIN start'..."
    if "$COLIMA_BIN" start >/dev/null 2>&1; then
      if "$DOCKER_BIN" info >/dev/null 2>&1; then
        log_info "Colima started Docker-compatible daemon."
        return
      fi
    fi
    fail "Colima could not start a Docker daemon; start Docker Desktop manually."
  fi
  fail "Docker daemon unreachable. Start Docker Desktop or install Colima."
}

store_brew_state_if_needed() {
  ensure_state_dir
  if [[ -f "$STATE_FILE" ]]; then
    local stored
    stored=$(<"$STATE_FILE") || true
    log_info "Existing brew state already recorded: ${stored:-unknown}."
    echo "${stored:-unknown}"
    return
  fi
  local state="$1"
  printf '%s\n' "$state" >"$STATE_FILE"
  log_info "Captured brew state before switching: $state."
  echo "$state"
}

start_stack_switch() {
  local current_status
  current_status=$(brew_service_status)
  store_brew_state_if_needed "$current_status" >/dev/null
  stop_brew_postgres
  ensure_docker_running
  log_info "Port 5432 is now reserved for docker-compose postgres."
}

stop_stack_switch() {
  if [[ ! -f "$STATE_FILE" ]]; then
    log_info "No recorded brew state (.dev/.brew_was_running missing); nothing to restore."
    return
  fi
  local previous_state
  previous_state=$(<"$STATE_FILE") || true
  rm -f "$STATE_FILE"
  if [[ "$previous_state" == "started" ]]; then
    start_brew_postgres
  else
    log_info "Recorded brew state was '$previous_state'; skipping restart."
  fi
}

detect_psql_bin() {
  if command_exists "$PSQL_BIN"; then
    echo "$PSQL_BIN"
    return
  fi
  for candidate in /opt/homebrew/bin/psql /usr/local/bin/psql; do
    if [[ -x "$candidate" ]]; then
      echo "$candidate"
      return
    fi
  done
  fail "psql binary not found. Set PSQL_BIN to override."
}

init_local_db() {
  local psql_bin
  psql_bin=$(detect_psql_bin)
  log_info "Using psql at $psql_bin for local bootstrap."
  if ! "$psql_bin" -Atqc "SELECT 1" postgres >/dev/null 2>&1; then
    log_warn "Cannot connect to local postgres via '$psql_bin postgres'. Is brew postgres running?"
  fi
  if ! "$psql_bin" -Atqc "SELECT 1 FROM pg_roles WHERE rolname='svarok'" postgres | grep -q 1; then
    log_info "Creating role svarok..."
    "$psql_bin" -v ON_ERROR_STOP=1 -c "CREATE ROLE svarok LOGIN PASSWORD 'svarok';" postgres >/dev/null
  else
    log_info "Role svarok already exists."
  fi
  if ! "$psql_bin" -Atqc "SELECT 1 FROM pg_database WHERE datname='svarok'" postgres | grep -q 1; then
    log_info "Creating database svarok owned by svarok..."
    "$psql_bin" -v ON_ERROR_STOP=1 -c "CREATE DATABASE svarok OWNER svarok;" postgres >/dev/null
  else
    log_info "Database svarok already exists."
  fi
  log_info "Local brew postgres is ready for svarok role/database."
}

print_lsof_owner() {
  if ! command_exists lsof; then
    log_warn "lsof not available; cannot inspect port 5432 ownership."
    return
  fi
  log_info "Port 5432 listeners (via lsof):"
  if ! lsof -nP -iTCP:5432 -sTCP:LISTEN; then
    log_warn "No listeners detected on port 5432 or lsof requires privileges."
  fi
}

print_brew_status() {
  local status
  status=$(brew_service_status)
  log_info "Homebrew $BREW_SERVICE_NAME status: $status"
}

run_pg_isready() {
  if ! command_exists pg_isready; then
    log_warn "pg_isready not found in PATH."
    return
  fi
  if pg_isready -h localhost -p 5432; then
    log_info "pg_isready reports PostgreSQL is accepting connections on 5432."
  else
    log_warn "pg_isready reports PostgreSQL on 5432 is unavailable."
  fi
}

print_database_url() {
  local effective_env
  if [[ -n "${DATABASE_URL:-}" ]]; then
    echo "DATABASE_URL (env): $DATABASE_URL"
    return
  fi
  if [[ -n "${ENV_FILE:-}" ]]; then
    local candidate="$ENV_FILE"
    if [[ -f "$candidate" ]]; then
      effective_env="$candidate"
    elif [[ -f "$REPO_ROOT/$candidate" ]]; then
      effective_env="$REPO_ROOT/$candidate"
    fi
  fi
  if [[ -z "$effective_env" && -f "$DEFAULT_ENV_FILE" ]]; then
    effective_env="$DEFAULT_ENV_FILE"
  fi
  if [[ -n "$effective_env" ]]; then
    local line
    line=$(grep -E '^DATABASE_URL=' "$effective_env" | tail -n 1 || true)
    if [[ -n "$line" ]]; then
      echo "DATABASE_URL ($effective_env): ${line#DATABASE_URL=}"
      return
    fi
  fi
  echo "DATABASE_URL: <not set>"
}

sanity_report() {
  print_lsof_owner
  print_brew_status
  run_pg_isready
  print_database_url
}

usage() {
  cat <<USAGE
Usage: $(basename "$0") <start|stop|init-local|sanity>
USAGE
}

main() {
  local cmd="${1:-}"
  case "$cmd" in
    start)
      start_stack_switch
      ;;
    stop)
      stop_stack_switch
      ;;
    init-local)
      init_local_db
      ;;
    sanity)
      sanity_report
      ;;
    *)
      usage
      exit 1
      ;;
  esac
}

main "$@"
