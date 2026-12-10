"""Aplica en SAP lo revisado de las entregas abiertas de OLA y Blu (Logistica, 2026-11-17).

Entradas (en la carpeta del proyecto):
  - revision_pods.csv  (revisar_pods.py): estado de la paquetera (Codigo_SAP), fecha de
    entrega en la paquetera, POD de la remision y su fecha de escaneo.
  - decisiones_pod.csv (revision visual de Claude): U_POD 2/3, VolNovedad 1 Parcial / 2 Total
    y la fecha leida en la guia firmada cuando la paquetera no la informa.
Por cada entrega abierta escribe (solo lo que falta, nunca pisa lo puesto a mano):
  - U_StatusEntrega = ultimo estado de la paquetera (o 8/9 si el POD muestra una novedad que
    la paquetera no reporta), si es distinto al de SAP,
  - U_FechaRealEntregaEnt (estado 7 u 8) y novedad Abierta + Parcial/Total (estado 8 o 9),
  - Anexos: SOLO la remision de esa entrega; U_FechaRetPOD si esta vacio;
  - U_POD = 2 o 3 solo si esta vacio, en 1 o en 4 (un 2 a mano que la revision ve No
    Conforme va a conformes_a_revisar.csv).
Muestra el plan y solo escribe si se confirma con SI.

Uso normal: aplicar_paqueteras.bat (OLA, Blu y SODIMAC con una sola confirmacion).
Solo OLA y Blu: aplicar_pods.bat  |  prueba: python aplicar_pods.py 93652
"""
import csv
import sys
from datetime import datetime

import avisos_pod
import config
import novedad_entrega
from sap_client import SAPClient
from status_mapping import SAP_STATUS_CODES

REVISION = config.BASE_DIR / "revision_pods.csv"
CARPETA = config.BASE_DIR / "revision_pods"


def leer(ruta):
    with open(ruta, newline="", encoding="utf-8-sig") as fh:
        return list(csv.DictReader(fh, delimiter=";"))


def planear(sap, solo=frozenset()) -> dict:
    """Arma el plan de escritura (no escribe nada)."""
    res = {"plan": [], "avisos": [], "omitidas": [], "abiertas": {}, "solo": bool(solo)}
    if not REVISION.exists():
        res["omitidas"].append("no hay revision_pods.csv: primero la revision")
        return res
    revision = {r["DocNum"]: r for r in leer(REVISION)}
    decisiones = novedad_entrega.leer_revision_visual()
    if solo:
        revision = {k: v for k, v in revision.items() if k in solo}
    print(f"Entregas en la revision: {len(revision)} | con decision de POD: "
          f"{sum(1 for k in revision if (decisiones.get(k) or {}).get('U_POD_decision') in ('2', '3'))}\n", flush=True)
    abiertas = res["abiertas"] = {str(e["DocNum"]): e for e in sap.get_open_deliveries(config.TRANSPORTADORES)}
    for docnum, r in sorted(revision.items()):
        e = abiertas.get(docnum)
        if not e:
            res["omitidas"].append(f"{docnum}: ya no esta abierta en SAP")
            continue
        d = decisiones.get(docnum) or {}
        campos, texto = {}, []
        codigo = novedad_entrega.codigo_final((r.get("Codigo_SAP") or "").strip() or None, d) or ""
        if codigo != (r.get("Codigo_SAP") or "").strip():
            texto.append(f"novedad en el POD (paquetera: {r.get('Codigo_SAP')})")
        actual_st = str(e.get("U_StatusEntrega") or "")
        if codigo and codigo != actual_st:
            campos["U_StatusEntrega"] = codigo
            texto.append(f"Estado {actual_st or 'vacio'} -> {codigo} {SAP_STATUS_CODES.get(codigo, '')}")
        extra, notas = novedad_entrega.campos_entrega(e, codigo or None, (r.get("FechaEntrega_paquetera") or "").strip() or None, d)
        campos.update(extra)
        if extra:
            texto.append(novedad_entrega.describir(extra))

        pdf = CARPETA / f"POD_Remision_{docnum}.pdf"
        adjuntar = None
        if d.get("U_POD_decision") in ("2", "3") and r.get("POD") and pdf.exists():
            adjuntar = pdf
            texto.append(f"adjuntar {pdf.name} (si la entrega no tiene ya su remision)")
            if r.get("FechaRetPOD") and not e.get("U_FechaRetPOD"):
                campos["U_FechaRetPOD"] = r["FechaRetPOD"]
                texto.append(f"FechaRetPOD {r['FechaRetPOD']}")
            actual = str(e.get("U_POD") or "")
            if actual in ("", "1", "4"):
                campos["U_POD"] = d["U_POD_decision"]
                texto.append(f"U_POD {actual or 'vacio'} -> {d['U_POD_decision']}")
            elif actual == "2" and d["U_POD_decision"] == "3":
                res["avisos"].append(avisos_pod.aviso(e, "revision visual: " + d.get("Motivo", ""), pdf))
                texto.append("U_POD se queda en 2 (a mano): va a conformes_a_revisar.csv")
        if campos or adjuntar:
            res["plan"].append((e, campos, adjuntar, texto))
    return res


