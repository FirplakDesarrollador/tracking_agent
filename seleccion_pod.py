"""Seleccion del POD de UNA entrega (Logistica, 2026-11-17).

De todos los escaneos que entrega la paquetera para la guia (EXXE: un anexo por remision;
OLA: un PDF con la guia del transportador + la remision), se queda SOLO con las paginas
cuyo titulo impreso dice "REMISION - <DocNum de la entrega>" (OCR local, ocr_pod.py).
Con eso:
  - el PDF que se guarda y se adjunta en SAP es solo la remision de esa entrega,
  - U_FechaRetPOD es la fecha de escaneo de ESA remision,
  - el recuadro "Recibi conforme" se analiza en esa remision (U_POD provisional).
"""
import logging

import ocr_pod

logger = logging.getLogger(__name__)


def seleccionar_remision(resultado, docnum: int, analizar: bool = True) -> dict:
    """analizar=False: no lee el recuadro "Recibi conforme" (ahorra tiempo cuando U_POD ya
    esta en 2 o 3 y no se va a cambiar)."""
    partes = []
    if resultado.pod_partes:
        partes = [(p["contenido"], p.get("fecha")) for p in resultado.pod_partes]
    elif resultado.pod_archivo:
        fecha = (resultado.fechas_escaneo_pod or [None])[0]
        partes = [(resultado.pod_archivo, fecha)]

    elegidas, fechas, leidos, analisis, otras = [], [], [], [], []
    for contenido, fecha in partes:
        try:
            imagenes = ocr_pod.paginas(contenido)
        except Exception as exc:  # noqa: BLE001  (archivo danado)
            logger.warning("Remision %s: no se pudo abrir un escaneo: %s", docnum, exc)
            continue
        for img in imagenes:
            n = ocr_pod.numero_remision(img)
            leidos.append(n)
            if n is None and not resultado.pod_partes:
                otras.append(img)       # OLA: la guia del transportador firmada viene en el mismo PDF
            if n == int(docnum):
                elegidas.append(img)
                if fecha:
                    fechas.append(fecha)
                if analizar:
                    analisis.append(ocr_pod.analizar_recibo(img))

    # Guia del transportador firmada (para leer la fecha de entrega si la paquetera no la informa):
    # OLA -> paginas del escaneo que no son remision; EXXE -> archivo "Principal".
    guia_firmada = ocr_pod.a_pdf(otras) if otras else (resultado.guide_pdf if resultado.pod_partes else None)
    res = {"pdf": None, "fecha_ret": None, "evaluacion": None, "paginas": len(elegidas), "guia_firmada": guia_firmada,
           "leidos": [x for x in leidos], "analisis": analisis}
    if not elegidas:
        vistos = ", ".join("guia/otro" if x is None else str(x) for x in leidos) or "ninguno"
        res["nota"] = f"ningun escaneo corresponde a la remision {docnum} (escaneos leidos: {vistos})"
        return res
    res["pdf"] = ocr_pod.a_pdf(elegidas)
    res["fecha_ret"] = min(fechas) if fechas else None
    res["evaluacion"] = ocr_pod.evaluar_paginas(analisis) if analizar else None
    res["nota"] = f"{len(elegidas)} pagina(s) de la remision {docnum}"
    return res
