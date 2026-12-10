"""Orquestador del agente de tracking.

Flujo por ejecucion:
  1. Login en SAP Service Layer.
  2. Traer entregas abiertas de los transportadores configurados, con
     fecha de despacho y guia ya digitados.
  3. Por cada entrega: scraper de su transportador -> estado + (si aplica) PDF.
  4. Si el estado mapeado difiere del actual en SAP: PATCH (salvo DRY_RUN=true).
  5. Guardar el PDF de la guia y el POD; adjuntar el POD en Anexos de la entrega en SAP
     (solo si DRY_RUN=false y ADJUNTAR_POD_SAP=true; no duplica). El POD es SOLO el escaneo
     de la remision de esa entrega (OCR del numero). Llenar U_FechaRetPOD con la fecha de
     escaneo de esa remision si esta vacio, y U_POD=3 si el recibo tiene obligatorios vacios.
     Un 2 Conforme puesto a mano nunca se cambia: si no cumple la regla se avisa en
     conformes_a_revisar.csv para que una persona lo revise.
     Llenar U_FechaRealEntregaEnt y, si el estado queda en 8 o 9, abrir la novedad
     (U_NovedadEntrega=Abierto, U_VolNovedad Parcial/Total) -> novedad_entrega.py.
  6. Loguear todo (exitos, sin cambios, errores, guias sin mapeo).

Pensado para correr agendado (Task Scheduler, cada 2h), no como tarea
autonoma de Claude/Cowork -- ver README.md.
"""
import logging
import re
import sys
from datetime import datetime, timedelta, timezone

import csv

import avisos_pod
import config
import lector_pod
import notify
import novedad_entrega
from sap_client import es_remision_de, SAPClient, SAPClientError
from seleccion_pod import seleccionar_remision
from scrapers import get_scraper

LOG_FILE = config.LOG_FOLDER / f"tracking_{datetime.now():%Y%m%d}.log"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[logging.FileHandler(LOG_FILE, encoding="utf-8"), logging.StreamHandler(sys.stdout)],
)
logger = logging.getLogger("tracking_agent")

# Entregas en 2 Conforme (puesto a mano) cuya remision no cumple la regla -> conformes_a_revisar.csv
AVISOS = []
# Revision visual de PODs (decisiones_pod.csv): VolNovedad y fecha leida en la guia firmada
REVISION_VISUAL = {}
# Decisiones tomadas por la IA en esta corrida -> logs/decisiones_ia_<fecha>.csv
REGISTRO_IA = []

# --- Resumen de la corrida (se envia a Power Automate al terminar: notify.py) ---
# Estados SAP: 7 entregada; 3, 8, 9, 10 con novedad; 1, 2, 4, 5, 6 en proceso/transito.
_ENTREGADAS = {"7"}
_CON_NOVEDAD = {"3", "8", "9", "10"}
_EN_TRANSITO = {"1", "2", "4", "5", "6"}
_TZ_BOGOTA = timezone(timedelta(hours=-5))   # Colombia no tiene horario de verano
_MAX_ERRORES_TEXTO = 10
_MAX_LARGO_ERROR = 160

STATS = {"entregas_revisadas": 0, "entregadas": 0, "con_novedad": 0, "en_transito": 0,
         "pods_revisados": 0, "pods_aprobados": 0, "actualizaciones_sap": 0}
ERRORES = []        # textos cortos de cada error (nivel ERROR del log o excepcion que corto la corrida)
POR_TRANSPORTADOR = {}   # transportador -> contadores para el detalle del resumen


def _contadores_de(transportador: str) -> dict:
    return POR_TRANSPORTADOR.setdefault(transportador or "(sin transportador)", {
        "revisadas": 0, "entregadas": 0, "con_novedad": 0, "en_transito": 0, "sin_estado": 0})


