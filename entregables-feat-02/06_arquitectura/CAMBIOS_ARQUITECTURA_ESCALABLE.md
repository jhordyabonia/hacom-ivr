# Arquitectura de buzones para escala operador — cambios y consideraciones

Fecha: 2026-12-09 · Rama: `feature/dev` · Contexto: servicio de buzón de voz e IVR que ofreceremos a un operador móvil grande (Millicom), con millones de buzones y varios mensajes en la mayoría.

## En una frase

El núcleo IMS (CSCF, HSS) es del operador. Nosotros somos un **servidor de aplicaciones**. La llamada nos llega por SIP con la identidad del dueño del buzón, y detrás de nuestra frontera (AS-Front) hay un **pool de FreeSWITCH sin estado**, una **BD de buzones** como única fuente de verdad y **almacenamiento compartido** de audios. Para crecer se añaden réplicas.

## Las 6 consideraciones y qué cambiamos

| # | Consideración | Antes | Ahora |
|---|---|---|---|
| 1 | **El core es del operador**: no tocamos su HSS ni sus CSCF | La maqueta asumía que el core era nuestro | Solo acordamos con el operador una iFC o desvío hacia nuestra dirección SIP y las cabeceras de identidad. El HSS de la maqueta queda como **simulador del operador**. |
| 2 | **El dueño del buzón viaja en la señalización** | El dueño se deducía del `Request-URI` y del `From`, y AS-Front **borraba** `P-Served-User` | AS-Front lee `P-Served-User` (RFC 5502). Si no viene, usa el `Request-URI` del buzón y, por último, `P-Asserted-Identity`, la identidad ya autenticada por la red. Lo entrega a FreeSWITCH como `X-Mailbox-Owner`. |
| 3 | **Una BD de buzones** como fuente de verdad | Datos repartidos: un XML por buzón, `terminals.json`, SQLite local del índice | La tabla `vas.mailbox` dice qué buzones existen, su estado, cuota e idioma. FreeSWITCH la lee en cada búsqueda (`directorio.lua`), sin XML ni `reloadxml`. El índice de mensajes también está en MySQL (BD `freeswitch`). |
| 4 | **Varios FreeSWITCH detrás del enrutamiento** | AS-Front enviaba todo a **un** FreeSWITCH fijo | Dispatcher en AS-Front: reparto por **hash del dueño** (un buzón siempre cae en la misma réplica, lo que mantiene el MWI), sondeo `OPTIONS` cada 5 s y **failover** a otra réplica si una cae o responde 503. Swarm corre 2 réplicas y escalar es un comando. |
| 5 | **Una saturación no debe tumbar el servicio** | Sin topes ni límites: el exceso degradaba a todos | Topes por capa con rechazo limpio (503 + `Retry-After`): <ul><li>AS-Front: 200 INVITE/s.</li><li>FreeSWITCH: 500 sesiones y 50 nuevas/s por réplica.</li><li>RTPEngine: 2000 sesiones.</li></ul> Además, límites y reservas de CPU/RAM por servicio. |
| 6 | **Despliegue y escalado fáciles** | Redespliegue manual y servicio por servicio | <ul><li>Un script idempotente (`scripts/desplegar_dev.sh`).</li><li>Secreto Docker para la BD.</li><li>*Rolling update* sin corte (`start-first`, con *rollback* automático).</li><li>`docker service scale mims3_freeswitch=N`: AS-Front incorpora las réplicas nuevas solo, en ≤10 s.</li></ul> |

## Cómo queda el recorrido

```
Operador (P/I/S-CSCF, HSS, TAS)          │ Nuestro servicio
                                         │
UE ── P-CSCF ── S-CSCF ── iFC/desvío ──► │ AS-Front ──hash(dueño)──► FreeSWITCH #1 ┐
                 (P-Served-User,         │  · tope INVITE/s          FreeSWITCH #2 ├─► BD de buzones (MySQL)
                  P-Asserted-Identity)   │  · sondeo + failover      FreeSWITCH #N ┘    · vas.mailbox
                                         │                                │             · índice de mensajes
UE ══ voz (RTP) ══ RTPEngine ════════════════════════════════════════════╝           Audios: almacenamiento compartido
```

