"""Scraper de Blu Logistics = EXXE Logistica (portal Solex).

Portal: https://solexapp.exxe.com.co/SolexRC/  (explorado 2026-11-09 con el usuario de Firplak)

1) ESTADO, HISTORIAL Y FECHAS -> rastreo publico, SIN login:
     GET /SolexRC/g?Numero=<guia>
   - Tabla #tablaEstado: filas [Fecha "dd-mm-aaaa HH:MM a. m." (hora 24h), Estado, Observaciones],
     en orden cronologico. Cada fila va precedida de <script>entradaEstado('<codigo>', ...)</script>.
   - Fieldset "Seguimiento Documental": Fecha elaboracion, impresion, despacho, cumplido bodega,
     cumplido operaciones, F. estimada entrega.
2) DOCUMENTOS (guia y POD) -> requiere login:
     POST /SolexRC/Account/LogOn   {UserName, Password, RememberMe=false}
     POST /SolexRC/FacturasGP/getData  {guia, IsGuia=true}  (solo consulta)
       -> JSON [{FileId, FileName: "Principal"|"Anexo", FileUrl, FileSize, Empresa}]
       "Principal" = guia EXXE firmada (retorno de documentos)
       "Anexo"     = REMISION Firplak firmada por el cliente  -> ES EL POD
   Las imagenes (/SolexRC/Docs2/...jpg) se descargan con la URL que da getData.
   Si la guia fue REDIRECCIONADA con "Segunda Guia: <n>", estado y documentos se toman de <n>.
   Una guia puede cubrir varias entregas (p.ej. 808810145 -> remisiones 93389 y 93391):
   en ese caso trae un Anexo por remision y TODOS se guardan como POD de cada entrega.

El portal tiene acciones que modifican datos (anular/cerrar guia, agregar estado,
citas, cuentas de cobro...). Este scraper SOLO usa los endpoints de consulta de arriba.

Credenciales en .env: EXXE_USUARIO, EXXE_PASSWORD (sin ellas: solo estado, sin documentos).
"""
import io
import logging
import os
import re
import time
from datetime import datetime
from typing import List, Optional, Tuple

import requests
from bs4 import BeautifulSoup

from scrapers.base import CourierScraper, TrackingResult
from status_mapping import map_blu_logistics_status

logger = logging.getLogger(__name__)

BASE = os.getenv("EXXE_BASE_URL", "https://solexapp.exxe.com.co/SolexRC").rstrip("/")
# El rastreo publico responde guias de CUALQUIER cliente de EXXE: se valida que la
# cuenta sea la de Firplak para no tomar el estado de otra guia si en SAP hay un numero mal digitado.
CUENTA_ESPERADA = os.getenv("EXXE_CUENTA", "FIRPLAK").strip().upper()

# Eventos administrativos que NO cambian el estado de la entrega: se ignoran al
# elegir el ultimo estado y se toma el evento real anterior. [APROBADO por Logistica,
# 2026-11-13: "un 'cerrar guia' depende de los estados anteriores para entender el
# contexto"]. Ej. 93046 / 808798040: ENTREGA PARCIAL -> ENTRADA/SALIDA MALLA ->
# CERRAR GUIA (destruccion de la unidad averiada) => 8 Entregada con Novedad.
# En 145 guias revisadas, DESASIGNADA (20 veces) y ENTRADA/SALIDA MALLA nunca
# quedaron como ultimo evento; CERRAR GUIA solo en ese caso.
EVENTOS_ADMINISTRATIVOS = {"CERRAR GUIA", "ENTRADA MALLA", "SALIDA MALLA", "GUIA DESASIGNADA DE LA PLANILLA"}

_SESION: Optional[requests.Session] = None  # sesion con login, compartida en la corrida
_SESION_FALLIDA = False


def _limpiar_estado(estado: str) -> str:
    return re.sub(r"\s+", " ", (estado or "").replace("*", "")).strip()


