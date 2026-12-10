"""Aplica en SAP lo revisado en el HUB de SODIMAC (revision_sodimac.csv, de revisar_sodimac.py).
Logistica, 2026-11-30.

Por cada entrega abierta de SODIMAC (solo lo que falta; nunca pisa lo puesto a mano):
  - Envia y DIC: U_StatusEntrega = estado del HUB si es distinto; U_FechaRealEntregaEnt (7/8, si
    esta vacio); novedad Abierta con 8/9 (9 Rechazada -> Total), con las mismas reglas de OLA/Blu.
    Proteccion: una entrega que en SAP ya esta en 7, 8 o 9 no se devuelve a 1, 2, 3 o 5.
  - Todas las de SODIMAC: U_ReceiptDocumentRef = Aviso de Recibo (ultima sesion), solo si esta vacio.
Muestra el plan y solo escribe si se confirma con SI. Registro: logs/aplicar_sodimac_<fecha>.csv

Uso normal: aplicar_paqueteras.bat (OLA, Blu y SODIMAC con una sola confirmacion).
Solo SODIMAC: aplicar_sodimac.bat  |  prueba: python aplicar_sodimac.py 95503
"""
import csv
import sys
from datetime import datetime

import config
import novedad_entrega
from sap_client import SAPClient
from status_mapping import SAP_STATUS_CODES

REVISION = config.BASE_DIR / "revision_sodimac.csv"
FINALES, NO_FINALES = ("7", "8", "9"), ("1", "2", "3", "5")


def planear(sap, solo=frozenset()) -> dict:
    """Arma el plan de escritura (no escribe nada)."""
    res = {"plan": [], "avisos": [], "omitidas": [], "revision": 0}
    if not REVISION.exists():
        res["omitidas"].append("no hay revision_sodimac.csv: primero la revision")
        return res
    with open(REVISION, newline="", encoding="utf-8-sig") as fh:
        revision = {r["DocNum"]: r for r in csv.DictReader(fh, delimiter=";")}
    if solo:
        revision = {k: v for k, v in revision.items() if k in solo}
    res["revision"] = len(revision)
    abiertas = {str(e["DocNum"]): e for e in sap.get_open_sodimac()}
    for docnum, r in sorted(revision.items()):
        e = abiertas.get(docnum)
        if not e:
            res["omitidas"].append(f"{docnum}: ya no esta abierta en SAP")
            continue
        campos, texto = {}, []
        if r.get("Aplica_estado") == "SI" and r.get("Codigo_SAP"):
            codigo, actual = r["Codigo_SAP"], str(e.get("U_StatusEntrega") or "")
            if actual in FINALES and codigo in NO_FINALES:
                res["avisos"].append(f"{docnum}: SAP en {actual} y el HUB dice {codigo} ({r.get('Motivo_estado')}): no se cambia")
                codigo = actual
            elif codigo != actual:
                campos["U_StatusEntrega"] = codigo
                texto.append(f"Estado {actual or 'vacio'} -> {codigo} {SAP_STATUS_CODES.get(codigo, '')}")
            # sin volumen del POD: 9 Rechazada abre la novedad como Total y 8 como Parcial
            fecha = r.get("FechaRealEntrega") or None
            if fecha and fecha > datetime.now().strftime("%Y-%m-%d"):   # nunca una fecha real futura
                res["avisos"].append(f"{docnum}: fecha real {fecha} es futura: no se escribe")
                fecha = None
            extra, _ = novedad_entrega.campos_entrega(e, codigo, fecha, {})
            campos.update(extra)
            if extra:
                texto.append(novedad_entrega.describir(extra))
        aviso = (r.get("Aviso_Recibo") or "").strip()
        if aviso and not str(e.get("U_ReceiptDocumentRef") or "").strip():
            campos["U_ReceiptDocumentRef"] = aviso
            texto.append(f"Referencia Recepcion {aviso}")
        if campos:
            res["plan"].append((e, campos, texto))
    return res


def mostrar(p: dict) -> None:
    for e, campos, texto in p["plan"]:
        print(f"  {e['DocNum']} ({e.get('U_Transportador')}, OC {e.get('NumAtCard')}): " + " | ".join(texto))
    for a in p["avisos"]:
        print("  AVISO " + a)
    for o in p["omitidas"]:
        print("  OMITIDA " + o)
    cuenta = lambda k: sum(1 for x in p["plan"] if k in x[1])
    print(f"\nResumen SODIMAC: {len(p['plan'])} entregas con cambios | estado: {cuenta('U_StatusEntrega')} | "
          f"fecha real: {cuenta('U_FechaRealEntregaEnt')} | novedades abiertas: {cuenta('U_NovedadEntrega')} | "
          f"Referencia Recepcion: {cuenta('U_ReceiptDocumentRef')}", flush=True)


def ejecutar(sap, p: dict) -> int:
    """Escribe el plan en SAP y deja el registro. Devuelve el numero de errores."""
    errores, registro = 0, []
    for e, campos, texto in p["plan"]:
        fila = {"DocNum": e["DocNum"], "Cliente": e.get("CardName"), "OC": e.get("NumAtCard"),
                "Transportador": e.get("U_Transportador"), "Cambios": " | ".join(texto)}
        try:
            sap.update_fields(e["DocEntry"], campos)
            fila["Resultado"] = "OK"
            print(f"  {e['DocNum']}: OK {campos}", flush=True)
        except Exception as exc:  # noqa: BLE001 - una entrega no detiene las demas
            errores += 1
            fila["Resultado"] = f"ERROR {exc}"
            print(f"  {e['DocNum']}: ERROR {exc}", flush=True)
        registro.append(fila)
    if registro:
        log = config.LOG_FOLDER / f"aplicar_sodimac_{datetime.now():%Y%m%d_%H%M}.csv"
        with open(log, "w", newline="", encoding="utf-8-sig") as fh:
            w = csv.DictWriter(fh, fieldnames=["DocNum", "Cliente", "OC", "Transportador", "Cambios", "Resultado"], delimiter=";")
            w.writeheader()
            w.writerows(registro)
        print(f"Registro de cambios SODIMAC: {log} | errores: {errores}", flush=True)
    return errores


def main():
    solo = {x.strip() for x in sys.argv[1:]}
    sap = SAPClient(config.SAP_BASE_URL, config.SAP_COMPANY_DB, config.SAP_USERNAME, config.SAP_PASSWORD, config.SAP_VERIFY_SSL)
    sap.login()
    try:
        p = planear(sap, solo)
        print(f"Entregas en la revision: {p['revision']}\n", flush=True)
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
