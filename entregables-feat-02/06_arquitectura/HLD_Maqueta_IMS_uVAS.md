# HLD — Maqueta Core IMS / uVAS

- **Versión:** 1.1
- **Estado:** borrador técnico para revisión y aprobación
- **Fecha:** 23 de octubre de 2026 · **Actualizado:** 9 de diciembre de 2026 (arquitectura de buzones escalable: ADR-06 a ADR-10)
- **Alcance:** arquitectura lógica y despliegue actual de la maqueta IMS/uVAS en DEV.
- **Audiencia:** equipo de telecomunicaciones, desarrollo, infraestructura y operación.

> Este documento describe el estado de DEV respaldado por el Compose Swarm y los entregables de validación disponibles. No constituye una arquitectura de producción ni un SLA aprobado. [DOC] [CODE] [CONFIG]

## 1. Resumen ejecutivo

> **Actualización 2026-12-09.** El servicio se ofrecerá a un operador móvil grande (Millicom), con millones de buzones, cuyo núcleo IMS (CSCF, HSS) es **del operador**: nuestra plataforma es un servidor de aplicaciones detrás de AS-Front. Se adoptó y desplegó en DEV un **pool de FreeSWITCH sin estado** con dispatcher por dueño del buzón y failover, una **BD de buzones** (`vas.mailbox` + índice de mensajes en MySQL) como fuente de verdad, identidad del dueño tomada de la señalización (`P-Served-User` / `P-Asserted-Identity`) y **control de sobrecarga** por capa con límites de recursos. Ver ADR-06 a ADR-10 y el resumen [CAMBIOS_ARQUITECTURA_ESCALABLE.md](CAMBIOS_ARQUITECTURA_ESCALABLE.md). En este documento, los CSCF y PyHSS de la maqueta pasan a ser el **simulador del core del operador**. [CODE] [DOC]

La maqueta implementa un núcleo IMS y servicios uVAS sobre Docker Swarm distribuido en tres servidores: Core IMS, Base de Datos y Core IVR+VoiceMail. Kamailio provee las funciones P-CSCF, I-CSCF, S-CSCF y AS-Front; PyHSS provee API/HSS/Diameter y utiliza SQLite; FreeSWITCH implementa IVR y VoiceMail; RTPEngine ancla medios; MySQL almacena datos de Kamailio/VAS; Redis está configurado como servicio auxiliar de PyHSS; DNS resuelve el dominio de laboratorio; y una UI Flask expone estado y pruebas E2E. [CODE]

El despliegue declara una réplica por servicio, salvo FreeSWITCH (pool de 2 réplicas desde 2026-12-09, ADR-08), y usa redes overlay separadas para tráfico general, ISC y gestión. La UI se agenda en el nodo IVR; tres proxies HAProxy filtran el acceso de la UI a la API Docker de cada nodo. [CODE]

La evidencia de la iteración final en DEV registra 22/22 verificaciones funcionales E2E y 14/14 contenedores de aplicación activos. El análisis 3GPP de la captura de esa iteración reporta 27/28 reglas aprobadas; la excepción registrada es G3, relacionada con MTU y fragmentación UDP. Estos resultados son evidencia de laboratorio de la iteración indicada, no una afirmación de estado vivo al momento de leer este documento. [CODE]

El acceso móvil a la web se identifica en DEV mediante `http://192.168.5.233:8090/`. El acceso SIP/RTP externo desde un softphone Android no forma parte de la topología Swarm actual: el P-CSCF no está publicado fuera de la overlay. La integración del cliente VPN con rutas hacia DEV también requiere confirmación de infraestructura. [CONFIG] [DOC]

## 2. Objetivo, alcance y exclusiones

### Objetivos

- Representar de forma compartida el contexto, los contenedores y la distribución de la maqueta en DEV. [CODE] [CONFIG]
- Explicar los flujos principales de registro IMS, llamada/IVR, VoiceMail y gestión. [CODE] [DOC]
- Registrar decisiones, límites, atributos de calidad observados y pendientes de aprobación. [INFERENCE]

### Incluido

- Señalización IMS de laboratorio con IMS-AKA y seguridad Gm mediante IPsec ESP. [CODE]
- Servicios de registro, selección de S-CSCF, perfiles de suscriptor/iFC e interworking ISC hacia aplicaciones. [CODE]
- IVR, DTMF, depósito y recuperación de mensajes, y MWI. [CODE]
- Pruebas E2E, observabilidad de servicios desde la UI y despliegue sobre tres nodos Swarm. [CODE] [CONFIG]
- Acceso web de usuario desde la red DEV; desde VPN móvil solo se considera soportado tras comprobar la ruta y la respuesta HTTP (R7). [ASSUMPTION]

### Fuera de alcance

- Una red IMS de operadora, interconexión con PSTN, carrier-grade SBC o tránsito de llamadas públicas. [INFERENCE]
- Alta disponibilidad, escalado horizontal validado, DR, copias de seguridad verificadas, RTO/RPO y SLA de producción; estos objetivos no están definidos en los artefactos examinados. [DOC]
- Afirmar que Linphone u otro softphone comercial puede registrar sin habilitar un perfil no-3GPP Digest y publicar/accesibilizar el endpoint SIP. [CODE] [CONFIG]
- Dimensionamiento de capacidad de producción y certificación completa 3GPP del producto. [DOC]

## 3. Usuarios y sistemas externos

