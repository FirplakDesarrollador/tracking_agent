"""REVISION DE POD (solo lectura) para las entregas abiertas de OLA y Blu Logistics.

Para cada entrega: toma los escaneos de la paquetera, se queda SOLO con la remision de esa
entrega (OCR del numero impreso), calcula U_FechaRetPOD (fecha de escaneo de esa remision)
y la decision provisional de U_POD (3 No Conforme si un campo obligatorio del recibo esta vacio). Guarda cada POD en revision_pods/ y el detalle en
revision_pods.csv. NO escribe en SAP.

Con DocNums como argumento (prueba controlada), ademas, previa confirmacion SI y SOLO en esas
entregas: adjunta el POD en Anexos, llena U_FechaRetPOD si esta vacio y U_POD=3 si aplica.
Uso: revisar_pods.bat                 (solo lectura, todas)
     prueba_campos_pod.bat            (escribe solo en las entregas indicadas en el .bat)
"""
import csv
import sys

import config
from sap_client import SAPClient
from scrapers import get_scraper
from seleccion_pod import seleccionar_remision
import avisos_pod
import novedad_entrega

ESCRIBIR_EN = {int(x) for x in sys.argv[1:]}
SALIDA = config.BASE_DIR / "revision_pods"
SALIDA.mkdir(exist_ok=True)
# Revision visual ya hecha (decisiones_pod.csv): manda sobre la lectura automatica del recuadro
REVISION_VISUAL = novedad_entrega.leer_revision_visual()


