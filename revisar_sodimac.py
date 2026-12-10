"""SOLO LECTURA. Revision de las entregas abiertas de SODIMAC contra el HUB de proveedores
(Logistica, 2026-11-30). No escribe en SAP ni cambia nada en el HUB.

  1. Lee de SAP las entregas abiertas de SODIMAC con OC (NumAtCard).
  2. Abre el HUB en Edge (la primera vez inicia sesion una persona en la ventana que se abre).
  3. Gestion de Ordenes: estado de cada OC; para Envia y DIC, tambien el tracking de la
     transportadora -> estado propuesto para U_StatusEntrega y fecha real de entrega.
  4. Recibo Sodimac: para las entregas sin Referencia Recepcion cuya OC ya fue recibida ->
     ultima sesion de recibo (Aviso de Recibo) para U_ReceiptDocumentRef.
Salida: revision_sodimac.csv (se abre con Excel). Despues: aplicar_sodimac.bat.
"""
import csv
import sys
import traceback
from datetime import datetime

import config
import sodimac
from hub_sodimac import HubError, HubSodimac
from sap_client import SAPClient
from status_mapping import SAP_STATUS_CODES

SALIDA = config.BASE_DIR / "revision_sodimac.csv"
LOG = config.LOG_FOLDER / f"revisar_sodimac_{datetime.now():%Y%m%d_%H%M}.log"


class _Tee:
    """Lo que sale en la ventana tambien queda en logs/revisar_sodimac_<fecha>.log."""
    def __init__(self, *salidas):
        self.salidas = salidas

    def write(self, txt):
        for s in self.salidas:
            s.write(txt)
            s.flush()

    def flush(self):
        for s in self.salidas:
            s.flush()


_log = open(LOG, "w", encoding="utf-8")
sys.stdout, sys.stderr = _Tee(sys.stdout, _log), _Tee(sys.stderr, _log)
TRANSP = {t.lower() for t in config.SODIMAC_TRANSPORTADORAS}

sap = SAPClient(config.SAP_BASE_URL, config.SAP_COMPANY_DB, config.SAP_USERNAME, config.SAP_PASSWORD, config.SAP_VERIFY_SSL)
sap.login()
try:
    entregas = sap.get_open_sodimac()
finally:
    sap.logout()
solo = {x.strip() for x in sys.argv[1:]}
if solo:
    entregas = [e for e in entregas if str(e["DocNum"]) in solo]
con_oc = [e for e in entregas if sodimac.oc_de(e.get("NumAtCard"))]
print(f"Entregas abiertas de SODIMAC: {len(entregas)} | con OC: {len(con_oc)} | "
      f"de {', '.join(config.SODIMAC_TRANSPORTADORAS)}: "
      f"{sum(1 for e in con_oc if str(e.get('U_Transportador') or '').lower() in TRANSP)}\n", flush=True)

