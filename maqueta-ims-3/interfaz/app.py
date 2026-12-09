#!/usr/bin/env python3
"""Interfaz de operación de la maqueta Core IMS.

Backend Flask que usa el socket de Docker para:
  - estado de los contenedores / DNS / listeners SIP
  - prueba E2E (registro IMS + llamada al AS con IVR)
  - acciones (registrar UEs, llamada de prueba, detener)
  - configuración de suscriptores (lectura + provisionado en PyHSS)
  - consulta de logs de los nodos
"""
import hashlib
import hmac
import io
import json
import math
import os
import re
import secrets
import shlex
import struct
import tarfile
import time
import wave

import docker
import requests
from flask import Flask, Response, jsonify, request, send_from_directory

DOMAIN = os.environ.get("IMS_DOMAIN", "ims.mnc001.mcc001.3gppnetwork.org")
PCSCF_IP = os.environ.get("PCSCF_IP", "172.32.0.8")
PYHSS_IP = os.environ.get("PYHSS_IP", "172.32.0.5")
PYHSS_API = f"http://{PYHSS_IP}:8080"

SOFTPHONE = "mims3_softphone"
FREESWITCH = "mims3_freeswitch"
ASFRONT = "mims3_asfront"
PCSCF = "mims3_pcscf"
PYHSS_HSS = "mims3_pyhss_hss"
MYSQL = "mims3_mysql"

VM_MAILBOX = "0100003"
VMS_DIR = "/var/lib/freeswitch/storage/vms"
# Buzón FEAT-02 (mod_voicemail): storage <base>/voicemail/<profile>/<domain>/<mailbox>
VM2_BASE = "/var/lib/freeswitch/storage/voicemail/default"
VM2_DOMAIN = os.environ.get("IMS_DOMAIN", "ims.mnc001.mcc001.3gppnetwork.org")
# Desde e9cb6e5 el mensaje se deja llamando al IVR 0100002 (ivr_flow.lua):
# bienvenida (~6 s) + menú (~14 s) + 3 s sin dígito + aviso y tono (~6 s): graba
# ~31 s después de contestar, en el INBOX del buzón 0100003 (que solo reproduce).
VM_IVR = "0100002"
# El padding coloca el audio web justo cuando arranca la grabación.
PROMPT_PAD_S = 31

CONTAINERS = [
    "mims3_dns", "mims3_mysql", "mims3_redis", "mims3_pyhss_api",
    "mims3_pyhss_hss", "mims3_pyhss_diameter", "mims3_icscf",
    "mims3_scscf", "mims3_pcscf", "mims3_rtpengine", "mims3_asfront",
    "mims3_freeswitch", "mims3_softphone", "mims3_ui",
]

LISTENERS = [  # (contenedor, puerto SIP/UDP)
    ("mims3_scscf", "6060"),
    ("mims3_icscf", "4060"),
    ("mims3_pcscf", "5060"),
    ("mims3_asfront", "5060"),
    ("mims3_freeswitch", "5060"),
]

SWARM_MODE = os.environ.get("SWARM_MODE", "").lower() in {"1", "true", "yes"}

DEFAULT_UES = {
    "1": {"imsi": "001011234567890", "msisdn": "0010100001",
          "display": "0010100001", "ki": "8baf473f2f8fd09487cccbd7097c6862",
          "port": "5061", "log": "pj1.log"},
    "2": {"imsi": "001011234567891", "msisdn": "0010100002",
          "display": "0010100002", "ki": "2a6ab8297e0d15c7a12eef0d8a12b143",
          "port": "5062", "log": "pj2.log"},
}

CONFIG_DIR = "/var/lib/ims-ui"
CONFIG_FILE = os.path.join(CONFIG_DIR, "config.json")

CONTAINER_GROUPS = {
    "mims3_dns": "core",
    "mims3_icscf": "core",
    "mims3_scscf": "core",
    "mims3_pcscf": "core",
    "mims3_rtpengine": "core",
    "mims3_asfront": "core",
    "mims3_mysql": "database",
    "mims3_redis": "database",
    "mims3_pyhss_api": "database",
    "mims3_pyhss_hss": "database",
    "mims3_pyhss_diameter": "database",
    "mims3_freeswitch": "ivr",
    "mims3_softphone": "ivr",
    "mims3_ui": "ivr",
}

user = os.environ.get("USER", "root")
if user == "root" and SWARM_MODE:
    clients = {
        group: docker.DockerClient(
            base_url=os.environ[f"DOCKER_API_{group.upper()}"],
            version="auto",
        )
        for group in ("core", "database", "ivr")
    }
elif user == "root":
    try:
        local_client = docker.from_env()
    except docker.errors.DockerException:
        local_client = None
    clients = {group: local_client for group in ("core", "database", "ivr")}
else:
    clients = {group: None for group in ("core", "database", "ivr")}

app = Flask(__name__)


# ---------- helpers ----------
def docker_ok():
    return all(client is not None for client in clients.values())


def container_client(name):
    group = CONTAINER_GROUPS.get(name)
    if group is None:
        raise ValueError(f"Contenedor desconocido: {name}")
    client = clients[group]
    if client is None:
        raise RuntimeError("Socket de Docker no disponible")
    return client


def get_container(name):
    client = container_client(name)
    if SWARM_MODE:
        matches = client.containers.list(
            filters={"label": f"com.docker.swarm.service.name={name}"},
        )
        if not matches:
            raise RuntimeError(f"No hay tarea Swarm activa para {name}")
        container = matches[0]
        container.reload()
        return container
    return client.containers.get(name)


def service_logs(name, since):
    """Logs de TODAS las réplicas de un servicio (FreeSWITCH escala a N tareas y
    el AS-Front reparte por dueño del buzón: la llamada puede caer en cualquiera)."""
    if SWARM_MODE:
        cts = container_client(name).containers.list(
            filters={"label": f"com.docker.swarm.service.name={name}"})
    else:
        cts = [get_container(name)]
    return "\n".join(c.logs(since=since).decode(errors="replace") for c in cts)


def container_ipv4(name):
    container = get_container(name)
    container.reload()
    networks = container.attrs.get("NetworkSettings", {}).get("Networks", {})
    # Red IMS primero: con el overlay de acceso externo (mims3_ext) el P-CSCF
    # tiene dos redes y el orden alfabético devolvía la externa, inalcanzable
    # desde el softphone.
    preferred = os.environ.get("IMS_NETWORK", "mims3_network")
    ordered = sorted(networks.items(), key=lambda kv: kv[0] != preferred)
    for _, network in ordered:
        address = network.get("IPAddress")
        if address:
            return address
    return None


def sh(ct, cmd, timeout=15):
    """Ejecuta un comando dentro de un contenedor y devuelve (exit_code, salida)."""
    try:
        r = get_container(ct).exec_run(["sh", "-c", cmd])
        return r.exit_code, r.output.decode(errors="replace")
    except Exception as e:  # noqa: BLE001
        return 1, f"ERROR: {e}"


def resolve_ipv4(container, hostname):
    rc, out = sh(container, f"getent ahostsv4 {shlex.quote(hostname)}")
    if rc != 0 or not out.strip():
        return None
    return out.splitlines()[0].split()[0]


def wait_for(ct, log, pattern, timeout_s):
    t0 = time.time()
    while time.time() - t0 < timeout_s:
        rc, out = sh(ct, f"grep -a '{pattern}' /tmp/{log}")
        if rc == 0:
            return True, out.strip().splitlines()[-1]
        time.sleep(1)
    return False, ""


def registered(log):
    """Detecta registro exitoso en /tmp/<log>: llegada del 200/REGISTER autenticado + Service-Route."""
    rc, _ = sh(SOFTPHONE, f"grep -a 'Response msg 200/REGISTER' /tmp/{log} && grep -a 'Service-Route' /tmp/{log}")
    return rc == 0