- **Plano de control:** la señalización del operador hasta AS-Front, y de ahí al pool.
- **Plano de usuario:** la voz pasa por RTPEngine y nunca toca los CSCF.
- **Datos:** BD de buzones y almacenamiento de audios, compartidos por todas las réplicas.

## Qué se desplegó en DEV

| Componente | Cambio |
|---|---|
| `mims3_freeswitch` | <ul><li>2 réplicas en el nodo IVR.</li><li>Directorio e índice en MySQL (secreto `mims3_fs_db_pass`).</li><li>Topes de 500 sesiones y 50 nuevas/s.</li><li>Límite de 2 CPU / 2 GB por réplica.</li><li>*Rolling update* `start-first`.</li></ul> |
| `mims3_asfront` | <ul><li>Dispatcher por dueño con failover.</li><li>Tope de 200 INVITE/s.</li><li>Pool regenerado desde `tasks.mims3_freeswitch`.</li></ul> |
| `mims3_rtpengine` | Tope de 2000 sesiones y reserva de 1 CPU. |
| `mims3_ui` | La pestaña Terminales escribe en `vas.mailbox` y vacía la caché de todas las réplicas. |
| MySQL | <ul><li>`vas.mailbox`.</li><li>BD `freeswitch` (índice de mensajes).</li><li>Usuario `freeswitch` con permisos mínimos.</li></ul> |

Los CSCF, el HSS y MySQL **no se reiniciaron**. El índice SQLite anterior se migró a MySQL una sola vez.

## Dimensionamiento orientativo para el operador

Supuestos, porque el RFP no fija el perfil de tráfico. Todo se recalcula con `scripts/estimar_almacenamiento_vms.py --buzones N`.

**Almacenamiento**, escenario medio de 5 mensajes de 30 s por buzón. Cada celda muestra neto / aprovisionado (×2 réplica + 30 %):

| Buzones | WAV actual | **Opus 16 kbit/s (recomendado)** | Metadatos BD |
|---|---|---|---|
| 1 M | 2,5 TB / 6,5 TB | **0,32 TB / 0,83 TB** | 4,6 GB |
| 10 M | 24,9 TB / 64,6 TB | **3,2 TB / 8,3 TB** | 46 GB |
| 30 M | 74,6 TB / 194 TB | **9,6 TB / 25 TB** | 138 GB |

**Cómputo para 10 M buzones** [INFERENCE]. Se supone:
- 0,2 depósitos y 0,2 escuchas por buzón al día, con un 10 % en la hora pico, lo que da ≈ 110 llamadas nuevas/s;
- 35 s de media por llamada, lo que da ≈ 3 900 llamadas simultáneas.

Con eso salen:
- **FreeSWITCH:** con el tope de 500 por réplica, 8 réplicas + 2 de reserva (N+2) de 4 vCPU. La prueba de estrés midió ≈ 0,4 % de un núcleo por llamada en WAV; Opus suma CPU al codificar.
- **RTPEngine:** ≈ 1,3 Gbit/s de voz en total. Necesita el módulo de kernel y nodos de media propios.
- **BD:** ≈ 110 escrituras/s y 50 M filas de índice. Basta MySQL/MariaDB con réplica, y un índice por `(username, domain)` en `voicemail_msgs`.

## Qué falta para producción (siguiente fase)

1. **Audios en almacenamiento de objetos (S3/MinIO) o NFS** compartido entre nodos. En DEV las 2 réplicas comparten un volumen local porque viven en el mismo nodo.
2. **Grabar en Opus 16 kbit/s**: 8× menos disco que WAV.
3. **Nodos de media dedicados** para RTPEngine, con módulo de kernel, separados físicamente de la señalización. En DEV comparte nodo con los CSCF.
4. **MySQL en alta disponibilidad** (primario + réplica) y respaldo diario. Hoy es un único contenedor, y el `root` de la maqueta tiene contraseña vacía en `%`: hay que cerrarlo.
5. **API de aprovisionamiento** para el BSS/CRM del operador sobre `vas.mailbox`. Hoy cumple ese papel la UI. La alternativa es el autoaprovisionamiento en el primer depósito.
6. **Acuerdo de interfaz con el operador**:
   - dirección SIP/SBC y TLS;
   - cabeceras (`P-Served-User`, `History-Info`/RFC 4458, `P-Asserted-Identity`);
   - formato del número (E.164);
   - cómo se gestiona el MWI.
