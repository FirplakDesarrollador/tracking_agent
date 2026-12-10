"""Prueba de la API de clientes de OLA (SOLO CONSULTA).

Usa unicamente los endpoints de consulta:
  - /api/estadoenvio    -> estado de la guia
  - /api/impresionguia  -> PDF de la guia (documento del operador o formato Ola)
NUNCA llama /api/generarenvio (crea envios reales) ni /api/cotizar.

Credenciales: agregar al archivo .env
  OLA_API_BASE_URL=https://app.olasas.com/public
  OLA_CODIGO_CLIENTE=...
  OLA_APIKEY=...

Uso: probar_api_ola.bat  (o: python probar_api_ola.py GUIA1 GUIA2 ...)
Salida: api_ola_prueba.json (respuestas crudas, sin la apikey) y PDFs en guias_descargadas/.
"""
import base64
import json
import os
import sys

import requests

import config  # carga .env

BASE = os.getenv("OLA_API_BASE_URL", "https://app.olasas.com/public").rstrip("/")
CLIENTE = os.getenv("OLA_CODIGO_CLIENTE", "").strip()
APIKEY = os.getenv("OLA_APIKEY", "").strip()

if not CLIENTE or not APIKEY:
    sys.exit("Faltan OLA_CODIGO_CLIENTE y/o OLA_APIKEY en el archivo .env")

# Guias de prueba: las de OLA abiertas hoy en SAP (solo lectura) + 395124 (formato OLA SAS)
guias = sys.argv[1:]
if not guias:
    from sap_client import SAPClient
    sap = SAPClient(config.SAP_BASE_URL, config.SAP_COMPANY_DB, config.SAP_USERNAME,
                    config.SAP_PASSWORD, config.SAP_VERIFY_SSL)
    sap.login()
    try:
        guias = [e["U_NoGuia"] for e in sap.get_open_deliveries(["OLA"]) if e.get("U_NoGuia")]
    finally:
        sap.logout()
    print(f"Guias OLA abiertas en SAP: {len(guias)}", flush=True)
    guias = sorted(set(guias))[:15] + ["395124"]


def post(endpoint, extra):
    body = {"codigocliente": CLIENTE, "apikey": APIKEY, **extra}
    r = requests.post(f"{BASE}/api/{endpoint}", json=body, timeout=60)
    try:
        data = r.json()
    except ValueError:
        data = {"_no_json": r.text[:2000]}
    return r.status_code, data


resultado = {}
for g in guias:
    print(f"Guia {g}:", flush=True)
    st, est = post("estadoenvio", {"paramguia": g})
    print(f"  estadoenvio(paramguia) -> HTTP {st}: {str(est.get('mensaje') if isinstance(est, dict) else est)[:80]}", flush=True)
    st_b, est_b = post("estadoenvio", {"guia": g})
    print(f"  estadoenvio(guia) -> HTTP {st_b}: {str(est_b.get('mensaje') if isinstance(est_b, dict) else est_b)[:80]}", flush=True)
    st2, imp = post("impresionguia", {"guia": g})
    print(f"  impresionguia -> HTTP {st2}", flush=True)
    pdf_info = None
    if isinstance(imp, dict) and isinstance(imp.get("data"), str):
        dato = imp["data"]
        if dato.startswith("JVBERi0"):
            destino = config.GUIDES_FOLDER / f"OLA_{g}.pdf"
            destino.write_bytes(base64.b64decode(dato))
            pdf_info = f"PDF guardado en {destino}"
        imp = {**imp, "data": (dato[:60] + f"... ({len(dato)} caracteres)") if len(dato) > 80 else dato}
    print(f"  {pdf_info or 'sin PDF en base64'}", flush=True)
    resultado[g] = {"estadoenvio": {"http": st, "respuesta": est},
                    "estadoenvio_guia": {"http": st_b, "respuesta": est_b},
                    "impresionguia": {"http": st2, "respuesta": imp, "pdf": pdf_info}}

salida = config.BASE_DIR / "api_ola_prueba.json"
salida.write_text(json.dumps(resultado, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
print(f"\nListo: {salida}")
