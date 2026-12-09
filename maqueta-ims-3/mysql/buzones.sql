-- buzones.sql — BD de buzones (fuente de verdad) e índice compartido de mensajes.
-- Idempotente: se puede aplicar en cada despliegue (scripts/aplicar_bd_buzones.sh).
--
--   vas.mailbox          un registro por buzón: existe, estado, plan/cuota, idioma.
--                        Lo lee FreeSWITCH (directorio dinámico, scripts/directorio.lua)
--                        y lo escribe la API de aprovisionamiento (hoy, la UI).
--   vas.subscriber_pin   PIN de recuperación (hash PBKDF2), ya existente.
--   freeswitch.*         índice de mod_voicemail (voicemail_msgs, voicemail_prefs):
--                        lo crea el propio módulo; compartido por todos los FreeSWITCH.
--
-- @FS_DB_PASS@ lo sustituye el script con el secreto mims3_fs_db_pass.

CREATE DATABASE IF NOT EXISTS vas CHARACTER SET utf8mb4;

CREATE TABLE IF NOT EXISTS vas.mailbox (
  msisdn      VARCHAR(20)  NOT NULL PRIMARY KEY,
  nombre      VARCHAR(40)  NOT NULL DEFAULT '',
  estado      ENUM('activo','suspendido') NOT NULL DEFAULT 'activo',
  plan        VARCHAR(16)  NOT NULL DEFAULT 'basico',
  cuota_seg   INT          NOT NULL DEFAULT 600,   -- vm-disk-quota: segundos de audio por buzón
  idioma      CHAR(5)      NOT NULL DEFAULT 'es',
  creado      DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
  actualizado DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- UE1/UE2 de las pruebas E2E (test_maqueta.sh).
INSERT IGNORE INTO vas.mailbox (msisdn, nombre) VALUES
  ('0010100001', 'UE1 pruebas E2E'),
  ('0010100002', 'UE2 pruebas E2E');

CREATE DATABASE IF NOT EXISTS freeswitch CHARACTER SET utf8mb4;

-- Usuario de FreeSWITCH: índice de mensajes (lectura/escritura) y directorio (solo lectura).
-- mysql_native_password: compatible con el conector MariaDB de mod_mariadb.
CREATE USER IF NOT EXISTS 'freeswitch'@'%' IDENTIFIED WITH mysql_native_password BY '@FS_DB_PASS@';
ALTER USER 'freeswitch'@'%' IDENTIFIED WITH mysql_native_password BY '@FS_DB_PASS@';
GRANT ALL ON freeswitch.* TO 'freeswitch'@'%';
GRANT SELECT ON vas.mailbox TO 'freeswitch'@'%';
FLUSH PRIVILEGES;