| Actor | Interacción con la maqueta | Estado |
|---|---|---|
| UE IMS de prueba | REGISTER, autenticación IMS-AKA, establecimiento IPsec y llamadas SIP. [CODE] | Validado mediante el UE de prueba incluido y los artefactos E2E/captura citados. [CODE] |
| Operador de laboratorio | Consulta estado, logs y ejecuta pruebas/acciones en la UI. [CODE] | UI desplegada en DEV; revisar autenticación y roles antes de habilitar acceso amplio (R5). [ASSUMPTION] |
| Administrador de plataforma | Gestiona Swarm y nodos por SSH/Docker. [CONFIG] | El acceso administrativo está asociado a las cuentas del entorno; su ciclo de altas/bajas no se documenta aquí. [CONFIG] |
| Usuario externo Android | Puede solicitar acceso a UI por VPN y, si se habilita, SIP/RTP. [DOC] | UI identificada; la conectividad real debe comprobarse desde el teléfono siguiendo R2, R3 y R7. [ASSUMPTION] |
| Servicio OpenVPN | El perfil cliente declara un endpoint OpenVPN. [CONFIG] | Verificar con el administrador de red la ruta permitida entre el túnel y DEV y probarla desde el teléfono (R7). [ASSUMPTION] |

## 4. Diagrama C4 — contexto

La frontera discontinua representa la red privada del laboratorio. El endpoint OpenVPN se muestra fuera del clúster porque el perfil de cliente referencia un servidor VPN, pero su terminación física/lógica y sus rutas no están definidas en el Compose de la maqueta. [CONFIG] [INFERENCE]

```mermaid
flowchart LR
    UE["UE IMS de prueba<br/>pjsua IMS-AKA/IPsec"]
    WebUser["Operador / navegador"]
    Android["Redmi 13<br/>OpenVPN + Linphone opcional"]
    VPN["Endpoint OpenVPN<br/>fuera del stack mims3"]
    subgraph Dev["DEV — red privada del laboratorio"]
        IMS["Maqueta Core IMS<br/>P/I/S-CSCF + PyHSS/HSS"]
        Apps["Servicios uVAS<br/>AS-Front + FreeSWITCH<br/>IVR / VMS"]
        Media["RTPEngine"]
        Ops["UI de operación y pruebas E2E"]
    end
    UE -->|"Gm: SIP; AKA; IPsec ESP"| IMS
    IMS -->|"ISC / iFC"| Apps
    Apps -->|"SIP + control de medios"| Media
    UE <-->|"RTP anclado"| Media
    WebUser -->|"HTTP :8090"| Ops
    Android --> VPN
    VPN -.->|"Ruta a DEV pendiente de confirmar"| Ops
    Android -.->|"SIP/RTP externo no publicado"| IMS
```

## 5. Diagrama C4 — contenedores y responsabilidades

| Contenedor/servicio | Responsabilidad arquitectónica | Datos o estado relevante |
|---|---|---|
| `dns` | Resolución del dominio de laboratorio y nombres de servicios. [CODE] | Configuración DNS de la red de prueba. [CODE] |
| `pcscf` (Kamailio IMS) | Borde Gm; procesa REGISTER/INVITE, autenticación IMS-AKA y negociación sec-agree/IPsec. [CODE] | Estado de señalización y políticas/SA IPsec del flujo de UE. [CODE] |
| `icscf` (Kamailio IMS) | Selección/enrutamiento inicial hacia S-CSCF y señalización IMS. [CODE] | Estado de servicio y configuración. [CODE] |
| `scscf` (Kamailio IMS) | Control de sesión, registro, contacto y evaluación de iFC; invoca AS por ISC. [CODE] | Estado IMS y registros sobre MySQL. [CODE] |
| `pyhss_api`, `pyhss_hss`, `pyhss_diameter` | Aprovisionamiento/API de suscriptores, función HSS y señalización Diameter. [CODE] | Los tres servicios montan `pyhss_db` en `/var/lib/pyhss`; la configuración declara SQLite en `hss.db`. El volumen nombrado es local y los servicios se colocan en el mismo nodo; no es almacenamiento compartido entre nodos ni HA. [CODE] |
| `mysql` | Persistencia relacional de P-/I-/S-CSCF y del esquema VAS usado por la UI. [CODE] | El volumen `mims3_database` es local al nodo de Base de Datos; la réplica única no ofrece failover de datos. [CODE] |
| `redis` | Servicio Redis en la red de base de datos; las variables de entorno PyHSS declaran su host. [CONFIG] | `appendonly` está desactivado y no se declara volumen de datos; verificar qué roles/funciones lo usan y si requieren persistencia antes de acordar recuperación. [CONFIG] |
| `asfront` (Kamailio) | Frontera/interworking ISC entre S-CSCF y aplicación SIP; conserva el encaminamiento necesario para sesiones y MWI. [CODE] | Estado de diálogo/señalización. [CODE] |
| `freeswitch` | AS de aplicación: IVR, DTMF, VoiceMail, PIN y recuperación de mensajes. [CODE] | Grabaciones VoiceMail en almacenamiento montado; scripts y configuración se montan desde el host. [CODE] |
| `rtpengine` | Anclaje y relay de medios; reescribe SDP y transporta RTP según la configuración de sesión. [CODE] | Confirmar el rango UDP y las reglas de firewall con una llamada bidireccional externa antes de habilitar ese acceso (R2/R7). [ASSUMPTION] |
| `softphone` | UE IMS software de pruebas dentro del entorno; ejecuta pjsua parcheado para los flujos de conformidad. [CODE] | Perfiles de prueba del UE; secretos de laboratorio deben mantenerse fuera de material público. [CODE] |
| `ui` (Flask) | Estado de la maqueta, listeners, diagnósticos, gestión de suscriptores y pruebas E2E. [CODE] | Volumen `ui_config` y configuración de la aplicación. [CODE] |
| `docker_proxy_core`, `docker_proxy_database`, `docker_proxy_ivr` | Proxies HAProxy por nodo, conectados a socket Docker local y a la red de gestión. [CODE] | API Docker filtrada por rutas/métodos; la lista permitida incluye operaciones de `exec` y carga de archivos, por lo que debe tratarse como plano administrativo privilegiado. [CODE] |

