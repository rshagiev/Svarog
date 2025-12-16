#!/usr/bin/env bash

set -euo pipefail

MODEL="${SVAROK_OLLAMA_MODEL:-llama3.2}"
HOST="${SVAROK_OLLAMA_HOST:-127.0.0.1}"
PORT="${SVAROK_OLLAMA_PORT:-11434}"
CHAT_URL="http://${HOST}:${PORT}/v1/chat/completions"

if ! command -v curl >/dev/null 2>&1; then
  echo "curl is required" >&2
  exit 1
fi

if ! command -v ollama >/dev/null 2>&1; then
  if command -v brew >/dev/null 2>&1; then
    echo "▶️  Installing ollama via brew..."
    brew install ollama
  else
    echo "ollama not found and brew is not available. Install Ollama manually: https://ollama.com" >&2
    exit 1
  fi
fi

if ! curl -sf "http://${HOST}:${PORT}/api/tags" >/dev/null 2>&1; then
  echo "▶️  Starting ollama server..."
  nohup ollama serve >/tmp/ollama-serve.log 2>&1 &
  disown || true
  for _ in $(seq 1 30); do
    if curl -sf "http://${HOST}:${PORT}/api/tags" >/dev/null 2>&1; then
      break
    fi
    sleep 0.5
  done
fi

echo "▶️  Pulling model: ${MODEL}"
ollama pull "${MODEL}" >/dev/null

echo "▶️  Smoke: direct OpenAI-compatible request to Ollama"
curl -sf "${CHAT_URL}" \
  -H "Content-Type: application/json" \
  -d "$(cat <<JSON
{
  "model": "${MODEL}",
  "messages": [
    {"role": "user", "content": "Скажи 'OK' одним словом."}
  ],
  "temperature": 0
}
JSON
)" | python3 -c 'import json,sys; body=json.load(sys.stdin); print((body.get("choices") or [{}])[0].get("message",{}).get("content","").strip() or body)'

echo "▶️  Smoke: Svarog harness (services/gateway/llm.py) against Ollama"
python3 - <<PY
import os
from services.gateway.llm import ChatLLMMessage, ChatLLMRequest, run_chat_llm

os.environ["SVAROK_LLM_MODE"] = "provider"
os.environ["SVAROK_LLM_API_KEY"] = "local-dummy"
os.environ["SVAROK_LLM_API_URL"] = "${CHAT_URL}"
os.environ["SVAROK_LLM_MODEL"] = "${MODEL}"
os.environ["SVAROK_LLM_TIMEOUT"] = "60"

req = ChatLLMRequest(
    persona_key="generic",
    messages=[ChatLLMMessage(role="user", content="Скажи 'OK' одним словом.")],
    system_prompt="Ответь одним словом: OK",
)
resp = run_chat_llm(req)
print("ok=", resp.ok, "mode=", resp.llm_mode, "fallback=", resp.used_fallback)
print(resp.content.strip()[:200])
PY

echo "✅  Done. Configure .env.local like:"
echo "SVAROK_LLM_MODE=provider"
echo "SVAROK_LLM_API_KEY=local-dummy"
echo "SVAROK_LLM_MODEL=${MODEL}"
echo "SVAROK_LLM_API_URL=${CHAT_URL}"
