"""Reglas para las entregas de SODIMAC leidas del HUB de proveedores (Edgar Aguilar, 2026-11-30).

1. Envia y DIC (transportadoras aliadas de SODIMAC; DIC en SAP = "LYT SMART" en el HUB):
   el estado de la entrega sale del HUB.
     - OC CANCELADO con estado de la nota de pedido DEVUELTO o DEVOLUCION EN TRANSITO -> 9 Rechazada
       (novedad Abierta, Total).
     - OC CANCELADO por otra razon -> no se cambia; queda para revision manual.
     - OC ESTADO FINAL -> 7 Entregada (8 si la nota de pedido dice entrega PARCIAL); fecha real =
       FECHA_REAL_ENTREGA del HUB (o la del evento 7 ENTREGADA del tracking).
     - En otro caso, el ultimo evento del tracking de la transportadora:
         2 PRODUCIDA -> 1 En Embarque
         4 DESPACHADA, 5 EN BODEGA DESTINO, 6 EN REPARTO, 10 RECOGIDA, 17 EN ESPERA DE RX,
           20 EN ESPERA DE RUTA DOMESTICA -> 2 En Transito
         7 ENTREGADA, 13 ENTREGADA DIGITALIZADA -> 7 Entregada
         8 NOVEDAD, 12 DEVOLUCION -> 3 En Novedad (la devolucion se vuelve 9 cuando la OC queda
           CANCELADO / DEVUELTO)
         21 EN ESPERA DE CITA -> 5 Cita Programada
       Un codigo nuevo queda "sin mapear" para aprobacion.
2. Toda entrega de SODIMAC con OC (NumAtCard), sea cual sea la transportadora: el Aviso de
   Recibo (sesion de recibo de Recibo Sodimac) va en U_ReceiptDocumentRef. Si la OC tiene
   varias sesiones se escribe solo la ULTIMA (decision de Edgar). Solo si el campo esta vacio.
"""
import re
from datetime import datetime
from typing import Optional, Tuple

# Codigo de tracking del HUB -> U_StatusEntrega [APROBADO 2026-11-30; 10, 17 y 20 aprobados el mismo dia
# despues de la primera corrida real]
CODIGOS_TRACKING = {2: "1", 4: "2", 5: "2", 6: "2", 10: "2", 17: "2", 19: "2", 20: "2",   # 19 EN REEXPEDICION: aprobado 2026-12-09
                    7: "7", 13: "7", 30: "7", 8: "3", 12: "3", 21: "5"}   # 30 ENTREGADO (DIC): aprobado 2026-12-07
# Nombre de la transportadora en el HUB -> como se escribe en SAP (U_Transportador).
# DIC en SAP es la misma "LYT SMART" del HUB (confirmado por Edgar, 2026-11-30).
TRANSPORTADORA_HUB_A_SAP = {"ENVIA": "Envia", "LYT SMART": "DIC"}
# "LOGISTICA PROPIA" en el HUB = Firplak despacha con cualquier otra transportadora (ni Envia ni DIC).
LOGISTICA_PROPIA = "LOGISTICA PROPIA"


def transportadora_coherente(transp_sap: str, transp_hub: str) -> bool:
    """True si la transportadora de SAP coincide con la del HUB (o si falta alguna de las dos)."""
    sap_, hub = (transp_sap or "").strip().lower(), (transp_hub or "").strip().upper()
    if not sap_ or not hub:
        return True
    aliadas = {v.lower() for v in TRANSPORTADORA_HUB_A_SAP.values()}
    if hub == LOGISTICA_PROPIA:
        return sap_ not in aliadas
    esperado = TRANSPORTADORA_HUB_A_SAP.get(hub)
    return esperado is None or esperado.lower() == sap_
NP_DEVOLUCION = ("DEVUELTO", "DEVOLUCION EN TRANSITO")
CODIGOS_ENTREGA = (7, 13, 30)


def oc_de(num_at_card) -> Optional[str]:
    """Numero de OC (solo digitos) a partir de NumAtCard."""
    m = re.search(r"\d{6,}", str(num_at_card or ""))
    return m.group(0) if m else None