filas = []
try:
    with HubSodimac(config.HUB_PERFIL_DIR, config.HUB_HEADLESS, config.HUB_ESPERA_LOGIN_SEG, config.LOG_FOLDER) as hub:
      try:
        ocs = sorted({sodimac.oc_de(e["NumAtCard"]) for e in con_oc})
        ordenes = hub.ordenes(ocs)
        if ocs and not ordenes:
            raise HubError("El HUB no devolvio ninguna de las OC consultadas (ver la imagen en logs/). "
                           "No se genero revision_sodimac.csv para no dejar datos equivocados.")
        eventos, recibos, sin_tracking, seguidos = {}, {}, {}, 0
        for e in con_oc:     # tracking: solo Envia/DIC que no esten en estado final ni canceladas
            oc, o = sodimac.oc_de(e["NumAtCard"]), ordenes.get(sodimac.oc_de(e["NumAtCard"]))
            if (o and str(e.get("U_Transportador") or "").lower() in TRANSP
                    and str(o.get("ESTADO") or "").upper() not in ("ESTADO FINAL", "CANCELADO") and oc not in eventos):
                try:
                    eventos[oc] = hub.tracking(oc)
                    seguidos = 0
                    print(f"  tracking {oc}: {len(eventos[oc])} eventos", flush=True)
                except HubError as exc:   # una OC que no abre no detiene la revision
                    eventos[oc], sin_tracking[oc] = [], str(exc)
                    seguidos += 1
                    print(f"  tracking {oc}: NO SE PUDO LEER ({exc})", flush=True)
                    if seguidos >= 5:
                        raise HubError("5 OC seguidas sin poder leer el tracking: el HUB no esta respondiendo bien")
        for e in con_oc:     # aviso de recibo: solo si falta y la OC ya fue recibida
            oc, o = sodimac.oc_de(e["NumAtCard"]), ordenes.get(sodimac.oc_de(e["NumAtCard"]))
            recibida = o and (str(o.get("ESTADO") or "").upper() == "ESTADO FINAL"
                              or "RECEIVED" in str(o.get("PMG_STAT_NAME") or "").upper())
            if recibida and not str(e.get("U_ReceiptDocumentRef") or "").strip() and oc not in recibos:
                try:
                    recibos[oc] = hub.recibos(oc)
                except HubError as exc:
                    recibos[oc] = exc
                print(f"  recibo {oc}: {recibos[oc] if isinstance(recibos[oc], Exception) else len(recibos[oc])}", flush=True)
      except Exception as exc:  # noqa: BLE001 - cualquier falla del navegador: pantalla al log y error claro
        traceback.print_exc()
        ruta = hub._captura("hub_error")
        if ruta:
            print(f"Pantalla del HUB guardada en {ruta}")
        raise exc if isinstance(exc, HubError) else HubError(f"{type(exc).__name__}: {exc}") from exc
except Exception as exc:  # noqa: BLE001
    if not isinstance(exc, HubError):
        traceback.print_exc()
    print(f"\nERROR HUB: {exc}")
    if SALIDA.exists():   # que aplicar no use una revision vieja
        SALIDA.unlink()
        print(f"Se borro el {SALIDA.name} anterior para no aplicar datos viejos.")
    print(f"Registro: {LOG}")
    sys.exit(1)

