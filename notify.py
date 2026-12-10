"""Aviso de fin de corrida a Power Automate (webhook "When a Teams webhook request is received").

La URL del webhook sale de la variable de entorno TRACKING_NOTIFY_WEBHOOK (en GitHub Actions es un
Secret). Nunca se escribe en el codigo ni en los logs. enviar_resumen() NUNCA lanza excepciones: si el
aviso falla, solo queda una linea en el log y la corrida no se afecta.

Cuerpo JSON esperado por el flujo:
  {"fecha": str, "modo": str, "entregas_revisadas": int, "entregadas": int, "con_novedad": int,
   "en_transito": int, "pods_revisados": int, "pods_aprobados": int, "actualizaciones_sap": int,
   "errores_total": int, "errores_texto": str, "detalle_texto": str}
"""
import logging
import os

import requests

logger = logging.getLogger("tracking_agent.notify")

TIMEOUT_SEG = 20


def enviar_resumen(resumen: dict) -> bool:
    """POST del resumen al webhook. Devuelve True si el flujo lo recibio (2xx). No lanza excepciones."""
    try:
        url = os.environ.get("TRACKING_NOTIFY_WEBHOOK", "").strip()
        if not url:
            logger.info("Aviso de resumen omitido: TRACKING_NOTIFY_WEBHOOK no esta definido")
            return False
        resp = requests.post(url, json=resumen, timeout=TIMEOUT_SEG)
        if 200 <= resp.status_code < 300:
            logger.info("Resumen enviado al flujo de Power Automate (HTTP %s)", resp.status_code)
            return True
        # No se loguea el cuerpo ni la URL: solo el codigo de respuesta
        logger.error("El flujo de Power Automate respondio HTTP %s; el resumen no se entrego", resp.status_code)
        return False
    except Exception as exc:  # noqa: BLE001 - el aviso jamas debe tumbar la corrida
        # str(exc) de requests puede incluir la URL del webhook: solo se loguea el tipo de error
        try:
            logger.error("No se pudo enviar el resumen a Power Automate (%s)", type(exc).__name__)
        except Exception:  # noqa: BLE001
            pass
        return False