def ue_command(ue, *args):
    """Construye el comando del UE IMS con los datos de configuración actuales."""
    c = load_config()[ue]
    pcscf_ip = container_ipv4(PCSCF)
    if not pcscf_ip:
        raise RuntimeError("No se pudo determinar la IP activa de la tarea P-CSCF")
    env = {
        f"UE{ue}_IMSI": c["imsi"],
        f"UE{ue}_MSISDN": c["msisdn"],
        f"UE{ue}_KI": c["ki"],
        "IMS_PCSCF_IP": pcscf_ip,
    }
    assignments = " ".join(f"{key}={shlex.quote(value)}" for key, value in env.items())
    command = f"{assignments} /mnt/softphone/scripts/ue.sh {shlex.quote(ue)}"
    if args:
        command += " " + shlex.join(args)
    return command


def listener_up(name, port):
    """Check a UDP listener with either ss or netstat, depending on the image."""
    rc, out = sh(name, "ss -lun 2>/dev/null || netstat -lun 2>/dev/null")
    return rc == 0 and f":{port} " in out


def pjsua_diagnostics(log):
    """Return useful UE startup/SIP lines with authentication material removed."""
    rc, out = sh(SOFTPHONE, f"cat /tmp/{shlex.quote(log)}")
    if rc != 0:
        return ["No se pudo leer el log del UE"]

    diagnostics = []
    for line in out.splitlines():
        if not re.search(
            r"Response msg|SIP/2\.0 [45]\d\d|401 Unauthorized|"
            r"registration|error|failed|not found|unknown option|unrecognized|"
            r"could not|cannot",
            line,
            re.IGNORECASE,
        ):
            continue
        line = re.sub(
            r"(?i)(?:WWW-Authenticate|Authorization|Authentication-Info|"
            r"Security-(?:Client|Server|Verify))\s*:[^\r\n]*",
            "[auth header redacted]",
            line,
        )
        line = re.sub(r"\b\d{15}\b", "[IMSI]", line)
        line = re.sub(r"\b\d{10}\b", "[MSISDN]", line)
        diagnostics.append(line[:300])
    return diagnostics[-12:] or ["El log está vacío o no contiene errores SIP"]


def ue_call(ue, dest, log="pjC.log"):
    """Llamada determinista: pjsua registra; un escritor retrasado por el pipe ordena
    la llamada ('m') en cuanto el REGISTER recibe 200 OK. Si la URI se pasa al
    arrancar, pjsua llama antes de registrar y el S-CSCF responde 403
    'You must register first with a S-CSCF'. La consola de pjsua solo procesa
    comandos vía pipe (no vía FIFO), y el 'sleep' evita el hangup por EOF."""
    kill_sip()
    launcher = (f"rm -f /tmp/{log}; "
                f"( until grep -aq 'Response msg 200/REGISTER' /tmp/{log} "
                f"2>/dev/null; do sleep 0.2; done; echo m; sleep 0.5; "
                f"echo 'sip:{dest}@{DOMAIN}'; {PJ_QUIT_TAIL} ) | "
                f"{ue_command(ue)} "
                f"> /tmp/{log} 2>&1 &")
    sh(SOFTPHONE, f"rm -f /tmp/{log}; {launcher}")
    confirmed, _ = wait_for(SOFTPHONE, log, "Call 0 state changed to CONFIRMED", 25)
    rc, out = sh(SOFTPHONE, f"grep -aq 'Response msg 200/REGISTER' /tmp/{log}")
    reg_ok = rc == 0
    kill_sip()
    return reg_ok, confirmed


def launch_pjsua(ue, extra=""):
    c = DEFAULT_UES[ue]
    # IMPORTANTE: tail -f /dev/null mantiene el stdin abierto; si pjsua recibe EOF
    # (comando lanzado con & sin redirección) cuelga la llamada en curso.
    args = shlex.split(extra)
    cmd = (f"rm -f /tmp/{c['log']}; ( {PJ_QUIT_TAIL} ) | "
           f"{ue_command(ue, *args)} > /tmp/{c['log']} 2>&1 &")
    kill_sip()
    return sh(SOFTPHONE, cmd, timeout=10)


# Cierre ordenado de pjsua. Cada pipe de comandos termina esperando la bandera
# PJ_QUIT y envía 'q': pjsua cuelga y se DES-REGISTRA por la SA IPsec, y el
# P-CSCF borra sus SAs. Con `kill -9` directo el registro y las SAs quedaban
# vivas hasta expirar; al relanzar el UE con los mismos puertos el P-CSCF
# acumulaba SAs salientes al mismo destino y ~1 de cada 2 veces cifraba el
# 200 OK del REGISTER con una SA vieja: el UE lo descartaba, retransmitía y
# recibía un 401 nuevo (fallo intermitente del E2E de la UI).
PJ_QUIT = "/tmp/pj_quit"
PJ_QUIT_TAIL = (f"until [ -f {PJ_QUIT} ]; do sleep 0.3; done; "
                "echo q; sleep 2")


# Ningún literal "pjsua" en este comando: `pkill -f` mataría al propio shell
# de kill_sip (su línea de órdenes lo contendría) antes de borrar la bandera.
# pjsua vivo (no zombi): el PID 1 del softphone es `sleep` y no recoge a los
# hijos terminados, así que pgrep también contaría los <defunct>.
PJ_ALIVE = ("ps -eo stat=,comm= | "
            "awk '$1 !~ /^Z/ && $2 ~ /^[p]jsua$/ {f=1} END {exit !f}'")


def kill_sip(wait_s=10):
    """Pide a pjsua que salga con 'q' (des-registro) y solo después fuerza."""
    sh(SOFTPHONE,
       f"touch {PJ_QUIT}; i=0; "
       f"while [ $i -lt {wait_s * 2} ] && {PJ_ALIVE}; "
       "do sleep 0.5; i=$((i+1)); done; "
       f"rm -f {PJ_QUIT}; pkill -9 -f '[p]jsua'; true",
       timeout=wait_s + 10)


# ---------- helpers VMS ----------
def vms_count(mailbox=VM_MAILBOX):
    """Número de mensajes de voz (msg*.wav) en la bandeja INBOX del buzón."""
    rc, out = sh(FREESWITCH,
                 f"ls {VMS_DIR}/{mailbox}/INBOX/msg*.wav 2>/dev/null | wc -l")
    try:
        return int(out.strip() or 0)
    except ValueError:
        return 0


def vm2_count(mailbox):
    """Mensajes (msg_*.wav) del buzón mod_voicemail (FEAT-02, path por dominio)."""
    rc, out = sh(FREESWITCH,
                 f"ls {VM2_BASE}/{VM2_DOMAIN}/{mailbox}/msg_*.wav 2>/dev/null | wc -l")
    try:
        return int(out.strip() or 0)
    except ValueError:
        return 0


def vms_messages(mailbox=VM_MAILBOX):
    """Lista de mensajes (msg*.wav) con metadatos para el reproductor.

    Con `format=wav` las grabaciones son PCM16 lineal a 8 kHz mono: la duración
    aproximada es ≈ bytes/16000. El listado se parsea de `stat -c '%s %Y %n'`:
    la imagen de FreeSWITCH es Alpine y su `ls` (busybox) no admite
    `--time-style`, con lo que la lista salía vacía aunque hubiera mensajes."""
    rc, out = sh(FREESWITCH,
                 f"stat -c '%s %Y %n' "
                 f"{VMS_DIR}/{mailbox}/INBOX/msg*.wav 2>/dev/null")
    messages = []
    for line in out.splitlines():
        parts = line.split(maxsplit=2)
        if len(parts) < 3:
            continue
        try:
            size, mtime = int(parts[0]), int(parts[1])
        except ValueError:
            continue
        name = parts[2].rsplit("/", 1)[-1]
        if not name.lower().endswith(".wav"):
            continue
        # PCM16 lineal 8 kHz mono: 16000 bytes/s + cabecera ~44
        messages.append({
            "name": name,
            "size": size,
            "modified": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(mtime)),
            "duration_s": round(max(size - 44, 0) / 16000),
        })
    messages.sort(key=lambda it: it["modified"], reverse=True)
    return messages


