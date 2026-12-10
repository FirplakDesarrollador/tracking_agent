"""PRUEBA CONTROLADA DE ESCRITURA EN SAP (Logistica Firplak, 2026-11-13).

Actualiza U_StatusEntrega SOLO de las entregas (DocNum) que se pasan como argumento,
con el ULTIMO estado de la guia en la paquetera. No toca ninguna otra entrega ni otro campo.

Flujo:
  1. Lee cada entrega en SAP (solo abiertas) y consulta su guia en la paquetera.
  2. Muestra el plan: status actual -> status nuevo, estado y fecha en la paquetera, POD.
  3. Pide confirmacion: solo escribe si se escribe SI.
  4. Escribe (PATCH de U_StatusEntrega), vuelve a leer SAP y muestra antes/despues.
Todo queda en logs/prueba_escritura_<fecha>.log. No depende de DRY_RUN.

Uso: prueba_escritura_sap.bat   (o: python prueba_escritura_sap.py 92860 93652)
"""
import logging
import sys
from datetime import datetime

import config
from pod import extraer_remision
from sap_client import SAPClient, SAPClientError
from scrapers import get_scraper
from status_mapping import SAP_STATUS_CODES

DOCNUMS = [int(x) for x in sys.argv[1:]] or [92860, 93652]

log_file = config.LOG_FOLDER / f"prueba_escritura_{datetime.now():%Y%m%d_%H%M}.log"
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s",
                    handlers=[logging.FileHandler(log_file, encoding="utf-8"), logging.StreamHandler(sys.stdout)])
log = logging.getLogger("prueba_escritura")
nombre = lambda c: f"{c} {SAP_STATUS_CODES.get(str(c), '?')}" if c else "(vacio)"
CAMPOS = "DocEntry,DocNum,CardName,DocumentStatus,U_Transportador,U_NoGuia,U_FechaDespacho,U_StatusEntrega"


def leer(sap, docnum):
    r = sap.session.get(f"{sap.base_url}/b1s/v1/DeliveryNotes",
                        params={"$filter": f"DocNum eq {docnum}", "$select": CAMPOS})
    if r.status_code != 200:
        raise SAPClientError(f"Error leyendo entrega {docnum}: {r.text[:300]}")
    v = r.json().get("value", [])
    return v[0] if v else None


sap = SAPClient(config.SAP_BASE_URL, config.SAP_COMPANY_DB, config.SAP_USERNAME, config.SAP_PASSWORD, config.SAP_VERIFY_SSL)
sap.login()
try:
    log.info("=== PRUEBA CONTROLADA DE ESCRITURA - entregas: %s ===", DOCNUMS)
    plan = []
    for dn in DOCNUMS:
        e = leer(sap, dn)
        if not e:
            log.warning("%s: no existe en SAP -> se omite", dn); continue
        if e["DocumentStatus"] != "bost_Open":
            log.warning("%s: la entrega esta cerrada -> se omite", dn); continue
        if not e.get("U_NoGuia") or not e.get("U_Transportador"):
            log.warning("%s: sin guia o transportador en SAP -> se omite", dn); continue
        r = get_scraper(e["U_Transportador"]).track(e["U_NoGuia"])
        if not r.encontrada or not r.codigo_sap:
            log.warning("%s: guia %s sin estado utilizable (%s) -> se omite", dn, e["U_NoGuia"], r.error or r.estado_web); continue
        pod = ""
        if r.pod_archivo and r.pod_extension == "pdf":
            rem = r.pod_archivo if r.pod_es_remision else extraer_remision(r.pod_archivo)[0]
            if rem:
                destino = config.GUIDES_FOLDER / f"POD_Remision_{dn}.pdf"
                destino.write_bytes(rem); pod = destino.name
        actual = str(e.get("U_StatusEntrega") or "")
        plan.append((e, r, actual, pod))
        log.info("%s | %s | %s guia %s | SAP: %s -> %s | paquetera: '%s' %s | POD: %s",
                 dn, e["CardName"], e["U_Transportador"], e["U_NoGuia"], nombre(actual), nombre(r.codigo_sap),
                 r.estado_web, r.fecha_estado or "", pod or "NO")

    cambios = [p for p in plan if p[1].codigo_sap != p[2]]
    if not cambios:
        log.info("Ninguna entrega cambia de status. No se escribe nada.")
    else:
        print(f"\nSe actualizara U_StatusEntrega de {len(cambios)} entrega(s): "
              + ", ".join(str(p[0]["DocNum"]) for p in cambios))
        if input("Escriba SI para escribir en SAP (cualquier otra cosa cancela): ").strip().upper() != "SI":
            log.info("Cancelado por el usuario. No se escribio nada en SAP.")
        else:
            for e, r, actual, _ in cambios:
                try:
                    sap.update_delivery_status(e["DocEntry"], r.codigo_sap)
                    despues = leer(sap, e["DocNum"])
                    nuevo = str(despues.get("U_StatusEntrega") or "")
                    ok = "OK" if nuevo == r.codigo_sap else "NO COINCIDE"
                    log.info("ESCRITO %s (DocEntry %s): antes %s -> ahora en SAP %s [%s]",
                             e["DocNum"], e["DocEntry"], nombre(actual), nombre(nuevo), ok)
                except SAPClientError as exc:
                    log.error("FALLO %s: %s", e["DocNum"], exc)
finally:
    sap.logout()
log.info("Log: %s", log_file)
