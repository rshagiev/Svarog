#!/usr/bin/env bash
set -Eeuo pipefail
IFS=$'\n\t'

# dump.sh v3.0 (Svarok edition)
# Генерирует структурированный архитектурный дамп для LLM/ревью.
# Поддерживает full/architectural режимы, фокус по сервису и подключение документации.

# ===== Config =====
OUT_FILE="SVAROK_DUMP.txt"
PROJECT_CONTEXT="Svarok G1 • PG-first ingestion & detections platform"
CORE_HEAD_LINES=160
SIGNATURES_FALLBACK=true

THREAT_MODEL_FILE="docs/security/threat-model.md"
if [[ ! -f "$THREAT_MODEL_FILE" && -f "docs/threat-model.md" ]]; then
  THREAT_MODEL_FILE="docs/threat-model.md"
fi

CORE_FILES_HEAD=(
  "README.md"
  "docs/runbooks/demo_script.md"
  "docs/runbooks/backout_plan.md"
  "$THREAT_MODEL_FILE"
  "docs/ADRs/ADR-0001-architecture.md"
  "docs/ADRs/ADR-0003-pg-only-observability.md"
  "docs/API/openapi-v1.yaml"
  "Makefile"
  "scripts/dev_up.sh"
  "scripts/migrate.sh"
  "scripts/seed_demo.sh"
  "services/gateway/ingest.py"
  "services/gateway/api.py"
  "services/leshiy/api.py"
  "services/svarok/api.py"
  "infra/compose/docker-compose.yml"
)

CORE_FILES_FULL=(
  "services/lib/app_factory.py"
  "services/lib/db.py"
  "services/lib/logging.py"
  "configs/logging.yaml"
  "configs/policies/pol-preset-balanced.json"
  "configs/policies/pol-preset-permissive.json"
  "configs/policies/pol-preset-strict.json"
  "configs/policies/pol-preset-docx_default.json"
  "configs/policies/pol-preset-chat_input_default.json"
  "configs/policies/pol-preset-chat_output_default.json"
  "configs/policies/pol-preset-file_vet_default.json"
  "alembic.ini"
)

DEFAULT_EXCLUDE=(
  ".git"
  ".mypy_cache"
  ".pytest_cache"
  ".ruff_cache"
  ".venv"
  "__pycache__"
  "*.pyc"
  "*.pyo"
  ".DS_Store"
  "htmlcov"
  "dist"
  "build"
  ".idea"
  ".vscode"
)

# ===== Args =====
FOCUS_MODULE=""
FULL_DUMP=false
INCLUDE_DOCS=false
QUIET=false
DEBUG_MODE=false

while [[ $# -gt 0 ]]; do
  case "${1:-}" in
    -o|--out) OUT_FILE="${2:?Missing value for $1}"; shift 2 ;;
    -f|--focus) FOCUS_MODULE="${2:?Missing value for $1}"; shift 2 ;;
    --full) FULL_DUMP=true; shift 1 ;;
    --include-docs) INCLUDE_DOCS=true; shift 1 ;;
    -q|--quiet) QUIET=true; shift 1 ;;
    -d|--debug) DEBUG_MODE=true; shift 1 ;;
    *) echo "[dump.sh] Unknown arg: ${1:-<empty>}" >&2; exit 1 ;;
  esac
done

# ===== Debug / trap =====
LOG_PREFIX="[dump.sh]"
log()   { if [[ "$QUIET" == false ]]; then echo "${LOG_PREFIX} $*" >&2; fi; }
warn()  { echo "${LOG_PREFIX} [WARN] $*" >&2; }
die()   { echo "${LOG_PREFIX} [ERROR] $*" >&2; exit 1; }

on_err() {
  local ec=$?
  local ln="${BASH_LINENO[0]:-${LINENO}}"
  echo "${LOG_PREFIX} FAILED at line ${ln} running: '${BASH_COMMAND:-<unknown>}' (exit ${ec})" >&2
  exit "$ec"
}
trap on_err ERR

if [[ "$DEBUG_MODE" == true ]]; then
  export PS4='+ [${BASH_SOURCE##*/}:${LINENO}] '
  set -x
  log "DEBUG mode enabled"
fi

# ===== Utils =====
get_size() {
  local file_path="${1:-}"
  [[ -n "$file_path" ]] || { echo "0"; return; }
  if stat -f%z "$file_path" >/dev/null 2>&1; then stat -f%z "$file_path"
  else stat -c%s "$file_path" 2>/dev/null || wc -c <"$file_path"
  fi
}