def vms_read_file(mailbox, msg):
    """Devuelve los bytes del audio de un mensaje (o None si no existe)."""
    path = f"{VMS_DIR}/{mailbox}/INBOX/{msg}"
    try:
        r = get_container(FREESWITCH).exec_run(["cat", path])
        return r.output if r.exit_code == 0 else None
    except Exception:  # noqa: BLE001
        return None


def inject_wav(name, data):
    """Inyecta un WAV (bytes) en /tmp/<name> dentro del softphone (put_archive).

    Reutilizado por ensure_tone() (tono determinista) y por el alta de un mensaje
    grabado/exportado desde la web (POST /api/vms/audio)."""
    tf = io.BytesIO()
    with tarfile.open(fileobj=tf, mode="w") as tar:
        ti = tarfile.TarInfo(name)
        ti.size = len(data)
        tar.addfile(ti, io.BytesIO(data))
    tf.seek(0)
    try:
        get_container(SOFTPHONE).put_archive("/tmp", tf)
        return True
    except Exception:  # noqa: BLE001
        return False


def pad_wav_start(data, pad_s):
    """Antepone <pad_s> s de silencio (PCM16 8 kHz mono) a un WAV para que el
    mensaje no se pierda mientras el AS reproduce los prompts antes de grabar.
    Devuelve los bytes del WAV ajustado."""
    try:
        with wave.open(io.BytesIO(data), "rb") as w:
            frames = w.readframes(w.getnframes())
            nch = w.getnchannels()
            rate = w.getframerate()
    except Exception:  # noqa: BLE001
        return data
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(nch)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\x00\x00" * (pad_s * rate))
        w.writeframes(frames)
    return out.getvalue()


def ensure_tone():
    """Garantiza /tmp/left_msg.wav (tono de 45 s, 8 kHz) dentro del softphone.

    La grabación necesita audio RTP real; con --null-audio pjsua no genera sonido
    y la app VoiceMail aborta ('Recording was 0 seconds long'). El archivo se
    genera en memoria y se inyecta con put_archive (el softphone no tiene python).
    Se regenera si falta o si su tamaño no corresponde a 45 s (720044 B): evita
    que un mensaje web sobrescrito contamine el test determinado."""
    if sh(SOFTPHONE, "test -f /tmp/left_msg.wav")[0] == 0 and \
            sh(SOFTPHONE, "test $(wc -c < /tmp/left_msg.wav) -eq 720044")[0] == 0:
        return True
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(8000)
        raw = bytearray()
        for i in range(8000 * 45):
            t = i / 8000
            v = int(9000 * math.sin(2 * math.pi * 420 * t) *
                    (0.9 if int(t * 2) % 2 else 0.35))
            raw += struct.pack("<h", v)
        w.writeframes(bytes(raw))
        data = buf.getvalue()
    return inject_wav("left_msg.wav", data)


def vms_call(ue="1", mailbox=VM_MAILBOX, log="pjV.log", say_ms=None):
    """Prueba E2E de buzón: registra el UE y llama a <mailbox>@dominio con audio
    real (tono). Devuelve (llamada_confirmada, mensaje_guardado, antes, después).

    El mensaje se deja vía el IVR (VM_IVR) y se cuenta en <mailbox>; 0100003
    ya no graba (solo escucha). `say_ms` (duración del wav web, en ms) ajusta
    la llamada: tono fijo 44 s (~12 s grabados), web = padding + duración + 3 s."""
    dial = VM_IVR if mailbox == VM_MAILBOX else mailbox
    before = vms_count(mailbox)
    kill_sip()
    # El mensaje web vive en /tmp/web_msg.wav (no toca el tono left_msg.wav),
    # así la prueba E2E determinista sigue usando siempre el tono de 45 s.
    play = "/tmp/web_msg.wav" if say_ms else "/tmp/left_msg.wav"
    if not say_ms:
        ensure_tone()
    # s hablando antes de colgar: determinista 18; web = padding(≈10s de prompts)
    # + duración + holgura
    talk = round(say_ms / 1000) + PROMPT_PAD_S + 3 if say_ms else 44
    launcher = (f"rm -f /tmp/{log}; "
                f"( until grep -aq 'Response msg 200/REGISTER' /tmp/{log} "
                f"2>/dev/null; do sleep 0.2; done; echo m; sleep 0.7; "
                f"echo 'sip:{dial}@{DOMAIN}'; sleep {talk}; echo h; {PJ_QUIT_TAIL} ) | "
                f"{ue_command(ue, '--play-file', play, '--auto-play')} "
                f"> /tmp/{log} 2>&1 &")
    sh(SOFTPHONE, f"rm -f /tmp/{log}; {launcher}")
    confirmed, _ = wait_for(SOFTPHONE, log, "Call 0 state changed to CONFIRMED", 25)
    # La secuencia del pipe (saludo -> grabación -> h) continúa sola: se espera a
    # que la app guarde el mensaje en la bandeja.
    after = before
    t0 = time.time()
    while after == before and time.time() - t0 < talk + 30:
        time.sleep(3)
        after = vms_count(mailbox)
    # El archivo aparece al EMPEZAR a grabar (solo cabecera WAV): se espera a
    # que FreeSWITCH lo cierre con audio (>16 KB = >1 s a 8 kHz/16 bit), como
    # test_maqueta.sh; si no, se colgaría a mitad de la grabación.
    size = 0
    while after > before and size <= 16000 and time.time() - t0 < talk + 40:
        rc, out = sh(FREESWITCH, f"stat -c %s $(ls -t {VMS_DIR}/{mailbox}/INBOX/"
                                 "msg*.wav | head -1) 2>/dev/null")
        try:
            size = int(out.strip() or 0)
        except ValueError:
            size = 0
        if size <= 16000:
            time.sleep(2)
    kill_sip()
    return confirmed, after > before and size > 16000, before, after


def load_config():
    cfg = dict(DEFAULT_UES)
    try:
        with open(CONFIG_FILE) as f:
            saved = json.load(f)
        for k in saved:
            if k in cfg:
                cfg[k].update(saved[k])
    except (OSError, ValueError, json.JSONDecodeError):  # noqa: S110
        pass
    return cfg


def save_config(cfg):
    os.makedirs(CONFIG_DIR, mode=0o755, exist_ok=True)
    try:
        with open(CONFIG_FILE, "w") as f:
            json.dump(cfg, f, indent=2)
        return True
    except OSError:
        return False


def result(ok, name, detail=""):
    return {"status": "PASS" if ok else "FAIL", "name": name, "detail": detail}


# ---------- helpers PIN (FEAT-02: buzón por MSISDN, recuperación) ----------
# QA-12: el PIN se guarda solo como hash PBKDF2-SHA256 con sal (columna
# pin_hash); la columna `pin` queda vacía. Los PIN en claro existentes (seed de
# mysql_init.sh o versiones anteriores) se migran en ensure_pin_schema().
PIN_ITER = 100_000
PIN_MAX_FAILS, PIN_LOCK_S = 5, 900
_pin_fails = {}  # msisdn -> [marcas de tiempo de intentos fallidos]


def pin_hash(pin, salt=None):
    salt = salt or secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", pin.encode(), bytes.fromhex(salt), PIN_ITER)
    # Separador ':' (no '$'): el valor viaja dentro de un comando de shell con
    # comillas dobles hacia mysql y '$' se expandiría.
    return f"pbkdf2_sha256:{PIN_ITER}:{salt}:{dk.hex()}"


def pin_verify(pin, stored):
    try:
        algo, it, salt, hexd = stored.split(":")
        dk = hashlib.pbkdf2_hmac("sha256", pin.encode(), bytes.fromhex(salt), int(it))
        return algo == "pbkdf2_sha256" and hmac.compare_digest(dk.hex(), hexd)
    except (ValueError, AttributeError):
        return False