def _texto_corto(texto) -> str:
    """Texto de error corto y sin datos sensibles (IPs/URLs del servidor) para el resumen."""
    t = re.sub(r"https?://\S+", "<url>", str(texto))
    t = re.sub(r"\b\d{1,3}(?:\.\d{1,3}){3}\b(?::\d+)?", "<ip>", t)
    host = re.sub(r"^https?://", "", config.SAP_BASE_URL or "").split("/")[0].split(":")[0]
    if host:
        t = t.replace(host, "<servidor>")
    t = " ".join(t.split())
    return t if len(t) <= _MAX_LARGO_ERROR else t[:_MAX_LARGO_ERROR - 3] + "..."


class _RegistroErrores(logging.Handler):
    """Guarda cada mensaje de nivel ERROR para el resumen final (no altera el log normal)."""

    def emit(self, record: logging.LogRecord) -> None:
        try:
            if record.name != "tracking_agent.notify":   # los fallos del aviso no cuentan como error del agente
                ERRORES.append(_texto_corto(record.getMessage()))
        except Exception:  # noqa: BLE001
            pass


logging.getLogger().addHandler(_RegistroErrores(level=logging.ERROR))


def construir_resumen() -> dict:
    """Arma el cuerpo JSON que espera el flujo de Power Automate."""
    errores = ERRORES[:_MAX_ERRORES_TEXTO]
    if len(ERRORES) > _MAX_ERRORES_TEXTO:
        errores.append(f"... y {len(ERRORES) - _MAX_ERRORES_TEXTO} errores mas (ver el log de la corrida)")
    lineas = [f"{nombre}: {c['revisadas']} revisadas, {c['entregadas']} entregadas, {c['con_novedad']} con novedad, "
              f"{c['en_transito']} en transito, {c['sin_estado']} sin estado"
              for nombre, c in POR_TRANSPORTADOR.items()]
    return {
        "fecha": f"{datetime.now(_TZ_BOGOTA):%Y-%m-%d %H:%M}",
        "modo": "PRUEBA (DRY_RUN)" if config.DRY_RUN else "REAL",
        **STATS,
        "errores_total": len(ERRORES),
        "errores_texto": "\n".join(f"- {e}" for e in errores) if errores else "Sin errores",
        "detalle_texto": "\n".join(lineas) if lineas else "Sin entregas para revisar",
    }


def pod_ya_procesado(sap: SAPClient, entrega: dict) -> bool:
    """True si el POD de la entrega ya quedo listo en SAP en una corrida anterior
    (U_FechaRetPOD lleno y el POD adjunto en Anexos): asi no se repite el OCR cada vez."""
    if config.DRY_RUN or not entrega.get("U_FechaRetPOD"):
        return False
    if config.USAR_IA_POD and not entrega.get("U_POD"):
        return False        # falta la decision de U_POD (p. ej. fallo la IA en una corrida anterior)
    try:
        _, nombres = sap.get_delivery_attachments(entrega["DocEntry"])
    except SAPClientError:
        return False
    return any(es_remision_de(n, entrega["DocNum"]) for n in nombres)


def registrar_fecha_ret_pod(sap: SAPClient, entrega: dict, fecha) -> None:
    """Llena U_FechaRetPOD con la fecha de escaneo de la remision, solo si esta vacio."""
    doc_entry = entrega["DocEntry"]
    if entrega.get("U_FechaRetPOD"):
        logger.info("DocEntry=%s: U_FechaRetPOD ya tiene %s -> no se cambia", doc_entry, str(entrega["U_FechaRetPOD"])[:10])
        return
    if not fecha:
        logger.warning("DocEntry=%s: la paquetera no informa fecha de escaneo de la remision -> U_FechaRetPOD vacio", doc_entry)
        return
    if config.DRY_RUN or not config.ESCRIBIR_FECHA_RET_POD:
        logger.info("DocEntry=%s: U_FechaRetPOD seria %s -> no se escribe (DRY_RUN=%s, ESCRIBIR_FECHA_RET_POD=%s)",
                    doc_entry, fecha, config.DRY_RUN, config.ESCRIBIR_FECHA_RET_POD)
        return
    try:
        sap.update_fields(doc_entry, {"U_FechaRetPOD": fecha})
        STATS["actualizaciones_sap"] += 1
        logger.info("DocEntry=%s: U_FechaRetPOD = %s", doc_entry, fecha)
    except SAPClientError as exc:
        logger.error("DocEntry=%s: no se pudo escribir U_FechaRetPOD: %s", doc_entry, exc)


