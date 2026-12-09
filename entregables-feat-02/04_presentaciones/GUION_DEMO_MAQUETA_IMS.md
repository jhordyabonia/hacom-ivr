# Guion de la demo — Maqueta Core IMS + IVR + Buzón de voz (uVAS 2026)

> **Audiencia:** todo el equipo, incluido el director. **Duración:** 45 minutos (40 de exposición y 5 de preguntas).
> **Entorno:** DEV, Docker Swarm de 3 nodos (`192.168.5.231` Core IMS · `.232` Base de datos · `.233` IVR + VMS). UI en `http://192.168.5.233:8090/`.
> **Fuentes de las cifras:** `07_pruebas_estres/INFORME_PRUEBAS_ESTRES.md`, `06_arquitectura/matriz_formatos_audio.md`, `06_arquitectura/HLD_Maqueta_IMS_uVAS.md`, `maqueta-ims-3/scripts/estimar_almacenamiento_vms.py` y `08_qa/INFORME_QA.md`. Cada cifra lleva su etiqueta de evidencia.

---

## 0. Preparación (T−30 min, no se presenta)

| # | Comprobación | Cómo | OK si |
|---|---|---|---|
| 1 | VPN de DEV activa en el PC **o** en el teléfono (comparten un perfil: solo uno a la vez) | `ip route get 192.168.5.231` | sale por el túnel de DEV |
| 2 | Stack sano | UI → pestaña **Estado** | 14 contenedores en verde y 5 listeners SIP |
| 3 | Regresión | `SWARM_MODE=1 bash maqueta-ims-3/scripts/test_maqueta.sh` | 22/22 PASS (guardar el log como plan B) |
| 4 | Terminal de demo **sin** dar de alta | UI → **Terminales** | el número elegido (p. ej. `0010100020`) no aparece |
| 5 | Teléfono con Linphone instalado, transporte **TCP**, `nat_helper` desactivado | Manual 3.0 | — |
| 6 | Buzón `0100003` vacío o con 1–2 mensajes conocidos | UI → **VMS** | — |
| 7 | Altavoz del PC conectado a la sala (para que se oigan las locuciones) | — | — |
| 8 | Pestañas abiertas: UI, este guion, diagrama `06_arquitectura/arquitectura_alto_nivel.drawio` y `arquitectura_bajo_nivel.drawio` | — | — |

**Regla:** no se reinicia ningún CSCF el día de la demo. Tras un reinicio, el REGISTER devuelve 504 durante unos 4 minutos (QA-23). [DOC]

---

## Agenda

| Minuto | Bloque | Quién habla / qué se muestra |
|---|---|---|
| 00:00–02:00 | 1. Apertura y objetivo | Diapositiva de título |
| 02:00–08:00 | 2. Arquitectura | Diagrama de alto nivel y de despliegue |
| 08:00–22:00 | 3. Demo en vivo paso a paso | UI + teléfono |
| 22:00–27:00 | 4. Bajo nivel: señalización | Diagrama de bajo nivel y captura |
| 27:00–31:00 | 5. Bajo nivel: transporte de la media | Diagrama de bajo nivel |
| 31:00–36:00 | 6. Formatos de audio, recomendación y disco | Tablas de este guion |
| 36:00–39:00 | 7. Consumo de recursos y capacidad | Gráficas del informe de estrés |
| 39:00–42:00 | 8. Escala operador: integración y crecimiento (nuevo) | `06_arquitectura/CAMBIOS_ARQUITECTURA_ESCALABLE.md` |
| 42:00–43:00 | 9. Calidad, riesgos y próximos pasos | — |
| 43:00–45:00 | Preguntas | — |

---

## 1. Apertura y objetivo (00:00–02:00)

**Decir:**
- «Montamos una red IMS completa, como la de un operador, en tres servidores. Sobre ella corren un IVR y un buzón de voz.»
- «El objetivo es demostrar, con estándares 3GPP, el camino completo: registro seguro del terminal, llamada al servicio, mensaje de voz, aviso de mensaje nuevo y recuperación con PIN. Al final verán cuánto disco y cuántos recursos necesita.»
- «Todo lo que vamos a ver está medido: 22 de 22 pruebas automáticas y 27 de 28 reglas 3GPP verificadas sobre capturas reales.» [CODE]

---

## 2. Arquitectura (02:00–08:00)

