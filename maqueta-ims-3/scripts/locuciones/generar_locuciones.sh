#!/bin/bash
# generar_locuciones.sh — regraba las locuciones del IVR y del buzón con voz neural.
#
# Motor: Piper TTS (https://github.com/rhasspy/piper, MIT), red neuronal VITS que
# corre en CPU y sin conexión: los textos no salen del equipo. Voz por defecto
# es_MX-claude-high (femenina, español latinoamericano neutro); alternativa
# es_AR-daniela-high. Modelos: huggingface.co/rhasspy/piper-voices (v1.0.0).
#
# Salida: PCM16 8 kHz mono (formato de reproducción de FreeSWITCH, sin
# transcodificar), banda telefónica 120-3600 Hz, 200 ms de silencio inicial y
# pico normalizado a -3 dBFS.
#
# Uso: bash scripts/locuciones/generar_locuciones.sh [voz] [dir_salida]
#   dir_salida por defecto: freeswitch/audio (ivr_bienvenida.wav va a freeswitch/)
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VOZ="${1:-es_MX-claude-high}"
OUT="$(cd "${2:-$HERE/../../freeswitch/audio}" && pwd)"
WORK="$(mktemp -d)"; trap 'rm -rf "$WORK"' EXIT
cp "$HERE/textos.txt" "$WORK/"
case "$VOZ" in
  es_MX-claude-high)  RUTA=es_MX/claude/high ;;
  es_AR-daniela-high) RUTA=es_AR/daniela/high ;;
  es_MX-ald-medium)   RUTA=es_MX/ald/medium ;;
  *) echo "voz no soportada: $VOZ" >&2; exit 2 ;;
esac
cat > "$WORK/run.sh" <<SH
set -e
apt-get -qq update >/dev/null && apt-get -qq install -y --no-install-recommends python3 python3-venv curl ca-certificates sox >/dev/null
python3 -m venv /venv && /venv/bin/pip -q install piper-tts==1.2.0
B=https://huggingface.co/rhasspy/piper-voices/resolve/v1.0.0/es/$RUTA/$VOZ
curl -sfL -o /voz.onnx \$B.onnx && curl -sfL -o /voz.onnx.json \$B.onnx.json
while IFS='|' read -r n t; do
  [ -n "\$n" ] || continue
  echo "\$t" | /venv/bin/piper -m /voz.onnx --length-scale 1.08 --sentence-silence 0.35 -f /tmp/\$n.wav 2>/dev/null
  sox /tmp/\$n.wav -r 8000 -c 1 -b 16 /w/\$n.wav gain -6 highpass 120 lowpass 3600 pad 0.2 0.3 gain -n -3
done < /w/textos.txt
chown $(id -u):$(id -g) /w/*.wav
SH
docker run --rm --network host -v "$WORK":/w debian:bookworm-slim sh /w/run.sh
for f in "$WORK"/*.wav; do
  n=$(basename "$f")
  if [ "$n" = ivr_bienvenida.wav ]; then cp "$f" "$OUT/../$n"; else cp "$f" "$OUT/$n"; fi
  echo "$n"
done