```mermaid
flowchart LR
    UE["UE IMS<br/>pjsua"]
    subgraph IMS["Funciones Core IMS"]
        P["P-CSCF"]
        I["I-CSCF"]
        S["S-CSCF"]
        HSS["PyHSS<br/>API / HSS / Diameter"]
        PYDB["SQLite<br/>pyhss_db (volumen local)"]
        DNS["DNS"]
        DB["MySQL<br/>Kamailio / VAS"]
        REDIS["Redis"]
    end
    subgraph Service["Aplicaciones y medios"]
        AS["AS-Front"]
        FS["FreeSWITCH<br/>IVR / VMS"]
        RTP["RTPEngine"]
    end
    subgraph Management["Operación"]
        UI["UI Flask"]
        PX["3 proxies Docker API<br/>HAProxy"]
        Tests["Pruebas E2E"]
    end
    UE -->|"Gm"| P
    P --> I --> S
    S <-->|"Cx / Diameter"| HSS
    P --> DB
    I --> DB
    S --> DB
    HSS --> PYDB
    HSS -.->|"host configurado; uso operativo por confirmar"| REDIS
    S -->|"ISC / iFC"| AS
    AS -->|"SIP"| FS
    P -.->|"control RTP / SDP"| RTP
    UE <-->|"RTP"| RTP
    DNS -.-> IMS
    UI --> PX
    UI --> HSS
    UI --> Tests
    PX -->|"API filtrada"| IMS
    PX -->|"API filtrada"| Service
```

## 6. Diagrama de despliegue DEV

Los nodos, direcciones y servicios se basan en la distribución del inventario y las restricciones `placement` de Compose Swarm. Cada servicio declara una réplica, salvo `mims3_freeswitch` (2 réplicas en el nodo IVR, escalable con `docker service scale`). Las redes se representan a nivel lógico; los rangos IP y las reglas inter-host deben consultarse en la configuración activa del clúster, no inferirse de este esquema. [CONFIG] [CODE]

```mermaid
flowchart TB
    subgraph N1["HCM4 — Core IMS<br/>192.168.5.231 · 4 vCPU · 8 GB RAM"]
        DNS["dns"]
        RTP["rtpengine"]
        PCSCF["pcscf"]
        ICSCF["icscf"]
        SCSCF["scscf"]
        AS["asfront"]
        PX1["docker_proxy_core"]
    end
    subgraph N2["Base de Datos<br/>192.168.5.232 · 2 vCPU · 4 GB RAM"]
        REDIS["redis"]
        MYSQL["mysql"]
        API["pyhss_api"]
        HSS["pyhss_hss"]
        DIA["pyhss_diameter"]
        PYDB["SQLite<br/>pyhss_db (local)"]
        PX2["docker_proxy_database"]
    end
    subgraph N3["Core IVR + VoiceMail<br/>192.168.5.233 · 4 vCPU · 8 GB RAM"]
        FS["freeswitch"]
        UE["softphone"]
        UI["ui<br/>HTTP :8090"]
        PX3["docker_proxy_ivr"]
    end
    subgraph OVL["Overlays Swarm"]
        M["mims3_network<br/>servicios IMS/datos/IVR"]
        ISC["mims3_isc<br/>S-CSCF ↔ AS-Front"]
        MGMT["mims3_management<br/>UI ↔ proxies"]
    end
    UE --- M
    PCSCF --- M
    API --- PYDB
    HSS --- PYDB
    DIA --- PYDB
    SCSCF --- ISC
    AS --- ISC
    UI --- MGMT
    PX1 --- MGMT
    PX2 --- MGMT
    PX3 --- MGMT
    CLIENT["Navegador<br/>192.168.5.233:8090"] -.->|"HTTP :8090; ruta VPN móvil pendiente"| UI
```

### Repartición de servicios

| Nodo DEV | Servicios de aplicación | Servicio de gestión |
|---|---|---|
| `192.168.5.231` — Core IMS | DNS, RTPEngine, I-CSCF, S-CSCF, P-CSCF, AS-Front. [CONFIG] | Proxy Docker del nodo Core. [CODE] |
| `192.168.5.232` — Base de Datos | Redis, MySQL, PyHSS API, HSS y Diameter. [CONFIG] | Proxy Docker del nodo Base de Datos. [CODE] |
| `192.168.5.233` — Core IVR+VoiceMail | FreeSWITCH, UE(s) de prueba y UI. [CONFIG] | Proxy Docker del nodo IVR. [CODE] |

La UI muestra 14 servicios de aplicación en su lista de componentes; al incluir los tres proxies de administración, el stack tiene 17 servicios según el estado de DEV registrado en la bitácora. [CODE] [CONFIG]

`pyhss_api`, `pyhss_hss` y `pyhss_diameter` comparten el mismo volumen Docker local `mims3_pyhss_db` en el nodo `.232`. La topología no replica ni distribuye esa base SQLite; validar el comportamiento de concurrencia, bloqueo y recuperación del archivo antes de considerar un cambio de ubicación o una operación de producción. [CODE] [INFERENCE]

## 7. Flujos principales

### 7.1 Registro y autenticación IMS

