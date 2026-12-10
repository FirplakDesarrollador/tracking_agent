# Agente de tracking de paqueteras (OLA / Blu Logistics) -> SAP B1

Consulta el estado de entrega en las webs de las paqueteras para las
entregas abiertas en SAP Business One, y actualiza el estado en SAP
(campo `U_StatusEntrega`). Cuando la paquetera expone un PDF de la guia,
lo descarga a una carpeta local.

## Reglas de negocio (Logistica Firplak, 2026-11-09)

1. **Siempre el ULTIMO estado de la guia.** El status que se escribe en SAP
   (`U_StatusEntrega`) sale SIEMPRE del ultimo estado que reporta la paquetera
   para la guia, nunca de un estado intermedio. Si dos eventos tienen la misma
   hora, gana el que la paquetera lista de ultimo. Si la guia se reenvio con una
   guia nueva (EXXE "Segunda Guia"), se toma el ultimo estado de la guia nueva.
   Unica excepcion: los eventos administrativos de EXXE (Cerrar guia, Entrada/
   Salida malla, Guia desasignada) no son un estado; se toma el ultimo estado real
   anterior, porque su significado depende de lo que paso antes.
2. **El estado sigue a la paquetera, haya o no POD.** Si la paquetera la reporta
   entregada, pasa a Entregada aunque no haya POD; la falta de POD queda en el log.
3. **POD = solo la remision Firplak firmada por el cliente** (no la guia del
   transportador). Se guarda como `guias_descargadas/POD_Remision_<DocNum>.pdf`
   y se **adjunta en la pestana Anexos de la entrega en SAP** (Attachments2 +
   AttachmentEntry), sin duplicar y sin borrar anexos existentes. Solo con
   DRY_RUN=false y ADJUNTAR_POD_SAP=true.
4. **Rechazada (9) solo cuando existe guia de devolucion.** Un rehusado o
   rechazo sin guia de devolucion es En Novedad (3): todavia puede reintentarse.
5. **No escribir en SAP** hasta la prueba controlada (`DRY_RUN=true`).

El mapeo estado-paquetera -> codigo SAP esta en `status_mapping.py` (cada bloque
marcado [APROBADO] o [PROPUESTA]).

## Decision de arquitectura (importante)

Este agente **corre como script Python independiente agendado con Windows
Task Scheduler**, cada 2 horas. NO corre como tarea autonoma de Claude/Cowork.
Razones: debe funcionar sin que Claude este abierto, debe ser reproducible,
logueable, versionable, y no depender de tokens de sesion de una app de chat.

## Instalacion

```bash
cd tracking_agent
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env
```

Edita `.env` con las credenciales reales del Service Layer (`SAP_USERNAME`,
`SAP_PASSWORD`) y deja `DRY_RUN=true` hasta validar una corrida controlada.

## Uso

```bash
python main.py
```

- Con `DRY_RUN=true` (default): hace login, lee entregas, scrapea, compara y
  **loguea** lo que haria, pero no escribe nada en SAP.
- Con `DRY_RUN=false`: ademas hace el PATCH real en SAP.

Los logs quedan en `logs/tracking_YYYYMMDD.log`. Los PDFs de guia (cuando la
paquetera los expone) quedan en `guias_descargadas/`.

**Antes de poner `DRY_RUN=false` en produccion:** correr una prueba controlada
sobre una sola entrega conocida y verificarla manualmente en SAP, y solo
despues soltar el proceso sobre todas las entregas abiertas.

## Agendar en Windows Task Scheduler

1. Task Scheduler -> Create Task.
2. Trigger: Repeat task every 2 hours, indefinitely.
3. Action: Start a program -> apuntar a `run_tracking_agent.bat` (usa el
   `.venv` local si existe, o el `python` del PATH).
4. "Start in": la carpeta `tracking_agent/`.
5. Revisar "Run whether user is logged on or not" si el proceso debe correr
   aunque nadie tenga sesion abierta en la maquina.

## Estado por transportador

Ver [couriers.md](couriers.md) — detalla URLs, mecanica de scraping, y que
falta para Blu Logistics (bloqueante: aun no se tiene su URL de rastreo).

## Estructura

```
tracking_agent/
  main.py              orquestador: SAP -> scraper -> SAP
  sap_client.py         cliente del Service Layer (login, GET, PATCH)
  status_mapping.py     catalogo U_StatusEntrega + mapeo texto->codigo por paqueteria
  config.py              carga .env
  couriers.md            documentacion de cada paquetera (URLs, mecanica, pendientes)
  scrapers/
    base.py               interfaz comun (CourierScraper, TrackingResult)
    ola.py                scraper de OLA (funcionando)
    blu_logistics.py       scraper de Blu Logistics (pendiente: falta URL)
  logs/                   logs de cada corrida
  guias_descargadas/      PDFs de guia descargados (cuando la paquetera los expone)
```

## Campos SAP confirmados (Firplak_SA)

| Campo SAP | Uso |
|---|---|
| `U_Transportador` | nombre del transportador: `OLA`, `Blu Logistics` |
| `U_NoGuia` | numero de guia |
| `U_FechaDespacho` | fecha de despacho |
| `U_StatusEntrega` | **campo que este agente escribe** — codigo 1-11, ver `status_mapping.py` |
"# tracking_agent" 
