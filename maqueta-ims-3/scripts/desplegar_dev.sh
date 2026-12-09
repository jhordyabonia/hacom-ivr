#!/bin/bash
# desplegar_dev.sh — publica en DEV (Swarm mims3, 3 nodos) la arquitectura de
# buzones escalable:
#
#   1. Respaldo: configuración de FreeSWITCH, índice SQLite de mod_voicemail y
#      volcado de la BD vas.
#   2. BD de buzones: secreto mims3_fs_db_pass (docker secret) y mysql/buzones.sql
#      (vas.mailbox, BD freeswitch y usuario de FreeSWITCH), idempotente.
#   3. Ficheros: FreeSWITCH (audio, scripts, conf, flujos) al nodo IVR; AS-Front,
#      init de RTPEngine y compose al nodo Core (manager).
#   4. UI: imagen mims3_ui:<tag> construida en el nodo IVR.
#   5. Servicios (sin reiniciar CSCF ni BD; QA-23):
#        mims3_freeswitch  pool de 2 réplicas sin estado, secreto, sin fs_db,
#                          topes de sesiones, límites de CPU/RAM, rolling update
#        mims3_asfront     dispatcher por dueño + failover + tope de INVITE/s
#        mims3_rtpengine   tope de sesiones de media y reserva de CPU
#        mims3_ui          imagen nueva (BD de buzones)
#   6. Migración única del índice de mensajes SQLite -> MySQL (si MySQL está vacío).
#   7. Verificación: réplicas, pool del dispatcher, directorio desde la BD.
#
# Equivale a `docker stack deploy -c docker-compose.yml -c docker-compose.swarm.yml mims3`
# para estos servicios, sin tocar el resto del stack.
# Escalar después:  docker service scale mims3_freeswitch=N   (AS-Front lo incorpora solo)
#
# Uso:   bash scripts/desplegar_dev.sh [tag]
# Requisitos: VPN de DEV activa y acceso SSH como administrator (clave o SSH_ASKPASS).
# Reversión: ver "Reversión" en entregables-feat-02/06_arquitectura/CAMBIOS_ARQUITECTURA_ESCALABLE.md
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
MANAGER="${SWARM_MANAGER:-192.168.5.231}"
DBN="${SWARM_DB:-192.168.5.232}"
IVR="${SWARM_IVR:-192.168.5.233}"
USR="${SWARM_USER:-administrator}"
REMOTE="/home/$USR/maqueta-ims-3"
TAG="${1:-buzones-$(date +%Y%m%d-%H%M)}"
FS_REPLICAS="${FS_REPLICAS:-2}"
SSH=(ssh -o ConnectTimeout=10 -o ControlMaster=auto -o ControlPath=/tmp/dev-%r@%h:%p -o ControlPersist=10m)
on() { local h="$1"; shift; "${SSH[@]}" "$USR@$h" "$@"; }
cid_of() { on "$1" "docker ps -q --filter label=com.docker.swarm.service.name=$2 | head -1"; }

echo "== 0. Estado previo"
on "$MANAGER" "docker service ls --format '{{.Name}} {{.Replicas}} {{.Image}}' | grep -E 'mims3_(ui|freeswitch|asfront|rtpengine|mysql) '"
MYSQL_CID="$(cid_of "$DBN" mims3_mysql)"; [ -n "$MYSQL_CID" ] || { echo "mims3_mysql no está en $DBN" >&2; exit 1; }

echo "== 1. Respaldo"
on "$IVR" "cd $REMOTE/freeswitch && tar czf /tmp/fs_antes_$TAG.tgz audio scripts conf flows ivr_bienvenida.wav init.sh \
  && docker run --rm -v mims3_fs_db:/db:ro -v /tmp:/out --entrypoint sh mims3_ui:latest -c \
     'cp /db/voicemail_default.db /out/voicemail_default_$TAG.db 2>/dev/null || true' \
  && ls -la /tmp/fs_antes_$TAG.tgz /tmp/voicemail_default_$TAG.db 2>/dev/null | awk '{print \"respaldo\", \$NF}'"