def _parse_fecha(texto: str) -> Optional[datetime]:
    m = re.match(r"(\d{2})-(\d{2})-(\d{4})\s+(\d{1,2}):(\d{2})", (texto or "").strip())
    if not m:
        return None
    d, mo, y, h, mi = map(int, m.groups())
    try:
        return datetime(y, mo, d, h, mi)
    except ValueError:
        return None


def _get(session: requests.Session, url: str, **kw) -> requests.Response:
    for intento in range(1, 4):
        try:
            return session.get(url, timeout=60, **kw)
        except (requests.ConnectionError, requests.Timeout) as exc:
            if intento == 3:
                raise
            logger.warning("EXXE: fallo de red (intento %d/3): %s", intento, exc)
            time.sleep(3 * intento)


def _post(session: requests.Session, url: str, **kw) -> requests.Response:
    for intento in range(1, 4):
        try:
            return session.post(url, timeout=60, **kw)
        except (requests.ConnectionError, requests.Timeout) as exc:
            if intento == 3:
                raise
            logger.warning("EXXE: fallo de red (intento %d/3): %s", intento, exc)
            time.sleep(3 * intento)


def _sesion_con_login() -> Optional[requests.Session]:
    global _SESION, _SESION_FALLIDA
    if _SESION is not None or _SESION_FALLIDA:
        return _SESION
    usuario, clave = os.getenv("EXXE_USUARIO", "").strip(), os.getenv("EXXE_PASSWORD", "").strip()
    if not usuario or not clave:
        logger.info("EXXE: sin EXXE_USUARIO/EXXE_PASSWORD en .env -> solo estado, sin guia ni POD")
        _SESION_FALLIDA = True
        return None
    s = requests.Session()
    s.headers["User-Agent"] = "Mozilla/5.0 (Firplak tracking agent)"
    _get(s, f"{BASE}/Account/LogOn")
    r = _post(s, f"{BASE}/Account/LogOn", data={"UserName": usuario, "Password": clave, "RememberMe": "false"})
    if "Account/LogOn" in r.url or "Bienvenido" not in r.text:
        inicio = _get(s, f"{BASE}/Home/Index")
        if "Bienvenido" not in inicio.text:
            logger.error("EXXE: el login fallo (revisar EXXE_USUARIO/EXXE_PASSWORD) -> sin guia ni POD")
            _SESION_FALLIDA = True
            return None
    logger.info("EXXE: login OK")
    _SESION = s
    return s


def _imagenes_a_pdf(imagenes: List[bytes]) -> Optional[bytes]:
    try:
        from PIL import Image
    except ImportError:
        logger.warning("Falta la libreria Pillow (pip install pillow): no se pueden armar los PDF de EXXE")
        return None
    paginas = [Image.open(io.BytesIO(b)).convert("RGB") for b in imagenes]
    if not paginas:
        return None
    salida = io.BytesIO()
    paginas[0].save(salida, "PDF", save_all=True, append_images=paginas[1:], resolution=150)
    return salida.getvalue()