def revisar_con_ia(entrega: dict, sel: dict) -> None:
    """Lee la remision con IA (lector_pod.py) y deja su decision en REVISION_VISUAL, salvo que la
    entrega ya tenga una decision revisada en decisiones_pod.csv (esa manda) o U_POD ya este en 3."""
    docnum = str(entrega["DocNum"])
    previa = REVISION_VISUAL.get(docnum) or {}
    if not config.USAR_IA_POD or previa.get("U_POD_decision") in ("2", "3") or str(entrega.get("U_POD") or "") == "3":
        return
    try:
        res = lector_pod.leer_pod(sel["pdf"], int(docnum))
    except (lector_pod.LectorPODError, ValueError) as exc:
        logger.error("DocEntry=%s: no se pudo leer el POD con IA: %s", entrega["DocEntry"], exc)
        return
    if res["error"] or not res["decision"]:
        logger.warning("DocEntry=%s: IA -> %s", entrega["DocEntry"], res["error"])
        return
    dec = res["decision"]
    REVISION_VISUAL[docnum] = {**previa, **dec, "Revisado_por": f"IA ({lector_pod.MODELO})"}
    REGISTRO_IA.append({"Fecha": f"{datetime.now():%Y-%m-%d %H:%M}", "DocNum": docnum, "Cliente": entrega.get("CardName"),
                        "U_POD_IA": dec["U_POD_decision"], "Motivo": dec["Motivo"],
                        "Estado_por_POD": dec["Estado_por_POD"], "VolNovedad": dec["VolNovedad"],
                        "Motivo_VolNovedad": dec["Motivo_VolNovedad"],
                        "Tokens": res["uso"].get("input_tokens", 0) + res["uso"].get("output_tokens", 0)})
    logger.info("DocEntry=%s: IA -> U_POD %s (%s)%s", entrega["DocEntry"], dec["U_POD_decision"], dec["Motivo"],
                f" | novedad en el POD: {dec['Motivo_VolNovedad']}" if dec["Estado_por_POD"] else "")


def registrar_u_pod(sap: SAPClient, entrega: dict, evaluacion, pod=None, decision=None) -> None:
    """U_POD = 2 o 3 segun la decision revisada (decisiones_pod.csv) o de la IA; sin ninguna de
    las dos, el OCR solo marca '3 No Conforme' cuando un obligatorio esta claramente vacio.
    Solo si U_POD esta vacio, en 1 Solicitado o 4 Re-Solicitado (nunca cambia un 2 o un 3 puesto a
    mano; un 2 que no cumple va a conformes_a_revisar.csv)."""
    doc_entry = entrega["DocEntry"]
    if decision and decision.get("U_POD_decision") in ("2", "3"):
        evaluacion = {"codigo_pod": decision["U_POD_decision"], "motivo": decision.get("Motivo", "")}
    if not evaluacion:
        return
    codigo = evaluacion.get("codigo_pod")
    if codigo not in ("2", "3"):
        logger.info("DocEntry=%s: U_POD no se decide automaticamente (%s)", doc_entry, evaluacion.get("motivo"))
        return
    if codigo == "2":
        STATS["pods_aprobados"] += 1    # POD conforme (aunque en DRY_RUN no se escriba en SAP)
    actual = str(entrega.get("U_POD") or "")
    if actual not in ("", "1", "4"):
        if actual == "2" and codigo == "3":
            logger.warning("DocEntry=%s: U_POD esta en 2 Conforme (puesto a mano) pero la remision no cumple "
                           "la regla (%s) -> revisar; no se cambia", doc_entry, evaluacion["motivo"])
            AVISOS.append(avisos_pod.aviso(entrega, evaluacion["motivo"], pod))
        else:
            logger.info("DocEntry=%s: U_POD ya tiene %s -> no se cambia", doc_entry, actual)
        return
    if config.DRY_RUN or not config.ESCRIBIR_U_POD:
        logger.info("DocEntry=%s: U_POD seria %s (%s) -> no se escribe (DRY_RUN=%s, ESCRIBIR_U_POD=%s)",
                    doc_entry, codigo, evaluacion["motivo"], config.DRY_RUN, config.ESCRIBIR_U_POD)
        return
    try:
        sap.update_fields(doc_entry, {"U_POD": codigo})
        STATS["actualizaciones_sap"] += 1
        logger.info("DocEntry=%s: U_POD = %s (%s)", doc_entry, codigo, evaluacion["motivo"])
    except SAPClientError as exc:
        logger.error("DocEntry=%s: no se pudo escribir U_POD: %s", doc_entry, exc)