for e in sorted(entregas, key=lambda x: x["DocNum"]):
    oc = sodimac.oc_de(e.get("NumAtCard"))
    o = ordenes.get(oc) if oc else None
    transp = str(e.get("U_Transportador") or "")
    aplica_estado = transp.lower() in TRANSP
    fila = {"DocNum": e["DocNum"], "Cliente": e.get("CardName"), "OC": oc or "", "Transportador": transp,
            "Guia_SAP": e.get("U_NoGuia") or "", "Estado_SAP": str(e.get("U_StatusEntrega") or ""),
            "Referencia_SAP": str(e.get("U_ReceiptDocumentRef") or "").replace("\r", " / "),
            "Aplica_estado": "SI" if aplica_estado else "NO"}
    notas = []
    if not oc:
        notas.append("sin OC en NumAtCard: no se busca en el HUB")
    elif not o:
        notas.append("la OC no aparece en el HUB")
    else:
        fila.update({"Estado_HUB": o.get("ESTADO"), "Estado_NP": o.get("ESTADO_SAPS"),
                     "Transportadora_HUB": o.get("TRANSPORTADORA"), "Guia_HUB": o.get("GUIA") or "",
                     "FechaRealEntrega_HUB": sodimac._fecha(o.get("FECHA_REAL_ENTREGA")) or ""})
        if not sodimac.transportadora_coherente(transp, o.get("TRANSPORTADORA")):
            t_hub = sodimac.TRANSPORTADORA_HUB_A_SAP.get(str(o.get("TRANSPORTADORA") or "").strip().upper(),
                                                         "otra que no es Envia ni DIC")
            notas.append(f"transportadora distinta: SAP {transp}, HUB {o.get('TRANSPORTADORA')} (= {t_hub})")
        g_hub, g_sap = str(fila["Guia_HUB"]).strip(), str(fila["Guia_SAP"]).strip()
        if aplica_estado and g_hub.isdigit() and g_sap and g_hub != g_sap:
            notas.append(f"guia distinta en el HUB ({fila['Guia_HUB']})")
        if aplica_estado:
            ev = eventos.get(oc, [])
            if oc in sin_tracking:
                notas.append("no se pudo leer el tracking en el HUB: el estado no se cambia (revisar a mano)")
            ult = sodimac.ultimo_evento(ev)
            if ult:
                fila["Ultimo_evento"] = f"{int(ult.get('ID_ESTADO_OC') or 0)} - {ult.get('DESCRIPCION_ESTADO_OC')}"
                fila["Fecha_evento"] = sodimac._fecha(ult.get("FECHA_EVENTO")) or ""
            codigo, fecha, texto = sodimac.estado_entrega(o, ev)
            fila["Codigo_SAP"] = codigo or ""
            fila["Estado_propuesto"] = f"{codigo} {SAP_STATUS_CODES.get(codigo, '')}".strip() if codigo else ""
            fila["FechaRealEntrega"] = fecha or ""
            fila["Motivo_estado"] = texto
            if codigo is None:
                notas.append(texto)
        r = recibos.get(oc)
        if isinstance(r, Exception):
            notas.append(f"Recibo Sodimac: {r}")
        elif r is not None:
            aviso, detalle = sodimac.aviso_recibo(r)
            fila["Aviso_Recibo"] = aviso or ""
            fila["Detalle_recibo"] = detalle
            if not aviso:
                notas.append("OC en estado final, pero Recibo Sodimac aun no tiene sesion de recibo")
        # una fecha real futura (p. ej. la entrega programada al cliente final) no se escribe:
        # se usa la fecha del recibo de SODIMAC si existe
        if fila.get("FechaRealEntrega") and fila["FechaRealEntrega"] > datetime.now().strftime("%Y-%m-%d"):
            f_rec = max((sodimac._fecha(x.get("fechaRecibo")) or "" for x in r), default="") if isinstance(r, list) else ""
            notas.append(f"fecha real del HUB {fila['FechaRealEntrega']} es futura: "
                         + (f"se usa la fecha de recibo {f_rec}" if f_rec else "no se escribe"))
            fila["FechaRealEntrega"] = f_rec
    fila["Nota"] = "; ".join(notas)
    filas.append(fila)

campos = ["DocNum", "Cliente", "OC", "Transportador", "Aplica_estado", "Estado_SAP", "Estado_HUB", "Estado_NP",
          "Transportadora_HUB", "Guia_SAP", "Guia_HUB", "Ultimo_evento", "Fecha_evento", "Codigo_SAP",
          "Estado_propuesto", "FechaRealEntrega", "Motivo_estado", "FechaRealEntrega_HUB", "Referencia_SAP",
          "Aviso_Recibo", "Detalle_recibo", "Nota"]
with open(SALIDA, "w", newline="", encoding="utf-8-sig") as fh:
    w = csv.DictWriter(fh, fieldnames=campos, delimiter=";", extrasaction="ignore")
    w.writeheader()
    w.writerows(filas)

est = [f for f in filas if f.get("Codigo_SAP") and f["Codigo_SAP"] != f["Estado_SAP"]]
print(f"\nListo: {SALIDA.name} ({len(filas)} entregas)")
print(f"  Envia/DIC con estado distinto al de SAP: {len(est)}")
print(f"  Avisos de recibo encontrados para escribir: {sum(1 for f in filas if f.get('Aviso_Recibo') and not f['Referencia_SAP'])}")
print(f"  Con nota para revisar: {sum(1 for f in filas if f['Nota'])}")
print(f"Registro: {LOG}")