sha256_of() {
  local file_path="${1:-}"
  [[ -n "$file_path" ]] || { echo "-"; return; }
  if command -v sha256sum >/dev/null 2>&1; then sha256sum "$file_path" | awk '{print $1}'
  else shasum -a 256 "$file_path" | awk '{print $1}'
  fi
}

mime_of() {
  local file_path="${1:-}"
  [[ -n "$file_path" ]] || { echo "application/octet-stream"; return; }
  if command -v file >/dev/null 2>&1; then file -b --mime-type "$file_path" 2>/dev/null || echo "application/octet-stream"
  else echo "application/octet-stream"
  fi
}

is_text() {
  local file_path="${1:-}"; [[ -n "$file_path" ]] || return 1
  local m; m="$(mime_of "$file_path")"
  [[ "$m" == text/* ]] && return 0
  case "$m" in
    application/json|application/xml|application/x-sh|application/x-shellscript|application/javascript|application/x-toml|application/yaml|application/x-yaml|image/svg+xml|inode/x-empty) return 0 ;;
  esac
  return 1
}

print_section() {
  local title="${1:-}"
  [[ -n "$title" ]] || title="[section]"
  echo ""
  echo "================================================================================"
  echo "--- $title ---"
  echo "================================================================================"
}

print_file_header() {
  local fp="${1:-}"
  [[ -n "$fp" ]] || fp="[unknown]"
  echo ""
  echo "FILE: $fp"
  echo "--------------------------------------------------------------------------------"
}

redact_stream() {
  if command -v perl >/dev/null 2>&1; then
    perl -pe 's/([A-Za-z0-9_]*(KEY|SECRET|TOKEN|PASSWORD|PASS|PWD|API|WEBHOOK|AUTH)[A-Za-z0-9_]*)\s*=\s*["'\''`]?[^"'\''#\s]+["'\''`]?/\1=... [REDACTED]/gi;
              s/(Bearer\s+)[A-Za-z0-9\.\-_]+/${1}... [REDACTED]/g;
              s/("?(api|secret|token|password|key)"?\s*:\s*")([^"]+)(")/$1... [REDACTED]$4/gi;'
  else
    sed -E 's/^([A-Za-z0-9_]+)\s*=\s*.*/\1=... [REDACTED]/'
  fi
}

safe_cat() {
  local f="${1:-}"
  if [[ -z "$f" ]]; then
    cat
    return 0
  fi
  if [[ "$(basename "$f")" == ".env" || "$f" =~ (secrets?|secret|token|apikey|api_key|config\.ya?ml|config\.json)$ ]]; then
    redact_stream < "$f"
  else
    cat "$f"
  fi
}

print_signatures() {
  local f="${1:-}"; [[ -n "$f" ]] || return 0
  is_text "$f" || return 0
  if command -v rg >/dev/null 2>&1; then
    rg -n '^\s*(class\s+\w+|async\s+def\s+\w+|def\s+\w+)\s*\(' "$f" || true
  else
    grep -nE '^\s*(class[[:space:]]+[A-Za-z_][A-Za-z0-9_]*|async[[:space:]]+def[[:space:]]+[A-Za-z_][A-Za-z0-9_]*|def[[:space:]]+[A-Za-z_][A-Za-z0-9_]*)\s*\(' "$f" || true
  fi
}

looks_core_contract() {
  local p="${1:-}"
  [[ "$p" == services/lib/* ]] && return 0
  [[ "$p" == */ingest.py ]] && return 0
  [[ "$p" == */pipeline* ]] && return 0
  [[ "$p" == */detector* ]] && return 0
  [[ "$p" == */models.py ]] && return 0
  [[ "$p" == */policies/* ]] && return 0
  return 1
}

# ===== Sections =====
section_project_index() {
  echo "Project index:"
  echo "Top-level directories (files count):"
  LC_ALL=C find . -mindepth 1 -maxdepth 1 -type d \( -name ".git" -o -name ".venv" -o -name "__pycache__" \) -prune -o -type d -print \
    | sed 's#^\./##' \
    | while read -r d; do
        [[ -z "$d" ]] && continue
        cnt=$(find "$d" -type f -not -path "*/.git/*" 2>/dev/null | wc -l | tr -d ' ' || echo 0)
        printf "  %s: %s\n" "$d" "$cnt"
      done || true
  echo ""
  echo "Ingestion stack summary:"
  if [[ -d services ]]; then
    local svc_cnt; svc_cnt=$(LC_ALL=C find services -mindepth 1 -maxdepth 1 -type d | wc -l | tr -d ' ')
    echo "  services/: ${svc_cnt} modules"
  fi
  if [[ -d scripts ]]; then
    local script_cnt; script_cnt=$(find scripts -maxdepth 1 -type f -name "*.py" | wc -l | tr -d ' ')
    echo "  scripts/*.py: ${script_cnt}"
  fi
  if [[ -d tests ]]; then
    local test_cnt; test_cnt=$(find tests -type f -name "test_*.py" | wc -l | tr -d ' ')
    echo "  tests/test_*.py: ${test_cnt}"
  fi
}

section_git_meta() {
  echo "Git meta:"
  if git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
    local has_head=true
    if ! git rev-parse --verify HEAD >/dev/null 2>&1; then
      has_head=false
    fi
    echo "  branch: $(git rev-parse --abbrev-ref HEAD 2>/dev/null || echo '-')"
    $has_head && echo "  head:   $(git rev-parse HEAD 2>/dev/null || echo '-')" || echo "  head:   [no commits]"
    local desc; desc=$(git describe --tags --always 2>/dev/null || true)
    [[ -n "$desc" && "$has_head" == true ]] && echo "  tag/desc: $desc"
    local status; status=$(git status -sb 2>/dev/null || true)
    [[ -n "$status" ]] && { echo "  status:"; echo "$status" | sed 's/^/    /'; }
  else
    echo "  [not a git repo]"
  fi
}

section_alembic() {
  echo "Alembic:"
  if [[ -d "alembic/versions" ]]; then
    echo "  Migration files:"
    LC_ALL=C ls -1 "alembic/versions/" | LC_ALL=C sort | sed 's/^/    /'
    echo ""
    echo "  Revision graph (revision <- down_revision):"
    awk 'BEGIN{rev="";down=""}
         /revision\s*=\s*/{ rev=$3; gsub(/["'\'' ,]/,"",rev) }
         /down_revision\s*=\s*/{ down=$3; gsub(/["'\'' ,]/,"",down); printf("    %s <- %s\n", rev, (down==""||down=="None")?"None":down) }' alembic/versions/*.py 2>/dev/null | LC_ALL=C sort || true
  else
    echo "  [alembic/versions not found]"
  fi
}

section_service_matrix() {
  echo "Service matrix:"
  if [[ ! -d services ]]; then
    echo "  [services directory missing]"
    return
  fi
  LC_ALL=C find services -mindepth 1 -maxdepth 1 -type d -not -name "__pycache__" \
    | sort \
    | while read -r svc; do
        local name="${svc#services/}"
        local py_cnt sloc test_cnt
        py_cnt=$(find "$svc" -type f -name "*.py" 2>/dev/null | wc -l | tr -d ' ' || echo 0)
        sloc=$(find "$svc" -type f -name "*.py" -print0 2>/dev/null | xargs -0 cat 2>/dev/null | wc -l | tr -d ' ' || echo 0)
        test_cnt=$(find tests -type f -name "*${name}*.py" 2>/dev/null | wc -l | tr -d ' ' || echo 0)
        printf "  %-12s | py:%4s | sloc:%6s | related tests:%3s\n" "$name" "$py_cnt" "$sloc" "$test_cnt"
      done || true
}

section_make_targets() {
  echo "Make targets:"
  if [[ -f Makefile ]]; then
    LC_ALL=C grep -E '^[a-zA-Z0-9_.-]+:' Makefile | cut -d':' -f1 | sort -u | sed 's/^/  /'
  else
    echo "  [Makefile missing]"
  fi
}

section_docs_overview() {
  echo "Docs overview:"
  if [[ -d docs ]]; then
    LC_ALL=C find docs -maxdepth 2 -type f \( -name "*.md" -o -name "*.yaml" -o -name "*.json" \) \
      | sort \
      | sed 's/^/  /'
  else
    echo "  [docs directory missing]"
  fi
}

section_detection_rules() {
  echo "Detection & policy surface:"
  if [[ -d configs/policies ]]; then
    for pol in configs/policies/*.json; do
      [[ -f "$pol" ]] || continue
      local size sha
      size=$(get_size "$pol")
      sha=$(sha256_of "$pol")
      printf "  %s (size=%s bytes, sha=%s)\n" "$pol" "$size" "$sha"
    done
  fi
  if [[ -f docs/canary_tags_registry.json ]]; then
    printf "  docs/canary_tags_registry.json (size=%s bytes)\n" "$(get_size docs/canary_tags_registry.json)"
  fi
  if [[ -d services/leshiy ]]; then
    echo ""
    echo "  Detector modules:"
    LC_ALL=C find services/leshiy -type f \( -name "*rule*.py" -o -name "*detector*.py" \) | sort | sed 's/^/    /' || true
  fi
}

section_env_templates() {
  echo ".env templates:"
  if [[ -f .env.sample ]]; then
    print_file_header ".env.sample"
    head -n 80 ".env.sample" | safe_cat
  else
    echo "  [.env.sample missing]"
  fi
}

section_infra_overview() {
  echo "Infra & tooling overview:"
  if [[ -f infra/compose/docker-compose.yml ]]; then
    printf "  docker-compose: infra/compose/docker-compose.yml (size=%s bytes)\n" "$(get_size infra/compose/docker-compose.yml)"
  fi
  if [[ -f Makefile ]]; then
    printf "  makefile targets tracked in Makefile (size=%s bytes)\n" "$(get_size Makefile)"
  fi
  if [[ -f alembic.ini ]]; then
    printf "  alembic.ini present (size=%s bytes)\n" "$(get_size alembic.ini)"
  fi
  if [[ -d scripts ]]; then
    local sh_scripts=()
    local py_scripts=()
    while IFS= read -r line; do
      [[ -z "$line" ]] && continue
      sh_scripts+=("$line")
    done < <(LC_ALL=C find scripts -maxdepth 1 -type f -name "*.sh" | sort || true)
    while IFS= read -r line; do
      [[ -z "$line" ]] && continue
      py_scripts+=("$line")
    done < <(LC_ALL=C find scripts -maxdepth 1 -type f -name "*.py" | sort || true)
    if (( ${#sh_scripts[@]} )); then
      echo "  scripts/*.sh:"
      printf '    %s\n' "${sh_scripts[@]}"
    fi
    if (( ${#py_scripts[@]} )); then
      echo "  scripts/*.py:"
      printf '    %s\n' "${py_scripts[@]}"
    fi
  else
    echo "  [scripts directory missing]"
  fi
}

section_tests_overview() {
  echo "Test suites overview:"
  if [[ ! -d tests ]]; then
    echo "  [tests directory missing]"
    return
  fi
  local total
  total=$(find tests -type f -name "test_*.py" 2>/dev/null | wc -l | tr -d ' ')
  echo "  total python tests: ${total}"
  if [[ -d tests/e2e ]]; then
    echo "  tests/e2e:"
    LC_ALL=C find tests/e2e -maxdepth 1 -type f -name "*.py" | sort | sed 's/^/    /'
  fi
  if [[ -d tests/unit ]]; then
    echo "  tests/unit:"
    LC_ALL=C find tests/unit -maxdepth 2 -type f -name "*.py" | sort | sed 's/^/    /'
  fi
  if [[ -d tests/leshiy ]]; then
    echo "  tests/leshiy:"
    LC_ALL=C find tests/leshiy -type f -name "*.py" | sort | sed 's/^/    /'
  fi
}

print_file() {
  local f="${1:-}"
  local head_lines="${2:-0}"
  print_file_header "$f"
  if [[ -z "$f" || ! -f "$f" ]]; then
    echo "[file not found]"
    return
  fi
  if is_text "$f"; then
    if (( head_lines > 0 )); then
      head -n "$head_lines" "$f" | safe_cat
      echo ""
      echo "[TRUNCATED TO ${head_lines} LINES]"
      if [[ "$SIGNATURES_FALLBACK" == true ]]; then
        echo ""
        echo "[CONTRACT MAP (class/def)]:"
        print_signatures "$f"
      fi
    else
      safe_cat "$f"
    fi
  else
    echo "[BINARY FILE SKIPPED]"
    echo "MIME:   $(mime_of "$f")"
    echo "SIZE:   $(get_size "$f") bytes"
    echo "SHA256: $(sha256_of "$f")"
  fi
}

# ===== Generate =====
log "Start. full=${FULL_DUMP} focus='${FOCUS_MODULE}' include_docs=${INCLUDE_DOCS}"
: > "$OUT_FILE" || die "cannot create OUT_FILE: $OUT_FILE"

declare -a exclude_patterns=("${DEFAULT_EXCLUDE[@]}")
exclude_patterns+=( "$(basename "$OUT_FILE")" )
if [[ "$INCLUDE_DOCS" == false ]]; then
  exclude_patterns+=( "docs" )
fi
if [[ -f ".dumpignore" ]]; then
  while IFS= read -r line; do
    [[ "$line" =~ ^\s*# || -z "$line" ]] && continue
    exclude_patterns+=( "$line" )
  done < ".dumpignore"
fi

declare -a find_exclude_args=()
for pattern in "${exclude_patterns[@]}"; do
  find_exclude_args+=( -name "$pattern" -prune -o )
done

mode="architectural"
[[ "$FULL_DUMP" == true ]] && mode="full"
[[ -n "$FOCUS_MODULE" ]] && mode="architectural (focus: $FOCUS_MODULE)"
[[ "$INCLUDE_DOCS" == true ]] && mode="$mode (docs included)"

{
  echo "================================================================================"
  echo "PROJECT CONTEXT: ${PROJECT_CONTEXT}"
  echo "================================================================================"
  echo "Dump created (UTC): $(TZ=UTC date +%Y-%m-%dT%H:%M:%SZ)"
  echo "Mode: ${mode}"
  echo "Docs: $([[ "$INCLUDE_DOCS" == true ]] && echo included || echo excluded)"
} >> "$OUT_FILE"

if [[ "$FULL_DUMP" == true ]]; then
  log "Mode=full: dumping whole tree with exclusions"
  (
    print_section "PROJECT STRUCTURE (tree)"
    if command -v tree >/dev/null 2>&1; then
      tree_exclude_arg=$(IFS='|'; echo "${exclude_patterns[*]}")
      tree -a -I "$tree_exclude_arg" || find . "${find_exclude_args[@]}" -print | sed 's#^\./##'
    else
      find . "${find_exclude_args[@]}" -print | sed 's#^\./##'
    fi

    print_section "FILE CONTENTS"
    find . "${find_exclude_args[@]}" -type f -print0 | while IFS= read -r -d '' f; do
      print_file "$f" 0
    done || true
  ) >> "$OUT_FILE"
else
  log "Mode=architectural: curated slices"
  (
    print_section "LAYER 0: CONTRACTS & SCHEMA"
    section_project_index
    echo ""
    section_git_meta
    echo ""
    [[ -f pyproject.toml ]] && { print_file_header "pyproject.toml"; safe_cat "pyproject.toml"; echo ""; } || echo "[pyproject.toml missing]"
    [[ -f pytest.ini ]] && { print_file_header "pytest.ini"; safe_cat "pytest.ini"; echo ""; } || true
    section_alembic
    echo ""
    section_env_templates
    echo ""
    section_infra_overview
    echo ""
    section_make_targets
    echo ""
    section_service_matrix
    echo ""
    section_detection_rules
    echo ""
    section_tests_overview
    if [[ "$INCLUDE_DOCS" == true ]]; then
      echo ""
      section_docs_overview
    fi

    print_section "LAYER 1: ORCHESTRATION CORE (contracts & signatures)"
    for f in "${CORE_FILES_FULL[@]}"; do
      if [[ -f "$f" ]]; then
        print_file "$f" 0
      else
        echo "[missing: $f]"
      fi
    done
    for f in "${CORE_FILES_HEAD[@]}"; do
      if [[ -f "$f" ]]; then
        print_file "$f" "$CORE_HEAD_LINES"
      else
        echo "[missing: $f]"
      fi
    done

    print_section "LAYER 1b: AUTO-CONTRACTS (services/lib, ingest, policies)"
    if [[ -d services ]]; then
      LC_ALL=C find services -type f -name "*.py" | LC_ALL=C sort | while read -r py; do
        if looks_core_contract "$py"; then
          print_file "$py" 0
        fi
      done || true
    else
      echo "[services directory missing]"
    fi

    print_section "LAYER 2: FOCUS MODULE"
    if [[ -n "$FOCUS_MODULE" ]]; then
      declare -a focus_dirs=()
      declare -a focus_files=()
      declare -a focus_test_dirs=()
      local focus_glob="$FOCUS_MODULE"

      case "$FOCUS_MODULE" in
        gateway)
          focus_dirs+=( "services/gateway" )
          focus_files+=( "services/gateway/ingest.py" "services/gateway/api.py" "services/gateway/models.py" )
          focus_test_dirs+=( "tests/unit/gateway" )
          focus_files+=( "tests/unit/gateway/test_ingest_helper.py" )
          focus_glob="gateway"
          ;;
        leshiy)
          focus_dirs+=( "services/leshiy" )
          focus_files+=( "services/leshiy/models.py" )
          focus_test_dirs+=( "tests/unit/leshiy" )
          focus_glob="leshiy"
          ;;
        svarok)
          focus_dirs+=( "services/svarok" )
          focus_test_dirs+=( "tests/unit/svarok" )
          focus_files+=( "tests/unit/svarok/test_replay_format.py" )
          focus_glob="svarok"
          ;;
        ingest)
          focus_dirs+=( "services/gateway" "services/leshiy" "services/svarok" )
          focus_files+=( "tests/e2e/test_ingest_to_llm_flow.py" "tests/e2e/test_ingest_trace_replay.py" "tests/e2e/test_ingest_low_contrast_docx.py" )
          focus_glob="ingest"
          ;;
        infra)
          focus_dirs+=( "infra" "scripts" )
          focus_files+=( "scripts/dev_up.sh" "scripts/migrate.sh" "scripts/seed_demo.sh" "infra/compose/docker-compose.yml" )
          focus_glob="infra"
          ;;
        policies|detections)
          focus_dirs+=( "configs/policies" "docs" )
          focus_files+=( "docs/canary_tags_registry.json" "docs/threat-model.md" )
          focus_glob="policy"
          ;;
        tests)
          focus_dirs+=( "tests" )
          focus_glob="test"
          ;;
        *)
          [[ -d "services/${FOCUS_MODULE}" ]] && focus_dirs+=( "services/${FOCUS_MODULE}" )
          [[ -d "scripts/${FOCUS_MODULE}" ]] && focus_dirs+=( "scripts/${FOCUS_MODULE}" )
          [[ -d "tests/${FOCUS_MODULE}" ]] && focus_test_dirs+=( "tests/${FOCUS_MODULE}" )
          ;;
      esac

      if (( ${#focus_dirs[@]} )); then
        for fd in "${focus_dirs[@]}"; do
          if [[ -d "$fd" ]]; then
            find "$fd" "${find_exclude_args[@]}" -type f -print0 | while IFS= read -r -d '' f; do
              print_file "$f" 0
            done || true
          else
            echo "[$fd not found]"
          fi
        done
      else
        echo "[no matching focus directories]"
      fi

      if (( ${#focus_files[@]} )); then
        for ff in "${focus_files[@]}"; do
          if [[ -f "$ff" ]]; then
            print_file "$ff" 0
          fi
        done
      fi

      if (( ${#focus_test_dirs[@]} )); then
        for td in "${focus_test_dirs[@]}"; do
          if [[ -d "$td" ]]; then
            find "$td" "${find_exclude_args[@]}" -type f -print0 | while IFS= read -r -d '' f; do
              print_file "$f" 0
            done || true
          fi
        done
      fi

      if [[ -d "tests/e2e" ]]; then
        LC_ALL=C find "tests/e2e" -type f -name "*${focus_glob}*.py" | LC_ALL=C sort | while read -r ef; do
          print_file "$ef" 0
        done || true
      fi
    else
      echo "[Use -f <gateway|leshiy|svarok|ingest|infra|policies> to deep-dive]"
    fi
  ) >> "$OUT_FILE"
fi

# ===== Footer =====
SZ="$(LC_ALL=C du -h "$OUT_FILE" | awk '{print $1}')"
CHARS="$(LC_ALL=C wc -m <"$OUT_FILE" | awk '{print $1}')"
TOK_EST=$(( (CHARS + 3) / 4 ))
if (( TOK_EST >= 1000000000 )); then
  TOK_EST_HUMAN="$(awk -v n="$TOK_EST" 'BEGIN{ printf "%.1fB", n/1000000000 }')"
elif (( TOK_EST >= 1000000 )); then
  TOK_EST_HUMAN="$(awk -v n="$TOK_EST" 'BEGIN{ printf "%.1fM", n/1000000 }')"
elif (( TOK_EST >= 1000 )); then
  TOK_EST_HUMAN="$(awk -v n="$TOK_EST" 'BEGIN{ printf "%.1fK", n/1000 }')"
else
  TOK_EST_HUMAN="$TOK_EST"
fi
echo "Dump written: $OUT_FILE"
echo "Size: $SZ"
echo "Tokens (approx): ~${TOK_EST_HUMAN} (~${TOK_EST})"
log "Done."

# Usage hints:
# ./scripts/dump.sh --full
# ./scripts/dump.sh --full --include-docs
# ./scripts/dump.sh -f gateway
# ./scripts/dump.sh --include-docs -f ingest