def registrar_campos_entrega(sap: SAPClient, entrega: dict, resultado) -> None:
    """U_FechaRealEntregaEnt y apertura de novedad (8/9) -> ver novedad_entrega.py."""
    doc_entry = entrega["DocEntry"]
    campos, notas = novedad_entrega.campos_entrega(entrega, resultado.codigo_sap, resultado.fecha_entrega,
                                                   REVISION_VISUAL.get(str(entrega["DocNum"])))
    for n in notas:
        logger.info("DocEntry=%s: %s", doc_entry, n)
    if not campos:
        return
    if config.DRY_RUN or not config.ESCRIBIR_CAMPOS_ENTREGA:
        logger.info("DocEntry=%s: se escribiria %s -> no se escribe (DRY_RUN=%s, ESCRIBIR_CAMPOS_ENTREGA=%s)",
                    doc_entry, novedad_entrega.describir(campos), config.DRY_RUN, config.ESCRIBIR_CAMPOS_ENTREGA)
        return
    try:
        sap.update_fields(doc_entry, campos)
        STATS["actualizaciones_sap"] += 1
        logger.info("DocEntry=%s: %s", doc_entry, novedad_entrega.describir(campos))
    except SAPClientError as exc:
        logger.error("DocEntry=%s: no se pudieron escribir %s: %s", doc_entry, list(campos), exc)


def adjuntar_pod(sap: SAPClient, doc_entry: int, nombre: str, contenido: bytes) -> None:
    """Adjunta el POD a la pestana Anexos de la entrega en SAP (sin duplicar)."""
    if config.DRY_RUN or not config.ADJUNTAR_POD_SAP:
        logger.info("DocEntry=%s: %s no se adjunta en SAP (DRY_RUN=%s, ADJUNTAR_POD_SAP=%s)",
                    doc_entry, nombre, config.DRY_RUN, config.ADJUNTAR_POD_SAP)
        return
    try:
        resultado = sap.attach_pdf_to_delivery(doc_entry, nombre, contenido)
        if resultado in ("agregado", "creado"):
            STATS["actualizaciones_sap"] += 1
        logger.info("DocEntry=%s: POD %s en Anexos de SAP -> %s", doc_entry, nombre, resultado)
    except SAPClientError as exc:
        logger.error("DocEntry=%s: no se pudo adjuntar el POD en SAP: %s", doc_entry, exc)


