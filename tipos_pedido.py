"""SOLO LECTURA. Lee la tabla vinculada al campo U_TipoPedidos (Tipo de pedido) y guarda tipos_pedido.json."""
import json
import config
from sap_client import SAPClient

sap = SAPClient(config.SAP_BASE_URL, config.SAP_COMPANY_DB, config.SAP_USERNAME, config.SAP_PASSWORD, config.SAP_VERIFY_SSL)
base = f"{sap.base_url}/b1s/v1/"
sap.login()
res = {}
try:
    r = sap.session.get(base + "UserFieldsMD", params={"$filter": "TableName eq 'ODLN' and Name eq 'TipoPedidos'"}, timeout=60)
    campo = r.json().get("value", [{}])[0]
    res["campo"] = {k: campo.get(k) for k in ("Name", "Description", "LinkedTable", "LinkedUDO", "LinkedSystemObject", "ValidValuesMD")}
    tabla = campo.get("LinkedTable")
    print("Tabla vinculada:", tabla, flush=True)
    if tabla:
        r = sap.session.get(f"{base}U_{tabla}", headers={"Prefer": "odata.maxpagesize=500"}, timeout=60)
        res["valores"] = r.json() if r.status_code == 200 else {"error": r.status_code, "texto": r.text[:500]}
finally:
    sap.logout()
(config.BASE_DIR / "tipos_pedido.json").write_text(json.dumps(res, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
print("Listo: tipos_pedido.json", flush=True)