### 2.1 Alto nivel (02:00–04:30) — mostrar `arquitectura_alto_nivel.drawio`

| Capa | Componente | Para qué sirve (en una frase) |
|---|---|---|
| Acceso | **P-CSCF** (Kamailio) | Puerta de entrada del teléfono. Negocia la seguridad (IPsec) y ancla la media en RTPEngine. |
| Control | **I-CSCF** (Kamailio) | Consulta al HSS qué S-CSCF atiende a cada abonado. |
| Control | **S-CSCF** (Kamailio) | Autentica, guarda el registro y decide, con las reglas iFC, qué llamadas van a un servicio. |
| Datos | **HSS** (PyHSS + Diameter Cx) | Base de abonados: claves de autenticación y perfil de servicio. |
| Servicio | **AS-Front** (Kamailio) | Nuestra frontera con el core del operador. Lee el dueño del buzón de la señalización, reparte entre los FreeSWITCH y protege de la sobrecarga. |
| Servicio | **FreeSWITCH** (pool de réplicas) | Servidor de aplicación sin estado: IVR, buzón, PIN y avisos MWI. Se escala añadiendo réplicas. |
| Datos | **BD de buzones** (MySQL) | Qué buzones existen y el índice de sus mensajes, compartido por todas las réplicas. |
| Media | **RTPEngine** | Relevo de la voz: une la red del teléfono con la red interna y traduce SRTP↔RTP. |
| Operación | **UI web** (Flask) | Estado, pruebas, buzones y, desde hoy, el alta de terminales. |

**Decir:** «En producción, el core (P/I/S-CSCF y HSS) es **del operador**: aquí lo simulamos. Lo nuestro empieza en AS-Front.» «Separamos los tres planos: el **control** (SIP, en Kamailio), los **datos de abonado** (HSS y MySQL) y la **media** (RTPEngine y FreeSWITCH). Por eso cada uno escala por separado.»

### 2.2 Despliegue (04:30–06:30) — mostrar la sección 6 del HLD

| Nodo | vCPU / RAM | Servicios |
|---|---|---|
| `.231` Core IMS (manager Swarm) | 4 / 7,9 GB | DNS, P/I/S-CSCF, AS-Front, RTPEngine |
| `.232` Base de datos | 2 / 3,9 GB | MySQL, Redis, PyHSS (API, HSS, Diameter) |
| `.233` IVR + VMS | 4 / 7,9 GB | FreeSWITCH ×2 réplicas, UE de pruebas, UI |

[CONFIG] Todo corre en contenedores orquestados por Docker Swarm, con redes overlay separadas: `mims3_network` (IMS), `mims3_isc` (S-CSCF ↔ AS) y `mims3_management` (UI ↔ Docker).

### 2.3 Números del servicio (06:30–08:00)

| Número | Servicio |
|---|---|
| `0100002` | IVR con menú DTMF. Si no se marca nada, deja un mensaje en el buzón `0100003`. |
| `0100003` | Buzón compartido de demo: 1 escuchar · 2 borrar · 3 contraseña |
| `0100004` | Buzón **propio** con PIN: escuchar, guardar y borrar |
| `00101XXXXX` | Número del abonado. Si no está registrado, la llamada cae en su buzón (*terminating unregistered*). |

---

## 3. Demo en vivo paso a paso (08:00–22:00)

