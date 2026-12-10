"""Aviso de entregas con U_POD = 2 Conforme puesto a mano cuya remision NO cumple la regla
(Logistica, 2026-11-17).

El agente nunca cambia un 2 puesto a mano: solo lo deja en conformes_a_revisar.csv para que
una persona lo revise. El archivo se acumula entre corridas:
  - una entrega nueva se agrega con la fecha del aviso;
  - una entrega que ya estaba se conserva tal cual (con lo que la persona haya escrito en
    Revisado_por / Observacion);
  - una entrega sale del archivo cuando su U_POD en SAP ya no esta en 2 (alguien la corrigio),
    o cuando la revision visual (decisiones_pod.csv) la aprobo como 2 Conforme (2026-11-30).
Se abre con Excel (separador ';').
"""
import csv
import logging
from datetime import datetime
from pathlib import Path

import config
import novedad_entrega

logger = logging.getLogger(__name__)

ARCHIVO = config.BASE_DIR / "conformes_a_revisar.csv"
CAMPOS = ["Fecha_aviso", "DocNum", "Cliente", "Transportador", "Guia", "U_POD_SAP",
          "Motivo", "POD", "Revisado_por", "Observacion"]


def aviso(entrega: dict, motivo: str, pod) -> dict:
    return {"Fecha_aviso": f"{datetime.now():%Y-%m-%d %H:%M}", "DocNum": str(entrega["DocNum"]),
            "Cliente": entrega.get("CardName") or "", "Transportador": entrega.get("U_Transportador") or "",
            "Guia": entrega.get("U_NoGuia") or "", "U_POD_SAP": str(entrega.get("U_POD") or ""),
            "Motivo": motivo, "POD": str(pod or "")}


def _leer() -> list:
    if not ARCHIVO.exists():
        return []
    with open(ARCHIVO, newline="", encoding="utf-8-sig") as fh:
        return list(csv.DictReader(fh, delimiter=";"))


def actualizar(nuevos: list, entregas_vistas: list) -> int:
    """Mezcla los avisos de esta corrida con los del archivo y lo guarda.
    entregas_vistas: entregas leidas de SAP en esta corrida (para saber cuales ya no estan en 2).
    Devuelve cuantas entregas quedan por revisar."""
    try:
        filas = _leer()
    except OSError as exc:
        logger.error("No se pudo leer %s: %s", ARCHIVO.name, exc)
        filas = []
    u_pod_actual = {str(e["DocNum"]): str(e.get("U_POD") or "") for e in entregas_vistas}
    # Aprobadas en la revision visual (decisiones_pod.csv = 2): no se avisan (Edgar, 2026-11-30)
    aprobadas = {k for k, d in novedad_entrega.leer_revision_visual().items() if d.get("U_POD_decision") == "2"}
    nuevos = [n for n in nuevos if n["DocNum"] not in aprobadas]
    resueltas = [f["DocNum"] for f in filas if f.get("DocNum") in aprobadas or
                 (f.get("DocNum") in u_pod_actual and u_pod_actual[f["DocNum"]] != "2")]
    filas = [f for f in filas if f.get("DocNum") not in resueltas]
    ya = {f.get("DocNum") for f in filas}
    agregadas = [n for n in nuevos if n["DocNum"] not in ya]
    filas += agregadas

    destino = ARCHIVO
    try:
        _escribir(destino, filas)
    except PermissionError:      # el archivo esta abierto en Excel
        destino = ARCHIVO.with_name(f"conformes_a_revisar_{datetime.now():%Y%m%d_%H%M}.csv")
        _escribir(destino, filas)
        logger.warning("%s esta abierto (Excel?): la lista se guardo en %s", ARCHIVO.name, destino.name)
    logger.info("Conformes a revisar: %d en %s (%d nuevas, %d resueltas)",
                len(filas), destino.name, len(agregadas), len(resueltas))
    return len(filas)


def _escribir(ruta: Path, filas: list) -> None:
    with open(ruta, "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, fieldnames=CAMPOS, delimiter=";", extrasaction="ignore")
        w.writeheader()
        w.writerows(filas)
