"""Prueba del scraper de Blu Logistics (EXXE) contra las entregas Blu abiertas en SAP.
SOLO LECTURA: lee SAP y consulta EXXE; NO escribe en SAP ni modifica nada en EXXE.
Salida: prueba_scraper_blu.csv + guia (Blu_Logistics_<guia>.pdf) y POD (POD_Remision_<entrega>.pdf)
en guias_descargadas/.
"""
import csv
import config
from sap_client import SAPClient
from scrapers.blu_logistics import BluLogisticsScraper
from status_mapping import SAP_STATUS_CODES

sap = SAPClient(config.SAP_BASE_URL, config.SAP_COMPANY_DB, config.SAP_USERNAME, config.SAP_PASSWORD, config.SAP_VERIFY_SSL)
sap.login()
try:
    entregas = sap.get_open_deliveries(["Blu Logistics"])
finally:
    sap.logout()

scraper = BluLogisticsScraper()
print(f"Entregas Blu Logistics abiertas en SAP (con guia y fecha despacho): {len(entregas)}\n", flush=True)
cache, filas = {}, []
for e in entregas:
    g = e["U_NoGuia"]
    if g not in cache:  # una guia puede cubrir varias entregas
        cache[g] = scraper.track(g)
        if cache[g].guide_pdf:
            (config.GUIDES_FOLDER / f"Blu_Logistics_{g}.pdf").write_bytes(cache[g].guide_pdf)
    r = cache[g]
    pod = ""
    if r.pod_archivo:
        destino = config.GUIDES_FOLDER / f"POD_Remision_{e['DocNum']}.pdf"
        destino.write_bytes(r.pod_archivo)
        pod = destino.name
    det = r.detalle or {}
    actual = str(e.get("U_StatusEntrega") or "")
    sugerido = r.codigo_sap or ""
    filas.append({
        "DocNum": e["DocNum"], "Cliente": e["CardName"], "Guia": g,
        "Status_SAP": SAP_STATUS_CODES.get(actual, actual),
        "Estado_EXXE": r.estado_web or r.error, "Fecha_estado": r.fecha_estado or "",
        "Status_sugerido": SAP_STATUS_CODES.get(sugerido, "(sin mapeo)" if r.encontrada else ""),
        "Cambia": "SI" if sugerido and sugerido != actual else "",
        "Fecha_despacho_EXXE": det.get("Fecha Despacho", ""), "Fecha_estimada_entrega": det.get("F. Estimada Entrega", ""), "Cita": det.get("cita", ""),
        "Ultimo_evento_portal": det.get("ultimo_evento_portal", ""), "Observacion": det.get("observacion", ""),
        "Guia_PDF": "SI" if r.guide_pdf else "", "Anexos": det.get("documentos_anexo", ""), "POD": pod,
    })
    f = filas[-1]
    print(f"{f['DocNum']} {g}: SAP={f['Status_SAP']} | EXXE={f['Estado_EXXE']} {f['Fecha_estado']} | guia={'SI' if r.guide_pdf else 'NO'} | POD={pod or 'NO'}", flush=True)

out = config.BASE_DIR / "prueba_scraper_blu.csv"
with open(out, "w", newline="", encoding="utf-8-sig") as fh:
    w = csv.DictWriter(fh, fieldnames=list(filas[0]) if filas else ["DocNum"], delimiter=";")
    w.writeheader(); w.writerows(filas)
print(f"\nCSV: {out}")
