"""Scraper de OLA (Organizaciones Logisticas Aliadas S.A.S. - olasas.com).

Modo principal: API de clientes de OLA (credenciales de PRODUCCION en .env):
  OLA_API_BASE_URL=https://app.olasas.com/public
  OLA_CODIGO_CLIENTE=...
  OLA_APIKEY=...
Endpoints usados (SOLO CONSULTA):
  - POST /api/estadoenvio   {codigocliente, apikey, paramguia}
        -> data: historial [{fecha, estado, descripcion, nombreoperador}]
           (NO viene ordenado: el estado actual es el de fecha mas reciente)
        -> comprobanteentrega: URL de la prueba de entrega (POD) o ""; redirige a un
           PDF escaneado de la guia firmada (S3 de Rapido Ochoa) que se descarga
  - POST /api/impresionguia {codigocliente, apikey, guia}
        -> rutapdf / data: URL del documento de la guia (o PDF base64)
NUNCA usar /api/generarenvio: crea envios reales.

Confirmado 2026-11-09 con guias reales de Firplak: las credenciales de prueba
responden "no se encuentra asociado"; solo las de produccion ven las guias.
El campo de la guia en estadoenvio es "paramguia" ("guia" no lo lee).

Respaldo: si no hay credenciales en .env, consulta la pagina publica
(https://app.olasas.com/public/consultarestado). Desde 2026-10 esa pagina ya
no usa token CSRF; si vuelve a aparecer, se envia.
"""
import base64
import logging
import os
import re
import time
import unicodedata
from datetime import datetime, timedelta
from typing import Optional

import requests
from bs4 import BeautifulSoup

from scrapers.base import CourierScraper, TrackingResult
from status_mapping import map_ola_status

logger = logging.getLogger(__name__)

BASE_URL = "https://app.olasas.com/public/consultarestado"
CONSULTA_URL = f"{BASE_URL}/consulta"

CAMPO_ESTADO = "ultimo estado"
CAMPO_FECHA_ESTADO = "fecha ultimo estado"


def _normalizar(texto: str) -> str:
    texto = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode("ascii")
    return texto.strip().lower()


