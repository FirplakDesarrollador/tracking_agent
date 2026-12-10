"""SOLO LECTURA. Exporta a JSON las Entregas abiertas con TODOS sus campos de
usuario (U_*), los campos U_* de sus Ordenes de Venta base, y la definicion
de los UDF de ODLN/ORDR (con sus valores validos).
Salida: entregas_detalle_YYYYMMDD_HHMM.json en esta carpeta.
"""
import json
from datetime import datetime

import config
from sap_client import SAPClient, SAPClientError

sap = SAPClient(config.SAP_BASE_URL, config.SAP_COMPANY_DB, config.SAP_USERNAME,
                config.SAP_PASSWORD, config.SAP_VERIFY_SSL)
base = f"{sap.base_url}/b1s/v1/"
H = {"Prefer": "odata.maxpagesize=200"}


def get_all(path, params):
    url, out = base + path, []
    while url:
        r = sap.session.get(url, params=params, headers=H)
        if r.status_code != 200:
            raise SAPClientError(f"{path} ({r.status_code}): {r.text[:500]}")
        d = r.json()
        out.extend(d.get("value", []))
        nxt = d.get("odata.nextLink") or d.get("@odata.nextLink")
        url = (nxt if nxt.startswith("http") else base + nxt) if nxt else None
        params = None
    return out


def resumir(doc):
    keep = {k: v for k, v in doc.items() if k.startswith("U_") or k in (
        "DocEntry", "DocNum", "DocDate", "DocDueDate", "CardCode", "CardName", "DocTotal",
        "Comments", "NumAtCard", "Series", "SalesPersonCode", "DocumentStatus")}
    keep["_bases"] = sorted({(l.get("BaseType"), l.get("BaseEntry")) for l in doc.get("DocumentLines", [])
                             if l.get("BaseEntry") is not None}, key=str)
    return keep


sap.login()
try:
    udfs = get_all("UserFieldsMD", {"$filter": "TableName eq 'ODLN' or TableName eq 'ORDR'",
                                    "$select": "TableName,Name,Description,ValidValuesMD"})
    entregas = [resumir(d) for d in get_all("DeliveryNotes", {"$filter": "DocumentStatus eq 'bost_Open'"})]
    ordenes_ids = sorted({b[1] for e in entregas for b in e["_bases"] if b[0] == 17})
    ordenes = {}
    for oid in ordenes_ids:
        r = sap.session.get(f"{base}Orders({oid})")
        if r.status_code == 200:
            ordenes[oid] = resumir(r.json())
finally:
    sap.logout()

out = config.BASE_DIR / f"entregas_detalle_{datetime.now():%Y%m%d_%H%M}.json"
out.write_text(json.dumps({"udfs": udfs, "entregas": entregas, "ordenes": ordenes},
                          ensure_ascii=False, default=str, indent=1), encoding="utf-8")
print(f"Entregas: {len(entregas)} | Ordenes base: {len(ordenes)}")
print(f"JSON: {out}")