| Minuto | Paso | Acción en pantalla | Qué decir / qué se ve | Plan B si falla |
|---|---|---|---|---|
| 08:00 | 3.1 Estado | UI → **Estado** | «14 contenedores en 3 nodos, todos en verde. Cada CSCF escucha en su puerto SIP.» | Captura de pantalla previa |
| 09:00 | 3.2 **Alta de terminal** (nuevo) | UI → **Terminales** → número `0010100020`, nombre «Demo dirección», PIN `2468` → **Registrar terminal** | Aparecen 3 pasos en verde: abonado en el HSS (con su iFC), buzón en la **BD de buzones** (activo al instante en todas las réplicas) y PIN guardado como hash. «Antes esto eran tres altas manuales en tres sistemas.» La UI muestra servidor, usuario y contraseña del softphone **una sola vez**. | Usar el terminal UE3 `0010100009`, ya configurado |
| 10:30 | 3.3 Configurar el softphone | Linphone → cuenta SIP: usuario `0010100020`, auth `0010100020@ims.mnc001.mcc001.3gppnetwork.org`, servidor `192.168.5.231:5060` **TCP**, contraseña copiada | «El teléfono comercial usa SIP Digest (perfil no-3GPP, TS 33.203 Anexo N); el UE IMS de laboratorio usa IMS-AKA con IPsec.» | — |
| 11:30 | 3.4 Registro | Linphone pasa a «Conectado»; UI → **Logs** → `mims3_scscf` | Se ve el `REGISTER` → `401` → `REGISTER` → `200 OK`. | Mostrar `test_maqueta.log` (paso 1) |
| 12:30 | 3.5 IVR | Llamar a `0100002` desde el teléfono, con el altavoz a la sala | Locución nueva con **voz neural**: bienvenida y menú. Marcar **1** (saldo) y luego **2** (ayuda). «Las locuciones se regrabaron con un motor de IA (Piper) que corre en nuestro propio equipo: los textos no salen a internet.» | Llamada desde la UI: **Operación** → «Llamada UE1 → 0100002» |
| 14:30 | 3.6 Mensaje de voz | Volver a llamar a `0100002` y no marcar nada | «Para dejar su mensaje…», tono y grabación. Hablar 10 s y colgar. | UI → **VMS** → «Enviar un mensaje desde la web» |
| 16:00 | 3.7 Ver el mensaje en la web | UI → **VMS** → Actualizar | El mensaje aparece con fecha, tamaño (≈ 16 KB por segundo) y reproductor. Reproducirlo en la sala. | — |
| 17:00 | 3.8 Buzón compartido | Llamar a `0100003` → **1** | «Estos son sus mensajes, del más reciente al más antiguo…» | — |
| 18:00 | 3.9 Buzón propio y MWI | Cerrar sesión en Linphone (o modo avión) y llamar a `0010100020` desde UE3 | El S-CSCF ve al abonado no registrado y la iFC (SessionCase 2) envía la llamada a FreeSWITCH, que graba en el buzón del abonado. Al volver a registrarse, el teléfono recibe el **NOTIFY de mensaje en espera** (icono de buzón). | Paso 4 de `test_maqueta.log` (MWI `yes`) |
| 19:30 | 3.10 Recuperación con PIN | Desde `0010100020`, llamar a `0100004` → PIN `2468` → **1** escuchar → **7** borrar | «Bienvenido a su buzón… Para borrar este mensaje, marque siete…». El PIN se valida contra el hash PBKDF2; tras 5 fallos el buzón se bloquea 15 min. | Paso 4 de `test_maqueta.log` |
| 21:00 | 3.11 Prueba automática | UI → **Prueba E2E** → Ejecutar (o mostrar el log) | «Este mismo recorrido se valida solo en cada despliegue: 22 de 22.» | Log guardado en T−30 |

**Cierre del bloque:** «Alta, registro, IVR, buzón, aviso y recuperación: el recorrido completo de un servicio uVAS, sobre IMS estándar.»

---

## 4. Bajo nivel — señalización (22:00–27:00)

> Explicación corta. Mostrar `arquitectura_bajo_nivel.drawio` y, si se pide, `check_3gpp.md` de la iteración final.

### 4.1 Registro con IMS-AKA + IPsec (22:00–24:00)

1. **UE → P-CSCF:** `REGISTER` con `Security-Client` (algoritmos y SPI/puertos IPsec que propone el terminal).
2. **P-CSCF → I-CSCF:** el I-CSCF pregunta al HSS por Diameter Cx (**UAR/UAA**) qué S-CSCF atiende al abonado.
3. **S-CSCF → HSS:** pide vectores de autenticación (**MAR/MAA**): RAND, AUTN, XRES, CK, IK.
4. **S-CSCF → UE:** `401 Unauthorized` con `WWW-Authenticate: Digest algorithm=AKAv1-MD5, nonce = RAND‖AUTN`. De camino, el P-CSCF toma CK/IK y crea las **asociaciones de seguridad IPsec ESP** (TS 33.203).
5. **UE:** su USIM comprueba AUTN (red auténtica) y calcula RES. El segundo `REGISTER` viaja **dentro del túnel IPsec**, con la respuesta derivada de RES.
6. **S-CSCF:** compara con XRES, descarga el perfil y sus reglas iFC (**SAR/SAA**) y responde `200 OK` con `Service-Route` y `Path`.