on "$DBN" "docker exec $MYSQL_CID mysqldump -u root --databases vas > /tmp/vas_antes_$TAG.sql && echo respaldo /tmp/vas_antes_$TAG.sql"
on "$MANAGER" "cd $REMOTE && tar czf /tmp/core_antes_$TAG.tgz asfront rtpengine docker-compose.yml docker-compose.swarm.yml 2>/dev/null; echo respaldo /tmp/core_antes_$TAG.tgz"

echo "== 2. BD de buzones (secreto + esquema)"
on "$MANAGER" "install -d -m 700 $REMOTE/.secrets && \
  { [ -s $REMOTE/.secrets/fs_db_pass ] || (umask 077; head -c 16 /dev/urandom | od -An -tx1 | tr -d ' \n' > $REMOTE/.secrets/fs_db_pass); } && \
  { docker secret inspect mims3_fs_db_pass >/dev/null 2>&1 || docker secret create mims3_fs_db_pass $REMOTE/.secrets/fs_db_pass >/dev/null; } && \
  echo 'secreto mims3_fs_db_pass listo'"
PASS="$(on "$MANAGER" "cat $REMOTE/.secrets/fs_db_pass")"
sed "s|@FS_DB_PASS@|$PASS|g" "$HERE/mysql/buzones.sql" | on "$DBN" "docker exec -i $MYSQL_CID mysql -u root"
unset PASS
on "$DBN" "docker exec $MYSQL_CID mysql -u root -N -e 'SELECT CONCAT(\"buzones en vas.mailbox: \", COUNT(*)) FROM vas.mailbox'"

echo "== 3. Ficheros"
STAGE="$(mktemp -d)"; trap 'rm -rf "$STAGE"' EXIT
cp -r "$HERE/freeswitch/audio" "$HERE/freeswitch/scripts" "$HERE/freeswitch/conf" \
      "$HERE/freeswitch/flows" "$HERE/freeswitch/ivr_bienvenida.wav" "$HERE/freeswitch/init.sh" "$STAGE/"
# Los buzones viven en la BD (vas.mailbox): no se publica ningún XML por buzón
# (los de directory/ims/ son restos locales del esquema anterior).
rm -rf "$STAGE/conf/directory/ims"
tar -C "$STAGE" -czf - audio scripts conf flows ivr_bienvenida.wav init.sh \
  | on "$IVR" "tar -C $REMOTE/freeswitch -xzf - && echo 'FreeSWITCH -> $IVR:$REMOTE/freeswitch'"
tar -C "$HERE" -czf - asfront rtpengine/rtpengine_init.sh docker-compose.yml docker-compose.swarm.yml mysql/buzones.sql \
  | on "$MANAGER" "tar -C $REMOTE -xzf - && echo 'AS-Front, RTPEngine y compose -> $MANAGER:$REMOTE'"

echo "== 4. UI: build mims3_ui:$TAG en $IVR"
tar -C "$HERE/interfaz" --exclude=__pycache__ -czf - Dockerfile requirements.txt app.py static \
  | on "$IVR" "rm -rf /tmp/ui_build && mkdir -p /tmp/ui_build && tar -C /tmp/ui_build -xzf - \
      && docker build -q -t mims3_ui:$TAG -t mims3_ui:latest /tmp/ui_build"

echo "== 5. Servicios"
FS_MOUNT_RM=""
on "$MANAGER" "docker service inspect --format '{{range .Spec.TaskTemplate.ContainerSpec.Mounts}}{{.Target}} {{end}}' mims3_freeswitch" \
  | grep -q "/var/lib/freeswitch/db" && FS_MOUNT_RM="--mount-rm /var/lib/freeswitch/db"
FS_SECRET_ADD="--secret-add source=mims3_fs_db_pass,target=fs_db_pass"
on "$MANAGER" "docker service inspect --format '{{range .Spec.TaskTemplate.ContainerSpec.Secrets}}{{.SecretName}} {{end}}' mims3_freeswitch" \
  | grep -q mims3_fs_db_pass && FS_SECRET_ADD=""