1. El UE envía REGISTER al P-CSCF por Gm. [CODE]
2. El P-CSCF inicia la señalización hacia I-CSCF/S-CSCF; el HSS/PyHSS participa en la autenticación y perfil de suscriptor mediante Diameter/Cx. [CODE]
3. El UE recibe el reto IMS-AKA `401`; el UE y el P-CSCF negocian `sec-agree` y establecen las SA IPsec ESP. [CODE]
4. El UE envía el REGISTER autenticado protegido por ESP; el S-CSCF completa el registro y devuelve `200 OK` con los parámetros de enrutamiento IMS. [CODE]

La captura DEV de la iteración final reporta validaciones de AKA, autenticador ESP y registros de prueba; no debe incluirse en documentación pública ninguna clave, nonce ni material de desafío. [CODE] [DOC]

### 7.2 Llamada a IVR

1. El UE origina INVITE hacia el servicio IMS. [CODE]
2. El S-CSCF evalúa el perfil/iFC y entrega la sesión al AS-Front mediante ISC. [CODE]
3. AS-Front realiza el interworking hacia FreeSWITCH. [CODE]
4. FreeSWITCH ejecuta la aplicación IVR y procesa DTMF; RTPEngine ancla los medios de la llamada. [CODE]

### 7.3 VoiceMail y MWI

1. Una llamada a un usuario no registrado puede disparar el iFC de terminación no registrada hacia el AS de VoiceMail. [CODE]
2. FreeSWITCH deposita la grabación en el buzón asignado. [CODE]
3. El UE puede suscribirse a `message-summary`; el flujo entrega NOTIFY de mensajes nuevos y de estado actualizado. [CODE]
4. La recuperación con PIN permite escuchar y borrar mensajes; el E2E registrado verifica el conteo antes/después y el estado MWI. [CODE]

### 7.4 Operación y prueba E2E

La UI consulta estado/listeners y ejecuta acciones E2E contra los contenedores. En Swarm se conecta a tres proxies separados, uno por nodo; los proxies filtran la API Docker, pero aún permiten un conjunto de operaciones administrativas como `exec`, por lo que deben permanecer aislados y accesibles solo desde la UI. [CODE]

## 8. Redes y límites de confianza

| Zona | Uso | Límite/consideración |
|---|---|---|
| Red de administración DEV (`192.168.5.0/24` del inventario) | SSH administrativo y acceso web a la UI. [CONFIG] | Validar las reglas reales de firewall y restringir los puertos administrativos por origen antes de ampliar el acceso. [ASSUMPTION] |
| `mims3_network` | Conectividad de servicios de la maqueta. [CODE] | Overlay privada Swarm; el P-CSCF no está publicado para acceso SIP externo según el registro DEV. [CONFIG] |
| `mims3_isc` | Señalización entre S-CSCF y AS-Front. [CODE] | Separación lógica del plano de servicios. [CODE] |
| `mims3_management` | Tráfico UI hacia los tres proxies Docker. [CODE] | Plano privilegiado; no conectar clientes externos a esta red. [INFERENCE] |
| Gm / ESP | Señalización protegida UE–P-CSCF tras IMS-AKA y negociación IPsec. [CODE] | La captura final demuestra el flujo en la red de prueba; el acceso desde VPN móvil requiere direccionamiento/ruta y exposición compatibles, aún no validados. [CONFIG] |
| RTP | Medios de voz anclados por RTPEngine. [CODE] | Necesita ruta y puertos UDP de medios permitidos; la conectividad externa no está probada. [ASSUMPTION] Validar mediante llamada bidireccional desde el cliente externo. |

## 9. Seguridad

- **Identidad IMS:** IMS-AKA del UE de prueba y autenticación asociada al perfil de suscriptor; no reutilizar las claves AKA como credenciales SIP de un softphone genérico. [CODE]
- **Seguridad de Gm:** `sec-agree` e IPsec ESP después del desafío inicial; la captura DEV muestra paquetes ESP y validación de integridad en la prueba descrita. [CODE]
- **Credenciales de laboratorio:** el despliegue usa archivos de entorno y configuración para parametrizar IMS; separar secretos del código, limitar permisos y rotar los valores de prueba antes de cualquier exposición fuera del laboratorio. [CODE] [INFERENCE]
- **Logs:** no registrar cabeceras de desafío AKA completas ni datos de autenticación; revisar retención y sanitización de logs en P-CSCF, S-CSCF, PyHSS y UI. [CODE] [ASSUMPTION]
- **Plano Docker:** el socket Docker da control elevado sobre el host. Aunque HAProxy permite solo rutas/métodos seleccionados, sus reglas autorizan `exec` y carga de archivos; limitar la red de gestión, la identidad y la disponibilidad de la UI. [CODE] [INFERENCE]
- **Acceso web:** el endpoint entregado usa HTTP en puerto 8090. Mantenerlo dentro de redes confiables/VPN; antes de producción, definir autenticación/autorización de operadores y TLS. [CONFIG] [ASSUMPTION]
- **Softphone externo:** Digest no-3GPP está desactivado en la configuración por defecto; su eventual activación requiere una cuenta de prueba separada, alcance limitado a DEV y procedimiento de reversión. [CODE]
- **VPN:** el perfil cliente declara OpenVPN sobre UDP/1195 y autenticación con certificado/usuario; no se deduce de ese perfil que existan rutas desde el túnel a las redes Swarm. [CONFIG]

## 10. Atributos de calidad y validación

Los valores siguientes son evidencia del baseline descrito o condiciones propuestas para repetir la misma prueba; no son garantías de servicio ni metas de producción. No se identificaron requisitos formales de disponibilidad, concurrencia o latencia. [DOC]

