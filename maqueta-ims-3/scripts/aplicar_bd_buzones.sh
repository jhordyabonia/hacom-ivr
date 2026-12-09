#!/bin/bash
# aplicar_bd_buzones.sh — BD de buzones en la maqueta LOCAL (docker compose).
#   1. Crea el secreto .secrets/fs_db_pass (aleatorio, 0600, fuera de git) si no existe.
#   2. Aplica mysql/buzones.sql en mims3_mysql (idempotente).
# En DEV (Swarm) lo hace scripts/desplegar_dev.sh con el secreto mims3_fs_db_pass.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SECRET="$HERE/.secrets/fs_db_pass"
if [ ! -s "$SECRET" ]; then
  install -d -m 700 "$HERE/.secrets"
  ( umask 077; openssl rand -hex 16 > "$SECRET" )
  echo "secreto creado: .secrets/fs_db_pass"
fi
PASS="$(tr -d '\n' < "$SECRET")"
sed "s|@FS_DB_PASS@|$PASS|g" "$HERE/mysql/buzones.sql" | docker exec -i mims3_mysql mysql -u root
docker exec mims3_mysql mysql -u root -N -e "SELECT COUNT(*) FROM vas.mailbox" | sed 's/^/buzones en vas.mailbox: /'
