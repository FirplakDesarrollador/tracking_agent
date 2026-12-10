"""Consulta en las webs de las transportadoras el estado de las entregas
'En Transito' del ultimo CSV entregas_abiertas_*.csv. SOLO LECTURA: no escribe en SAP.

Salida: estado_transito_YYYYMMDD_HHMM.csv en esta carpeta.
"""
import csv
import sys
import time
from datetime import datetime

import config
from scrapers import get_scraper
from status_mapping import SAP_STATUS_CODES

archivos = sorted(config.BASE_DIR.glob("entregas_abiertas_*.csv"))
if not archivos:
    sys.exit("No hay CSV entregas_abiertas_*.csv; ejecute primero listar_entregas_abiertas.bat")
origen = archivos[-1]
with open(origen, encoding="utf-8-sig") as fh:
    filas = [f for f in csv.DictReader(fh, delimiter=";") if f.get("Estado") == "En Transito"]
print(f"Origen: {origen.name} -> {len(filas)} entregas En Transito")

salida_campos = ["DocNum", "DocEntry", "CardName", "U_Transportador", "U_NoGuia", "U_FechaDespacho",
                 "Estado_SAP", "Consultada", "Estado_web", "Fecha_estado_web", "Codigo_sugerido",
                 "Estado_sugerido", "Cambia", "Observacion"]
resultados = []
for i, f in enumerate(filas, 1):
    tr, guia = f.get("U_Transportador") or "", f.get("U_NoGuia") or ""
    r = {k: f.get(k, "") for k in salida_campos}
    r["Estado_SAP"] = f.get("Estado", "")
    r["Consultada"] = "NO"
    if not guia:
        r["Observacion"] = "Sin numero de guia en SAP"
    else:
        try:
            scraper = get_scraper(tr)
            res = scraper.track(guia)
            if res.encontrada:
                r["Consultada"] = "SI"
                r["Estado_web"] = res.estado_web or ""
                r["Fecha_estado_web"] = res.fecha_estado or ""
                r["Codigo_sugerido"] = res.codigo_sap or ""
                r["Estado_sugerido"] = SAP_STATUS_CODES.get(res.codigo_sap or "", "")
                r["Cambia"] = "SI" if res.codigo_sap and res.codigo_sap != f.get("U_StatusEntrega") else "NO"
                if not res.codigo_sap:
                    r["Observacion"] = "Estado web sin mapeo a codigo SAP"
            else:
                r["Observacion"] = res.error or "No encontrada"
            time.sleep(0.5)
        except (ValueError, NotImplementedError):
            r["Observacion"] = f"Transportadora sin consulta automatica aun ({tr or 'vacio'})"
        except Exception as exc:  # noqa: BLE001
            r["Observacion"] = f"Error: {exc}"
    resultados.append(r)
    print(f"[{i}/{len(filas)}] {tr} {guia}: {r['Estado_web'] or r['Observacion']}")

out = config.BASE_DIR / f"estado_transito_{datetime.now():%Y%m%d_%H%M}.csv"
with open(out, "w", newline="", encoding="utf-8-sig") as fh:
    w = csv.DictWriter(fh, fieldnames=salida_campos, delimiter=";", extrasaction="ignore")
    w.writeheader()
    w.writerows(resultados)
print(f"\nConsultadas: {sum(r['Consultada'] == 'SI' for r in resultados)} de {len(resultados)}")
print(f"CSV: {out}")
