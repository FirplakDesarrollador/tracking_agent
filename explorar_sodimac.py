"""SOLO LECTURA. Exploracion para agregar SODIMAC (HUB de proveedores) al agente (2026-11-30).

Lee de SAP, sin escribir nada:
  1. La definicion de los campos de usuario de la Entrega que tienen que ver con la recepcion
     (U_ReceiptDocumentRef y similares) y la del campo U_Transportador (como se escriben
     Envia y DIC).
  2. Las entregas ABIERTAS de SODIMAC: cuantas hay por transportador y con que datos (OC,
     guia, estado, referencia de recepcion).
  3. Dos entregas completas de SODIMAC (todos sus campos) para ver donde queda el numero de
     la Orden de Compra (NumAtCard u otro campo).
  4. Ejemplos de entregas ya cerradas con U_ReceiptDocumentRef lleno (formato del Aviso de Recibo).
Salida: explorar_sodimac.json (lo revisa Claude).
"""
import collections
import json

import config
from sap_client import SAPClient

BUSCADOS = ("RECEIPT", "RECEP", "RECIBO", "TRANSPORTADOR", "OC", "ORDEN", "SESION")

sap = SAPClient(config.SAP_BASE_URL, config.SAP_COMPANY_DB, config.SAP_USERNAME, config.SAP_PASSWORD, config.SAP_VERIFY_SSL)
base = f"{sap.base_url}/b1s/v1/"
res = {}


def todas(url, params):
    filas = []
    while url:
        r = sap.session.get(url, params=params)
        if r.status_code != 200:
            return filas, f"{r.status_code}: {r.text[:500]}"
        j = r.json()
        filas += j.get("value", [])
        sig = j.get("odata.nextLink") or j.get("@odata.nextLink")
        url, params = (base + sig if sig and not sig.startswith("http") else sig), None
    return filas, None


sap.login()
try:
    # 1. Campos de usuario de la Entrega
    campos, err = todas(base + "UserFieldsMD", {"$filter": "TableName eq 'ODLN'"})
    res["campos_usuario"] = [{
        "Nombre": "U_" + c.get("Name", ""), "Descripcion": c.get("Description"), "Tipo": c.get("Type"),
        "Tamano": c.get("Size") or c.get("EditSize"),
        "ValoresValidos": [(v.get("Value"), v.get("Description")) for v in c.get("ValidValuesMD") or []],
        "TablaVinculada": c.get("LinkedTable") or c.get("LinkedUDO")}
        for c in campos if any(b in (str(c.get("Name", "")) + str(c.get("Description", ""))).upper() for b in BUSCADOS)]
    if err:
        res["error_campos"] = err
    print("Campos de usuario relacionados:")
    for c in res["campos_usuario"]:
        print(" ", json.dumps(c, ensure_ascii=False, default=str)[:400], flush=True)

    # 2. Entregas abiertas de SODIMAC
    sel = ("DocEntry,DocNum,DocDate,CardCode,CardName,NumAtCard,U_Transportador,U_NoGuia,U_FechaDespacho,"
           "U_StatusEntrega,U_FechaRealEntregaEnt,U_NovedadEntrega,U_ReceiptDocumentRef,U_TipoPedidos")
    filtro = "DocumentStatus eq 'bost_Open' and (contains(CardName,'SODIMAC') or contains(CardName,'Sodimac'))"
    abiertas, err = todas(base + "DeliveryNotes", {"$filter": filtro, "$select": sel})
    if err:   # si algun campo no existe, se intenta sin los campos de usuario dudosos
        res["error_abiertas"] = err
        abiertas, err2 = todas(base + "DeliveryNotes", {"$filter": filtro, "$select": sel.replace(",U_ReceiptDocumentRef", "")})
        if err2:
            res["error_abiertas_2"] = err2
    res["abiertas_total"] = len(abiertas)
    res["abiertas_por_transportador"] = collections.Counter(str(e.get("U_Transportador")) for e in abiertas).most_common()
    res["abiertas_por_cliente"] = collections.Counter(f"{e.get('CardCode')} {e.get('CardName')}" for e in abiertas).most_common()
    res["abiertas_con_ReceiptDocumentRef"] = sum(1 for e in abiertas if e.get("U_ReceiptDocumentRef"))
    res["abiertas_muestra"] = abiertas[:60]
    print(f"\nEntregas abiertas de SODIMAC: {len(abiertas)}")
    for t, n in res["abiertas_por_transportador"]:
        print(f"  {t}: {n}")

    # 3. Dos entregas completas (todos los campos de cabecera; sin lineas)
    res["entregas_completas"] = []
    for e in abiertas[:2]:
        r = sap.session.get(f"{base}DeliveryNotes({e['DocEntry']})")
        if r.status_code == 200:
            d = r.json()
            lineas = d.pop("DocumentLines", []) or []
            d = {k: v for k, v in d.items() if v not in (None, "", [], 0, 0.0) and not isinstance(v, (list, dict))}
            d["_primera_linea"] = {k: v for k, v in (lineas[0] if lineas else {}).items()
                                   if v not in (None, "", [], 0, 0.0) and not isinstance(v, (list, dict))}
            res["entregas_completas"].append(d)

    # 4. Entregas ya cerradas con Aviso de Recibo lleno
    ej, err = todas(base + "DeliveryNotes", {
        "$filter": "U_ReceiptDocumentRef ne null and U_ReceiptDocumentRef ne ''",
        "$select": "DocNum,DocDate,CardName,NumAtCard,U_Transportador,U_NoGuia,U_ReceiptDocumentRef,DocumentStatus",
        "$orderby": "DocEntry desc", "$top": 30})
    res["ejemplos_con_ReceiptDocumentRef"] = ej[:30]
    if err:
        res["error_ejemplos"] = err
    print(f"\nEjemplos con U_ReceiptDocumentRef lleno: {len(ej)}")
    for x in ej[:10]:
        print(" ", json.dumps(x, ensure_ascii=False, default=str), flush=True)
finally:
    sap.logout()

(config.BASE_DIR / "explorar_sodimac.json").write_text(json.dumps(res, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
print("\nListo: explorar_sodimac.json")
