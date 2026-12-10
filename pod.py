"""Extraccion del POD de Firplak desde el escaneo que entrega la paquetera.

Definicion (Logistica, 2026-11-09): el POD es UNICAMENTE la REMISION de Firplak
firmada por el cliente. No es la guia del transportador.

Lo observado en OLA / Rapido Ochoa (2026-11-09, 4 guias reales): el escaneo
(comprobanteentrega) trae en la pagina 1 la guia de transporte firmada y, a
continuacion, la(s) pagina(s) de la remision Firplak firmada. Hay escaneos de
1 sola pagina (solo la guia): en ese caso NO hay POD.
Los escaneos no tienen capa de texto, asi que se separa por posicion de pagina.
"""
import io
import logging
from typing import Optional, Tuple

logger = logging.getLogger(__name__)


def extraer_remision(escaneo_pdf: bytes) -> Tuple[Optional[bytes], int]:
    """Devuelve (PDF solo con las paginas de la remision, total de paginas del escaneo).
    Si el escaneo tiene 1 pagina (solo la guia del transportador) devuelve (None, 1)."""
    try:
        from pypdf import PdfReader, PdfWriter
    except ImportError:
        logger.warning("Falta la libreria pypdf (pip install pypdf): no se puede separar la remision del escaneo")
        return None, 0
    lector = PdfReader(io.BytesIO(escaneo_pdf))
    total = len(lector.pages)
    if total < 2:
        return None, total
    escritor = PdfWriter()
    for pagina in lector.pages[1:]:
        escritor.add_page(pagina)
    salida = io.BytesIO()
    escritor.write(salida)
    return salida.getvalue(), total
