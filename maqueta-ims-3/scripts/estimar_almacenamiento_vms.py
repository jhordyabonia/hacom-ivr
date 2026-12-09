#!/usr/bin/env python3
"""estimar_almacenamiento_vms.py — dimensionamiento de almacenamiento del VMS.

Uso:  python3 scripts/estimar_almacenamiento_vms.py [--buzones 1000000] [--md]

Base medida en la maqueta (mod_voicemail, file-extension=wav):
  msg_20261006_012208.wav = 272 044 B para 17,0 s  ->  PCM16 8 kHz mono
  = 16 000 B/s + 44 B de cabecera WAV (ver interfaz/app.py, vms_messages()).
Límites configurados en freeswitch/conf/autoload_configs/voicemail.conf.xml:
  min-record-len = 3 s, max-record-len = 300 s, sin tope de mensajes por buzón.

Los escenarios de uso (mensajes guardados por buzón, duración media, saludos)
son SUPUESTOS: el RFP uVAS 2026 no fija perfil de tráfico ni retención del VMS.
"""
import argparse

WAV_HDR = 44
BLOCK = 4096                       # bloque típico ext4/xfs: cada fichero redondea
META_MSG = 512                     # fila voicemail_msgs (uuid, rutas, cid, flags)
META_BUZON = 2048                  # prefs del buzón + PIN + perfil IMS en el HSS

# Bytes por segundo de audio según formato de almacenamiento.
CODECS = {
    "WAV PCM16 8 kHz (actual)": 16000,
    "WAV G.711 8 bit": 8000,
    "Opus 16 kbit/s": 2000,
    "AMR-NB 12,2 kbit/s": 1600,    # 32 B por trama de 20 ms (RFC 4867 storage)
}

# (nombre, mensajes guardados por buzón en promedio, duración media s,
#  % buzones con saludo personal, duración saludo s)
ESCENARIOS = [
    ("Bajo", 2, 20, 0.20, 8),
    ("Medio", 5, 30, 0.30, 10),
    ("Alto", 10, 45, 0.50, 15),
    ("Techo de política", 20, 300, 1.00, 30),
]

REPLICA = 2.0                      # copia en 2 nodos/RAID1 (sin almacenamiento central)
HOLGURA = 1.30                     # 30 % libre para crecimiento y operación


def fichero(seg, bps):
    raw = WAV_HDR + seg * bps
    return -(-raw // BLOCK) * BLOCK   # redondeo al bloque del sistema de ficheros


def escenario(buzones, msgs, dur, pct_saludo, dur_saludo, bps):
    audio = buzones * msgs * fichero(dur, bps)
    saludos = buzones * pct_saludo * (fichero(dur_saludo, bps) + fichero(3, bps))  # + nombre
    meta = buzones * (META_BUZON + msgs * META_MSG)
    neto = audio + saludos + meta
    return neto, neto * REPLICA * HOLGURA


def gb(b):
    return b / 1e9


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--buzones", type=int, default=1_000_000)
    a = ap.parse_args()

    print("## Tamaño de un mensaje (por fichero, sin réplica)\n")
    print("| Duración | " + " | ".join(CODECS) + " |")
    print("|---|" + "---|" * len(CODECS))
    for s in (3, 17, 30, 60, 300):
        print("| %d s | " % s + " | ".join("%.0f KB" % (fichero(s, b) / 1e3) for b in CODECS.values()) + " |")

    print("\n## %s buzones — almacenamiento neto / provisionado (x%.0f réplica, +%d %% holgura)\n"
          % (f"{a.buzones:,}".replace(",", "."), REPLICA, round((HOLGURA - 1) * 100)))
    print("| Escenario | " + " | ".join(CODECS) + " |")
    print("|---|" + "---|" * len(CODECS))
    for nombre, m, d, ps, ds in ESCENARIOS:
        celdas = []
        for bps in CODECS.values():
            neto, prov = escenario(a.buzones, m, d, ps, ds, bps)
            celdas.append("%.0f GB / %.0f GB" % (gb(neto), gb(prov)))
        print("| %s (%d msg x %d s) | " % (nombre, m, d) + " | ".join(celdas) + " |")
    print("\nMetadatos (BD de buzones + HSS) incluidos: ~%.1f GB para %d buzones con 5 msg."
          % (gb(a.buzones * (META_BUZON + 5 * META_MSG)), a.buzones))


if __name__ == "__main__":
    main()
