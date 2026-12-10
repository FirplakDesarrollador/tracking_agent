"""Interfaz comun que debe implementar cada scraper de paquetera."""
from dataclasses import dataclass
from typing import Optional


@dataclass
class TrackingResult:
    guia: str
    encontrada: bool
    estado_web: Optional[str] = None
    codigo_sap: Optional[str] = None
    fecha_estado: Optional[str] = None
    guide_pdf: Optional[bytes] = None
    error: Optional[str] = None
    comprobante_url: Optional[str] = None  # link a la prueba de entrega (POD), si la paquetera lo da
    guia_url: Optional[str] = None  # link al documento de la guia, si la paquetera lo da
    pod_archivo: Optional[bytes] = None  # prueba de entrega descargada (PDF escaneado o imagen)
    pod_extension: Optional[str] = None  # 'pdf', 'jpg' o 'png'
    pod_es_remision: bool = False  # True si pod_archivo YA es solo la remision Firplak (no hay que separar paginas)
    pod_partes: Optional[list] = None  # escaneos por separado: [{'contenido': bytes, 'fecha': 'AAAA-MM-DD'}] (EXXE: un anexo por remision)
    fechas_escaneo_pod: Optional[list] = None  # fecha (AAAA-MM-DD) de escaneo de cada archivo de remision -> U_FechaRetPOD
    detalle: Optional[dict] = None  # datos extra de la paquetera (fechas de despacho, estimada, etc.)
    fecha_entrega: Optional[str] = None  # AAAA-MM-DD del evento de entrega en la paquetera -> U_FECHAREALENTREGAENT


class CourierScraper:
    nombre: str = "base"

    def track(self, guia: str) -> TrackingResult:
        raise NotImplementedError