sap = SAPClient(config.SAP_BASE_URL, config.SAP_COMPANY_DB, config.SAP_USERNAME, config.SAP_PASSWORD, config.SAP_VERIFY_SSL)
sap.login()
try:
    entregas = sap.get_open_deliveries(["OLA", "Blu Logistics"])
    if ESCRIBIR_EN:
        entregas = [e for e in entregas if e["DocNum"] in ESCRIBIR_EN]
    print(f"Entregas a revisar: {len(entregas)}\n", flush=True)
    cache, filas, plan, avisos = {}, [], [], []
    for i, e in enumerate(entregas, 1):
        g = e["U_NoGuia"]
        if g not in cache:
            try:
                cache[g] = get_scraper(e["U_Transportador"]).track(g)
            except Exception as exc:  # noqa: BLE001
                cache[g] = exc
        r = cache[g]
        fila = {"DocNum": e["DocNum"], "Cliente": e["CardName"], "Transportador": e["U_Transportador"], "Guia": g,
                "U_POD_actual": e.get("U_POD") or "", "U_FechaRetPOD_actual": str(e.get("U_FechaRetPOD") or "")[:10]}
        if isinstance(r, Exception) or not r.encontrada:
            fila["Nota"] = f"ERROR: {r}" if isinstance(r, Exception) else r.error
        else:
            fila["Estado"] = r.estado_web
            fila["Codigo_SAP"] = r.codigo_sap or ""
            fila["FechaEntrega_paquetera"] = r.fecha_entrega or ""
            entregada = r.codigo_sap in ("7", "8")
            if r.pod_archivo or r.pod_partes:
                u_pod_actual = str(e.get("U_POD") or "")
                # Se revisa tambien el 2 puesto a mano (pudo usarse un criterio mas flexible);
                # solo se omite el 3, que ya es No Conforme.
                analizar = u_pod_actual != "3"
                sel = seleccionar_remision(r, e["DocNum"], analizar=analizar)
                fila["Escaneos_leidos"] = ", ".join("guia/otro" if x is None else str(x) for x in sel["leidos"])
                fila["Nota"] = sel["nota"]
                if sel.get("guia_firmada"):
                    guia_arch = SALIDA / f"Guia_firmada_{e['DocNum']}.pdf"
                    guia_arch.write_bytes(sel["guia_firmada"])
                    fila["Guia_firmada"] = guia_arch.name
                if sel["pdf"]:
                    archivo = SALIDA / f"POD_Remision_{e['DocNum']}.pdf"
                    archivo.write_bytes(sel["pdf"])
                    fila["POD"] = archivo.name
                    fila["FechaRetPOD"] = sel["fecha_ret"] or ""
                    ev = sel["evaluacion"] or {}
                    fila["U_POD_provisional"] = "3 No Conforme" if ev.get("codigo_pod") == "3" else ""
                    rv = REVISION_VISUAL.get(str(e["DocNum"])) or {}
                    decision_rv = rv.get("U_POD_decision") if rv.get("U_POD_decision") in ("2", "3") else None
                    no_cumple = decision_rv == "3" if decision_rv else ev.get("codigo_pod") == "3"
                    if u_pod_actual == "2" and no_cumple:
                        motivo = ("revision visual: " + rv.get("Motivo", "")) if decision_rv else ev.get("motivo", "")
                        fila["Revisar_Conforme_manual"] = "SI: esta en 2 pero no cumple la regla"
                        avisos.append(avisos_pod.aviso(e, motivo, archivo))
                    fila["Motivo_U_POD"] = ev.get("motivo", "") if analizar else \
                        f"no se revisa: U_POD ya esta en {u_pod_actual} (puesto a mano)"
                    plan.append((e, sel, archivo))
            else:
                fila["Nota"] = "la paquetera no tiene escaneos" + (" (entregada)" if entregada else "")
        filas.append(fila)
        print(f"[{i}/{len(entregas)}] {fila['DocNum']} {g}: {fila.get('POD') or '-'} | ret {fila.get('FechaRetPOD') or '-'} | "
              f"{fila.get('U_POD_provisional') or 'U_POD sin decidir'} | {fila.get('Nota', '')}", flush=True)

    out = config.BASE_DIR / "revision_pods.csv"
    campos = ["DocNum", "Cliente", "Transportador", "Guia", "Estado", "Codigo_SAP", "FechaEntrega_paquetera",
              "Guia_firmada", "POD", "FechaRetPOD",
              "U_POD_provisional", "Motivo_U_POD", "U_POD_actual",
              "U_FechaRetPOD_actual", "Revisar_Conforme_manual", "Escaneos_leidos", "Nota"]
    with open(out, "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, fieldnames=campos, delimiter=";", extrasaction="ignore")
        w.writeheader(); w.writerows(filas)
    con_pod = [f for f in filas if f.get("POD")]
    print(f"\nCon POD de su remision: {len(con_pod)} de {len(filas)} | "
          f"U_POD 3 No Conforme provisional: {sum(1 for f in con_pod if f.get('U_POD_provisional'))} | "
          f"en 2 a mano que no cumplen la regla: {sum(1 for f in con_pod if f.get('Revisar_Conforme_manual'))}")
    print(f"CSV: {out}\nPDF: {SALIDA}")
    if not ESCRIBIR_EN:
        n = avisos_pod.actualizar(avisos, entregas)
        print(f"Conformes puestos a mano para revisar: {n} -> {avisos_pod.ARCHIVO}")

    if ESCRIBIR_EN and plan:
        print("\nPRUEBA CONTROLADA. Se escribira en SAP SOLO en: " + ", ".join(str(e["DocNum"]) for e, _, _ in plan))
        for e, sel, _ in plan:
            ev = sel["evaluacion"] or {}
            print(f"  {e['DocNum']}: adjuntar POD ({sel['paginas']} pag) | U_FechaRetPOD {sel['fecha_ret'] or '-'} "
                  f"(actual: {str(e.get('U_FechaRetPOD') or 'vacio')[:10]}) | U_POD "
                  f"{'3' if ev.get('codigo_pod') == '3' else 'sin cambio'} (actual: {e.get('U_POD') or 'vacio'})")
        if input("Escriba SI para escribir en SAP (cualquier otra cosa cancela): ").strip().upper() == "SI":
            for e, sel, archivo in plan:
                print(f"  {e['DocNum']}: anexo -> {sap.attach_pdf_to_delivery(e['DocEntry'], archivo.name, sel['pdf'])}")
                campos_sap = {}
                if sel["fecha_ret"] and not e.get("U_FechaRetPOD"):
                    campos_sap["U_FechaRetPOD"] = sel["fecha_ret"]
                if (sel["evaluacion"] or {}).get("codigo_pod") == "3" and str(e.get("U_POD") or "") in ("", "1", "4"):
                    campos_sap["U_POD"] = "3"
                if campos_sap:
                    sap.update_fields(e["DocEntry"], campos_sap)
                v = sap.session.get(f"{sap.base_url}/b1s/v1/DeliveryNotes({e['DocEntry']})",
                                    params={"$select": "DocNum,U_POD,U_FechaRetPOD,AttachmentEntry"}).json()
                print(f"  {e['DocNum']} ahora en SAP: U_POD={v.get('U_POD')} U_FechaRetPOD={str(v.get('U_FechaRetPOD'))[:10]} "
                      f"anexo={v.get('AttachmentEntry')}")
        else:
            print("Cancelado. No se escribio nada en SAP.")
finally:
    sap.logout()
