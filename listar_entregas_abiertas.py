"""Lista TODAS las Entregas (DeliveryNotes) abiertas en SAP B1. SOLO LECTURA.

Uso:  .venv/Scripts/python.exe listar_entregas_abiertas.py
Salida: entregas_abiertas_YYYYMMDD_HHMM.csv en esta carpeta + resumen en consola.
"""
import csv
from collections import Counter
from datetime import datetime

import config
from sap_client import SAPClient, SAPClientError
from status_mapping import SAP_STATUS_CODES

CAMPOS = ["DocEntry", "DocNum", "DocDate", "CardCode", "CardName", "DocTotal",
          "U_Transportador", "U_NoGuia", "U_FechaDespacho", "U_StatusEntrega"]


def main():
    sap = SAPClient(config.SAP_BASE_URL, config.SAP_COMPANY_DB, config.SAP_USERNAME,
                    config.SAP_PASSWORD, config.SAP_VERIFY_SSL)
    sap.login()
    try:
        base = f"{sap.base_url}/b1s/v1/"
        url = base + "DeliveryNotes"
        params = {"$filter": "DocumentStatus eq 'bost_Open'", "$select": ",".join(CAMPOS),
                  "$orderby": "DocNum"}
        headers = {"Prefer": "odata.maxpagesize=500"}
        filas = []
        while url:
            r = sap.session.get(url, params=params, headers=headers)
            if r.status_code != 200:
                raise SAPClientError(f"Error ({r.status_code}): {r.text}")
            d = r.json()
            filas.extend(d.get("value", []))
            nxt = d.get("odata.nextLink") or d.get("@odata.nextLink")
            url = (nxt if nxt.startswith("http") else base + nxt) if nxt else None
            params = None
    finally:
        sap.logout()

    for f in filas:
        f["Estado"] = SAP_STATUS_CODES.get(str(f.get("U_StatusEntrega") or ""), "")
        for k in ("DocDate", "U_FechaDespacho"):
            if f.get(k):
                f[k] = str(f[k])[:10]

    salida = config.BASE_DIR / f"entregas_abiertas_{datetime.now():%Y%m%d_%H%M}.csv"
    with open(salida, "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, fieldnames=CAMPOS + ["Estado"], delimiter=";", extrasaction="ignore")
        w.writeheader()
        w.writerows(filas)

    print(f"TOTAL ENTREGAS ABIERTAS: {len(filas)}")
    print("Por transportador:", dict(Counter(f.get("U_Transportador") or "(vacio)" for f in filas)))
    print("Por estado:", dict(Counter(f["Estado"] or "(sin estado)" for f in filas)))
    print(f"CSV: {salida}")


if __name__ == "__main__":
    main()