def procesar_entrega(sap: SAPClient, entrega: dict) -> None:
    doc_entry = entrega["DocEntry"]
    guia = entrega["U_NoGuia"]
    transportador = entrega["U_Transportador"]
    estado_actual = entrega.get("U_StatusEntrega")
    STATS["entregas_revisadas"] += 1
    por_transp = _contadores_de(transportador)
    por_transp["revisadas"] += 1

    try:
        scraper = get_scraper(transportador)
    except ValueError as exc:
        logger.error("DocEntry=%s guia=%s: %s", doc_entry, guia, exc)
        return

    try:
        resultado = scraper.track(guia)
    except NotImplementedError as exc:
        logger.warning("DocEntry=%s guia=%s (%s): %s", doc_entry, guia, transportador, exc)
        return
    except Exception as exc:  # noqa: BLE001 - un scraper individual no debe tumbar la corrida
        logger.error("DocEntry=%s guia=%s (%s): error inesperado en scraper: %s", doc_entry, guia, transportador, exc)
        por_transp["sin_estado"] += 1
        return

    if not resultado.encontrada:
        logger.warning("DocEntry=%s guia=%s (%s): no encontrada -> %s", doc_entry, guia, transportador, resultado.error)
        por_transp["sin_estado"] += 1
        return

    # POD = SOLO el escaneo de la remision de ESTA entrega (OCR del numero impreso). Se selecciona
    # antes del estado porque una novedad vista en el POD puede cambiar el estado (regla 2026-11-18).
    hay_pod = bool(resultado.pod_archivo or resultado.pod_partes)
    pod_listo = hay_pod and pod_ya_procesado(sap, entrega)
    sel = None
    if hay_pod and not pod_listo:
        try:
            # Sin IA, el OCR revisa el recuadro (tambien el 2 puesto a mano, para avisar); el 3 no.
            analizar = config.ESCRIBIR_U_POD and str(entrega.get("U_POD") or "") != "3" and not config.USAR_IA_POD
            sel = seleccionar_remision(resultado, entrega["DocNum"], analizar=analizar)
        except ImportError as exc:
            logger.error("Falta la libreria de OCR (pip install rapidocr_onnxruntime): %s", exc)
        if sel and sel["pdf"]:
            STATS["pods_revisados"] += 1
            revisar_con_ia(entrega, sel)

    # Novedad vista en el POD que la paquetera no reporta -> manda la del POD (decisiones_pod.csv o IA)
    por_pod = novedad_entrega.codigo_final(resultado.codigo_sap, REVISION_VISUAL.get(str(entrega["DocNum"])))
    if por_pod != resultado.codigo_sap:
        logger.info("DocEntry=%s: la paquetera dice %s pero el POD muestra novedad -> %s",
                    doc_entry, resultado.codigo_sap, por_pod)
        resultado.codigo_sap = por_pod

    if not resultado.codigo_sap:
        logger.warning(
            "DocEntry=%s guia=%s (%s): estado web '%s' sin mapeo a codigo SAP",
            doc_entry, guia, transportador, resultado.estado_web,
        )
        por_transp["sin_estado"] += 1
        return

    if resultado.codigo_sap in _ENTREGADAS:
        STATS["entregadas"] += 1
        por_transp["entregadas"] += 1
    elif resultado.codigo_sap in _CON_NOVEDAD:
        STATS["con_novedad"] += 1
        por_transp["con_novedad"] += 1
    elif resultado.codigo_sap in _EN_TRANSITO:
        STATS["en_transito"] += 1
        por_transp["en_transito"] += 1

    if resultado.codigo_sap == estado_actual:
        logger.info("DocEntry=%s guia=%s (%s): sin cambios (estado=%s)", doc_entry, guia, transportador, estado_actual)
    else:
        logger.info(
            "DocEntry=%s guia=%s (%s): %s -> %s ('%s')",
            doc_entry, guia, transportador, estado_actual, resultado.codigo_sap, resultado.estado_web,
        )
        if config.DRY_RUN:
            logger.info("DRY_RUN activo: no se escribe en SAP")
        else:
            try:
                sap.update_delivery_status(doc_entry, resultado.codigo_sap)
                STATS["actualizaciones_sap"] += 1
            except SAPClientError as exc:
                logger.error("DocEntry=%s: fallo el PATCH a SAP: %s", doc_entry, exc)
                return

    registrar_campos_entrega(sap, entrega, resultado)

    if resultado.guide_pdf:
        destino = config.GUIDES_FOLDER / f"{transportador.replace(' ', '_')}_{guia}.pdf"
        destino.write_bytes(resultado.guide_pdf)
        logger.info("Guia PDF guardada en %s", destino)
    elif resultado.guia_url:
        logger.info("DocEntry=%s guia=%s: documento de guia en %s", doc_entry, guia, resultado.guia_url)
    if pod_listo:
        logger.info("DocEntry=%s: POD ya procesado (anexo, U_FechaRetPOD y U_POD en SAP) -> no se vuelve a leer", doc_entry)
    elif hay_pod:
        if sel and sel["pdf"]:
            destino = config.GUIDES_FOLDER / f"POD_Remision_{entrega['DocNum']}.pdf"
            destino.write_bytes(sel["pdf"])
            logger.info("DocEntry=%s guia=%s: POD (%s) guardado en %s", doc_entry, guia, sel["nota"], destino)
            adjuntar_pod(sap, doc_entry, destino.name, sel["pdf"])
            registrar_fecha_ret_pod(sap, entrega, sel["fecha_ret"])
            registrar_u_pod(sap, entrega, sel["evaluacion"], pod=destino,
                            decision=REVISION_VISUAL.get(str(entrega["DocNum"])))
        elif sel:
            logger.warning("DocEntry=%s guia=%s: %s -> sin POD", doc_entry, guia, sel["nota"])
    elif resultado.comprobante_url:
        logger.warning("DocEntry=%s guia=%s: no se pudo descargar el escaneo de entrega: %s", doc_entry, guia, resultado.comprobante_url)
    if not (resultado.pod_archivo or resultado.pod_partes) and resultado.codigo_sap in ("7", "8"):
        logger.warning("DocEntry=%s guia=%s (%s): entregada sin POD disponible en la paquetera", doc_entry, guia, transportador)


