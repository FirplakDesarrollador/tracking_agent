"""SOLO LECTURA. Calcula U_FechaRetPOD para las entregas abiertas de OLA y Blu Logistics,
sin escribir en SAP, y mide el cumplimiento del compromiso de 48 h (entrega -> POD).

Uso: revisar_fecha_ret_pod.bat                -> todas las entregas abiertas de OLA y Blu
     python revisar_fecha_ret_pod.py 93652 ... -> y ademas ESCRIBE U_FechaRetPOD solo en esos
                                                DocNum, previa confirmacion (escribir SI)
Salida: revision_fecha_ret_pod.csv
"""
import csv
import re
import sys
from collections import Counter
from datetime import datetime

import config
from fecha_ret_pod import calcular_fecha_ret_pod
from sap_client import SAPClient
from scrapers import get_scraper

ESCRIBIR_EN = {int(x) for x in sys.argv[1:]}


def fecha_entrega(texto):
    """'29-10-2026 17:10 p. m.' (EXXE) o '2026-10-05 09:01:57' (OLA) -> date."""
    t = (texto or "").strip()
    for patron, orden in ((r"(\d{2})-(\d{2})-(\d{4})", "dmy"), (r"(\d{4})-(\d{2})-(\d{2})", "ymd")):
        m = re.match(patron, t)
        if m:
            a, b, c = map(int, m.groups())
            return datetime(c, b, a).date() if orden == "dmy" else datetime(a, b, c).date()
    return None


sap = SAPClient(config.SAP_BASE_URL, config.SAP_COMPANY_DB, config.SAP_USERNAME, config.SAP_PASSWORD, config.SAP_VERIFY_SSL)
sap.login()
try:
    entregas = sap.get_open_deliveries(["OLA", "Blu Logistics"])
    conteo = Counter(e["U_NoGuia"] for e in entregas)
    print(f"Entregas abiertas OLA/Blu: {len(entregas)}\n", flush=True)
    cache, filas, a_escribir = {}, [], []
    for i, e in enumerate(entregas, 1):
        g = e["U_NoGuia"]
        if g not in cache:
            try:
                cache[g] = get_scraper(e["U_Transportador"]).track(g)
            except Exception as exc:  # noqa: BLE001
                cache[g] = exc
        r = cache[g]
        fila = {"DocNum": e["DocNum"], "Cliente": e["CardName"], "Transportador": e["U_Transportador"], "Guia": g,
                "U_FechaRetPOD_actual": str(e.get("U_FechaRetPOD") or "")[:10]}
        if isinstance(r, Exception) or not r.encontrada:
            fila["Nota"] = f"ERROR: {r}" if isinstance(r, Exception) else r.error
        else:
            entregada = r.codigo_sap in ("7", "8")
            fecha, nota = calcular_fecha_ret_pod(r.fechas_escaneo_pod, conteo[g] > 1) if r.pod_archivo else (None, "sin POD (remision) disponible")
            f_ent = fecha_entrega(r.fecha_estado) if entregada else None
            dias = (datetime.strptime(fecha, "%Y-%m-%d").date() - f_ent).days if (fecha and f_ent) else None
            fila.update({"Estado": r.estado_web, "Fecha_entrega": f_ent.isoformat() if f_ent else "",
                         "FechaRetPOD_calculada": fecha or "", "Dias_entrega_a_POD": "" if dias is None else dias,
                         "Cumple_48h": "" if dias is None else ("SI" if dias <= 2 else "NO"), "Nota": nota})
            if fecha and e["DocNum"] in ESCRIBIR_EN and not e.get("U_FechaRetPOD"):
                a_escribir.append((e, fecha))
        filas.append(fila)
        print(f"[{i}/{len(entregas)}] {fila['DocNum']} {g}: {fila.get('FechaRetPOD_calculada') or '-'} | {fila.get('Nota', '')}", flush=True)

    out = config.BASE_DIR / "revision_fecha_ret_pod.csv"
    campos = ["DocNum", "Cliente", "Transportador", "Guia", "Estado", "Fecha_entrega", "FechaRetPOD_calculada",
              "Dias_entrega_a_POD", "Cumple_48h", "U_FechaRetPOD_actual", "Nota"]
    with open(out, "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, fieldnames=campos, delimiter=";", extrasaction="ignore")
        w.writeheader(); w.writerows(filas)
    con = [f for f in filas if f.get("FechaRetPOD_calculada")]
    medidas = [f for f in con if f.get("Cumple_48h")]
    print(f"\nCon fecha de retorno calculada: {len(con)} de {len(filas)}")
    if medidas:
        print(f"Cumplen 48 h: {sum(f['Cumple_48h'] == 'SI' for f in medidas)} de {len(medidas)} entregadas con POD")
    print(f"CSV: {out}")

    if ESCRIBIR_EN:
        if not a_escribir:
            print("\nNinguna de las entregas indicadas tiene fecha calculada y el campo vacio: no se escribe nada.")
        else:
            print("\nSe escribira U_FechaRetPOD en: " + ", ".join(f"{e['DocNum']}={f}" for e, f in a_escribir))
            if input("Escriba SI para escribir en SAP (cualquier otra cosa cancela): ").strip().upper() == "SI":
                for e, f in a_escribir:
                    sap.update_fields(e["DocEntry"], {"U_FechaRetPOD": f})
                    v = sap.session.get(f"{sap.base_url}/b1s/v1/DeliveryNotes({e['DocEntry']})",
                                        params={"$select": "DocNum,U_FechaRetPOD"}).json()
                    print(f"ESCRITO {e['DocNum']}: U_FechaRetPOD ahora en SAP = {str(v.get('U_FechaRetPOD'))[:10]}")
            else:
                print("Cancelado. No se escribio nada en SAP.")
finally:
    sap.logout()