**Decir:** «Autenticación mutua: el teléfono comprueba la red y la red comprueba el teléfono. Desde el segundo mensaje, todo va cifrado e íntegro.» El softphone comercial usa Digest MD5 por TCP, sin IPsec, solo en el perfil de demo (`NON3GPP_DIGEST=1`).

### 4.2 Llamada al servicio (24:00–25:30)

1. `INVITE sip:0100002@dominio` (con SDP) → P-CSCF → S-CSCF, por la `Service-Route` del registro.
2. El S-CSCF evalúa las **iFC**: método INVITE + caso de sesión originante + destino `0100002..4` ⇒ envía al **AS-Front** por la red ISC.
3. AS-Front → FreeSWITCH (SIP plano dentro de la red de servicio). FreeSWITCH contesta `200 OK` con su SDP.
4. La respuesta vuelve por el mismo camino (`Record-Route`). El P-CSCF pide a RTPEngine (*offer/answer*) que reescriba las direcciones del SDP.
5. `ACK` y, al colgar, `BYE` siguen la ruta grabada.

### 4.3 Buzón y aviso de mensaje (25:30–27:00)

- **Depósito:** llamada a un abonado **no registrado** ⇒ iFC *terminating-unregistered* (SessionCase 2) ⇒ FreeSWITCH `mod_voicemail` graba en el buzón del MSISDN.
- **MWI (TS 24.606 / RFC 3842):** el teléfono se suscribe con `SUBSCRIBE Event: message-summary`; con cada mensaje nuevo, leído o borrado, FreeSWITCH envía `NOTIFY` con `Messages-Waiting: yes/no` y el contador `nuevos/guardados`.
- **DTMF:** las teclas viajan como eventos RFC 4733 (`telephone-event`) **dentro del flujo RTP**, no como mensajes SIP.

---

## 5. Bajo nivel — transporte de la media (27:00–31:00)

1. **Negociación (SDP):** códec G.711 (PCMU/PCMA, 8 kHz), paquetes de 20 ms y `telephone-event/8000` para DTMF. El SDP solo describe; la voz no pasa por los CSCF.
2. **Anclaje:** la voz sigue el camino `Teléfono ⇄ RTPEngine (interfaz ext, 192.168.5.231:49900–49999) ⇄ RTPEngine (interfaz int, overlay) ⇄ FreeSWITCH`. RTPEngine resuelve NAT (*latching* del primer paquete) y separa la red externa de la interna.
3. **Cifrado:** Linphone exige SRTP (SDES, `a=crypto`). RTPEngine cifra y descifra hacia el teléfono y entrega RTP plano a FreeSWITCH (QA-24). [CODE]
4. **Tamaño de cada paquete:** 160 B de voz + 12 RTP + 8 UDP + 20 IP = **200 B cada 20 ms ⇒ 80 kbit/s por sentido** a nivel IP (≈ 100 kbit/s dentro de la overlay VXLAN, que añade ~50 B). RTCP va por el puerto siguiente. [INFERENCE]
5. **En FreeSWITCH:** reproduce las locuciones (PCM16 8 kHz, se codifican a G.711 sin remuestrear) y graba decodificando G.711 a PCM16: **16 000 B/s en disco**. [CODE]
6. **Limitación conocida:** RTPEngine reenvía en espacio de usuario porque el módulo de kernel no carga en DEV. Funciona, pero consume más CPU por llamada que en producción. [CONFIG]

**Decir:** «La señalización decide; la media viaja aparte, por el camino más corto posible, y solo RTPEngine y FreeSWITCH la tocan.»

---

## 6. Formatos de audio, recomendación y disco (31:00–36:00)

### 6.1 Tamaño de un mensaje (por archivo, sin réplica) [CODE: `estimar_almacenamiento_vms.py`]

| Duración | **WAV PCM16 8 kHz (actual)** | WAV G.711 | **Opus 16 kbit/s (recomendado)** | AMR-NB 12,2 |
|---|---|---|---|---|
| 30 s | 483 KB | 242 KB | **61 KB** | 49 KB |
| 60 s | 963 KB | 483 KB | **123 KB** | 98 KB |
| 300 s (máximo configurado) | 4,8 MB | 2,4 MB | **0,6 MB** | 0,5 MB |