on "$MANAGER" "set -e
  docker service update --detach=false --image mims3_ui:$TAG \
    --env-add EXT_ADVERTISE_IP=${EXT_ADVERTISE_IP:-$MANAGER} mims3_ui >/dev/null && echo 'mims3_ui actualizado'
  docker service update --detach=false --env-add RTP_MAX_SESSIONS=2000 \
    --reserve-cpu 1 --reserve-memory 256M mims3_rtpengine >/dev/null && echo 'mims3_rtpengine actualizado'
  docker service update --detach=false $FS_SECRET_ADD $FS_MOUNT_RM \
    --env-add FS_MAX_SESSIONS=500 --env-add FS_SPS=50 \
    --limit-cpu 2 --limit-memory 2G --reserve-cpu 0.5 --reserve-memory 512M \
    --update-parallelism 1 --update-delay 15s --update-order start-first --update-failure-action rollback \
    --replicas $FS_REPLICAS --force mims3_freeswitch >/dev/null && echo 'mims3_freeswitch: pool de $FS_REPLICAS réplicas'
  docker service update --detach=false --env-add ASFRONT_MAX_CPS=200 \
    --limit-cpu 1 --limit-memory 512M --force mims3_asfront >/dev/null && echo 'mims3_asfront actualizado'
  docker service ls --format '{{.Name}} {{.Replicas}} {{.Image}}' | grep -E 'mims3_(ui|freeswitch|asfront|rtpengine) '"

echo "== 6. Índice de mensajes SQLite -> MySQL (una vez)"
for i in $(seq 1 30); do
  N="$(on "$DBN" "docker exec $MYSQL_CID mysql -u root -N -e 'SELECT COUNT(*) FROM information_schema.tables WHERE table_schema=\"freeswitch\" AND table_name=\"voicemail_msgs\"'")"
  [ "$N" = "1" ] && break; sleep 2
done
MSGS="$(on "$DBN" "docker exec $MYSQL_CID mysql -u root -N -e 'SELECT COUNT(*) FROM freeswitch.voicemail_msgs'")"
if [ "$MSGS" = "0" ]; then
  on "$IVR" "docker run --rm -i -v mims3_fs_db:/db:ro --entrypoint python3 mims3_ui:latest -" <<'PY' \
    | on "$DBN" "docker exec -i $MYSQL_CID mysql -u root"
import os, sqlite3
p = "/db/voicemail_default.db"
if os.path.exists(p):
    c = sqlite3.connect(p)
    def q(v):
        if v is None:
            return "NULL"
        if isinstance(v, (int, float)):
            return str(v)
        return "'" + str(v).replace("\\", "\\\\").replace("'", "\\'") + "'"
    for t in ("voicemail_msgs", "voicemail_prefs"):
        try:
            cur = c.execute(f"SELECT * FROM {t}")
        except sqlite3.Error:
            continue
        cols = ",".join(d[0] for d in cur.description)
        for r in cur:
            print(f"INSERT INTO freeswitch.{t} ({cols}) VALUES ({','.join(q(v) for v in r)});")
PY
  echo "migrados: $(on "$DBN" "docker exec $MYSQL_CID mysql -u root -N -e 'SELECT COUNT(*) FROM freeswitch.voicemail_msgs'") mensajes"
else
  echo "MySQL ya tiene $MSGS mensajes: no se migra"
fi

echo "== 7. Verificación"
on "$IVR" "for c in \$(docker ps -q --filter label=com.docker.swarm.service.name=mims3_freeswitch); do \
    for i in \$(seq 1 30); do docker exec \$c fs_cli -x 'sofia status profile external' 2>/dev/null | grep -q RUNNING && break; sleep 2; done; \
    echo \"réplica \$c: \$(docker logs \$c 2>&1 | grep -a 'FreeSWITCH: BD de buzones' | tail -1 | tr -d '\r') | UE2 existe: \$(docker exec \$c fs_cli -x 'user_exists id 0010100002 ims.mnc001.mcc001.3gppnetwork.org')\"; done"
sleep 12
ASF="$(cid_of "$MANAGER" mims3_asfront)"
on "$MANAGER" "docker exec $ASF kamcmd -s unix:/run/kamailio/kamailio_asfront_ctl dispatcher.list | grep -E 'URI|FLAGS' | paste - - | sed 's/^/pool: /'"
echo "Desplegado: $TAG"
