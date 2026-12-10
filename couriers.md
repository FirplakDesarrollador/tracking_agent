# Paqueteras

> **Regla general:** para todas las paqueteras el status SAP sale SIEMPRE del
> ULTIMO estado de la guia (ver README, "Reglas de negocio").

## OLA (Organizaciones Logisticas Aliadas S.A.S. — olasas.com)

- **Estado:** FUNCIONANDO via **API de clientes** (confirmado 2026-11-09 con
  guias reales de Firplak). Respaldo: pagina publica si no hay credenciales.
- **API:** base `https://app.olasas.com/public`, credenciales en `.env`
  (`OLA_CODIGO_CLIENTE`, `OLA_APIKEY`). **Deben ser las de PRODUCCION**: con
  las de prueba la API responde "El numero de envio no se encuentra asociado".
  - `POST /api/estadoenvio` con `paramguia` (el campo `guia` NO lo lee) →
    `data`: historial `[{fecha, estado, descripcion, nombreoperador}]` **sin
    orden garantizado**: el estado actual es el de fecha mas reciente.
    `comprobanteentrega`: URL de la prueba de entrega (POD) cuando existe.
  - `POST /api/impresionguia` con `guia` → `rutapdf`/`data`: URL del documento
    de la guia (para Rapido Ochoa es un reporte BIRT; se intenta descargar con
    `/birt/run?` en vez de `/birt/frameset?`). Puede venir PDF en base64.
  - **NUNCA usar `/api/generarenvio`**: crea envios reales.
- **POD = SOLO la remision Firplak firmada por el cliente** (definicion de
  Logistica). El link `comprobanteentrega` redirige a un PDF escaneado (S3 de
  Rapido Ochoa) cuya pagina 1 es la guia del transportador y las siguientes la
  remision Firplak firmada. `pod.py` separa las paginas 2+ y el agente las
  guarda como `guias_descargadas/POD_Remision_<DocNum>.pdf`. Si el escaneo tiene
  1 sola pagina (solo la guia) NO hay POD y queda un aviso en el log.
- Los numeros 2994… son guias del operador Rapido Ochoa; la API los acepta.
- La guia 395124 tiene un evento con fecha 2029 (error de OLA); el scraper
  ignora fechas futuras al elegir el estado actual.
- **Pagina publica (respaldo):** `https://app.olasas.com/public/consultarestado`,
  POST a `/consulta` con `paramguia`. Desde 2026-10 ya no usa token CSRF.
- Estados vistos en la API: GUIA ELABORADA, RECOGIDA URBANA, EN PROCESO DE
  CARGUE, DESPACHO NACIONAL, RECIBIDA EN BODEGA, CLIENTE CON CITA, ENTREGADA,
  LISTA PARA FACTURAR. Mapeo a codigo SAP en `status_mapping.OLA_STATUS_MAP`;
  confirmados: ENTREGADA → 7, DESPACHO NACIONAL → 2, DIRECCION ERRADA → 3.

## Blu Logistics = EXXE Logistica (portal Solex)

- **Estado:** IMPLEMENTADO (2026-11-09), pendiente de prueba en el equipo y de
  aprobar el mapeo de estados. Nombre en SAP: `Blu Logistics`.
- **Portal:** `https://solexapp.exxe.com.co/SolexRC/`
- **Estado, historial y fechas (sin login):** `GET /SolexRC/g?Numero=<guia>`.
  HTML server-side. Tabla `#tablaEstado` en orden cronologico (fecha
  "dd-mm-aaaa HH:MM" en 24h). Fieldset "Seguimiento Documental": fecha despacho,
  cumplidos, fecha estimada de entrega.
  - **Responde guias de CUALQUIER cliente de EXXE**: el scraper valida que la
    "Cuenta" sea FIRPLAK (`EXXE_CUENTA`) y si no, marca error.
  - Eventos administrativos (CERRAR GUIA, ENTRADA/SALIDA MALLA, GUIA
    DESASIGNADA DE LA PLANILLA) se ignoran al elegir el estado actual.
- **Documentos (con login, `EXXE_USUARIO`/`EXXE_PASSWORD` en `.env`):**
  `POST /SolexRC/Account/LogOn` (UserName, Password, RememberMe) y luego
  `POST /SolexRC/FacturasGP/getData` (guia, IsGuia=true) → JSON con los
  archivos: `Principal` = guia EXXE firmada; `Anexo` = **remision Firplak
  firmada = POD**. Las imagenes JPG se bajan de `FileUrl` (cambiar `\` por `/`)
  y se arman en PDF con Pillow.
  - Una guia puede cubrir varias entregas (ej. 808810145 → remisiones 93389 y
    93391): trae un anexo por remision y todos quedan en el POD de cada entrega.
- **No tocar** las acciones del portal que modifican datos (anular/cerrar guia,
  agregar estado, citas, cuentas de cobro, recaudos).

## Como agregar una paquetera nueva

1. Crear `scrapers/<nombre>.py` implementando `CourierScraper.track(guia)` y
   devolviendo un `TrackingResult` (ver `scrapers/base.py`).
2. Agregar el mapeo de estado texto→codigo SAP en `status_mapping.py`.
3. Registrar el scraper en `scrapers/__init__.py` (`get_scraper`).
4. Agregar el nombre exacto del transportador (como esta en `U_Transportador`
   en SAP) a `TRANSPORTADORES` en `.env`.
