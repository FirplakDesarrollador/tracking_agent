"""SOLO LECTURA. Foto de como quedaron en SAP las entregas de la ultima revision
(revision_pods.csv): estado, fecha real de entrega, novedad, U_POD, U_FechaRetPOD y si la
remision esta en Anexos, con el Tipo de OV (U_TipoPedidos). Salida: resumen_sap.csv (se abre con Excel).
"""
import csv

import config
from sap_client import SAPClient, SAPClientError, es_remision_de
from status_mapping import SAP_STATUS_CODES

with open(config.BASE_DIR / "revision_pods.csv", newline="", encoding="utf-8-sig") as fh:
    revision = {r["DocNum"]: r for r in csv.DictReader(fh, delimiter=";")}

sap = SAPClient(config.SAP_BASE_URL, config.SAP_COMPANY_DB, config.SAP_USERNAME, config.SAP_PASSWORD, config.SAP_VERIFY_SSL)
sap.login()
filas = []
try:
    abiertas = {str(e["DocNum"]): e for e in sap.get_open_deliveries(config.TRANSPORTADORES)}
    # Tipo de OV: U_TipoPedidos guarda el codigo de la tabla de usuario FIR_TIPOPEDIDOS
    r = sap.session.get(f"{sap.base_url}/b1s/v1/U_FIR_TIPOPEDIDOS", headers={"Prefer": "odata.maxpagesize=500"})
    tipos = {str(t.get("Code")): t.get("Name") for t in (r.json().get("value", []) if r.status_code == 200 else [])}
    for i, (docnum, r) in enumerate(sorted(revision.items()), 1):
        e = abiertas.get(docnum)
        if not e:
            filas.append({"DocNum": docnum, "Cliente": r.get("Cliente"), "Nota": "ya no esta abierta en SAP"})
            continue
        try:
            _, nombres = sap.get_delivery_attachments(e["DocEntry"])
        except SAPClientError:
            nombres = []
        st = str(e.get("U_StatusEntrega") or "")
        filas.append({
            "DocNum": docnum, "Cliente": e.get("CardName"),
            "Tipo_OV": tipos.get(str(e.get("U_TipoPedidos") or ""), str(e.get("U_TipoPedidos") or "")),
            "Transportador": e.get("U_Transportador"),
            "Estado_paquetera": r.get("Estado"), "Codigo_paquetera": r.get("Codigo_SAP"),
            "U_StatusEntrega": f"{st} {SAP_STATUS_CODES.get(st, '')}".strip(),
            "Coincide_estado": "SI" if st == (r.get("Codigo_SAP") or "") else "NO",
            "U_FechaRealEntregaEnt": str(e.get("U_FechaRealEntregaEnt") or "")[:10],
            "U_NovedadEntrega": e.get("U_NovedadEntrega") or "", "U_VolNovedad": {"1": "Parcial", "2": "Total"}.get(str(e.get("U_VolNovedad") or ""), ""),
            "U_POD": e.get("U_POD") or "", "U_FechaRetPOD": str(e.get("U_FechaRetPOD") or "")[:10],
            "Remision_en_Anexos": "SI" if any(es_remision_de(n, docnum) for n in nombres) else "NO",
            "Nota": r.get("Nota") or ""})
        if i % 20 == 0:
            print(f"  {i}/{len(revision)}", flush=True)
finally:
    sap.logout()

campos = ["DocNum", "Cliente", "Tipo_OV", "Transportador", "Estado_paquetera", "Codigo_paquetera", "U_StatusEntrega",
          "Coincide_estado", "U_FechaRealEntregaEnt", "U_NovedadEntrega", "U_VolNovedad", "U_POD",
          "U_FechaRetPOD", "Remision_en_Anexos", "Nota"]
with open(config.BASE_DIR / "resumen_sap.csv", "w", newline="", encoding="utf-8-sig") as fh:
    w = csv.DictWriter(fh, fieldnames=campos, delimiter=";", extrasaction="ignore")
    w.writeheader()
    w.writerows(filas)
print(f"\nListo: resumen_sap.csv ({len(filas)} entregas)")