def ensure_pin_schema():
    """Esquema vas.subscriber_pin idempotente y migración de PIN en claro a hash
    (el contenedor mysql puede estar arrancando; se tolera el fallo y el schema
    también se garantiza en mysql_init.sh)."""
    rc, _ = sh(MYSQL, """mysql -u root -e "CREATE DATABASE IF NOT EXISTS vas CHARACTER SET utf8mb4;
CREATE TABLE IF NOT EXISTS vas.subscriber_pin (
  msisdn VARCHAR(20) NOT NULL PRIMARY KEY,
  pin VARCHAR(8) NOT NULL DEFAULT '',
  pin_hash VARCHAR(128) NULL,
  updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
);
INSERT IGNORE INTO vas.subscriber_pin (msisdn, pin) VALUES
  ('0010100001','1234'), ('0010100002','5678');" """)
    if rc != 0:
        return False
    rc, out = sh(MYSQL, "mysql -u root -N -e \"SELECT COUNT(*) FROM information_schema.COLUMNS "
                        "WHERE TABLE_SCHEMA='vas' AND TABLE_NAME='subscriber_pin' AND COLUMN_NAME='pin_hash'\"")
    if out.strip() == "0":
        sh(MYSQL, "mysql -u root -e \"ALTER TABLE vas.subscriber_pin ADD COLUMN pin_hash VARCHAR(128) NULL AFTER pin\"")
    rc, out = sh(MYSQL, "mysql -u root -N -e \"SELECT msisdn, pin FROM vas.subscriber_pin WHERE pin <> ''\"")
    for line in out.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
            # Valores validados (dígitos / hex): SQL literal sin riesgo de inyección.
            sh(MYSQL, f"mysql -u root -e \"UPDATE vas.subscriber_pin SET pin_hash='{pin_hash(parts[1])}', pin='' "
                      f"WHERE msisdn='{parts[0]}'\"")
    return True


_pin_schema_ok = False


def pin_schema_ready():
    """Migra el esquema una sola vez, en el primer uso: al arrancar la UI, MySQL
    puede no estar listo aún y la migración de ensure_pin_schema() fallar."""
    global _pin_schema_ok
    if not _pin_schema_ok:
        _pin_schema_ok = ensure_pin_schema()
    return _pin_schema_ok


def pin_auth(caller, pin):
    """True si <pin> coincide con el hash de vas.subscriber_pin del MSISDN.
    Tras PIN_MAX_FAILS fallos en PIN_LOCK_S s el buzón queda bloqueado ese tiempo.
    SQL literal: `caller` validado como dígitos en el endpoint."""
    now = time.time()
    fails = [t for t in _pin_fails.get(caller, []) if now - t < PIN_LOCK_S]
    if len(fails) >= PIN_MAX_FAILS:
        _pin_fails[caller] = fails
        return None  # bloqueado
    pin_schema_ready()
    rc, out = sh(MYSQL, f"mysql -u root -N -e \"SELECT pin_hash FROM vas.subscriber_pin WHERE msisdn='{caller}'\"")
    ok = rc == 0 and pin_verify(pin, out.strip())
    _pin_fails[caller] = [] if ok else fails + [now]
    return ok


# ---------- endpoints ----------
@app.get("/")
def index():
    return send_from_directory("static", "index.html")


@app.get("/health")
def health():
    return jsonify({"ok": docker_ok()}), (200 if docker_ok() else 503)


@app.get("/api/pin")
def api_pin():
    """Buzones con PIN configurado (FEAT-02). Nunca devuelve el PIN ni su hash."""
    ensure_pin_schema()
    rc, out = sh(MYSQL, "mysql -u root -N -e \"SELECT msisdn, pin_hash IS NOT NULL, updated_at "
                        "FROM vas.subscriber_pin ORDER BY msisdn\"")
    rows = []
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) == 3:
            rows.append({"msisdn": parts[0], "pin_configurado": parts[1] == "1", "actualizado": parts[2]})
    return jsonify({"ok": rc == 0, "pins": rows})


@app.post("/api/pin/auth")
def api_pin_auth():
    """Autentica el PIN del MSISDN (usado por vm_pin.lua al recuperar el buzón).
    POST con formulario: el PIN no queda en la URL ni en el log de accesos."""
    caller = request.form.get("caller", "")
    pin = request.form.get("pin", "")
    if not (caller.isdigit() and pin.isdigit()):
        return jsonify({"ok": False, "error": "caller/pin deben ser digitos"}), 400
    ok = pin_auth(caller, pin)
    if ok is None:
        return jsonify({"ok": False, "caller": caller, "error": "bloqueado"}), 429
    return jsonify({"ok": ok, "caller": caller})


@app.get("/api/status")
def api_status():
    data = {"domain": DOMAIN, "containers": [], "dns": None, "listeners": []}
    if not docker_ok():
        return jsonify({"error": "Socket de Docker no disponible"}), 503
    for name in CONTAINERS:
        try:
            c = get_container(name)
            state = c.attrs.get("State", {})
            data["containers"].append({
                "name": name,
                "running": state.get("Running", False),
                "status": c.status,
                "started": state.get("StartedAt", ""),
                "image": c.image.tags[0] if c.image.tags else "",
            })
        except Exception:  # noqa: BLE001
            data["containers"].append({"name": name, "running": False, "status": "not found"})
    rc, out = sh(SOFTPHONE, f"getent ahostsv4 {DOMAIN}")
    expected_pcscf_ip = (
        resolve_ipv4(SOFTPHONE, PCSCF) if SWARM_MODE else PCSCF_IP
    )
    data["dns"] = {
        "domain": DOMAIN,
        "ip": out.splitlines()[0].split()[0] if rc == 0 and out.strip() else None,
        "expected": expected_pcscf_ip,
        "configured": PCSCF_IP,
    }
    for name, port in LISTENERS:
        data["listeners"].append({
            "container": name, "port": port, "up": listener_up(name, port),
        })
    return jsonify(data)


@app.post("/api/test")
def api_test():
    if not docker_ok():
        return jsonify({"error": "Socket de Docker no disponible"}), 503
    results = []

    # 1. contenedores
    up = 0
    for name in CONTAINERS:
        try:
            if get_container(name).attrs["State"]["Running"]:
                up += 1
        except Exception:  # noqa: BLE001
            pass
    results.append(result(up == len(CONTAINERS), "Contenedores arriba",
                          f"{up}/{len(CONTAINERS)}"))

    # 2. DNS
    rc, out = sh(SOFTPHONE, f"getent ahostsv4 {DOMAIN}")
    try:
        ip = out.splitlines()[0].split()[0]
    except IndexError:
        ip = None
    expected_pcscf_ip = (
        resolve_ipv4(SOFTPHONE, PCSCF) if SWARM_MODE else PCSCF_IP
    )
    results.append(result(
        rc == 0 and ip is not None and expected_pcscf_ip is not None
        and ip == expected_pcscf_ip,
        "Resolución DNS",
                          f"{DOMAIN} -> {ip} (esperado {expected_pcscf_ip or 'IP P-CSCF no disponible'})"))

    # 3. listeners SIP/UDP
    for name, port in LISTENERS:
        results.append(result(listener_up(name, port), f"Listener {name}:{port}",
                              "ss/netstat"))

    # 4. registro IMS
    kill_sip()
    ues = load_config()
    for ue, tag in (("1", "UE1"), ("2", "UE2")):
        launch_pjsua(ue)
        ok, _ = wait_for(SOFTPHONE, ues[ue]["log"],
                         "Response msg 200/REGISTER", 20)
        ok = ok and sh(SOFTPHONE, f"grep -a 'Response msg 200/REGISTER' /tmp/{ues[ue]['log']}")[0] == 0
        if tag == "UE1":
            rc, out = sh(SOFTPHONE, f"grep -aE 'Response msg 401/REGISTER|401 Unauthorized' /tmp/{ues['1']['log']} && grep -a 'Service-Route' /tmp/{ues['1']['log']}")
            ok = ok and rc == 0
            det = ("401 -> 200 OK + Service-Route" if ok else
                   "fallo: " + " | ".join(pjsua_diagnostics(ues["1"]["log"])))
        else:
            det = ("200 OK" if ok else
                   "fallo: " + " | ".join(pjsua_diagnostics(ues[ue]["log"])))
        results.append(result(ok, f"Registro IMS {tag}", det))
    kill_sip()