class BluLogisticsScraper(CourierScraper):
    nombre = "Blu Logistics"

    def track(self, guia: str) -> TrackingResult:
        resultado, guia_docs = self._consultar_estado(guia, profundidad=0)
        if resultado.encontrada:
            self._adjuntar_documentos(resultado, guia_docs)
        return resultado

    def _consultar_estado(self, guia: str, profundidad: int) -> Tuple[TrackingResult, str]:
        """Devuelve (resultado, guia de la que se toman los documentos).

        REDIRECCIONADA (aprobado por Logistica 2026-11-09) tiene dos variantes segun la observacion:
          - "Guia Devolucion: <n>" -> la mercancia regresa a Firplak -> 9 Rechazada.
          - "Segunda Guia: <n>"    -> reenvio al cliente con guia nueva -> se consulta <n>
                                      y se toma SU estado (y sus documentos).
        """
        publica = requests.Session()
        try:
            r = _get(publica, f"{BASE}/g", params={"Numero": guia})
            r.raise_for_status()
        except requests.RequestException as exc:
            return TrackingResult(guia=guia, encontrada=False, error=f"Error de red EXXE: {exc}"), guia

        eventos, detalle = self._parsear_rastreo(r.text)
        if not eventos:
            return TrackingResult(guia=guia, encontrada=False, error="Guia no encontrada en EXXE"), guia
        cuenta = (detalle.get("cuenta") or "").upper()
        if CUENTA_ESPERADA and CUENTA_ESPERADA not in cuenta:
            return TrackingResult(guia=guia, encontrada=False,
                                  error=f"La guia pertenece a otra cuenta de EXXE ('{detalle.get('cuenta')}'): revisar el numero en SAP"), guia

        actual = self._evento_actual(eventos)
        estado = _limpiar_estado(actual["estado"])
        detalle["ultimo_evento_portal"] = _limpiar_estado(eventos[-1]["estado"])
        detalle["observacion"] = actual["observacion"]
        codigo = map_blu_logistics_status(estado)
        # Fecha real de entrega: el evento de entrega mas reciente (ENTREGA EXXE, ENTREGA PARCIAL,
        # NOVEDAD CON LA FACTURA...: los que mapean a 7 u 8). Solo aplica si la guia quedo entregada.
        entregas = [e for e in eventos if e["fecha"] and map_blu_logistics_status(_limpiar_estado(e["estado"])) in ("7", "8")]
        fecha_entrega = max(entregas, key=lambda e: e["fecha"])["fecha"].strftime("%Y-%m-%d") if entregas else None

        # INGRESO DE CITA trae la ventana de la cita en la observacion, p.ej.
        # "INGRESO DE CITA 2026/10/22 07:00:00 - 2026/10/22 12:00:00": se guarda en detalle
        for e in eventos:
            ventana = re.search(r"INGRESO DE CITA\s+(\d{4}/\d{2}/\d{2} \d{2}:\d{2})(?::\d{2})?\s*-\s*(\d{4}/\d{2}/\d{2} \d{2}:\d{2})",
                                e["observacion"] or "")
            if ventana:
                detalle["cita"] = f"{ventana.group(1)} a {ventana.group(2)[-5:]}"

        if estado.upper() == "REDIRECCIONADA":
            devolucion = re.search(r"Devoluci.n:\s*(\d+)", actual["observacion"] or "", re.I)
            segunda = re.search(r"Segunda\s+Gu.a:\s*(\d+)", actual["observacion"] or "", re.I)
            if devolucion:
                estado, codigo = f"REDIRECCIONADA - DEVOLUCION A FIRPLAK (guia {devolucion.group(1)})", "9"
                detalle["guia_devolucion"] = devolucion.group(1)
            elif segunda and profundidad < 3:
                nueva = segunda.group(1)
                res2, docs2 = self._consultar_estado(nueva, profundidad + 1)
                if res2.encontrada:
                    res2.guia = guia
                    res2.estado_web = f"{res2.estado_web} (segunda guia {nueva})"
                    res2.detalle = {**(res2.detalle or {}), "segunda_guia": nueva, "guia_original": guia}
                    return res2, docs2
                logger.warning("EXXE guia %s: no se pudo consultar la segunda guia %s: %s", guia, nueva, res2.error)
                codigo = None
            else:
                codigo = None  # variante no reconocida: queda 'sin mapeo' para revision manual

        return TrackingResult(
            guia=guia,
            encontrada=True,
            estado_web=estado,
            codigo_sap=codigo,
            fecha_estado=actual["fecha_texto"],
            detalle=detalle,
            fecha_entrega=fecha_entrega if codigo in ("7", "8") else None,
        ), guia

    @staticmethod
    def _parsear_rastreo(html: str) -> Tuple[list, dict]:
        soup = BeautifulSoup(html, "html.parser")
        eventos = []
        tabla = soup.select_one("#tablaEstado")
        for fila in (tabla.select("tbody tr") if tabla else []):
            celdas = [c.get_text(" ", strip=True) for c in fila.find_all("td")]
            if len(celdas) >= 2 and celdas[1]:
                eventos.append({"fecha_texto": celdas[0], "fecha": _parse_fecha(celdas[0]),
                                "estado": celdas[1], "observacion": celdas[2] if len(celdas) > 2 else ""})
        detalle = {}
        etiqueta = soup.find("span", string=re.compile(r"^\s*Cuenta:"))
        if etiqueta:
            valor = etiqueta.find_next(["text", "input"])
            if valor is not None:
                detalle["cuenta"] = (valor.get("value") or valor.get_text(" ", strip=True)).strip()
        for fs in soup.find_all("fieldset"):
            h3 = fs.find("h3")
            if h3 and "Seguimiento Documental" in h3.get_text():
                cab = [th.get_text(" ", strip=True) for th in fs.select("thead th")]
                val = [td.get_text(" ", strip=True) for td in fs.select("tbody td")]
                detalle.update(dict(zip(cab, val)))
        return eventos, detalle

    @staticmethod
    def _evento_actual(eventos: list) -> dict:
        """REGLA DE LA HERRAMIENTA: siempre el ULTIMO estado de la guia.
        El portal lista los eventos en orden cronologico; se ordena por fecha de forma
        estable para que, ante dos eventos en el mismo minuto (p.ej. 808810121:
        'LLEGO AL PUNTO DE ENTREGA' y 'DEVOLUCION POR NO ESTAR DESTINATARIO' a las 09:54),
        gane el ultimo listado."""
        utiles = [e for e in eventos if _limpiar_estado(e["estado"]).upper() not in EVENTOS_ADMINISTRATIVOS] or eventos
        ordenados = sorted(utiles, key=lambda e: e["fecha"] or datetime.min)  # sorted() es estable
        return ordenados[-1]

    def _adjuntar_documentos(self, resultado: TrackingResult, guia_docs: Optional[str] = None) -> None:
        s = _sesion_con_login()
        if s is None:
            return
        guia_docs = guia_docs or resultado.guia
        try:
            r = _post(s, f"{BASE}/FacturasGP/getData", data={"guia": guia_docs, "IsGuia": "true"},
                      headers={"X-Requested-With": "XMLHttpRequest"})
            archivos = r.json() if r.ok else None
        except (requests.RequestException, ValueError) as exc:
            logger.warning("EXXE guia %s: no se pudo consultar documentos: %s", resultado.guia, exc)
            return
        if not archivos:
            return
        principal, anexos, fechas_anexos, partes = [], [], [], []
        for a in archivos:
            url = (a.get("FileUrl") or "").replace("\\", "/")
            if not url:
                continue
            try:
                img = _get(s, url)
            except requests.RequestException as exc:
                logger.warning("EXXE guia %s: no se pudo bajar %s: %s", resultado.guia, a.get("FileId"), exc)
                continue
            if not img.ok or not img.content:
                continue
            if (a.get("FileName") or "").lower() == "principal":
                principal.append(img.content)
            else:
                anexos.append(img.content)
                # Fecha de escaneo de ESTA remision: carpeta AAAAMMDD de la ruta,
                # p.ej. E:\\Images\\000364\\20261019\\Guias\\612942\\80881014580A.jpg -> 2026-10-19
                m = re.search(r"[\\/](20\d{2})(\d{2})(\d{2})[\\/]", (a.get("FilePath") or "") + " " + (a.get("FileUrl") or ""))
                fecha = f"{m.group(1)}-{m.group(2)}-{m.group(3)}" if m else None
                if fecha:
                    fechas_anexos.append(fecha)
                partes.append({"contenido": img.content, "fecha": fecha, "archivo": a.get("FileId")})
        if principal:
            resultado.guide_pdf = _imagenes_a_pdf(principal)
        if anexos:
            resultado.pod_archivo = _imagenes_a_pdf(anexos)
            resultado.pod_extension = "pdf" if resultado.pod_archivo else None
            resultado.pod_es_remision = bool(resultado.pod_archivo)
            resultado.fechas_escaneo_pod = fechas_anexos or None
            resultado.pod_partes = partes or None  # cada anexo por separado: se elige por numero de remision (OCR)
        resultado.detalle = {**(resultado.detalle or {}), "documentos_principal": len(principal),
                             "documentos_anexo": len(anexos)}
