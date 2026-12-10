"""Campos de la Entrega que dependen del estado final de la guia (Logistica, 2026-11-17).

  - U_FechaRealEntregaEnt: fecha del evento de entrega en la paquetera (OLA "ENTREGADA";
    EXXE ENTREGA EXXE / ENTREGA PARCIAL / NOVEDAD CON LA FACTURA). Si la paquetera no la
    informa, la fecha leida en la guia del transportador firmada (decisiones_pod.csv,
    columna FechaRealEntrega_guia). Solo con estado 7 u 8 y solo si el campo esta vacio.
  - Novedad: si el estado queda en 8 Entregada con Novedad o 9 Rechazada y U_NovedadEntrega
    esta vacio -> U_NovedadEntrega = "Abierto" y U_VolNovedad = 1 Parcial / 2 Total.
    Regla: 9 -> Total; 8 -> Parcial, salvo que la revision del POD o la paquetera digan que
    fue todo (decisiones_pod.csv, columna VolNovedad). Nunca reabre ni cambia una novedad
    que ya esta En Proceso o Cerrada.
  - Novedad en el POD (regla de Edgar, 2026-11-18): si la remision firmada muestra una novedad
    (averia, faltante, devolucion) que el estado final de la paquetera no refleja, manda la del
    POD: decisiones_pod.csv, columna Estado_por_POD = 8 (o 9 si el cliente no recibio nada).
  - El POD tambien manda sobre un 9 Rechazada de la paquetera (Edgar, 2026-11-30, caso 95053):
    si el cumplido muestra que el cliente recibio parte y devolvio el resto, queda 8 Parcial.
    Si la novedad sigue en "Abierto" (aun nadie la trabaja), se corrige U_VolNovedad con la del POD.
Valores validos en SAP (UserFieldsMD, 2026-11-17): U_NovedadEntrega Abierto/EnProceso/Cerrado;
U_VolNovedad 1 Parcial / 2 Total; U_FechaRealEntregaEnt fecha.
"""
import csv
from typing import Optional, Tuple

import config

NOVEDAD_ABIERTA = "Abierto"
VOL_PARCIAL, VOL_TOTAL = "1", "2"
VOL_TEXTO = {VOL_PARCIAL: "Parcial", VOL_TOTAL: "Total"}
DECISIONES = config.BASE_DIR / "decisiones_pod.csv"


def leer_revision_visual() -> dict:
    """DocNum -> {'VolNovedad': '1'/'2'/'', 'FechaRealEntrega_guia': 'AAAA-MM-DD'/''} de decisiones_pod.csv."""
    if not DECISIONES.exists():
        return {}
    with open(DECISIONES, newline="", encoding="utf-8-sig") as fh:
        return {d["DocNum"]: d for d in csv.DictReader(fh, delimiter=";")}


def codigo_final(codigo: Optional[str], revision: Optional[dict] = None) -> Optional[str]:
    """Estado a escribir: el de la paquetera, salvo que el POD muestre otra cosa
    (paquetera 7 y POD con novedad -> 8 o 9; paquetera 9 y POD con devolucion parcial -> 8)."""
    por_pod = ((revision or {}).get("Estado_por_POD") or "").strip()
    if por_pod in ("8", "9") and codigo in ("7", "8", "9") and por_pod != codigo:
        return por_pod
    return codigo


def campos_entrega(entrega: dict, codigo: Optional[str], fecha_paquetera: Optional[str],
                   revision: Optional[dict] = None) -> Tuple[dict, list]:
    """Devuelve (campos a escribir, notas). No escribe nada."""
    revision = revision or {}
    campos, notas = {}, []
    if codigo in ("7", "8"):
        fecha = fecha_paquetera or (revision.get("FechaRealEntrega_guia") or "").strip() or None
        if entrega.get("U_FechaRealEntregaEnt"):
            pass
        elif fecha:
            campos["U_FechaRealEntregaEnt"] = fecha
        else:
            notas.append("sin fecha real de entrega: ni la paquetera ni la guia firmada la informan")
    if codigo in ("8", "9"):
        actual = (entrega.get("U_NovedadEntrega") or "").strip()
        vol_pod = (revision.get("VolNovedad") or "").strip()
        if (actual == NOVEDAD_ABIERTA and vol_pod in (VOL_PARCIAL, VOL_TOTAL)
                and str(entrega.get("U_VolNovedad") or "") != vol_pod):
            # Novedad abierta y sin trabajar: se corrige el volumen segun el POD (2026-11-30)
            campos["U_VolNovedad"] = vol_pod
        elif actual:
            notas.append(f"novedad ya en '{actual}': no se cambia")
        else:
            vol = (revision.get("VolNovedad") or "").strip()
            if vol not in (VOL_PARCIAL, VOL_TOTAL):
                vol = VOL_TOTAL if codigo == "9" else VOL_PARCIAL
            campos["U_NovedadEntrega"] = NOVEDAD_ABIERTA
            campos["U_VolNovedad"] = vol
    return campos, notas


def describir(campos: dict) -> str:
    partes = []
    if "U_FechaRealEntregaEnt" in campos:
        partes.append(f"FechaRealEntrega {campos['U_FechaRealEntregaEnt']}")
    if "U_NovedadEntrega" in campos:
        partes.append(f"Novedad {campos['U_NovedadEntrega']} ({VOL_TEXTO.get(campos.get('U_VolNovedad'), '?')})")
    elif "U_VolNovedad" in campos:
        partes.append(f"Novedad abierta pasa a {VOL_TEXTO.get(campos['U_VolNovedad'], '?')} (segun el POD)")
    return ", ".join(partes)
