"""Prueba del scraper de OLA (API) contra las guias OLA abiertas en SAP.
SOLO LECTURA: lee SAP y consulta OLA; NO escribe en SAP.
Salida: prueba_scraper_ola.csv + PDF de guia (OLA_<guia>.pdf) y POD = remision firmada (POD_Remision_<entrega>.pdf) en guias_descargadas/.
"""
import csv
import config
from sap_client import SAPClient
from scrapers.ola import OlaScraper
from status_mapping import SAP_STATUS_CODES
from pod import extraer_remision

sap = SAPClient(config.SAP_BASE_URL, config.SAP_COMPANY_DB, config.SAP_USERNAME, config.SAP_PASSWORD, config.SAP_VERIFY_SSL)
sap.login()
try:
    entregas = sap.get_open_deliveries(["OLA"])
finally:
    sap.logout()

scraper = OlaScraper()
print(f"Modo: {'API' if scraper.usa_api else 'pagina publica'} | entregas OLA abiertas: {len(entregas)}\n", flush=True)
filas = []
for e in entregas:
    g = e["U_NoGuia"]
    r = scraper.track(g)
    pdf = ""
    if r.guide_pdf:
        destino = config.GUIDES_FOLDER / f"OLA_{g}.pdf"
        destino.write_bytes(r.guide_pdf)
        pdf = destino.name
    pod = ""
    if r.pod_archivo and r.pod_extension == "pdf":
        remision, paginas = extraer_remision(r.pod_archivo)
        if remision:
            destino = config.GUIDES_FOLDER / f"POD_Remision_{e['DocNum']}.pdf"
            destino.write_bytes(remision)
            pod = destino.name
        else:
            pod = f"SIN REMISION (escaneo de {paginas} pag.)"
    elif r.comprobante_url:
        pod = "no se pudo descargar el escaneo"
    actual = str(e.get("U_StatusEntrega") or "")
    filas.append({"DocNum": e["DocNum"], "Cliente": e["CardName"], "Guia": g,
                  "Status_SAP": SAP_STATUS_CODES.get(actual, actual), "Estado_OLA": r.estado_web or r.error,
                  "Fecha_OLA": r.fecha_estado or "", "Status_sugerido": SAP_STATUS_CODES.get(r.codigo_sap or "", "(sin mapeo)" if r.encontrada else ""),
                  "PDF_guia": pdf, "POD": pod, "URL_guia": r.guia_url or "", "Comprobante_entrega": r.comprobante_url or ""})
    print(f"{e['DocNum']} {g}: SAP={filas[-1]['Status_SAP']} | OLA={filas[-1]['Estado_OLA']} {filas[-1]['Fecha_OLA']} | PDF={'SI' if pdf else 'NO'} | POD={pod or 'NO'}", flush=True)

out = config.BASE_DIR / "prueba_scraper_ola.csv"
with open(out, "w", newline="", encoding="utf-8-sig") as fh:
    w = csv.DictWriter(fh, fieldnames=list(filas[0]) if filas else ["DocNum"], delimiter=";")
    w.writeheader(); w.writerows(filas)
print(f"\nCSV: {out}")
