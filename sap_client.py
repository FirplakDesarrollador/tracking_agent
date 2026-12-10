"""Cliente para el Service Layer de SAP Business One (Firplak_SA).

Campos UDF confirmados contra datos reales (ver couriers.md / memoria del proyecto):
  - U_Transportador : nombre del transportador ("OLA", "Blu Logistics")
  - U_NoGuia        : numero de guia
  - U_FechaDespacho : fecha de despacho
  - U_StatusEntrega : codigo numerico de estado (catalogo definido en SAP, ver status_mapping.py)
"""
import logging
import os
import re
from datetime import datetime

import requests

logger = logging.getLogger(__name__)


def es_remision_de(nombre_archivo: str, docnum) -> bool:
    """True si el nombre de un anexo indica que es la remision de esa entrega:
    'Rem. 94838.pdf', 'Remision 94838', 'REM-94838', 'POD_Remision_94838.pdf'...
    (regla de Edgar, 2026-11-18: si la entrega ya tiene su remision en Anexos, no se vuelve a cargar)."""
    base = re.sub(r"\.(pdf|jpe?g|png|tiff?|bmp|gif|docx?|xlsx?|msg|eml|zip)$", "", str(nombre_archivo), flags=re.I)
    return bool(re.search(r"REM|POD", base, re.I)) and bool(re.search(rf"(?<!\d)0*{int(docnum)}(?!\d)", base))


class SAPClientError(Exception):
    pass


# Tiempo maximo de espera de cada llamada a SAP (segundos): (conexion, lectura). Sin esto una
# llamada colgada dejaria la corrida esperando para siempre. Se puede ajustar con SAP_TIMEOUT_SEG.
_TIMEOUT_CONEXION_SEG = 15
_TIMEOUT_LECTURA_SEG = int(os.getenv("SAP_TIMEOUT_SEG", "120"))


class _SesionConTimeout(requests.Session):
    """requests.Session que aplica un timeout por defecto a todas las llamadas (get/post/patch...)."""

    def request(self, method, url, **kwargs):
        kwargs.setdefault("timeout", (_TIMEOUT_CONEXION_SEG, _TIMEOUT_LECTURA_SEG))
        return super().request(method, url, **kwargs)