7. **Validación del PIN sin pasar por la UI**: un servicio de autenticación propio, replicado.

## Operación rápida

```bash
# Desplegar o actualizar DEV (idempotente)
bash scripts/desplegar_dev.sh buzones-20261209
# Escalar el pool de FreeSWITCH
docker service scale mims3_freeswitch=4
# Ver el pool del dispatcher
docker exec <asfront> kamcmd -s unix:/run/kamailio/kamailio_asfront_ctl dispatcher.list
# Local
docker compose up -d && bash scripts/aplicar_bd_buzones.sh
```

## Reversión

El script deja respaldos con el tag del despliegue:
- en el nodo IVR: `/tmp/fs_antes_<tag>.tgz` y `/tmp/voicemail_default_<tag>.db`;
- en el nodo BD: `/tmp/vas_antes_<tag>.sql`;
- en el nodo Core: `/tmp/core_antes_<tag>.tgz`.

Para volver atrás:

1. Restaurar los tgz en `~/maqueta-ims-3`.
2. Revertir la UI:
   ```bash
   docker service update --image mims3_ui:terminales-20261202 mims3_ui
   ```
3. Volver a una réplica de FreeSWITCH con su volumen de índice local:
   ```bash
   docker service update --replicas 1 --secret-rm mims3_fs_db_pass --mount-add type=volume,source=mims3_fs_db,target=/var/lib/freeswitch/db --force mims3_freeswitch
   ```
4. Reiniciar AS-Front:
   ```bash
   docker service update --force mims3_asfront
   ```

## Evidencia

- Local: `test_maqueta.sh` **22/22**. El dueño aparece en el log de AS-Front (`dueño=0010100002` en el depósito). El índice queda en `freeswitch.voicemail_msgs` y el alta y baja de 0010100055 se aplican en el directorio al instante. [CODE]
- DEV, 2026-12-09, despliegue `buzones-20261209` con `scripts/desplegar_dev.sh`: [CODE]
  - Las 2 réplicas de FreeSWITCH arrancan con «BD de buzones en mims3_mysql» y resuelven UE2 desde `vas.mailbox`. El pool del dispatcher queda con 2 destinos activos (`AP`).
  - `SWARM_MODE=1 test_maqueta.sh`: **22/22**.
  - Reparto por dueño: UE1 cae siempre en una réplica y UE2 en la otra. Durante el *rolling update* el pool se actualizó solo.
  - **Failover:** se detuvo una réplica a las 11:13:26. A los ≤6 s había salido del pool y el tráfico iba a la otra. Swarm creó la réplica nueva y AS-Front la incorporó a los ~30 s, sin intervención.
  - El índice SQLite anterior estaba vacío (0 mensajes): no hubo nada que migrar.
  - Corrección durante el despliegue: se habían copiado a DEV dos XML de buzones locales (0010100010/20) y la UI los importó. Se borraron de DEV y el script ya no publica `directory/ims/`.
- Captura y análisis 3GPP (iter-32, `03_iteraciones/iter-32-dev-escalable/ANALISIS_ITER32.md`): [CODE]
  - 3GPP **27/28** en DEV, sin regresión frente a la iter-31. G3 sigue fallando por el MTU 1450 de la overlay. En local, **28/28**.
  - En el pcap, `X-Mailbox-Owner` es igual al P-Served-User en 7 de 7 peticiones, incluido el desvío a un usuario no registrado. Cada dueño cae siempre en la misma réplica: UE1 → .237; UE2 → .236 (depósito, MWI y PIN).
  - UI E2E **14/14** en 4 corridas seguidas tras corregir el cierre de pjsua (SA IPsec huérfanas), los logs multi-réplica y la prueba VMS vía el IVR 0100002.