Medido en la maqueta: un mensaje de 17 s ocupa 272 044 B, es decir, 16 000 B/s + 44 B de cabecera. [CODE]

### 6.2 1 millón de buzones (escenario medio: 5 mensajes de 30 s por buzón)

| Formato | Neto | Provisionado (×2 réplica, +30 % holgura) |
|---|---|---|
| WAV PCM16 (actual) | 2,5 TB | 6,5 TB |
| G.711 | 1,2 TB | 3,2 TB |
| **Opus 16 kbit/s** | **0,32 TB** | **0,83 TB** |
| AMR-NB | 0,26 TB | 0,67 TB |

- Solo el **alta** de un buzón vacío ocupa ~1,5 KB (directorio, HSS y PIN): ~1,5 GB por millón. El espacio lo ponen los mensajes, no la provisión. [INFERENCE]
- Las locuciones del IVR y el buzón (19 archivos, 112 s) ocupan 1,8 MB: es despreciable. [CODE]
- Los escenarios de uso son supuestos: el RFP no fija retención ni perfil de tráfico. [ASSUMPTION]

### 6.3 Recomendación (decir en 3 frases)

1. **Guardar los mensajes en Opus 16 kbit/s (Ogg, mono): 8 veces menos disco que el WAV actual (−87,5 %)**, con calidad de banda ancha, libre de regalías y reproducible en web y móvil. [DOC] [INFERENCE]
2. **No se pierde calidad perceptible:** la llamada llega en G.711 (banda estrecha) y guardarla en un formato más grande no recupera lo que la red ya recortó.
3. **Migración segura:** se sigue grabando en WAV y se transcodifica a Opus de forma asíncrona, hasta validar la grabación directa con `mod_opusfile` y `libopusenc`. Las locuciones se quedan en WAV/G.711 para no gastar CPU al reproducirlas.

Descartados: MP3 (necesita el doble de bitrate para igualar), G.729 (licencias, peor calidad y no se reproduce en web), AMR/AAC (patentes, sin escritor de archivo en FreeSWITCH). [INFERENCE]

---

## 7. Consumo de recursos y capacidad (36:00–39:00) [CODE: informe de estrés]

| Medida | Resultado |
|---|---|
| Llamadas de la batería | **1 030 de 1 030** completadas (IVR y buzón), sin errores de transporte |
| Tiempo de establecimiento (INVITE → 200 OK) | p50 ≈ 121 ms · p95 ≤ 149 ms, de 10 a 45 llamadas simultáneas |
| CPU de los nodos con 45 llamadas | Core 4,5 % · IVR 6,7 % · BD 7,2 % |
| FreeSWITCH | ≈ 0,4 % de un núcleo y ≈ 0,9 MB de RAM **por llamada** (19,5 % y 76 MB con 45) |
| RTPEngine | ≈ 5 % de un núcleo y 78 MB con 45 llamadas |
| Red | ≈ 80 kbit/s IP por sentido y por llamada (G.711) |
| Disco por grabación activa | 16 KB/s en WAV (2 KB/s en Opus 16) |
| Capacidad extrapolada de FreeSWITCH (4 vCPU) | ≈ 600 llamadas por CPU; antes limitarían la E/S de disco y `max-sessions` [INFERENCE] |

**Primer cuello de botella medido: el HSS.** Con una ráfaga de 50 registros a 5 por segundo, el 12 % recibió 504 y la CPU del nodo de BD llegó al 67,6 % (Redis al 84 %). Para producción: HSS con más vCPU o comercial, base de datos que no sea SQLite y registros escalonados en los clientes. [CODE] [INFERENCE]

---

## 8. Escala operador: integración y crecimiento (39:00–42:00)

**Decir (39:00):** «El servicio es para un operador con millones de buzones. Su core no es nuestro: nos llega la llamada por SIP y en ella viene de quién es el buzón.»

