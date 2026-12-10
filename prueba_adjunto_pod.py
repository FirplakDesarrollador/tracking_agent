"""PRUEBA CONTROLADA: adjuntar el POD a la pestana Anexos de entregas puntuales en SAP.

Para cada DocNum indicado:
  1. Lee la entrega en SAP y sus anexos actuales.
  2. Toma el POD de guias_descargadas/POD_Remision_<DocNum>.pdf; si no existe, lo
     descarga de la paquetera.
  3. Muestra el plan y pide confirmacion (escribir SI).
  4. Adjunta el PDF (sin duplicar) y vuelve a leer los anexos para verificar.
Solo toca los anexos de las entregas indicadas. No cambia el status ni otro campo.
Log en logs/prueba_adjunto_<fecha>.log.

Uso: prueba_adjunto_pod.bat   (o: python prueba_adjunto_pod.py 93652)
"""
import logging
import sys
from datetime import datetime

import config
from pod import extraer_remision
from sap_client import SAPClient, SAPClientError
from scrapers import get_scraper

DOCNUMS = [int(x) for x in sys.argv[1:]] or [93652]

log_file = config.LOG_FOLDER / f"prueba_adjunto_{datetime.now():%Y%m%d_%H%M}.log"
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s",
                    handlers=[logging.FileHandler(log_file, encoding="utf-8"), logging.StreamHandler(sys.stdout)])
log = logging.getLogger("prueba_adjunto")


def leer(sap, docnum):
    r = sap.session.get(f"{sap.base_url}/b1s/v1/DeliveryNotes",
                        params={"$filter": f"DocNum eq {docnum}",
                                "$select": "DocEntry,DocNum,CardName,U_Transportador,U_NoGuia"})
    if r.status_code != 200:
        raise SAPClientError(f"Error leyendo entrega {docnum}: {r.text[:300]}")
    v = r.json().get("value", [])
    return v[0] if v else None


def obtener_pod(e):
    archivo = config.GUIDES_FOLDER / f"POD_Remision_{e['DocNum']}.pdf"
    if archivo.exists():
        return archivo.name, archivo.read_bytes()
    r = get_scraper(e["U_Transportador"]).track(e["U_NoGuia"])
    if r.pod_archivo and r.pod_extension == "pdf":
        rem = r.pod_archivo if r.pod_es_remision else extraer_remision(r.pod_archivo)[0]
        if rem:
            archivo.write_bytes(rem)
            return archivo.name, rem
    return None, None


sap = SAPClient(config.SAP_BASE_URL, config.SAP_COMPANY_DB, config.SAP_USERNAME, config.SAP_PASSWORD, config.SAP_VERIFY_SSL)
sap.login()
try:
    log.info("=== PRUEBA CONTROLADA DE ANEXOS - entregas: %s ===", DOCNUMS)
    plan = []
    for dn in DOCNUMS:
        e = leer(sap, dn)
        if not e:
            log.warning("%s: no existe en SAP -> se omite", dn); continue
        nombre, contenido = obtener_pod(e)
        if not contenido:
            log.warning("%s: no hay POD (remision firmada) disponible -> se omite", dn); continue
        entry, existentes = sap.get_delivery_attachments(e["DocEntry"])
        log.info("%s | %s | POD: %s (%d KB) | anexos actuales en SAP: %s",
                 dn, e["CardName"], nombre, len(contenido) // 1024,
                 f"entrada {entry}: {', '.join(existentes)}" if entry else "ninguno")
        plan.append((e, nombre, contenido))

    if not plan:
        log.info("Nada para adjuntar.")
    else:
        print(f"\nSe adjuntara el POD en la pestana Anexos de {len(plan)} entrega(s): "
              + ", ".join(str(p[0]["DocNum"]) for p in plan))
        if input("Escriba SI para adjuntar en SAP (cualquier otra cosa cancela): ").strip().upper() != "SI":
            log.info("Cancelado por el usuario. No se adjunto nada en SAP.")
        else:
            for e, nombre, contenido in plan:
                try:
                    res = sap.attach_pdf_to_delivery(e["DocEntry"], nombre, contenido)
                    entry, existentes = sap.get_delivery_attachments(e["DocEntry"])
                    log.info("ADJUNTO %s (DocEntry %s): %s -> anexos ahora (entrada %s): %s",
                             e["DocNum"], e["DocEntry"], res, entry, ", ".join(existentes))
                except SAPClientError as exc:
                    log.error("FALLO %s: %s", e["DocNum"], exc)
finally:
    sap.logout()
log.info("Log: %s", log_file)