class SAPClient:
    def __init__(self, base_url: str, company_db: str, username: str, password: str, verify_ssl: bool = False):
        self.base_url = base_url.rstrip("/")
        self.company_db = company_db
        self.username = username
        self.password = password
        self.session = _SesionConTimeout()
        self.session.verify = verify_ssl
        if not verify_ssl:
            requests.packages.urllib3.disable_warnings()

    def login(self) -> None:
        url = f"{self.base_url}/b1s/v1/Login"
        payload = {
            "CompanyDB": self.company_db,
            "UserName": self.username,
            "Password": self.password,
        }
        resp = self.session.post(url, json=payload)
        if resp.status_code != 200:
            raise SAPClientError(f"Login SAP fallo ({resp.status_code}): {resp.text}")
        logger.info("Login SAP Service Layer OK")

    def logout(self) -> None:
        url = f"{self.base_url}/b1s/v1/Logout"
        self.session.post(url)

    def get_open_deliveries(self, transportadores, top: int = 200):
        """Trae DeliveryNotes abiertas para los transportadores dados, con
        fecha de despacho y guia ya digitados."""
        filtro_transportador = " or ".join(f"U_Transportador eq '{t}'" for t in transportadores)
        filter_query = (
            f"DocumentStatus eq 'bost_Open' and ({filtro_transportador}) "
            f"and U_FechaDespacho ne null and U_NoGuia ne null and U_NoGuia ne ''"
        )
        select_fields = ("DocEntry,DocNum,CardName,U_Transportador,U_NoGuia,U_FechaDespacho,U_StatusEntrega,U_POD,"
                         "U_FechaRetPOD,U_FechaRealEntregaEnt,U_NovedadEntrega,U_VolNovedad,U_TipoPedidos")
        url = f"{self.base_url}/b1s/v1/DeliveryNotes"
        params = {"$filter": filter_query, "$select": select_fields, "$top": top}

        deliveries = []
        while url:
            resp = self.session.get(url, params=params)
            if resp.status_code != 200:
                raise SAPClientError(f"Error consultando entregas ({resp.status_code}): {resp.text}")
            data = resp.json()
            deliveries.extend(data.get("value", []))
            next_link = data.get("odata.nextLink") or data.get("@odata.nextLink")
            if next_link and not next_link.startswith("http"):
                next_link = f"{self.base_url}/b1s/v1/{next_link}"
            url = next_link
            params = None  # el nextLink ya incluye el query string
        return deliveries

    def get_open_sodimac(self, top: int = 200):
        """Entregas ABIERTAS de SODIMAC (cualquier transportador) con su OC (NumAtCard) y la
        Referencia Recepcion (U_ReceiptDocumentRef), para el HUB de proveedores (2026-11-30)."""
        params = {
            "$filter": "DocumentStatus eq 'bost_Open' and (contains(CardName,'SODIMAC') or contains(CardName,'Sodimac'))",
            "$select": ("DocEntry,DocNum,CardCode,CardName,NumAtCard,U_Transportador,U_NoGuia,U_FechaDespacho,"
                        "U_StatusEntrega,U_FechaRealEntregaEnt,U_NovedadEntrega,U_VolNovedad,U_ReceiptDocumentRef,"
                        "U_TipoPedidos"),
            "$top": top}
        url, filas = f"{self.base_url}/b1s/v1/DeliveryNotes", []
        while url:
            resp = self.session.get(url, params=params)
            if resp.status_code != 200:
                raise SAPClientError(f"Error consultando entregas de SODIMAC ({resp.status_code}): {resp.text}")
            data = resp.json()
            filas.extend(data.get("value", []))
            sig = data.get("odata.nextLink") or data.get("@odata.nextLink")
            url, params = (f"{self.base_url}/b1s/v1/{sig}" if sig and not sig.startswith("http") else sig), None
        return filas

    def update_delivery_status(self, doc_entry: int, status_code: str, extra_fields: dict = None) -> None:
        url = f"{self.base_url}/b1s/v1/DeliveryNotes({doc_entry})"
        payload = {"U_StatusEntrega": status_code}
        if extra_fields:
            payload.update(extra_fields)
        resp = self.session.patch(url, json=payload)
        if resp.status_code not in (200, 204):
            raise SAPClientError(f"Error actualizando entrega {doc_entry} ({resp.status_code}): {resp.text}")
        logger.info("Entrega DocEntry=%s actualizada a U_StatusEntrega=%s", doc_entry, status_code)

    def update_fields(self, doc_entry: int, campos: dict) -> None:
        """PATCH de campos puntuales de la entrega (p.ej. U_FechaRetPOD)."""
        resp = self.session.patch(f"{self.base_url}/b1s/v1/DeliveryNotes({doc_entry})", json=campos)
        if resp.status_code not in (200, 204):
            raise SAPClientError(f"Error actualizando entrega {doc_entry} {list(campos)} ({resp.status_code}): {resp.text}")
        logger.info("Entrega DocEntry=%s actualizada: %s", doc_entry, campos)

    # ------------------------------------------------------------------ Anexos
    # SAP B1 guarda los anexos en el objeto Attachments2 (tabla ATC1): un "AbsoluteEntry"
    # con una o varias lineas (archivos). El documento lo referencia en AttachmentEntry
    # y se ve en la pestana "Anexos". Subir un archivo por Service Layer (multipart)
    # lo copia a la carpeta de anexos configurada en SAP (Gestion > Inicializacion
    # del sistema > Parametrizaciones generales > Ruta > Carpeta de anexos).

    def get_delivery_attachments(self, doc_entry: int):
        """Devuelve (AttachmentEntry o None, [nombres de archivo con extension])."""
        r = self.session.get(f"{self.base_url}/b1s/v1/DeliveryNotes({doc_entry})",
                             params={"$select": "DocEntry,AttachmentEntry"})
        if r.status_code != 200:
            raise SAPClientError(f"Error leyendo anexos de la entrega {doc_entry} ({r.status_code}): {r.text}")
        entry = r.json().get("AttachmentEntry")
        if not entry:
            return None, []
        r = self.session.get(f"{self.base_url}/b1s/v1/Attachments2({entry})")
        if r.status_code != 200:
            raise SAPClientError(f"Error leyendo Attachments2({entry}) ({r.status_code}): {r.text}")
        nombres = []
        for linea in r.json().get("Attachments2_Lines", []):
            ext = linea.get("FileExtension") or ""
            nombres.append(f"{linea.get('FileName')}.{ext}" if ext else str(linea.get("FileName")))
        return entry, nombres

    def _subir(self, metodo: str, url: str, nombre: str, contenido: bytes) -> requests.Response:
        files = {"files": (nombre, contenido, "application/pdf")}
        return self.session.request(metodo, url, files=files)

    def attach_pdf_to_delivery(self, doc_entry: int, nombre: str, contenido: bytes) -> str:
        """Adjunta un PDF a la pestana Anexos de la entrega, sin duplicar.
        Devuelve 'ya_estaba', 'agregado' (linea nueva en el anexo existente) o 'creado'."""
        entry, existentes = self.get_delivery_attachments(doc_entry)
        base = os.path.splitext(nombre)[0].lower()
        if any(os.path.splitext(n)[0].lower().startswith(base) for n in existentes):
            return "ya_estaba"
        # La entrega ya tiene su remision cargada con otro nombre (ej. "Rem. 94838"): no se vuelve a cargar
        m = re.search(r"Remision_(\d+)", nombre, re.I)
        if m and any(es_remision_de(n, m.group(1)) for n in existentes):
            return "ya_tenia_remision"

        def con_reintento(metodo, url):
            r = self._subir(metodo, url, nombre, contenido)
            if r.status_code in (200, 201, 204):
                return r
            # Si en la carpeta de anexos ya existe un archivo con ese nombre, se reintenta con sufijo
            if "exist" in r.text.lower():
                alterno = f"{os.path.splitext(nombre)[0]}_{datetime.now():%Y%m%d%H%M%S}.pdf"
                r = self._subir(metodo, url, alterno, contenido)
                if r.status_code in (200, 201, 204):
                    return r
            raise SAPClientError(f"Error subiendo anexo {nombre} ({r.status_code}): {r.text}")

        if entry:
            con_reintento("PATCH", f"{self.base_url}/b1s/v1/Attachments2({entry})")
            logger.info("Entrega DocEntry=%s: %s agregado al anexo %s", doc_entry, nombre, entry)
            return "agregado"

        r = con_reintento("POST", f"{self.base_url}/b1s/v1/Attachments2")
        nuevo = r.json().get("AbsoluteEntry")
        if not nuevo:
            raise SAPClientError(f"SAP no devolvio AbsoluteEntry al subir {nombre}: {r.text[:300]}")
        r = self.session.patch(f"{self.base_url}/b1s/v1/DeliveryNotes({doc_entry})", json={"AttachmentEntry": nuevo})
        if r.status_code not in (200, 204):
            raise SAPClientError(f"Anexo {nuevo} creado pero no se pudo enlazar a la entrega {doc_entry} ({r.status_code}): {r.text}")
        logger.info("Entrega DocEntry=%s: anexo %s creado con %s", doc_entry, nuevo, nombre)
        return "creado"
