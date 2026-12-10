"""Carga la configuracion desde el archivo .env."""
import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")


def _bool(value: str, default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in ("1", "true", "yes", "si")


SAP_BASE_URL = os.getenv("SAP_BASE_URL", "")
SAP_COMPANY_DB = os.getenv("SAP_COMPANY_DB", "")
SAP_USERNAME = os.getenv("SAP_USERNAME", "")
SAP_PASSWORD = os.getenv("SAP_PASSWORD", "")
SAP_VERIFY_SSL = _bool(os.getenv("SAP_VERIFY_SSL"), default=False)

TRANSPORTADORES = [t.strip() for t in os.getenv("TRANSPORTADORES", "OLA,Blu Logistics").split(",") if t.strip()]

# SODIMAC / HUB de proveedores (hub.homecenter.co), 2026-11-30.
# Transportadoras aliadas de SODIMAC cuyo estado sale del HUB (como se escriben en U_Transportador).
SODIMAC_TRANSPORTADORAS = [t.strip() for t in os.getenv("SODIMAC_TRANSPORTADORAS", "Envia,DIC").split(",") if t.strip()]
# Perfil del navegador para el HUB (guarda la sesion). Fuera de OneDrive para no sincronizarlo.
HUB_PERFIL_DIR = Path(os.getenv("HUB_PERFIL_DIR") or
                      Path(os.getenv("LOCALAPPDATA") or Path.home()) / "tracking_agent" / "hub_perfil")
# true (por defecto, 2026-12-03) = Edge trabaja oculto; si el HUB pide iniciar sesion, se abre la
# ventana para que una persona ingrese. false = la ventana se ve siempre (para diagnosticar).
HUB_HEADLESS = _bool(os.getenv("HUB_HEADLESS"), default=True)
HUB_ESPERA_LOGIN_SEG = int(os.getenv("HUB_ESPERA_LOGIN_SEG", "600"))

GUIDES_FOLDER = Path(os.getenv("GUIDES_FOLDER", "./guias_descargadas")).resolve()
LOG_FOLDER = Path(os.getenv("LOG_FOLDER", "./logs")).resolve()

DRY_RUN = _bool(os.getenv("DRY_RUN"), default=True)
# Adjuntar el POD (remision firmada) en la pestana Anexos de la entrega en SAP.
# Solo aplica cuando DRY_RUN=false.
ADJUNTAR_POD_SAP = _bool(os.getenv("ADJUNTAR_POD_SAP"), default=True)
# Llenar U_FechaRetPOD (fecha de escaneo de la remision en la paquetera) si esta vacio.
# Solo aplica cuando DRY_RUN=false.
ESCRIBIR_FECHA_RET_POD = _bool(os.getenv("ESCRIBIR_FECHA_RET_POD"), default=True)
# U_POD provisional sin IA: escribe 3 No Conforme solo si un obligatorio del recibo esta vacio.
ESCRIBIR_U_POD = _bool(os.getenv("ESCRIBIR_U_POD"), default=True)
# U_FechaRealEntregaEnt (fecha de entrega en la paquetera) y apertura de la novedad
# (U_NovedadEntrega=Abierto, U_VolNovedad Parcial/Total) cuando el estado queda en 8 o 9.
ESCRIBIR_CAMPOS_ENTREGA = _bool(os.getenv("ESCRIBIR_CAMPOS_ENTREGA"), default=True)
# Lectura del POD con IA (lector_pod.py): decide U_POD 2/3 y detecta novedades en el POD.
# Se activa sola cuando hay ANTHROPIC_API_KEY en el .env (se puede apagar con USAR_IA_POD=false).
USAR_IA_POD = _bool(os.getenv("USAR_IA_POD"), default=True) and bool(os.getenv("ANTHROPIC_API_KEY", "").strip())

GUIDES_FOLDER.mkdir(parents=True, exist_ok=True)
LOG_FOLDER.mkdir(parents=True, exist_ok=True)