| Pregunta del negocio | Respuesta de la arquitectura |
|---|---|
| ¿Cómo sabemos de quién es el buzón? | El operador nos manda `P-Served-User` (abonado servido) y `P-Asserted-Identity` (quien llama, ya autenticado por su red). AS-Front lo traduce a `X-Mailbox-Owner`. [CODE] |
| ¿Dónde están los buzones? | En una **BD de buzones** (`vas.mailbox`) y el índice de mensajes también en MySQL: una sola fuente de verdad para todas las réplicas. [CODE] |
| ¿Cómo crece? | `docker service scale mims3_freeswitch=N`. AS-Front incorpora las réplicas en ≤ 10 s y reparte por dueño, así el depósito, la escucha y el MWI de un buzón caen en la misma réplica. [CODE] |
| ¿Y si se cae un FreeSWITCH? | AS-Front lo detecta por `OPTIONS` (5 s) y reintenta la llamada en otra réplica. [CODE] |
| ¿Y si hay un pico? | Topes por capa con 503 limpio: 200 INVITE/s en AS-Front, 500 sesiones por FreeSWITCH, 2000 en RTPEngine, más límites de CPU/RAM. Se protege a quien ya está en llamada. [CODE] |
| ¿Cuánto para 10 M de buzones? | Disco en Opus: 3,2 TB netos / 8,3 TB aprovisionados. ≈ 3 900 llamadas simultáneas en hora pico → ≈ 10 réplicas de FreeSWITCH de 4 vCPU (supuestos en el documento de cambios). [INFERENCE] |

**Mostrar (41:00), si hay VPN:** `docker service ls` con `mims3_freeswitch 2/2` y el pool del dispatcher (`kamcmd … dispatcher.list`, dos destinos `AP`).

## 9. Calidad, riesgos y próximos pasos (42:00–43:00)

- **Calidad:** E2E 22/22 · 3GPP 27/28. La regla G3 falla por fragmentación UDP con MTU 1450 y se resuelve con *jumbo frames* o con SIP sobre TCP en Gm. [CODE]
- **Riesgos abiertos:** la UI no tiene autenticación ni roles (no exponerla fuera de la VPN); HSS en SQLite; RTPEngine en espacio de usuario; el buzón `0100003` es compartido.
- **Próximos pasos:** (1) audios en almacenamiento de objetos (S3/MinIO) y grabación en Opus; (2) nodos de media dedicados con RTPEngine en kernel; (3) MySQL en alta disponibilidad; (4) API de aprovisionamiento para el BSS del operador y acuerdo de interfaz SIP; (5) autenticación de la UI.

---

## Anexo A — Preguntas probables y respuesta corta

| Pregunta | Respuesta |
|---|---|
| ¿Cuánto disco para 1 M de buzones? | 2,5 TB netos en el formato actual y 0,32 TB en Opus (escenario medio; 6,5 y 0,83 TB provisionados). |
| ¿Hay límite de buzones? | No hay tope configurado. Hoy los límites son la numeración (100 000 números `00101XXXXX`) y el HSS de laboratorio. |
| ¿Cuánto ocupa un mensaje? | 16 KB por segundo en WAV (≈ 1 MB por minuto); en Opus, 2 KB por segundo. |
| ¿Las voces son de un proveedor externo? | No. Piper TTS (código abierto, MIT) corre en nuestro equipo; los textos no salen. Se regeneran con `maqueta-ims-3/scripts/locuciones/generar_locuciones.sh`. |
| ¿Es estándar 3GPP? | Sí en registro (IMS-AKA, IPsec), encaminamiento por iFC/ISC y MWI; verificado con 27 reglas sobre capturas reales. |
| ¿Necesitamos acceso al core del operador? | No. Solo que su iFC o desvío apunte a nuestra dirección SIP y que envíe `P-Served-User` / `P-Asserted-Identity`. |
| ¿Se puede tener varios FreeSWITCH? | Sí: hoy corren 2 réplicas en DEV detrás del dispatcher de AS-Front; escalar es un comando. |
| ¿Una saturación tumba el servicio? | No debería: cada capa tiene un tope y rechaza el exceso con 503; las llamadas en curso no se degradan. La separación física de la media va en la fase de producción. |
| ¿Cuántas llamadas aguanta? | 45 simultáneas sin esfuerzo (CPU < 8 % por nodo); se extrapolan cientos con el hardware actual. |

## Anexo B — Locuciones regrabadas

Voz neural `es_MX-claude-high` (Piper TTS, sin conexión), PCM16 8 kHz mono, banda 120–3600 Hz y pico a −3 dBFS. Los textos están en `maqueta-ims-3/scripts/locuciones/textos.txt`. Nuevas: `vms_escuchar_siguiente` y `vms_opciones_mensaje`; antes, el menú de recuperación por PIN reproducía el menú del IVR o silencio.