# 5. llamada al AS
    before = time.time()
    reg_ok, ok = ue_call("1", "0100002")
    results.append(result(ok, "Llamada UE1 -> AS (CONFIRMED)",
                          "registro previo " + ("OK" if reg_ok else "fallido") +
                          " · INVITE -> 100 -> 200 OK -> ACK" if ok else "no se confirmó el diálogo"))
    # FreeSWITCH escribe su consola con buffer (sin TTY): las líneas llegan a
    # `docker logs` con varios segundos de retraso, así que se sondea un tiempo.
    deadline = time.time() + 12
    while True:
        time.sleep(2)
        astdout = service_logs(FREESWITCH, int(before))
        pcout = get_container(PCSCF).logs(since=int(before)).decode(errors="replace")
        if ("ivr_bienvenida.wav" in astdout and
                "RTPEngine engaged for Application Server" in pcout) or time.time() > deadline:
            break
    lab = f"durante los últimos {(time.time()-before):.0f}s"
    results.append(result("ivr_bienvenida.wav" in astdout,
                          "FreeSWITCH reproduce IVR", lab))
    results.append(result("RTPEngine engaged for Application Server" in pcout,
                          "RTPEngine engaged (P-CSCF)", lab))
    kill_sip()

    # 6. VMS: el UE1 deja un mensaje de voz en el buzón (iFC nuevo -> 0100003)
    vms_conf, vms_saved, vms_before, vms_after = vms_call("1", VM_MAILBOX)
    results.append(result(vms_conf, f"VMS: llamada UE1 -> IVR {VM_IVR} (CONFIRMED)",
                          f"{VM_IVR}@{DOMAIN} vía iFC; graba en el buzón {VM_MAILBOX}"))
    results.append(result(vms_saved, "VMS: mensaje grabado en INBOX",
                          f"mensajes msg*.wav: {vms_before} -> {vms_after}"))
    kill_sip()

    ok_all = all(r["status"] == "PASS" for r in results)
    return jsonify({"results": results, "ok": ok_all})


@app.get("/api/config")
def api_config():
    return jsonify({"ues": load_config(), "domain": DOMAIN,
                    "ifc": {"file": "maqueta_ifc.xml",
                            "rule": f"INVITE + SessionCase 0 -> sip:asfront.{DOMAIN}:5060"},
                    "source": "entorno .env (persistido en config.json)"})


@app.post("/api/config")
def api_config_update():
    try:
        cfg = load_config()
        body = request.get_json(force=True)
        for k, v in body.items():
            if k in cfg:
                cfg[k].update({kk: str(vv) for kk, vv in v.items()})
        save_config(cfg)
        return jsonify({"ok": True, "ues": cfg})
    except Exception as e:  # noqa: BLE001
        return jsonify({"ok": False, "error": str(e)}), 400


@app.post("/api/config/provision")
def api_config_provision():
    """Provisiona los suscriptores UE1/UE2 en PyHSS (API REST + scscf en SQLite)."""
    cfg = load_config()
    out = []
    opc = "61f0f589e23b2bd9c35fe9f2d09db0c1"
    for ue, tag in (("1", "UE1"), ("2", "UE2")):
        c = cfg[ue]
        steps = [
            ("auc  (vector de autenticación)  → PyHSS API", "/auc/",
             {"ki": c["ki"], "opc": opc, "amf": "8000", "sqn": 7091}),
            ("subscriber  (EPS)  → PyHSS API", "/subscriber/",
             {"imsi": c["imsi"], "msisdn": c["msisdn"], "apn_list": ["internet"]}),
            ("ims_subscriber  (IMS + iFC)  → PyHSS API", "/ims_subscriber/",
             {"imsi": c["imsi"], "msisdn": c["msisdn"],
              "msisdn_list": c["msisdn"], "ifc_path": "maqueta_ifc.xml"}),
        ]
        for label, path, payload in steps:
            if label.startswith("ims_subscriber"):
                # El endpoint PUT de PyHSS no admite actualizar un suscriptor existente
                # (falla con UNIQUE) y su borrado usa la PK numérica (no msisdn).
                # Se hace un UPSERT directo en la BD (idempotente).
                continue
            try:
                r = requests.put(PYHSS_API + path, json=payload, timeout=10)
                detail = f"HTTP {r.status_code}" if r.ok else f"HTTP {r.status_code}: {r.text[:150]}"
                out.append({"tag": tag, "label": label, "ok": r.ok, "detail": detail})
            except Exception as e:  # noqa: BLE001
                out.append({"tag": tag, "label": label, "ok": False, "detail": f"ERROR: {e}"})
        # UPSERT de apn + auc + subscriber + ims_subscriber + scscf en SQLite
        # (idempotente). La API REST de PyHSS falla para subscriber con SQLite
        # ("type 'list' is not supported" en apn_list), así que se escribe la
        # lógica de provisión directamente en la BD (equivalente al antiguo
        # provision_hss.sql pero dirigido a la UI vía POST /api/config/provision).
        rc, sout = sh(PYHSS_HSS, """python3 <<'PYEOF'
import sqlite3
c = sqlite3.connect('/var/lib/pyhss/hss.db')
imsi, msisdn, ki = '%IMSI%', '%MSISDN%', '%KI%'

# APN por defecto (requerido por subscriber.default_apn)
c.execute("INSERT OR IGNORE INTO apn (apn, ip_version, apn_ambr_dl, apn_ambr_ul, charging_characteristics) VALUES ('internet', 0, 999999, 999999, '0800')")
apn_id = c.execute("SELECT apn_id FROM apn WHERE apn='internet'").fetchone()[0]

# auC (vector AKA: Ki + OPC + AMF + SQN. sqn/opc erróneos => PyHSS no puede
# generar vectores AKA y el S-CSCF respondía 504 en lugar de 401 AKAv1-MD5)
c.execute("DELETE FROM auc WHERE imsi=?", (imsi,))
c.execute("INSERT INTO auc (ki, opc, amf, sqn, imsi, algo) VALUES (?, ?, '8000', 7091, ?, '3')", (ki, '%OPC%', imsi))
auc_id = c.execute("SELECT auc_id FROM auc WHERE imsi=?", (imsi,)).fetchone()[0]

# subscriber (EPS)
c.execute("DELETE FROM subscriber WHERE imsi=?", (imsi,))
c.execute("INSERT INTO subscriber (imsi, enabled, auc_id, default_apn, apn_list, msisdn) VALUES (?, 1, ?, ?, 'internet', ?)",
          (imsi, auc_id, apn_id, msisdn))

# ims_subscriber (IMS + iFC)
scscf = 'sip:scscf.%DOMAIN%'; realm = '%DOMAIN%'
c.execute("DELETE FROM ims_subscriber WHERE imsi=? OR msisdn=?", (imsi, msisdn))
c.execute("INSERT INTO ims_subscriber (imsi,msisdn,msisdn_list,ifc_path,scscf,scscf_realm) VALUES (?,?,?,?,?,?)",
          (imsi, msisdn, msisdn, 'maqueta_ifc.xml', scscf, realm))
c.commit()
print('OK')
PYEOF
""".replace("%IMSI%", c["imsi"]).replace("%MSISDN%", c["msisdn"]).replace("%DOMAIN%", DOMAIN).replace("%KI%", c["ki"]).replace("%OPC%", opc))
        out.append({"tag": tag, "label": "ims_subscriber  (IMS + iFC)  → SQLite (UPSERT)",
                    "ok": rc == 0 and "OK" in sout, "detail": sout.strip() or "error"})
        rc, sout = sh(PYHSS_HSS, """python3 <<'PYEOF'
import sqlite3
c = sqlite3.connect('/var/lib/pyhss/hss.db')
scscf = 'sip:scscf.%DOMAIN%'; realm = '%DOMAIN%'
c.execute("UPDATE ims_subscriber SET scscf=?, scscf_realm=? WHERE imsi='%IMSI%'", (scscf, realm))
c.commit(); print('OK')
PYEOF
""".replace("%IMSI%", c["imsi"]).replace("%DOMAIN%", DOMAIN))
        out.append({"tag": tag, "label": "scscf asignado (SQLite)",
                    "ok": rc == 0 and "OK" in sout, "detail": sout.strip() or "error"})
    ok = all(r["ok"] for r in out)
    return jsonify({"ok": ok, "results": out})