| Prioridad | Fuente y estímulo | Entorno y artefacto | Respuesta esperada | Medida | Estado / brecha |
|---|---|---|---|---|---|
| 1 | Operador ejecuta la suite tras desplegar una versión candidata. [CODE] | DEV; artefacto `test_maqueta.log`. [CODE] | Las aserciones funcionales completan sin fallos. [INFERENCE] | 22/22 PASS en la corrida registrada. [CODE] | Repetir por release; la corrida no acredita disponibilidad continua. [INFERENCE] |
| 2 | Analista inspecciona la captura SIP filtrada de la iteración final. [CODE] | Captura DEV; artefacto `check_3gpp.md`. [CODE] | Reglas de validación aprobadas sin fragmentación que impida analizar mensajes. [INFERENCE] | 27/28 reglas; falla G3 por MTU/fragmentación. [CODE] | No acredita conformidad total; resolver G3 y repetir. [INFERENCE] |
| 3 | Operador consulta tareas tras desplegar el stack. [CODE] | DEV; estado Swarm registrado en la bitácora. [CODE] | Servicios de aplicación declarados en ejecución. [INFERENCE] | 14/14 servicios de aplicación; 17 servicios contando proxies, una réplica cada uno. [CODE] | No mide uptime ni recuperación; no se ha definido un SLO. [DOC] |
| 4 | Usuario Android hace GET a la UI sobre la VPN. [ASSUMPTION] | Redmi en red VPN; `http://192.168.5.233:8090/`. [CONFIG] | La página responde HTTP 200. [ASSUMPTION] | 1/1 solicitud exitosa. [ASSUMPTION] | Criterio de prueba propuesto; confirmar ruta VPN y ejecutar desde el teléfono (R7). [ASSUMPTION] |
| 5 | Usuario Android registra el softphone y origina una llamada. [ASSUMPTION] | Softphone externo en red VPN; endpoint SIP/RTP de DEV por confirmar. [ASSUMPTION] | Registro exitoso y audio bidireccional durante la llamada. [ASSUMPTION] | 1/1 registro y 1/1 llamada con audio bidireccional. [ASSUMPTION] | Criterio propuesto; definir endpoint, rutas, puertos y cuenta Digest, y aprobarlo antes de considerarlo soportado (R2/R3/R7). [ASSUMPTION] |
| 6 | Operación simula la caída de un servicio/nodo y restaura datos. [ASSUMPTION] | DEV; prueba controlada y registros de recuperación. [ASSUMPTION] | Servicio recuperado y datos dentro de los objetivos acordados. [ASSUMPTION] | Propuesta inicial: ≤300 segundos de recuperación y RPO de 24 horas. [ASSUMPTION] | Objetivos no aprobados: operación/producto debe aceptarlos o reemplazarlos y ejecutar pruebas antes de producción. [ASSUMPTION] |

## 11. Preocupaciones transversales de operación

| Preocupación | Mecanismo actual | Estado y cierre |
|---|---|---|
| Autenticación IMS | IMS-AKA para el UE del perfil de laboratorio; IPsec ESP en Gm tras la negociación. [CODE] | Validado en captura de prueba; no representa autenticación de usuario de la UI. [CODE] |
| Autorización de operadores | La UI expone acciones de gestión/pruebas; los proxies limitan rutas y métodos Docker. [CODE] | No se encontró evidencia suficiente de autenticación/roles para usuarios UI; revisar antes de habilitar acceso amplio. [ASSUMPTION] |
| Logging | Logs de contenedores consultables desde UI y registros de prueba E2E. [CODE] | Definir retención, centralización, sanitización y alertas; no publicar cabeceras ni secretos. [ASSUMPTION] |
| Monitoreo | La UI consulta estado de tareas/contenedores y listeners SIP; el contrato E2E valida flujos funcionales. [CODE] | En los artefactos revisados no hay evidencia de monitoreo continuo, métricas históricas o notificación de incidentes. [DOC] |
| Manejo de errores | Pruebas E2E reportan aserciones PASS/FAIL; la UI tiene diagnósticos SIP redactados. [CODE] | Acordar códigos/acciones operativas, límites de reintento y escalamiento. [ASSUMPTION] |
| Reinicio | Política Swarm `restart_policy.condition: any` en servicios. [CODE] | El reinicio no reemplaza redundancia, failover de datos ni una prueba de recuperación. [INFERENCE] |
| Despliegue/rollback | Stack versionado y actualización Swarm; iteraciones registran imágenes y estado de DEV. [CODE] | Documentar versión aprobada, rollback probado, compatibilidad de datos y autorización de cambios. [ASSUMPTION] |

## 12. Decisiones de arquitectura (ADR retrospectivos)

### ADR-01 — Despliegue de DEV distribuido en tres nodos Swarm

- **Estado:** adoptado en DEV. [CONFIG]
- **Contexto:** el inventario distribuye funciones Core IMS, Base de Datos e IVR/VoiceMail entre tres servidores; el Compose fija servicios mediante labels de rol. [CODE] [CONFIG]
- **Decisión:** desplegar el stack `mims3` con restricciones de ubicación por nodo y overlays privadas. [CODE]
- **Alternativa descartada:** ejecutar todos los contenedores en un único host; no representa la topología de validación de tres servidores. [INFERENCE]
- **Consecuencias:** separa dominios funcionales y valida rutas inter-nodo; añade dependencia de red Swarm, consistencia de montaje/configuración entre hosts y operación de clúster. Cada servicio continúa con una réplica, así que la distribución no implica alta disponibilidad. [CODE] [INFERENCE]

