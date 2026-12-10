"""SOLO LECTURA. Lee de SAP la definicion de los campos de usuario U_POD y U_FechaRetPOD
de la Entrega (ODLN) -tipo, tamano y valores validos- y sus valores actuales en algunas
entregas, para saber exactamente que escribir. Salida: campos_pod.json
"""
import json
import config
from sap_client import SAPClient

sap = SAPClient(config.SAP_BASE_URL, config.SAP_COMPANY_DB, config.SAP_USERNAME, config.SAP_PASSWORD, config.SAP_VERIFY_SSL)
base = f"{sap.base_url}/b1s/v1/"
sap.login()
res = {}
try:
    r = sap.session.get(base + "UserFieldsMD", params={"$filter": "TableName eq 'ODLN' and (Name eq 'POD' or Name eq 'FechaRetPOD')"})
    res["definicion"] = r.json().get("value", r.text[:500]) if r.status_code == 200 else {"error": r.status_code, "texto": r.text[:500]}
    print("Definicion:", json.dumps(res["definicion"], ensure_ascii=False, indent=1, default=str)[:3000], flush=True)
    r = sap.session.get(base + "DeliveryNotes", params={
        "$filter": "U_POD ne null", "$select": "DocNum,U_Transportador,U_StatusEntrega,U_POD,U_FechaRetPOD",
        "$orderby": "DocEntry desc", "$top": 30})
    res["ejemplos_con_valor"] = r.json().get("value", []) if r.status_code == 200 else {"error": r.status_code, "texto": r.text[:500]}
    print("Ejemplos:", json.dumps(res["ejemplos_con_valor"], ensure_ascii=False, default=str)[:1500], flush=True)
finally:
    sap.logout()
(config.BASE_DIR / "campos_pod.json").write_text(json.dumps(res, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
print("Listo: campos_pod.json")