def guardar_registro_ia() -> None:
    if not REGISTRO_IA:
        return
    ruta = config.LOG_FOLDER / f"decisiones_ia_{datetime.now():%Y%m%d_%H%M}.csv"
    with open(ruta, "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, fieldnames=list(REGISTRO_IA[0]), delimiter=";")
        w.writeheader()
        w.writerows(REGISTRO_IA)
    logger.info("Decisiones de la IA: %d -> %s", len(REGISTRO_IA), ruta.name)


def ejecutar() -> None:
    logger.info("=== Inicio corrida (DRY_RUN=%s, IA POD=%s) ===", config.DRY_RUN, config.USAR_IA_POD)

    sap = SAPClient(
        base_url=config.SAP_BASE_URL,
        company_db=config.SAP_COMPANY_DB,
        username=config.SAP_USERNAME,
        password=config.SAP_PASSWORD,
        verify_ssl=config.SAP_VERIFY_SSL,
    )

    REVISION_VISUAL.update(novedad_entrega.leer_revision_visual())
    try:
        sap.login()
        entregas = sap.get_open_deliveries(config.TRANSPORTADORES)
        logger.info("Entregas abiertas a procesar: %d", len(entregas))
        for entrega in entregas:
            procesar_entrega(sap, entrega)
        avisos_pod.actualizar(AVISOS, entregas)
        guardar_registro_ia()
    except SAPClientError as exc:
        logger.error("Error de SAP, se detiene la corrida: %s", exc)
    finally:
        sap.logout()

    logger.info("=== Fin corrida ===")


def main() -> None:
    """Corre el agente y, pase lo que pase (incluso una excepcion), avisa el resumen a Power Automate."""
    try:
        ejecutar()
    except Exception as exc:  # noqa: BLE001 - se registra para el resumen y se vuelve a lanzar
        ERRORES.append(_texto_corto(f"La corrida se corto por una excepcion: {type(exc).__name__}: {exc}"))
        raise
    finally:
        notify.enviar_resumen(construir_resumen())


if __name__ == "__main__":
    main()