@app.post("/api/actions/register")
def api_register():
    ue = request.get_json(force=True).get("ue", "1")
    c = load_config()[ue]
    launch_pjsua(ue)
    ok, _ = wait_for(SOFTPHONE, c["log"], "Response msg 200/REGISTER", 20)
    lines = pjsua_diagnostics(c["log"])
    ok = ok and sh(SOFTPHONE, f"grep -a 'Service-Route' /tmp/{c['log']}")[0] == 0
    return jsonify({"ok": ok, "ue": ue, "lines": lines[-12:]})


@app.post("/api/actions/call")
def api_call():
    body = request.get_json(force=True) if request.data else {}
    dest = body.get("dest", "0100002")
    ue = body.get("ue", "1")
    reg_ok, ok = ue_call(ue, dest)
    rc, out = sh(SOFTPHONE, "cat /tmp/pjC.log")
    lines = [ln for ln in out.splitlines()
             if any(k in ln for k in ("Making call", "Call 0 state", "200 OK", "SIP/2.0 401", "200/REGISTER"))]
    return jsonify({"ok": ok and reg_ok, "dest": dest, "ue": ue,
                    "registro": reg_ok, "lines": lines[-12:]})


@app.post("/api/actions/stop")
def api_stop():
    kill_sip()
    return jsonify({"ok": True, "detail": "Procesos pjsua detenidos"})


@app.get("/api/vms")
def api_vms():
    """Estado de los buzones, lista de mensajes y disponibilidad de prompts."""
    mailboxes = []
    for mb in ("0100002", "0100003"):
        cnt = vms_count(mb)
        mp = vms_messages(mb)
        mailboxes.append({"mailbox": mb, "messages": cnt,
                          "last": mp[0]["name"] if mp else None, "list": mp})
    for mb in sorted({"0010100001", "0010100002"} | fs_mailbox_ids()):
        cnt = vm2_count(mb)
        mailboxes.append({"mailbox": mb, "messages": cnt,
                          "last": None, "list": []})
    rc, out = sh(FREESWITCH, "ls /mnt/freeswitch/ivr_bienvenida.wav 2>/dev/null")
    return jsonify({"mailboxes": mailboxes, "prompts": rc == 0})


@app.get("/api/vms/media")
def api_vms_media():
    """Streaming del audio de un mensaje (reproductor en la pestaña VMS)."""
    mailbox = request.args.get("mailbox", VM_MAILBOX)
    msg = os.path.basename(request.args.get("msg", ""))
    # FreeSWITCH graba msg_AAAAMMDD_HHMMSS_<uuid>.wav (dialplan 0100003; antes
    # sin uuid); se aceptan también los msgNNNN.wav heredados de Asterisk.
    if not re.fullmatch(r"msg(_\d{8}_\d{6}(_[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12})?|\d+)\.wav", msg.lower()):
        return jsonify({"error": "mensaje inválido"}), 400
    data = vms_read_file(mailbox, msg)
    if data is None:
        return jsonify({"error": "mensaje no encontrado"}), 404
    return Response(data, mimetype="audio/wav",
                    headers={"Content-Disposition": f'inline; filename="{msg}"',
                             "Accept-Ranges": "bytes",
                             "Cache-Control": "no-store"})


@app.post("/api/actions/vms")
def api_vms_action():
    body = request.get_json(force=True) if request.data else {}
    ue = body.get("ue", "1")
    mailbox = body.get("dest", VM_MAILBOX)
    confirmed, saved, before, after = vms_call(ue, mailbox)
    rc, out = sh(SOFTPHONE, "cat /tmp/pjV.log")
    lines = [ln for ln in out.splitlines()
             if any(k in ln for k in ("Making call", "Call 0 state",
                                      "200 OK", "200/REGISTER"))]
    return jsonify({"ok": confirmed and saved, "dest": mailbox, "ue": ue,
                    "confirmed": confirmed, "messages_before": before,
                    "messages_after": after, "lines": lines[-10:]})


@app.post("/api/vms/audio")
def api_vms_audio():
    """Recibe un WAV PCM16 8 kHz grabado/subido desde la web y lo graba en el buzón.

    El navegador convierte la grabación/archivo a PCM16 mono 8 kHz. El servidor
    valida la cabecera, lo inyecta como /tmp/left_msg.wav en el softphone y llama
    a <dest>@dominio como ya hace la prueba determinista.
    """
    up = request.files.get("audio")
    if not up:
        return jsonify({"error": "campo 'audio' (multipart) requerido"}), 400
    data = up.read()
    if len(data) > 2 * 1024 * 1024:
        return jsonify({"error": "audio > 2 MB"}), 413
    if not (data[:4] == b"RIFF" and data[8:12] == b"WAVE"):
        return jsonify({"error": "solo WAV PCM16 mono 8 kHz (el navegador lo convierte)"}), 400
    dur = (len(data) - 44) / 16000
    if dur < 1.5 or dur > 120:
        return jsonify({"error": f"duración {dur:.1f}s fuera de rango (1.5–120s)"}), 400
    # El mensaje web vive en /tmp/web_msg.wav; el tono determinista (left_msg.wav)
    # queda intacto para que /api/test siga siendo reproducible.
    # El AS tarda ~4 s (prompts vm-*) antes de empezar a grabar: se antepone ese
    # silencio para que el audio del usuario llegue justo cuando graba.
    data = pad_wav_start(data, PROMPT_PAD_S)
    if not inject_wav("web_msg.wav", data):
        return jsonify({"error": "no se pudo inyectar el audio en el softphone"}), 500
    body = request.form.to_dict()
    ue = body.get("ue", "1")
    mailbox = body.get("dest", VM_MAILBOX)
    confirmed, saved, before, after = vms_call(ue, mailbox, say_ms=round(dur * 1000))
    rc, out = sh(SOFTPHONE, "cat /tmp/pjV.log")
    lines = [ln for ln in out.splitlines()
             if any(k in ln for k in ("Making call", "Call 0 state",
                                      "200 OK", "200/REGISTER"))]
    return jsonify({"ok": confirmed and saved, "dest": mailbox, "ue": ue,
                    "duration_s": round(dur, 1), "confirmed": confirmed,
                    "messages_before": before, "messages_after": after,
                    "lines": lines[-10:]})


# ---------- Registro de terminales (softphone + buzón) ----------
# Un terminal es un abonado IMS con buzón mod_voicemail propio:
#   1. PyHSS (SQLite): auc (Ki/OPc) + subscriber + ims_subscriber con la iFC de
#      la maqueta. Con NON3GPP_DIGEST=1 la Ki es la contraseña SIP Digest del
#      softphone (usuario <msisdn>@<dominio>).
#   2. BD de buzones: fila en vas.mailbox. FreeSWITCH la lee en cada réplica
#      (scripts/directorio.lua): sin XML por buzón ni reloadxml.
#   3. MySQL: PIN de recuperación del buzón (0100004) como hash PBKDF2 (QA-12).
# La numeración la fija el dialplan del depósito: ^00101[0-9]{5}$.
TERM_RE = re.compile(r"00101\d{5}")
TERM_IMSI_PREFIX = "0010177000"        # + 5 últimos dígitos del MSISDN = IMSI de 15
TERM_OPC = "61f0f589e23b2bd9c35fe9f2d09db0c1"
TERM_RESERVED = {"0010100001", "0010100002"}    # UE1/UE2 de las pruebas E2E
FS_DIR_ETC = "/etc/freeswitch/directory/ims"
FS_DIR_MNT = "/mnt/freeswitch/conf/directory/ims"
TERMINALS_FILE = os.path.join(CONFIG_DIR, "terminals.json")
EXT_ADVERTISE_IP = os.environ.get("EXT_ADVERTISE_IP", "")
NAME_RE = re.compile(r"[^\w .,()-]", re.UNICODE)