### ADR-02 — Separación de Core, ISC y gestión en redes overlay

- **Estado:** adoptado en DEV. [CODE]
- **Contexto:** el flujo IMS, el enlace S-CSCF–AS y el acceso de la UI a Docker tienen distintos límites funcionales. [CODE]
- **Decisión:** usar `mims3_network`, `mims3_isc` y `mims3_management`. [CODE]
- **Alternativa descartada:** una única red común para señalización y administración; haría menos explícito el límite del plano privilegiado. [INFERENCE]
- **Consecuencias:** los servicios se resuelven mediante redes/alias internos; la gestión requiere proxies por nodo y una UI autorizada; la segmentación de red no sustituye autenticación ni control de acceso. [CODE] [INFERENCE]

### ADR-03 — IMS-AKA e IPsec ESP para el UE de conformidad

- **Estado:** adoptado para el perfil IMS de laboratorio. [CODE]
- **Contexto:** el objetivo de la maqueta es ejercitar autenticación y señalización IMS de tipo 3GPP con UE de prueba. [DOC]
- **Decisión:** ejecutar UE pjsua parcheado con IMS-AKA y establecer IPsec ESP en Gm usando `sec-agree`. [CODE]
- **Alternativa descartada:** usar solo Digest genérico para conformidad IMS; no satisface el mismo objetivo de autenticación del perfil IMS-AKA. [CODE] [INFERENCE]
- **Consecuencias:** requiere soporte específico de UE, gestión estricta de claves y coordinación de IP/puertos para SA; una app SIP Android no sustituye este UE. [CODE]

### ADR-04 — UI con proxies Docker restringidos por nodo

- **Estado:** adoptado en DEV; endurecimiento pendiente. [CODE] [INFERENCE]
- **Contexto:** la UI necesita observar y operar contenedores distribuidos entre tres hosts. [CODE]
- **Decisión:** mantener un proxy por nodo, con HAProxy y reglas de método/ruta delante del socket Docker, accesibles desde la red de gestión. [CODE]
- **Alternativa descartada:** exponer directamente el socket Docker a la red de usuario/cliente; el socket es una interfaz administrativa del host. [INFERENCE]
- **Consecuencias:** reduce la superficie respecto a un socket expuesto sin filtro, pero las rutas de `exec`/archivo requieren control reforzado, aislamiento y auditoría. [CODE]

### ADR-05 — Una réplica y estado local/persistente fijado al nodo para DEV

- **Estado:** adoptado en DEV; no aprobado para producción. [CODE]
- **Contexto:** cada servicio Swarm declara una réplica; el despliegue usa volúmenes nombrados y bind mounts en paths del host. [CODE]
- **Decisión:** conservar una instancia por servicio y persistencia según las rutas declaradas en el host de destino. [CODE]
- **Alternativa descartada:** replicar servicios con estado sin definir consistencia, almacenamiento compartido y failover; la configuración disponible no prueba esa operación. [INFERENCE]
- **Consecuencias:** sencillez de laboratorio, pero una caída de nodo puede interrumpir los servicios asignados y dejar datos inaccesibles desde otra ubicación; PyHSS además comparte el volumen SQLite local entre tres roles. Se requiere probar concurrencia, bloqueo, backup/restore y diseñar HA si se exige. [INFERENCE]

> **ADR-05 queda reemplazado para FreeSWITCH por ADR-08**: el estado del buzón (directorio e índice) sale del contenedor hacia la BD de buzones y el servicio corre con varias réplicas. Sigue vigente para PyHSS, MySQL y el resto de servicios. [CODE]

### ADR-06 — El core IMS es del operador; somos un servidor de aplicaciones

- **Estado:** adoptado 2026-12-09. [DOC]
- **Contexto:** el servicio se vende a un operador móvil (Millicom) que ya opera sus CSCF, HSS y TAS; no tendremos acceso a ellos. [DOC]
- **Decisión:** la frontera de integración es AS-Front: el operador configura iFC o desvío hacia nuestra dirección SIP/SBC y entrega cabeceras de identidad; los CSCF/PyHSS de la maqueta son solo un **simulador** de ese core. [INFERENCE]
- **Alternativa descartada:** aprovisionar buzones en el HSS del operador o depender de Sh; acoplaría el servicio a un sistema que no controlamos. [INFERENCE]
- **Consecuencias:** se necesita un acuerdo de interfaz (dirección SIP, TLS, cabeceras, formato E.164, MWI) y una API de aprovisionamiento propia para el BSS/CRM del operador. [INFERENCE]

### ADR-07 — Dueño del buzón tomado de la señalización

- **Estado:** adoptado y desplegado en DEV. [CODE]
- **Contexto:** el dueño es el abonado desviado al depositar y quien llama al escuchar; antes se deducía del `Request-URI`/`From` y AS-Front borraba `P-Served-User`. [CODE]
- **Decisión:** AS-Front calcula el dueño con prioridad `P-Served-User` (RFC 5502) → `Request-URI` de buzón → `P-Asserted-Identity` (RFC 3325) → `From`, y lo envía a FreeSWITCH como `X-Mailbox-Owner`; `vm_pin.lua` lo usa para la escucha. RFC 4458/`History-Info` quedan como extensión según lo que entregue el operador. [CODE]
- **Alternativa descartada:** confiar en `From`, que el usuario puede falsificar. [INFERENCE]
- **Consecuencias:** la identidad depende de que el operador garantice la cadena de confianza de esas cabeceras (dominio de confianza, TS 24.229). [INFERENCE]

### ADR-08 — Pool de FreeSWITCH sin estado con BD de buzones compartida