def _parse_fecha(texto: str) -> Optional[datetime]:
    try:
        return datetime.strptime((texto or "").strip()[:19], "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None


def _evento_actual(eventos: list) -> Optional[dict]:
    """REGLA DE LA HERRAMIENTA: siempre el ULTIMO estado de la guia.
    La API de OLA no ordena el historial, asi que el ultimo es el de fecha mas reciente
    (con segundos). Ignora fechas futuras (OLA tiene al menos una guia con fecha 2029
    por error de digitacion) salvo que no haya otra."""
    con_fecha = [(_parse_fecha(e.get("fecha")), e) for e in eventos if e.get("estado")]
    con_fecha = [(f, e) for f, e in con_fecha if f]
    if not con_fecha:
        return eventos[0] if eventos else None
    limite = datetime.now() + timedelta(days=1)
    validos = [x for x in con_fecha if x[0] <= limite] or con_fecha
    return max(validos, key=lambda x: x[0])[1]


class OlaScraper(CourierScraper):
    nombre = "OLA"

    def __init__(self, timeout: int = 30):
        self.timeout = timeout
        self.api_base = os.getenv("OLA_API_BASE_URL", "https://app.olasas.com/public").rstrip("/")
        self.codigo_cliente = os.getenv("OLA_CODIGO_CLIENTE", "").strip()
        self.apikey = os.getenv("OLA_APIKEY", "").strip()

    @property
    def usa_api(self) -> bool:
        return bool(self.codigo_cliente and self.apikey)

    def track(self, guia: str) -> TrackingResult:
        if self.usa_api:
            return self._track_api(guia)
        return self._track_web(guia)

    # ------------------------------------------------------------------ API
    def _post_api(self, endpoint: str, extra: dict, intentos: int = 3) -> dict:
        """POST a la API con reintentos ante cortes de red/DNS (vistos en la
        prueba del 2026-11-09: 'getaddrinfo failed' puntual en 2 de 4 guias)."""
        body = {"codigocliente": self.codigo_cliente, "apikey": self.apikey, **extra}
        for intento in range(1, intentos + 1):
            try:
                resp = requests.post(f"{self.api_base}/api/{endpoint}", json=body, timeout=self.timeout)
                resp.raise_for_status()
                return resp.json()
            except (requests.ConnectionError, requests.Timeout) as exc:
                if intento == intentos:
                    raise
                espera = 3 * intento
                logger.warning("API OLA %s: fallo de red (intento %d/%d), reintento en %ds: %s",
                               endpoint, intento, intentos, espera, exc)
                time.sleep(espera)

    def _track_api(self, guia: str) -> TrackingResult:
        try:
            est = self._post_api("estadoenvio", {"paramguia": guia})
        except (requests.RequestException, ValueError) as exc:
            return TrackingResult(guia=guia, encontrada=False, error=f"Error API OLA: {exc}")

        eventos = est.get("data") if isinstance(est.get("data"), list) else []
        if est.get("status") != "OK" or not eventos:
            return TrackingResult(guia=guia, encontrada=False,
                                  error=f"API OLA: {est.get('mensaje') or 'sin datos'}")

        actual = _evento_actual(eventos)
        estado_web = (actual or {}).get("estado")
        # Fecha real de entrega: el evento ENTREGADA mas reciente (sin fechas futuras por error de digitacion)
        limite = datetime.now() + timedelta(days=1)
        entregas = [f for f in (_parse_fecha(e.get("fecha")) for e in eventos
                                if _normalizar(e.get("estado") or "") == "entregada") if f and f <= limite]
        resultado = TrackingResult(
            guia=guia,
            encontrada=bool(estado_web),
            estado_web=estado_web,
            codigo_sap=map_ola_status(estado_web) if estado_web else None,
            fecha_estado=(actual or {}).get("fecha"),
            comprobante_url=est.get("comprobanteentrega") or None,
        )
        if resultado.codigo_sap in ("7", "8") and entregas:
            resultado.fecha_entrega = max(entregas).strftime("%Y-%m-%d")
        self._adjuntar_guia(resultado)
        self._adjuntar_pod(resultado)
        return resultado

    def _adjuntar_pod(self, resultado: TrackingResult) -> None:
        """Descarga la prueba de entrega (POD). Confirmado 2026-11-09: el link
        comprobanteentrega (app.olasas.com/public/rochoa/consultaentregable/...)
        redirige a un PDF escaneado de la guia firmada en el S3 de Rapido Ochoa
        (tmland-amazon-store.../rapidoochoa/guiasescaneadas/...pdf)."""
        url = resultado.comprobante_url
        if not url:
            return
        for intento in range(1, 4):
            try:
                r = requests.get(url, timeout=60, allow_redirects=True)
                break
            except (requests.ConnectionError, requests.Timeout) as exc:
                if intento == 3:
                    logger.warning("Guia %s: no se pudo descargar el POD: %s", resultado.guia, exc)
                    return
                time.sleep(3 * intento)
        if not r.ok:
            logger.warning("Guia %s: POD respondio HTTP %s", resultado.guia, r.status_code)
            return
        firmas = {b"%PDF-": "pdf", b"\xff\xd8\xff": "jpg", b"\x89PNG": "png"}
        for firma, ext in firmas.items():
            if r.content.startswith(firma):
                resultado.pod_archivo, resultado.pod_extension = r.content, ext
                # Fecha de escaneo en el nombre del archivo final (tras la redireccion), p.ej.
                # .../guiasescaneadas/191026/20261019160646824iX.pdf -> 2026-10-19
                m = re.search(r"/(20\d{2})(\d{2})(\d{2})\d{6}[^/]*$", r.url or "")
                if m:
                    resultado.fechas_escaneo_pod = [f"{m.group(1)}-{m.group(2)}-{m.group(3)}"]
                return
        logger.info("Guia %s: el link del POD no devolvio PDF/imagen (%s); queda el link",
                    resultado.guia, r.headers.get("content-type"))

    def _adjuntar_guia(self, resultado: TrackingResult) -> None:
        """Obtiene el documento de la guia. La API devuelve PDF base64 o una URL
        (p.ej. reporte BIRT de Rapido Ochoa); si es URL se intenta descargar."""
        try:
            imp = self._post_api("impresionguia", {"guia": resultado.guia})
        except (requests.RequestException, ValueError) as exc:
            logger.warning("Guia %s: no se pudo consultar impresionguia: %s", resultado.guia, exc)
            return
        data = imp.get("data") if isinstance(imp.get("data"), str) else ""
        url = imp.get("rutapdf") or (data if data.startswith("http") else "")
        if data.startswith("JVBERi0"):
            resultado.guide_pdf = base64.b64decode(data)
        resultado.guia_url = url or None
        if resultado.guide_pdf or not url:
            return
        candidatos = [url]
        if "/birt/frameset?" in url:  # el visor BIRT 'frameset' devuelve HTML; 'run' entrega el PDF directo
            candidatos.insert(0, url.replace("/birt/frameset?", "/birt/run?"))
        for cand in candidatos:
            try:
                r = requests.get(cand, timeout=60)
                if r.ok and r.content[:5] == b"%PDF-":
                    resultado.guide_pdf = r.content
                    return
            except requests.RequestException as exc:
                logger.warning("Guia %s: error descargando PDF (%s): %s", resultado.guia, cand[:80], exc)
        logger.info("Guia %s: la URL de la guia no devolvio un PDF directo; queda el link", resultado.guia)

    # --------------------------------------------------- pagina publica (respaldo)
    def _get_csrf_token(self, session: requests.Session) -> Optional[str]:
        resp = session.get(BASE_URL, timeout=self.timeout)
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "html.parser")
        token_input = soup.find("input", {"name": "csrf_olasas_name"})
        return token_input.get("value") if token_input else None

    def _track_web(self, guia: str) -> TrackingResult:
        session = requests.Session()
        try:
            token = self._get_csrf_token(session)
            resp = session.post(
                CONSULTA_URL,
                data={"paramguia": guia, **({"csrf_olasas_name": token} if token else {})},
                timeout=self.timeout,
            )
            resp.raise_for_status()
        except requests.RequestException as exc:
            return TrackingResult(guia=guia, encontrada=False, error=f"Error de red: {exc}")

        campos = self._extraer_campos(resp.text)
        estado_web = campos.get(CAMPO_ESTADO)
        if not estado_web:
            return TrackingResult(guia=guia, encontrada=False, error="Guia no encontrada / estado no localizado en OLA")
        return TrackingResult(
            guia=guia,
            encontrada=True,
            estado_web=estado_web,
            codigo_sap=map_ola_status(estado_web),
            fecha_estado=campos.get(CAMPO_FECHA_ESTADO),
        )

    @staticmethod
    def _extraer_campos(html: str) -> dict:
        soup = BeautifulSoup(html, "html.parser")
        campos = {}
        for bloque in soup.select(".m-ola"):
            h4 = bloque.find_all("h4")
            if len(h4) >= 2:
                etiqueta, valor = _normalizar(h4[0].get_text()), h4[1].get_text(strip=True)
                if etiqueta and valor:
                    campos.setdefault(etiqueta, valor)
        for fila in soup.find_all("tr"):
            celdas = fila.find_all(["td", "th"])
            if len(celdas) >= 2:
                etiqueta, valor = _normalizar(celdas[0].get_text()), celdas[1].get_text(strip=True)
                if etiqueta and valor:
                    campos.setdefault(etiqueta, valor)
        for linea in soup.get_text("\n").split("\n"):
            linea = linea.strip()
            if ":" in linea:
                etiqueta, _, valor = linea.partition(":")
                etiqueta, valor = _normalizar(etiqueta), valor.strip()
                if etiqueta and valor:
                    campos.setdefault(etiqueta, valor)
        return campos
