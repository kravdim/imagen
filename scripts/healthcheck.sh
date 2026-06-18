#!/bin/bash
# Health check: проверяет ComfyUI + Telegram connectivity
# Использование: bash scripts/healthcheck.sh

set -e

# Загружаем .env если есть
if [ -f .env ]; then
    set -a
    # shellcheck disable=SC1091
    source .env
    set +a
fi

COMFYUI_URL="${IMAGEN_COMFYUI_BASE_URL:-http://192.168.78.100:8188}"
TIMEOUT=5

echo "=== Health check for imagen bot ==="
echo ""

# 1. ComfyUI
echo "1. ComfyUI @ $COMFYUI_URL"
CHECKPOINTS=$(curl -s -m "$TIMEOUT" "$COMFYUI_URL/models/checkpoints" 2>&1)
if [ $? -eq 0 ] && echo "$CHECKPOINTS" | grep -q "flux"; then
    echo "   ✅ ComfyUI responds"
    echo "   Checkpoints: $(echo "$CHECKPOINTS" | python3 -c "import json, sys; data = json.load(sys.stdin); print(', '.join(data))" 2>/dev/null || echo "$CHECKPOINTS")"
else
    echo "   ❌ ComfyUI unreachable or no flux checkpoints"
    echo "   Response: $CHECKPOINTS"
    exit 1
fi
echo ""

# 2. Telegram API
echo "2. Telegram API"
if [ -z "$IMAGEN_TELEGRAM_BOT_TOKEN" ] || [ "$IMAGEN_TELEGRAM_BOT_TOKEN" = "DEV_TOKEN_REPLACE_ME" ]; then
    echo "   ⚠️  TELEGRAM_BOT_TOKEN not set (or still placeholder)"
    echo "   Set in .env to enable Telegram checks"
else
    ME=$(curl -s -m "$TIMEOUT" "https://api.telegram.org/bot${IMAGEN_TELEGRAM_BOT_TOKEN}/getMe" 2>&1)
    if echo "$ME" | grep -q '"ok":true'; then
        BOT_NAME=$(echo "$ME" | python3 -c "import json, sys; print(json.load(sys.stdin)['result']['username'])" 2>/dev/null)
        echo "   ✅ Telegram bot @${BOT_NAME} is alive"
    else
        echo "   ❌ Telegram getMe failed: $ME"
        exit 1
    fi
fi
echo ""

# 3. Storage paths
echo "3. Storage"
for VAR in IMAGEN_DB_PATH IMAGEN_OUTPUT_DIR IMAGEN_LOG_DIR; do
    PATH_VAL=$(eval echo "${!VAR}")
    if [ -z "$PATH_VAL" ]; then continue; fi
    PATH_EXPANDED=$(eval echo "$PATH_VAL")
    if [ -d "$PATH_EXPANDED" ] || mkdir -p "$PATH_EXPANDED" 2>/dev/null; then
        echo "   ✅ $VAR = $PATH_EXPANDED (writable)"
    else
        echo "   ❌ $VAR = $PATH_EXPANDED (not writable)"
        exit 1
    fi
done
echo ""

echo "=== All checks passed ==="
