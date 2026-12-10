"""Calculo de U_FechaRetPOD: fecha en que la transportadora devolvio el POD firmado.

Regla (Logistica, 2026-11-16): se toma la fecha del ESCANEO DE LA REMISION de esa entrega
(EXXE: carpeta de fecha de cada anexo; OLA: nombre del archivo escaneado).
  - Una sola fecha (o todas iguales)              -> esa fecha.
  - Varias fechas y la guia es de UNA entrega      -> la primera (cuando el POD estuvo disponible).
  - Varias fechas y la guia cubre VARIAS entregas  -> no se puede saber cual es de esta remision
                                                      sin leer el numero: se deja vacio y se avisa.
"""
from typing import Optional, Tuple


def calcular_fecha_ret_pod(fechas: Optional[list], guia_compartida: bool) -> Tuple[Optional[str], str]:
    if not fechas:
        return None, "la paquetera no informa fecha de escaneo"
    unicas = sorted(set(fechas))
    if len(unicas) == 1:
        return unicas[0], "fecha del escaneo de la remision"
    if guia_compartida:
        return None, (f"guia con varias entregas y escaneos en fechas distintas ({', '.join(unicas)}): "
                      "no se puede asignar sin leer el numero de remision -> revisar a mano")
    return unicas[0], f"varios escaneos ({', '.join(unicas)}): se toma el primero"
