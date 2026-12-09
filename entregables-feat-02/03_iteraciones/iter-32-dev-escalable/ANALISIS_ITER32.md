# Iteración 32 — arquitectura escalable (FreeSWITCH ×2 + BD de buzones) — 2026-12-09

Primera captura con la arquitectura de escala operador desplegada en DEV
(`desplegar_dev.sh buzones-20261209`): AS-Front con dispatcher por dueño de buzón,
2 réplicas de FreeSWITCH, buzones en MySQL. Procedimiento de `doc/extraer-pcaps.md`:
`tcpdump -i any -s0 -w maqueta_ims.pcap` → `tshark -Y sip -w maqueta_ims_sip_only.pcap`
→ verificador 3GPP. [CODE]

## Resultados

| Corrida | E2E (`test_maqueta.sh`) | 3GPP (`check_3gpp.py`) | Dueño de buzón (`check_owner_routing.py`) | UI E2E |
|---|---|---|---|---|
| iter-31 DEV (antes, 1 FreeSWITCH) | 22/22 | 27/28 (G3) | — | 14/14 (intermitente) |
| **iter-32 DEV** (`iter-32-dev-escalable/`) | **22/22** | **27/28** (G3) | **O1 7/7, O2 PASS, 2 réplicas** | **14/14 ×4 seguidas** |
| **iter-32 local** (`../iter-32-local-escalable/`) | **22/22** | **28/28 (100 %)** | **O1 6/6, O2 PASS** | **14/14 ×5 seguidas** |

Evidencias: `test_maqueta.log`, `check_3gpp.md`, `check_owner_routing.md`, `nodes.json`
y los pcap de cada carpeta. [CODE]

## Comparación con análisis previos

- **Cumplimiento 3GPP sin regresión.** Las 27 reglas que pasaban en la iter-31 siguen en
  PASS: IMS-AKA (A1–A6, RES/AUTN verificados con Milenage), sec-agree e IPsec (S1–S6,
  130 paquetes ESP con ICV válido, 19 IK distintas), registro (R1–R5), sesión (C1–C5),
  MWI (M1–M3). [CODE]
- **G3 sigue en FAIL en DEV, solo por la red.** Las peticiones UDP de 1,4–2 kB
  (REGISTER, INVITE con SDP) se fragmentan en la overlay de Swarm (MTU 1450). En local,
  con bridge de MTU 9000, G3 pasa: es el mismo diagnóstico de la iter-31. La solución
  sigue siendo de infraestructura (MTU ≥ 2200 en el underlay) o SIP sobre TCP en Gm. [CODE] [DOC]
- **El AS-Front no altera la señalización ISC hacia el núcleo.** C4 (Route AS + ODI,
  P-Asserted-Identity, P-Served-User) y C5 (iFC terminating-unregistered) siguen en
  PASS. `X-Mailbox-Owner` solo aparece en el tramo interno AS-Front → FreeSWITCH. [CODE]
- **Tráfico nuevo: OPTIONS del dispatcher.** Hay 178 OPTIONS en DEV, frente a 0 en la
  iter-31. Son el sondeo de salud cada 5 s a cada réplica: unos 0,4 mensajes/s por
  réplica, despreciable frente al tráfico de señalización. [CODE] [INFERENCE]

## Enrutamiento por dueño (nuevo, `check_owner_routing.md`)

| Dueño (P-Served-User) | Peticiones | Réplica FreeSWITCH |
|---|---|---|
| 0010100001 (UE1) | 4 INVITE al IVR 0100002 | 172.32.0.237 |
| 0010100002 (UE2) | INVITE desviado (no registrado), SUBSCRIBE MWI, INVITE 0100004 (PIN) | 172.32.0.236 |

- **O1.** `X-Mailbox-Owner` es igual al P-Served-User (RFC 5502) del ISC en 7 de 7
  peticiones. Esto incluye el caso clave: UE1 llama a UE2 no registrado. Ahí el
  P-Asserted-Identity es UE1 y el dueño correcto es UE2. [CODE]
- **O2.** Todo lo que corresponde a un mismo buzón cae en la misma réplica: depósito,
  suscripción MWI y recuperación con PIN. Por eso el NOTIFY MWI sale del nodo que
  guardó el mensaje. [CODE]

