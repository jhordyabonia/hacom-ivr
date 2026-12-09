# Entregables FEAT-02 — maqueta IMS uVAS

Rama: `feature/feat-02` · Fecha: 2026-10-06 · Actualizado: 2026-10-27 (acceso externo por VPN, arquitectura, estrés y QA)

| # | Entregable | Archivo |
|---|---|---|
| 1 | Verificación de cumplimiento 3GPP (señalización, autenticación y seguridad) | `01_verificacion_3gpp/INFORME_CUMPLIMIENTO_3GPP.md` · informes del verificador `check_3gpp_linea_base.md` (5/27) y `check_3gpp_final.md` (27/27) |
| 2 | FEAT-02 VMS completo: implementación y definición de hecho | `02_feat02/FEAT-02_VMS_IMPLEMENTACION.md` |
| 3 | Iteraciones captura → análisis → corrección (29 corridas) | `03_iteraciones/BITACORA_ITERACIONES.md` y `03_iteraciones/iter-*/` |
| 4 | Avance, cronograma PMV y paso a paso a DEV (diapositivas) | `04_presentaciones/FEAT-02_avance_PMV_ruta_DEV.pptx` (+ PDF) |
| 4 | Tutorial: conectar un softphone externo | `04_presentaciones/Tutorial_softphone_externo.pptx` (+ PDF) y `TUTORIAL_SOFTPHONE_EXTERNO.md` |
| 5 | Arquitectura alto nivel (vista lógica DEV y objetivo producción) | `06_arquitectura/arquitectura_alto_nivel.drawio` |
| 6 | Arquitectura bajo nivel (red/puertos DEV, secuencia de buzón, almacenamiento objetivo) | `06_arquitectura/arquitectura_bajo_nivel.drawio` |
| 7 | Almacenamiento y recuperación de buzones a escala (cientos de miles de buzones) | `06_arquitectura/almacenamiento_y_recuperacion_buzones.md` |
| 8 | Matriz comparativa de formatos de audio (recomendación: Opus 16 kbit/s) | `06_arquitectura/matriz_formatos_audio.md` |
| 9 | Pruebas de estrés DEV (CPU, RAM, red, latencias) | `07_pruebas_estres/INFORME_PRUEBAS_ESTRES.md` (+ PDF, gráficas y datos crudos) |
| 10 | Informe de QA con capturas y registro de defectos | `08_qa/INFORME_QA.md` (+ PDF y `capturas/`) |
| 11 | Arquitectura escalable para el operador (core del operador, BD de buzones, pool de FreeSWITCH, sobrecarga) — 2026-12-09 | `06_arquitectura/CAMBIOS_ARQUITECTURA_ESCALABLE.md` (+ HLD v1.1, ADR-06 a ADR-10) |
| 12 | Guion de demo minuto a minuto y recorrido de una llamada | `04_presentaciones/GUION_DEMO_MAQUETA_IMS.md` y `04_presentaciones/recorrido_maqueta_ims.html` |

## Resultado

- E2E `scripts/test_maqueta.sh`: **22/22** (antes 16/20).
- Verificación de la captura `maqueta_ims_sip_only.pcap`: **27/27 reglas 3GPP** (antes 5/27),
  en dos corridas consecutivas (`iter-28-final`, `iter-29-confirmacion`).
- Autenticación IMS-AKA real e IPsec ESP en Gm, verificados criptográficamente sobre la captura.

## Reproducir

```bash
cd maqueta-ims-3
docker compose up -d --build
bash scripts/capture_iteration.sh ../entregables-feat-02/03_iteraciones/iter-NN
```

Cada carpeta `iter-*` contiene `test_maqueta.log`, `maqueta_ims_sip_only.pcap` y
`check_3gpp.md`. Las capturas completas (`maqueta_ims.pcap`) solo se conservan en la
línea base y las dos corridas finales; las capturas no se versionan en git (`*.pcap`
está en `.gitignore`).

## Despliegue DEV (Docker Swarm, 3 nodos) — 2026-10-14

- UI E2E (`http://192.168.5.231|232|233:8090`, pestaña Prueba E2E): **14/14**.
- Contrato `SWARM_MODE=1 bash scripts/test_maqueta.sh`: **22/22** contra los tres nodos.
- Captura DEV (`03_iteraciones/iter-31-dev-swarm-final/`): **27/28 reglas 3GPP**. Única regla
  en FAIL: G3 (RFC 3261 §18.1.1), porque la overlay de Swarm hereda MTU 1450 del underlay y
  las peticiones UDP > 1250 B se fragmentan. IMS-AKA, IPsec (ICV verificado), registro,
  sesión, ISC y MWI cumplen.

```bash
cd maqueta-ims-3
SWARM_MODE=1 bash scripts/test_maqueta.sh                 # contrato E2E en DEV
bash scripts/capture_iteration_swarm.sh ../entregables-feat-02/03_iteraciones/iter-NN
```