def mostrar(p: dict) -> None:
    plan = p["plan"]
    for e, campos, adjuntar, texto in plan:
        print(f"  {e['DocNum']}: " + " | ".join(texto))
    for o in p["omitidas"]:
        print("  OMITIDA " + o)
    cuenta = lambda f: sum(1 for x in plan if f(x[1]))
    print(f"\nResumen OLA y Blu: {len(plan)} entregas con cambios | "
          f"estado: {cuenta(lambda c: 'U_StatusEntrega' in c)} | "
          f"fecha real de entrega: {cuenta(lambda c: 'U_FechaRealEntregaEnt' in c)} | "
          f"novedades abiertas: {cuenta(lambda c: 'U_NovedadEntrega' in c)} | "
          f"remisiones a adjuntar: {sum(1 for x in plan if x[2])} | "
          f"U_POD 2: {cuenta(lambda c: c.get('U_POD') == '2')} | U_POD 3: {cuenta(lambda c: c.get('U_POD') == '3')} | "
          f"FechaRetPOD: {cuenta(lambda c: 'U_FechaRetPOD' in c)} | "
          f"en 2 a mano que no cumplen: {len(p['avisos'])}", flush=True)


def ejecutar(sap, p: dict) -> int:
    """Escribe el plan en SAP, deja el registro y actualiza conformes_a_revisar.csv. Devuelve los errores."""
    errores, registro = 0, []
    for e, campos, adjuntar, texto in p["plan"]:
        fila = {"DocNum": e["DocNum"], "Cliente": e.get("CardName"), "Cambios": " | ".join(texto)}
        try:
            anexo = sap.attach_pdf_to_delivery(e["DocEntry"], adjuntar.name, adjuntar.read_bytes()) if adjuntar else "-"
            if campos:
                sap.update_fields(e["DocEntry"], campos)
            fila["Resultado"] = f"OK (anexo {anexo})"
            print(f"  {e['DocNum']}: anexo {anexo} | {campos or 'sin cambios de campos'}", flush=True)
        except Exception as exc:  # noqa: BLE001 - una entrega no detiene las demas
            errores += 1
            fila["Resultado"] = f"ERROR {exc}"
            print(f"  {e['DocNum']}: ERROR {exc}", flush=True)
        registro.append(fila)
    if registro:
        log = config.LOG_FOLDER / f"aplicar_pods_{datetime.now():%Y%m%d_%H%M}.csv"
        with open(log, "w", newline="", encoding="utf-8-sig") as fh:
            w = csv.DictWriter(fh, fieldnames=["DocNum", "Cliente", "Cambios", "Resultado"], delimiter=";")
            w.writeheader()
            w.writerows(registro)
        print(f"Registro de cambios OLA y Blu: {log} | errores: {errores}", flush=True)
    if not p["solo"] and p["abiertas"]:
        avisos_pod.actualizar(p["avisos"], list(p["abiertas"].values()))
    return errores


def main():
    solo = {x.strip() for x in sys.argv[1:]}
    sap = SAPClient(config.SAP_BASE_URL, config.SAP_COMPANY_DB, config.SAP_USERNAME, config.SAP_PASSWORD, config.SAP_VERIFY_SSL)
    sap.login()
    try:
        p = planear(sap, solo)
        mostrar(p)
        if p["plan"] and input("\nEscriba SI para escribir en SAP (cualquier otra cosa cancela): ").strip().upper() == "SI":
            errores = ejecutar(sap, p)
            print(f"\nListo. Errores: {errores}.")
        else:
            print("Cancelado. No se escribio nada en SAP." if p["plan"] else "No hay nada que escribir.")
    finally:
        sap.logout()


if __name__ == "__main__":
    main()