- **Estado:** adoptado y desplegado en DEV (2 réplicas en el nodo IVR). [CODE]
- **Contexto:** millones de buzones con varios mensajes; un único FreeSWITCH con índice SQLite y XML por buzón no escala ni tolera caídas. [CODE] [INFERENCE]
- **Decisión:** `vas.mailbox` (MySQL) es la fuente de verdad; FreeSWITCH la lee con un xml-handler Lua (`directorio.lua`, caché 60 s), guarda el índice de `mod_voicemail` en la BD `freeswitch` vía `mod_mariadb` y los audios en almacenamiento compartido. Contraseña por secreto Docker `mims3_fs_db_pass`. [CODE]
- **Alternativa descartada:** afinidad estricta buzón→nodo con almacenamiento local; obliga a mover buzones al crecer y pierde el buzón si cae el nodo. [INFERENCE]
- **Consecuencias:** escalar es añadir réplicas; MySQL pasa a ser componente crítico (requiere HA) y, entre nodos distintos, los audios necesitan almacenamiento de objetos o NFS (en DEV las réplicas comparten volumen en un mismo nodo). [INFERENCE]

### ADR-09 — Dispatcher en AS-Front: hash por dueño, sondeo y failover

- **Estado:** adoptado y desplegado en DEV. [CODE]
- **Contexto:** el VIP de Swarm no balancea SIP/UDP desde un único origen y no detecta fallos a nivel SIP. [INFERENCE]
- **Decisión:** módulo `dispatcher` con algoritmo 7 (hash por `$var(owner)`), sondeo `OPTIONS` cada 5 s, inactivación tras 2 fallos, `failure_route` que reintenta en otra réplica ante timeout/500/503, y pool regenerado cada 10 s desde `tasks.mims3_freeswitch` (`kamcmd dispatcher.reload`). [CODE]
- **Alternativa descartada:** round-robin puro; separaría el depósito y la suscripción MWI de un mismo buzón en réplicas distintas. [INFERENCE]
- **Consecuencias:** `docker service scale mims3_freeswitch=N` es suficiente para crecer; tras un failover el MWI se restablece cuando el UE renueva su suscripción. [INFERENCE]

### ADR-10 — Control de sobrecarga por capa y límites de recursos

- **Estado:** adoptado y desplegado en DEV. [CODE]
- **Contexto:** sin topes, una saturación degradaba a todos los usuarios; señalización y media comparten nodo en DEV. [CODE]
- **Decisión:** AS-Front 200 INVITE/s (`pipelimit`, 503 + `Retry-After`); FreeSWITCH 500 sesiones y 50 nuevas/s por réplica; RTPEngine 2000 sesiones; límites/reservas de CPU y RAM en Swarm; rolling update `start-first` con rollback. [CODE]
- **Alternativa descartada:** sobredimensionar sin topes; no protege a las llamadas en curso ante picos. [INFERENCE]
- **Consecuencias:** el exceso se rechaza limpio y el core del operador reintenta; los valores son de laboratorio y deben recalcularse con el perfil de tráfico real (R8). La separación física de la media (nodos RTPEngine dedicados, módulo de kernel) queda para producción (R11). [INFERENCE]

### Trazabilidad de contenedores a decisiones

Los componentes de la tabla C4 tienen una justificación primaria, sin abrir un ADR por cada servicio: DNS y Redis son dependencias de soporte; las funciones IMS, AS, FreeSWITCH y RTPEngine se conservan como servicios ya implementados y se ubican por ADR-01; P-CSCF y el UE de conformidad quedan cubiertos por ADR-03; PyHSS y sus datos por ADR-05; y UI/proxies por ADR-04. Esta trazabilidad es retrospectiva al Compose DEV, no una evaluación de alternativas comerciales. [CODE]

## 13. Riesgos y acciones para cerrar el diseño