def load_terminals():
    try:
        with open(TERMINALS_FILE) as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_terminals(data):
    os.makedirs(CONFIG_DIR, mode=0o755, exist_ok=True)
    try:
        with open(TERMINALS_FILE, "w") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
        return True
    except OSError:
        return False


def hss_subscribers():
    """{msisdn: imsi} de ims_subscriber (sin los abonados de carga 00101880NN)."""
    rc, out = sh(PYHSS_HSS, """python3 -c "
import sqlite3
c = sqlite3.connect('/var/lib/pyhss/hss.db')
for m, i in c.execute('SELECT msisdn, imsi FROM ims_subscriber'): print(m, i)
" """)
    subs = {}
    if rc == 0:
        for line in out.splitlines():
            p = line.split()
            if len(p) == 2 and p[0].isdigit() and not p[0].startswith("00101880"):
                subs[p[0]] = p[1]
    return subs


# BD de buzones (vas.mailbox): fuente de verdad de qué buzones existen. La lee
# FreeSWITCH (scripts/directorio.lua) en cada réplica; aquí se escribe. Mismo
# esquema que mysql/buzones.sql (que además crea el usuario de FreeSWITCH).
MAILBOX_DDL = ("CREATE TABLE IF NOT EXISTS vas.mailbox ("
               "msisdn VARCHAR(20) NOT NULL PRIMARY KEY, nombre VARCHAR(40) NOT NULL DEFAULT '', "
               "estado ENUM('activo','suspendido') NOT NULL DEFAULT 'activo', "
               "plan VARCHAR(16) NOT NULL DEFAULT 'basico', cuota_seg INT NOT NULL DEFAULT 600, "
               "idioma CHAR(5) NOT NULL DEFAULT 'es', creado DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP, "
               "actualizado DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP"
               ") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4")
_mailbox_schema_ok = False


def mailbox_schema_ready():
    """Crea vas.mailbox si falta y migra una vez los buzones del esquema anterior
    (un XML por buzón en directory/ims y nombres en terminals.json)."""
    global _mailbox_schema_ok
    if _mailbox_schema_ok:
        return True
    rc, _ = sh(MYSQL, f"mysql -u root -e \"CREATE DATABASE IF NOT EXISTS vas; {MAILBOX_DDL}; "
                      f"INSERT IGNORE INTO vas.mailbox (msisdn, nombre) VALUES "
                      f"('0010100001','UE1 pruebas E2E'),('0010100002','UE2 pruebas E2E')\"")
    if rc != 0:
        return False
    rc, out = sh(FREESWITCH, f"ls {FS_DIR_ETC} {FS_DIR_MNT} 2>/dev/null")
    legacy = {n[:-4] for n in out.split() if n.endswith(".xml")} if rc == 0 else set()
    names = load_terminals()
    ids = sorted(m for m in legacy | set(names) if TERM_RE.fullmatch(m))
    if ids:
        vals = ",".join(f"('{m}','{NAME_RE.sub('', str(names.get(m, {}).get('nombre', '')))[:40]}')"
                        for m in ids)
        sh(MYSQL, f"mysql -u root -e \"INSERT IGNORE INTO vas.mailbox (msisdn, nombre) VALUES {vals}\"")
    _mailbox_schema_ok = True
    return True


def mailboxes():
    """{msisdn: {nombre, estado, creado}} de vas.mailbox."""
    mailbox_schema_ready()
    rc, out = sh(MYSQL, "mysql -u root -N -B -e \"SELECT msisdn, estado, "
                        "DATE_FORMAT(creado, '%Y-%m-%d %H:%i'), nombre FROM vas.mailbox\"")
    boxes = {}
    for line in out.splitlines() if rc == 0 else []:
        p = line.split("\t")
        if len(p) >= 3 and TERM_RE.fullmatch(p[0]):
            boxes[p[0]] = {"estado": p[1], "creado": p[2], "nombre": p[3] if len(p) > 3 else ""}
    return boxes


def fs_mailbox_ids():
    return set(mailboxes())


def fs_all(cmd):
    """Ejecuta <cmd> en TODAS las réplicas de FreeSWITCH (p. ej. vaciar la caché
    del directorio). Devuelve cuántas réplicas lo ejecutaron."""
    try:
        if SWARM_MODE:
            cts = container_client(FREESWITCH).containers.list(
                filters={"label": f"com.docker.swarm.service.name={FREESWITCH}"})
        else:
            cts = [get_container(FREESWITCH)]
    except Exception:  # noqa: BLE001
        return 0
    done = 0
    for c in cts:
        try:
            c.exec_run(["sh", "-c", cmd])
            done += 1
        except Exception:  # noqa: BLE001
            pass
    return done


def pin_msisdns():
    rc, out = sh(MYSQL, "mysql -u root -N -e \"SELECT msisdn FROM vas.subscriber_pin WHERE pin_hash IS NOT NULL\"")
    return {ln.strip() for ln in out.splitlines() if ln.strip().isdigit()}


def hss_upsert(imsi, msisdn, ki):
    """UPSERT del abonado (mismo esquema que /api/config/provision). Valores ya
    validados como dígitos/hex, por eso se interpolan en el script."""
    return sh(PYHSS_HSS, f"""python3 <<'PYEOF'
import sqlite3
c = sqlite3.connect('/var/lib/pyhss/hss.db')
imsi, msisdn, ki, opc, dom = '{imsi}', '{msisdn}', '{ki}', '{TERM_OPC}', '{DOMAIN}'
c.execute("INSERT OR IGNORE INTO apn (apn, ip_version, apn_ambr_dl, apn_ambr_ul, charging_characteristics) VALUES ('internet', 0, 999999, 999999, '0800')")
apn_id = c.execute("SELECT apn_id FROM apn WHERE apn='internet'").fetchone()[0]
c.execute("DELETE FROM ims_subscriber WHERE imsi=? OR msisdn=?", (imsi, msisdn))
c.execute("DELETE FROM subscriber WHERE imsi=? OR msisdn=?", (imsi, msisdn))
c.execute("DELETE FROM auc WHERE imsi=?", (imsi,))
c.execute("INSERT INTO auc (ki, opc, amf, sqn, imsi, algo) VALUES (?, ?, '8000', 7091, ?, '3')", (ki, opc, imsi))
auc_id = c.execute("SELECT auc_id FROM auc WHERE imsi=?", (imsi,)).fetchone()[0]
c.execute("INSERT INTO subscriber (imsi, enabled, auc_id, default_apn, apn_list, msisdn) VALUES (?, 1, ?, ?, 'internet', ?)", (imsi, auc_id, apn_id, msisdn))
c.execute("INSERT INTO ims_subscriber (imsi,msisdn,msisdn_list,ifc_path,scscf,scscf_realm) VALUES (?,?,?,?,?,?)", (imsi, msisdn, msisdn, 'maqueta_ifc.xml', 'sip:scscf.' + dom, dom))
c.commit()
print('OK')
PYEOF
""")


def hss_delete(msisdn):
    return sh(PYHSS_HSS, f"""python3 <<'PYEOF'
import sqlite3
c = sqlite3.connect('/var/lib/pyhss/hss.db')
m = '{msisdn}'
imsis = [r[0] for r in c.execute("SELECT imsi FROM ims_subscriber WHERE msisdn=?", (m,))]
c.execute("DELETE FROM ims_subscriber WHERE msisdn=?", (m,))
for i in imsis:
    c.execute("DELETE FROM subscriber WHERE imsi=?", (i,))
    c.execute("DELETE FROM auc WHERE imsi=?", (i,))
c.commit()
print('OK', len(imsis))
PYEOF
""")


