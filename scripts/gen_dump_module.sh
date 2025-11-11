#!/usr/bin/env bash
set -euo pipefail

INPUT=${1:-SVAROK_DUMP.txt}
OUTPUT=${2:-services/svarok/dump_snapshot.py}

if [[ ! -f "$INPUT" ]]; then
  echo "Input dump $INPUT not found" >&2
  exit 1
fi

mkdir -p "$(dirname "$OUTPUT")"
python - <<PY
from pathlib import Path
input_path = Path("$INPUT")
output_path = Path("$OUTPUT")
data = input_path.read_text(encoding="utf-8")
output_path.write_text(
    "\"\"\"Auto-generated dump snapshot.\"\"\"\nDUMP = '''{}'''\n".format(data.replace("'''", "\\'\\'\\'")),
    encoding="utf-8",
)
print(f"Written dump module to {output_path}")
PY