| ID | Riesgo / decisión pendiente | Acción de cierre | Responsable sugerido |
|---|---|---|---|
| R1 | MTU de overlay produce fragmentación de paquetes REGISTER grandes; G3 falla en la captura final DEV. [CODE] | Acordar cambio de MTU en underlay/hipervisor o transporte; capturar y volver a ejecutar el verificador sin debilitar reglas. [INFERENCE] | Infraestructura + IMS |
| R2 | P-CSCF y RTPEngine no están expuestos a clientes fuera de la overlay; el softphone externo no tiene ruta SIP confirmada. [CONFIG] | Definir patrón de acceso remoto soportado, prefiriendo una ruta L3 administrada; confirmar direcciones anunciadas, puertos SIP/RTP, firewall y prueba móvil. [ASSUMPTION] | Redes + Seguridad + IMS |
| R3 | Perfil SIP Digest no-3GPP está deshabilitado y no se documenta una cuenta externa aprobada. [CODE] | Si se requiere Linphone, habilitarlo temporalmente en DEV, provisionar una cuenta separada y comprobar rollback. [INFERENCE] | IMS + Seguridad |
| R4 | API Docker proxy incluye capacidades administrativas. [CODE] | Revisar si UI requiere realmente `exec` y `PUT archive`; reducir allowlist; añadir autenticación/autorización y auditoría. [INFERENCE] | Plataforma + Seguridad |
| R5 | La UI usa HTTP y no hay evidencia en el alcance revisado de controles de identidad de operador. [CONFIG] [ASSUMPTION] | Documentar y probar autenticación, roles, TLS y exposición por VPN antes de producción. [ASSUMPTION] | Plataforma + Seguridad |
| R6 | No hay objetivos aprobados de HA, backup, restore, RTO/RPO o retención de grabaciones. [DOC] | Aprobar o reemplazar la propuesta inicial de ≤300 segundos de recuperación/RPO de 24 horas y probar restauración de MySQL, PyHSS y VoiceMail. [ASSUMPTION] | Dueño de servicio + Operación |
| R7 | Especificación de rutas VPN hacia el segmento DEV no se encuentra en el Compose ni en el perfil cliente revisado. [CONFIG] | Confirmar rutas permitidas con el dueño de VPN y realizar prueba desde Redmi a UI y, si se aprueba, a SIP/RTP. [ASSUMPTION] | Redes/VPN |
| R8 | Requisitos de carga concurrente, latencia y pérdida de medios no están definidos. [DOC] | Acordar perfiles de carga y umbrales mensurables antes de dimensionar o escalar. [ASSUMPTION] | Dueño de producto + Operación |
| R10 | Audios en volumen local del nodo IVR: las réplicas de FreeSWITCH solo pueden vivir en ese nodo. [CONFIG] | Mover los audios a almacenamiento de objetos (S3/MinIO) o NFS y grabar en Opus 16 kbit/s. [INFERENCE] | Plataforma + VMS |
| R11 | RTPEngine comparte nodo con los CSCF y reenvía en espacio de usuario. [CONFIG] | Nodos de media dedicados con módulo de kernel y red/NIC propia para RTP. [INFERENCE] | Infraestructura + IMS |
| R12 | MySQL (BD de buzones) es instancia única y `root@%` tiene contraseña vacía en la maqueta. [CODE] | Primario + réplica, backup diario probado, cerrar `root@%`, índice `(username, domain)` en `voicemail_msgs`. [INFERENCE] | Base de Datos + Seguridad |
| R13 | La validación del PIN pasa por la UI (punto único en la ruta de la llamada). [CODE] | Servicio de autenticación de PIN propio y replicado. [INFERENCE] | VMS |
| R9 | Los tres roles PyHSS montan el mismo volumen SQLite local; no hay evidencia de prueba concurrente de bloqueo, consistencia o restauración. [CODE] | Probar lecturas/escrituras simultáneas y recuperación del archivo; confirmar soporte para este patrón o migrar a persistencia servidor/almacenamiento admitido. [ASSUMPTION] | IMS + Base de Datos |

## 14. Recomendación de evolución

1. **Cerrar límites de acceso DEV:** documentar rutas de VPN, exposición de UI y, si se requiere telefonía externa, punto de entrada SIP/RTP y cuenta Digest de prueba. [INFERENCE]
2. **Cerrar G3:** resolver el MTU de la red subyacente o seleccionar un transporte compatible; conservar la aserción del verificador y repetir captura. [CODE] [INFERENCE]
3. **Endurecer gestión:** reducir operaciones del proxy Docker, controlar identidad de operadores y limitar UI/management a redes autorizadas. [CODE] [INFERENCE]
4. **Definir operación:** acordar y documentar backups, restauración, retención, logging, métricas, alertas, RTO/RPO y recuperación de nodos según requisitos validados (R6). [ASSUMPTION]
5. **Escala operador (ADR-06 a ADR-10):** cerrar R10–R13 (audios compartidos y Opus, nodos de media, MySQL HA, servicio de PIN) y firmar el acuerdo de interfaz SIP con el operador. [INFERENCE]
6. **Considerar producción solo tras aprobación:** validar requisitos de disponibilidad/capacidad, redundancia, almacenamiento, seguridad, observabilidad y pruebas de aceptación; el diseño DEV actual no demuestra esas propiedades. [INFERENCE]

## 15. Fuentes y trazabilidad

- [Cambios de arquitectura escalable (2026-12-09)](CAMBIOS_ARQUITECTURA_ESCALABLE.md) — consideraciones, despliegue DEV y dimensionamiento. [DOC]
- [AS-Front](../../maqueta-ims-3/asfront/kamailio_asfront.cfg), [directorio dinámico](../../maqueta-ims-3/freeswitch/scripts/directorio.lua), [BD de buzones](../../maqueta-ims-3/mysql/buzones.sql), [despliegue DEV](../../maqueta-ims-3/scripts/desplegar_dev.sh). [CODE]

- [Compose Swarm](../../maqueta-ims-3/docker-compose.swarm.yml) — placement, réplicas, volúmenes, overlays y proxies. [CODE]
- [Compose de desarrollo](../../maqueta-ims-3/docker-compose.yml) — puertos de la UI, servicios y redes locales. [CODE]
- [Inventario de servidores](../../doc/hacom%20-%20maqueta%20IMS%20v1.1%20-%2010102026.csv) — nodos, recursos y distribución de componentes. [CONFIG]
- [README de entregables FEAT-02](../README.md) — resumen de pruebas e iteración DEV. [DOC]
- [Log E2E final DEV](../03_iteraciones/iter-31-dev-swarm-final/test_maqueta.log) — 22/22 verificaciones funcionales registradas. [CODE]
- [Informe 3GPP de la captura final DEV](../03_iteraciones/iter-31-dev-swarm-final/check_3gpp.md) — 27/28 reglas, incluyendo el detalle de G3. [CODE]
- [Bitácora de iteraciones](../03_iteraciones/BITACORA_ITERACIONES.md) — evolución y limitaciones de validación. [DOC]
- [Tutorial de softphone externo](../04_presentaciones/TUTORIAL_SOFTPHONE_EXTERNO.md) — restricciones de cliente SIP externo. [DOC]
- [Configuración del proxy Docker](../../maqueta-ims-3/interfaz/docker-proxy/haproxy.cfg) — allowlist del API Docker. [CODE]