def _fecha(texto) -> Optional[str]:
    """'28/11/2026' o '28/11/2026 16:44:48' o '2026-11-30T00:00:00' -> '2026-11-28'."""
    t = str(texto or "").strip()
    for fmt, n in (("%d/%m/%Y %H:%M:%S", 19), ("%d/%m/%Y", 10), ("%Y-%m-%dT%H:%M:%S", 19), ("%Y-%m-%d", 10)):
        try:
            return datetime.strptime(t[:n], fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return None


def _momento(ev) -> datetime:
    t = str(ev.get("FECHA_EVENTO") or ev.get("FECHA_CREACION") or "")
    try:
        return datetime.strptime(t[:19], "%d/%m/%Y %H:%M:%S")
    except ValueError:
        return datetime.min


def ultimo_evento(eventos) -> Optional[dict]:
    return max(eventos, key=_momento) if eventos else None


def estado_entrega(orden: dict, eventos: list) -> Tuple[Optional[str], Optional[str], str]:
    """(codigo U_StatusEntrega o None, fecha real AAAA-MM-DD o None, explicacion)."""
    est = str(orden.get("ESTADO") or "").strip().upper()
    np_ = str(orden.get("ESTADO_SAPS") or "").strip().upper()
    entregas = [e for e in eventos if int(e.get("ID_ESTADO_OC") or 0) in CODIGOS_ENTREGA]
    fecha_ev = _fecha(min(entregas, key=_momento).get("FECHA_EVENTO")) if entregas else None
    if est == "CANCELADO":
        if np_ in NP_DEVOLUCION:
            return "9", None, f"OC cancelada en el HUB, nota de pedido {np_}"
        return None, None, f"OC cancelada en el HUB ({np_ or 'sin estado de nota de pedido'}): revisar a mano"
    if est == "ESTADO FINAL":
        fecha = _fecha(orden.get("FECHA_REAL_ENTREGA")) or fecha_ev
        if "PARCIAL" in np_:
            return "8", fecha, f"estado final, {np_}"
        return "7", fecha, f"estado final, {np_ or 'sin estado de nota de pedido'}"
    ult = ultimo_evento(eventos)
    if not ult:
        return None, None, f"OC {est or '?'} sin tracking de la transportadora"
    cod_hub = int(ult.get("ID_ESTADO_OC") or 0)
    texto = f"{cod_hub} - {ult.get('DESCRIPCION_ESTADO_OC')} ({_fecha(ult.get('FECHA_EVENTO')) or '?'})"
    codigo = CODIGOS_TRACKING.get(cod_hub)
    if codigo is None:
        return None, None, f"codigo de tracking sin mapear: {texto}"
    return codigo, (fecha_ev or _fecha(orden.get("FECHA_REAL_ENTREGA"))) if codigo == "7" else None, texto


def aviso_recibo(filas: list) -> Tuple[Optional[str], str]:
    """(ultima sesion de recibo, detalle). Detalle: todas las sesiones y si el recibo fue parcial."""
    filas = [f for f in filas or [] if f.get("sesionRecibo")]
    if not filas:
        return None, ""
    ultima = max(filas, key=lambda f: (str(f.get("fechaRecibo") or ""), int(f.get("sesionRecibo") or 0)))
    sesiones = sorted({int(f["sesionRecibo"]) for f in filas})
    pedida = sum(float(f.get("cantidadPedida") or 0) for f in filas)
    recibida = sum(float(f.get("cantidadRecibida") or 0) for f in filas)
    detalle = f"sesiones {', '.join(map(str, sesiones))}; recibo {_fecha(ultima.get('fechaRecibo')) or '?'}"
    if recibida < pedida:
        detalle += f"; RECIBO PARCIAL ({recibida:g} de {pedida:g})"
    novedades = {str(f.get("novedades")).strip() for f in filas if f.get("novedades")}
    if novedades:
        detalle += "; novedades: " + " | ".join(sorted(novedades))
    return str(ultima["sesionRecibo"]), detalle