## Fallos de la UI corregidos en esta iteración

| # | Síntoma | Causa raíz | Corrección (`interfaz/app.py`) |
|---|---|---|---|
| U1 | DEV: «Registro IMS UE1» falla en ~1 de cada 4 corridas. Tras el 2º REGISTER llega otro 401 | La UI mataba pjsua con `kill -9`, sin des-registrar. El P-CSCF acumulaba SA IPsec (30 vivas) hacia los mismos puertos del UE. A veces cifraba el 200 OK con una SA vieja; el UE lo descartaba y su retransmisión recibía un 401 nuevo. El HSS respondía bien (SAA 2001). [CODE] | Cierre ordenado: cada pipe de pjsua termina con `q` (des-registro por la SA) al activar la bandera `/tmp/pj_quit`. Solo después se fuerza. Es lo mismo que ya hacía `test_maqueta.sh`. |
| U2 | Variante de U1: la bandera de salida no se borraba y la siguiente llamada colgaba al marcar | `pkill -f pjsua` coincidía con el propio shell de `kill_sip` | Patrón `[p]jsua` (sin el literal en la orden) y espera que ignora zombis (el PID 1 del softphone es `sleep` y no los recoge) |
| U3 | El check «FreeSWITCH reproduce IVR» dependía de la réplica | Leía los logs de una sola tarea (`matches[0]`); con 2 réplicas, la llamada puede caer en la otra | `service_logs()`: une los logs de todas las réplicas |
| U4 | «VMS: mensaje grabado» FAIL (2 → 2) | Desde `e9cb6e5` el 0100003 solo escucha; el mensaje se deja por el IVR 0100002. La UI seguía llamando al 0100003 | `vms_call` marca al IVR 0100002, cuenta en el buzón 0100003 y exige audio (> 16 KB), igual que `test_maqueta.sh`. Textos de la pestaña VMS actualizados |
| U5 | Local con `docker-compose.local-ext.yml`: ningún registro respondía | `container_ipv4` devolvía la primera red en orden alfabético (`mims3_ext`), inalcanzable desde el softphone | Se prefiere la red IMS (`IMS_NETWORK`, por defecto `mims3_network`) |

UI desplegada en DEV como `mims3_ui:e2e-20261209`. La reversión es
`docker service update --image mims3_ui:buzones-20261209 mims3_ui`. [CONFIG]

## Observación para el operador (fuera del alcance del AS)

U1 también puede pasar con terminales reales. Si un móvil se reinicia o pierde cobertura
y vuelve a registrarse desde los mismos puertos antes de que expiren sus SA, este P-CSCF
de laboratorio (Kamailio `ims_ipsec_pcscf`) conserva las SA viejas hasta que caducan.
TS 33.203 §7.4 prevé borrar las SA antiguas cuando el UE empieza a usar las nuevas. En
Millicom el P-CSCF es del operador, así que el riesgo no está en nuestro AS. Conviene
confirmarlo con su proveedor del núcleo en las pruebas de integración. [DOC] [INFERENCE]

## Filtro literal frente a filtro ampliado

`maqueta_ims_sip_only_comando_literal.pcap` sale del comando literal de
`doc/extraer-pcaps.md` (`-Y sip`):

- **DEV, 16/28.** En la overlay, `-Y sip` guarda solo el último fragmento IP de cada
  mensaje grande.
- **Local, 20/28.** Sin el decodificador ESP-NULL, tshark no ve como SIP lo que va por
  la SA.

El pcap principal usa el filtro de `capture_iteration*.sh`: ESP-NULL más los fragmentos
`ip.flags.mf == 1`. Ese es el que se evalúa. [CODE]

## Herramientas

- `scripts/check_owner_routing.py` (nuevo): reglas O1/O2, integrado en
  `capture_iteration.sh` y `capture_iteration_swarm.sh`.
- `capture_iteration_swarm.sh`: `nodes.json` ahora mapea todas las réplicas de cada
  servicio. Antes solo la primera, y la 2ª FreeSWITCH aparecía como IP desconocida.
