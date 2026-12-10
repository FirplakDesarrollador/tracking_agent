"""SOLO LECTURA. Lee de SAP la definicion de los campos de usuario de la Entrega (ODLN)
que el agente va a llenar ademas del POD: fecha real de entrega, novedad y volumen de la
novedad (tipo, tamano y valores validos) y ejemplos de entregas que ya los tienen llenos.
Salida: campos_entrega.json
"""
import json

import config
from sap_client import SAPClient

BUSCADOS = ("FECHAREALENTREGA", "NOVEDAD", "VOLNOV")

sap = SAPClient(config.SAP_BASE_URL, config.SAP_COMPANY_DB, config.SAP_USERNAME, config.SAP_PASSWORD, config.SAP_VERIFY_SSL)
base = f"{sap.base_url}/b1s/v1/"
sap.login()
res = {"definicion": [], "ejemplos": []}
try:
    url, todos = base + "UserFieldsMD", []
    params = {"$filter": "TableName eq 'ODLN'"}
    while url:
        r = sap.session.get(url, params=params)
        if r.status_code != 200:
            res["error"] = f"{r.status_code}: {r.text[:500]}"
            break
        j = r.json()
        todos += j.get("value", [])
        sig = j.get("odata.nextLink") or j.get("@odata.nextLink")
        url, params = (base + sig if sig and not sig.startswith("http") else sig), None
    campos = [c for c in todos if any(b in str(c.get("Name", "")).upper() for b in BUSCADOS)]
    for c in campos:
        res["definicion"].append({
            "Nombre": "U_" + c.get("Name", ""), "Descripcion": c.get("Description"), "Tipo": c.get("Type"),
            "SubTipo": c.get("SubType"), "Tamano": c.get("Size") or c.get("EditSize"),
            "Obligatorio": c.get("Mandatory"), "ValorPorDefecto": c.get("DefaultValue"),
            "ValoresValidos": [(v.get("Value"), v.get("Description")) for v in c.get("ValidValuesMD") or []],
            "TablaVinculada": c.get("LinkedTable") or c.get("LinkedUDO")})
    print("Campos encontrados en la Entrega:")
    for d in res["definicion"]:
        print(" ", json.dumps(d, ensure_ascii=False, default=str), flush=True)

    nombres = [d["Nombre"] for d in res["definicion"]]
    if nombres:
        filtro = " or ".join(f"{n} ne null" for n in nombres if "NOVEDAD" in n.upper()) or f"{nombres[0]} ne null"
        r = sap.session.get(base + "DeliveryNotes", params={
            "$filter": filtro, "$select": ",".join(["DocNum", "U_Transportador", "U_StatusEntrega"] + nombres),
            "$orderby": "DocEntry desc", "$top": 40})
        res["ejemplos"] = r.json().get("value", []) if r.status_code == 200 else {"error": r.status_code, "texto": r.text[:500]}
        print("\nEjemplos de entregas con estos campos llenos:")
        print(json.dumps(res["ejemplos"], ensure_ascii=False, default=str)[:3000], flush=True)
finally:
    sap.logout()
(config.BASE_DIR / "campos_entrega.json").write_text(json.dumps(res, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
print("\nListo: campos_entrega.json")