def fs_flush(msisdn):
    """Vacía la caché de directorio del buzón en todas las réplicas (cacheable 60 s)."""
    return fs_all(f"fs_cli -x 'xml_flush_cache id {msisdn} {VM2_DOMAIN}'")


def fs_mailbox_add(msisdn, nombre=""):
    """Alta (o reactivación) del buzón en vas.mailbox: vale al instante en todas
    las réplicas de FreeSWITCH, sin XML ni reloadxml."""
    if not mailbox_schema_ready():
        return 1, "BD de buzones no disponible"
    rc, out = sh(MYSQL, f"mysql -u root -e \"INSERT INTO vas.mailbox (msisdn, nombre) "
                        f"VALUES ('{msisdn}', '{nombre}') "
                        f"ON DUPLICATE KEY UPDATE nombre=VALUES(nombre), estado='activo'\"")
    fs_flush(msisdn)
    return rc, out


def fs_mailbox_del(msisdn, purge_messages):
    rc, out = sh(MYSQL, f"mysql -u root -e \"DELETE FROM vas.mailbox WHERE msisdn='{msisdn}'\"")
    if purge_messages:
        # Índice compartido de mod_voicemail (si está en MySQL) y audios del volumen.
        sh(MYSQL, f"mysql -u root -e \"DELETE FROM freeswitch.voicemail_msgs WHERE username='{msisdn}'\"")
        sh(FREESWITCH, f"rm -rf {VM2_BASE}/{VM2_DOMAIN}/{msisdn}")
    fs_flush(msisdn)
    return rc, out


def pin_set(msisdn, pin):
    pin_schema_ready()
    return sh(MYSQL, f"mysql -u root -e \"INSERT INTO vas.subscriber_pin (msisdn, pin, pin_hash) "
                     f"VALUES ('{msisdn}', '', '{pin_hash(pin)}') "
                     f"ON DUPLICATE KEY UPDATE pin='', pin_hash=VALUES(pin_hash)\"")


def softphone_params(msisdn, ki=None):
    p = {"servidor": EXT_ADVERTISE_IP or PCSCF_IP, "puerto": 5060, "transporte": "TCP",
         "dominio": DOMAIN, "usuario": msisdn, "usuario_auth": f"{msisdn}@{DOMAIN}",
         "buzon": "0100004 (pide el PIN)", "ivr": "0100002"}
    if ki:
        p["contrasena"] = ki
    return p


@app.get("/api/terminals")
def api_terminals():
    """Terminales: abonados IMS (PyHSS) + buzón (BD de buzones vas.mailbox) + PIN.
    Nunca devuelve la Ki ni el PIN."""
    subs, boxes, pins = hss_subscribers(), mailboxes(), pin_msisdns()
    rows = []
    for m in sorted(set(subs) | set(boxes)):
        b = boxes.get(m, {})
        rows.append({"msisdn": m, "imsi": subs.get(m), "nombre": b.get("nombre", ""),
                     "creado": b.get("creado"), "estado": b.get("estado"), "hss": m in subs,
                     "buzon": m in boxes, "pin": m in pins, "mensajes": vm2_count(m) if m in boxes else 0,
                     "protegido": m in TERM_RESERVED})
    return jsonify({"terminales": rows, "softphone": softphone_params("<msisdn>"),
                    "rango": "00101XXXXX (10 dígitos)"})


@app.post("/api/terminals")
def api_terminals_add():
    """Alta de un terminal: abonado IMS + buzón + PIN. Si el MSISDN ya existe en el
    HSS se conserva su clave (solo se crea/actualiza buzón y PIN), salvo que se
    pida `nueva_clave`, que regenera la Ki (el softphone deberá reconfigurarse)."""
    body = request.get_json(force=True, silent=True) or {}
    msisdn = str(body.get("msisdn", "")).strip()
    pin = str(body.get("pin", "")).strip()
    nombre = NAME_RE.sub("", str(body.get("nombre", "")))[:40].strip()
    nueva_clave = bool(body.get("nueva_clave"))
    if not TERM_RE.fullmatch(msisdn):
        return jsonify({"ok": False, "error": "El número debe tener 10 dígitos y empezar por 00101 (00101XXXXX)."}), 400
    if not re.fullmatch(r"\d{4}", pin):
        return jsonify({"ok": False, "error": "El PIN del buzón debe tener 4 dígitos."}), 400
    if msisdn in TERM_RESERVED and nueva_clave:
        return jsonify({"ok": False, "error": f"{msisdn} es un UE de las pruebas E2E: no se cambia su clave."}), 409
    subs = hss_subscribers()
    steps, ki = [], None
    if msisdn not in subs or nueva_clave:
        ki = secrets.token_hex(16)
        imsi = subs.get(msisdn) or TERM_IMSI_PREFIX + msisdn[-5:]
        rc, out = hss_upsert(imsi, msisdn, ki)
        steps.append({"paso": "Abonado IMS en el HSS (auc + subscriber + ims_subscriber, iFC)",
                      "ok": rc == 0 and "OK" in out, "detalle": f"IMSI {imsi}" if rc == 0 else out[-200:]})
    else:
        steps.append({"paso": "Abonado IMS en el HSS", "ok": True,
                      "detalle": f"ya existía (IMSI {subs[msisdn]}): se conserva su clave"})
    rc, out = fs_mailbox_add(msisdn, nombre)
    steps.append({"paso": "Buzón en la BD de buzones (vas.mailbox, activo en todas las réplicas)",
                  "ok": rc == 0, "detalle": "guardado" if rc == 0 else out.strip()[-200:]})
    rc, out = pin_set(msisdn, pin)
    steps.append({"paso": "PIN del buzón en MySQL (hash PBKDF2)", "ok": rc == 0,
                  "detalle": "guardado" if rc == 0 else out[-200:]})
    ok = all(s["ok"] for s in steps)
    return jsonify({"ok": ok, "msisdn": msisdn, "pasos": steps,
                    "softphone": softphone_params(msisdn, ki)}), (200 if ok else 500)


@app.delete("/api/terminals/<msisdn>")
def api_terminals_delete(msisdn):
    if not TERM_RE.fullmatch(msisdn):
        return jsonify({"ok": False, "error": "número inválido"}), 400
    if msisdn in TERM_RESERVED:
        return jsonify({"ok": False, "error": f"{msisdn} lo usan las pruebas E2E: no se elimina."}), 409
    steps = []
    rc, out = hss_delete(msisdn)
    steps.append({"paso": "Abonado IMS (HSS)", "ok": rc == 0 and "OK" in out, "detalle": out.strip()[-120:]})
    rc, out = fs_mailbox_del(msisdn, purge_messages=True)
    steps.append({"paso": "Buzón y mensajes (BD de buzones y almacenamiento)", "ok": rc == 0, "detalle": out.strip()[-120:]})
    rc, out = sh(MYSQL, f"mysql -u root -e \"DELETE FROM vas.subscriber_pin WHERE msisdn='{msisdn}'\"")
    steps.append({"paso": "PIN (MySQL)", "ok": rc == 0, "detalle": "borrado" if rc == 0 else out[-120:]})
    names = load_terminals()
    names.pop(msisdn, None)
    save_terminals(names)
    return jsonify({"ok": all(s["ok"] for s in steps), "pasos": steps})


@app.get("/api/logs")
def api_logs():
    name = request.args.get("name", PCSCF)
    tail = int(request.args.get("tail", "80"))
    try:
        out = get_container(name).logs(tail=tail).decode(errors="replace")
        return jsonify({"name": name, "logs": out.splitlines()})
    except Exception as e:  # noqa: BLE001
        return jsonify({"error": str(e)}), 500


if __name__ == "__main__":
    # Migra los PIN en claro a hash antes de aceptar peticiones (QA-12); si
    # MySQL aún no responde, se reintenta en el primer uso (pin_schema_ready).
    pin_schema_ready()
    mailbox_schema_ready()
    app.run(host="0.0.0.0", port=8888, debug=False)