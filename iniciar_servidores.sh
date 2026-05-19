#!/bin/bash
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"

echo ""
echo "  ================================================="
echo "   JOGO DA FORCA — Servidores S1 + S2 (Python)"
echo "  ================================================="
echo ""

if ! command -v python3 &>/dev/null && ! command -v python &>/dev/null; then
  echo "  ❌ Python não encontrado. Instale em: https://python.org"
  exit 1
fi

PYTHON=$(command -v python3 || command -v python)
echo "  ✅ $($PYTHON --version)"
echo ""

LOCAL_IP=$(hostname -I 2>/dev/null | awk '{print $1}' || ipconfig getifaddr en0 2>/dev/null || echo "SEU_IP")

echo "  Iniciando Servidor S1 (porta 8080)..."
$PYTHON "$SCRIPT_DIR/server/server.py" 8080 S1 8081 &
PID1=$!
sleep 1

echo "  Iniciando Servidor S2 (porta 8081)..."
$PYTHON "$SCRIPT_DIR/server/server.py" 8081 S2 8080 &
PID2=$!

echo ""
echo "  🎮 Servidores rodando!"
echo ""
echo "  ▸ Na mesma máquina : http://localhost:8080"
echo "  ▸ Outros na rede   : http://$LOCAL_IP:8080"
echo ""
echo "  Pressione Ctrl+C para encerrar."
echo ""

trap "kill $PID1 $PID2 2>/dev/null; echo 'Encerrado.'" EXIT INT TERM
wait
