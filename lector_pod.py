"""Lectura del POD (remision Firplak firmada) con Claude por API -- reglas de Logistica
acordadas con Edgar Aguilar entre el 2026-11-16 y el 2026-11-25 (las mismas que se
aplicaron en la revision visual de decisiones_pod.csv).

Se envia a la API SOLO el escaneo de la remision de la entrega (seleccion_pod) y el modelo
devuelve lo que ve en un JSON. La decision la toma ESTE codigo, no el modelo:

  2 Conforme    = Nombre, Cedula y Fecha de recibo llenos y legibles, en el recuadro
                  "RECIBI CONFORME" o en un SELLO DEL CLIENTE.
  3 No Conforme = falta alguno o no es legible.
  - Del sello del cliente: nombre = empresa o persona; cedula = NIT o numero de identificacion
    (tambien el escrito a mano sobre el sello); fecha = la del sello.
  - NO cuenta: el sello de Firplak ("FIRPLAK Inspirando hogares DESPACHO <fecha>") ni su
    renglon "Firma:" ni lo escrito muy cerca (son datos del TRANSPORTADOR que recibe el
    despacho); un sello del cliente estampado encima del sello de Firplak.
  - Una firma sola no es nombre legible. Un celular (10 digitos que empiezan por 3) no es cedula.
  Criterios de Edgar del 2026-11-23 (la letra a mano y los sellos casi nunca son perfectos):
  - Sello de quien recibe (cliente, almacen, bodega o porteria) con nombre y fecha: cuenta y NO
    necesita NIT ni cedula (ajuste de Edgar del 2026-11-23, caso 95048). Sin sello del cliente
    (persona natural), el numero de documento en el recuadro si es obligatorio.
    Un sello que solo toca el borde del de Firplak cuenta; uno estampado encima, no.
  - Nombre legible en el recuadro y cedula escrita: cuenta aunque la cedula no sea legible
    (basta con que este; nombre y fecha si deben ser legibles). Confirmado por Edgar 2026-11-23.
  - Fecha escrita fuera del campo de fecha: cuenta si acompana la misma firma/nombre/cedula del
    recuadro (misma persona) y no esta escrita encima del sello de Firplak ni en su renglon "Firma:".
  - Datos escritos a mano fuera del recuadro (Edgar, 2026-11-25, casos 95253 y 95129): cuentan
    si son legibles y estan LEJOS del sello de Firplak (ni encima, ni en su renglon "Firma:", ni
    junto a el). Lo escrito junto al sello de Firplak sigue siendo del transportador.
  - Novedad en el POD (averia, faltante, devolucion, rechazo anotados por el cliente):
    Estado_por_POD = 8 (9 si el cliente no recibio nada) y VolNovedad 1 Parcial / 2 Total.
    "Sin verificar contenido" o "sin revisar" NO son novedad.

Config (.env): ANTHROPIC_API_KEY (obligatoria), ANTHROPIC_MODEL (por defecto claude-sonnet-5-5).
"""
import base64
import json
import logging
import os
import re
import time
from typing import Optional

import requests

logger = logging.getLogger(__name__)

API_URL = "https://api.anthropic.com/v1/messages"
MODELO = os.getenv("ANTHROPIC_MODEL", "claude-sonnet-5-5")

INSTRUCCIONES = """Eres auditor de documentos de entrega de FIRPLAK S.A.S. (Colombia). El PDF adjunto es
el escaneo de la REMISION Firplak numero {docnum} firmada al entregar la mercancia (puede tener
varias paginas). Describe con exactitud lo que ves; no inventes ni completes nada.

PARTES DE LA REMISION
- Arriba: titulo "REMISION - <numero>" y la tabla de productos (descripcion y cantidad).
- Al centro: el recuadro "RECIBI CONFORME" con los renglones Nombre, Cedula y Cargo; a su
  izquierda el campo "FECHA Y HORA DE RECIBIDO" (letras guia impresas DD MM AAAA HH:MM, que NO
  son escritura) y el recuadro "Observaciones Cliente".
- Abajo: el SELLO DE FIRPLAK ("FIRPLAK Inspirando hogares DESPACHO" con una fecha) y debajo un
  renglon "Firma:". Ese sello, su fecha, su renglon "Firma:" y todo lo escrito muy cerca de el
  (nombre, cedula, fecha u hora) son del TRANSPORTADOR que recibe el despacho: NO son del cliente.

QUE REPORTAR
1. recuadro: lo escrito a mano DENTRO del recuadro "RECIBI CONFORME" y en "FECHA Y HORA DE
   RECIBIDO" (o una fecha escrita en el renglon de Cargo). nombre_es_solo_firma = true si en
   Nombre solo hay una firma o garabato sin un nombre que se pueda leer.
2. sello_cliente: un sello del CLIENTE o de quien recibe (empresa, almacen, obra, conjunto,
   porteria; suele decir RECIBIDO, NIT, fecha) en cualquier parte de la remision, que NO sea un
   sello de Firplak (ni "FIRPLAK DESPACHO" ni "FIRPLAK RECIBIDO"). Reporta el nombre de la empresa
   o persona, la identificacion (NIT, o cedula escrita a mano sobre el sello; pon ? en cada digito
   que no puedas leer) y la fecha del sello (o la escrita a mano sobre o junto al sello).
   tiene_identificacion = true si el sello trae un NIT o un numero de identificacion, aunque no
   se lean todos sus digitos. sobre_sello_firplak = true solo si esta estampado ENCIMA del sello
   de Firplak o de su renglon "Firma:" (si apenas se tocan los bordes, false).
3. fecha_junto_a_firma_cliente: una fecha escrita a mano FUERA del campo "FECHA Y HORA DE
   RECIBIDO", al lado de una firma, nombre o cedula que coinciden con los del recuadro (la misma
   persona que recibio). misma_persona_del_recuadro = true solo si ves ese mismo nombre/firma o
   esa misma cedula junto a la fecha. sobre_sello_firplak = true si la fecha esta escrita encima
   del sello de Firplak o en su renglon "Firma:".
4. fuera_del_recuadro: nombre, cedula y fecha de quien recibio escritos a mano en otra parte de
   la remision (no en el recuadro ni en un sello del cliente). Reporta cada dato con su
   legibilidad (mismo criterio de abajo). cerca_sello_firplak = true si esos datos estan escritos
   encima del sello de Firplak, en su renglon "Firma:" o junto a el (en ese caso son del
   transportador). Si no hay nada escrito fuera del recuadro, hay = false.
5. observaciones: todo lo que el cliente escribio en "Observaciones Cliente" o como nota a mano.
6. novedad: true SOLO si el cliente deja constancia de un problema con la mercancia: averia,
   rotura, faltante, devolucion o rechazo de productos. "Sin verificar contenido", "sin revisar",
   "recibo sellado" o "pendiente revisar" NO son novedad. alcance = "total" si afecta todos los
   productos de la remision (o no recibio nada), "parcial" si afecta una parte (compara con las
   cantidades de la tabla); rechazo_total = true solo si el cliente no recibio nada.

LEGIBILIDAD (criterio de Logistica: la letra a mano casi nunca es perfecta)
- nombre_legible = true si se entiende un nombre de persona (al menos nombre y un apellido, o un
  nombre completo), aunque la letra sea fea o falte una letra del apellido. false si es solo una
  firma/garabato o no se puede saber que nombre es.
- cedula_legible = true si puedes transcribir el numero completo (todos los digitos); false solo
  si hay digitos que no puedes leer (pon ? en cada digito dudoso). cedula_escrita = true si en el
  renglon Cedula hay un numero escrito, aunque no se pueda leer (no cuenta una firma ni una raya).
- fecha_legible = true si se entiende el dia, el mes y el ano.
Fechas en formato AAAA-MM-DD (si el ano esta en 2 digitos, 26 = 2026). Si algo esta vacio usa "".
Si hay escritura que no puedes leer, transcribe lo que puedas y marca legible=false.

Responde solo con el JSON del formato pedido."""

_TXT = {"type": "string"}
_BOOL = {"type": "boolean"}
HERRAMIENTA = {
    "name": "reportar_remision",
    "description": "Reporta lo que se ve en la remision Firplak escaneada.",
    "input_schema": {
        "type": "object",
        "properties": {
            "numero_remision": _TXT,
            "recuadro": {"type": "object", "properties": {
                "nombre": _TXT, "nombre_es_solo_firma": _BOOL, "nombre_legible": _BOOL,
                "cedula": _TXT, "cedula_escrita": _BOOL, "cedula_legible": _BOOL,
                "fecha": {"type": "string", "description": "AAAA-MM-DD o vacio"},
                "fecha_texto": _TXT, "fecha_legible": _BOOL, "cargo": _TXT},
                "required": ["nombre", "nombre_es_solo_firma", "nombre_legible", "cedula",
                             "cedula_escrita", "cedula_legible", "fecha", "fecha_legible"]},
            "sello_cliente": {"type": "object", "properties": {
                "hay": _BOOL, "nombre": _TXT, "identificacion": _TXT, "tiene_identificacion": _BOOL,
                "fecha": {"type": "string", "description": "AAAA-MM-DD o vacio"},
                "legible": _BOOL, "sobre_sello_firplak": _BOOL, "texto": _TXT},
                "required": ["hay", "nombre", "identificacion", "tiene_identificacion", "fecha",
                             "legible", "sobre_sello_firplak"]},
            "fecha_junto_a_firma_cliente": {"type": "object", "properties": {
                "hay": _BOOL, "fecha": {"type": "string", "description": "AAAA-MM-DD o vacio"},
                "fecha_texto": _TXT, "fecha_legible": _BOOL, "misma_persona_del_recuadro": _BOOL,
                "sobre_sello_firplak": _BOOL},
                "required": ["hay", "fecha", "fecha_legible", "misma_persona_del_recuadro",
                             "sobre_sello_firplak"]},
            "fuera_del_recuadro": {"type": "object", "properties": {
                "hay": _BOOL, "nombre": _TXT, "nombre_es_solo_firma": _BOOL, "nombre_legible": _BOOL,
                "cedula": _TXT, "cedula_escrita": _BOOL,
                "fecha": {"type": "string", "description": "AAAA-MM-DD o vacio"},
                "fecha_texto": _TXT, "fecha_legible": _BOOL, "cerca_sello_firplak": _BOOL},
                "required": ["hay", "nombre", "nombre_es_solo_firma", "nombre_legible", "cedula",
                             "cedula_escrita", "fecha", "fecha_legible", "cerca_sello_firplak"]},
            "observaciones": _TXT,
            "novedad": {"type": "object", "properties": {
                "hay": _BOOL, "descripcion": _TXT,
                "alcance": {"type": "string", "enum": ["", "parcial", "total"]},
                "rechazo_total": _BOOL},
                "required": ["hay", "descripcion", "alcance", "rechazo_total"]},
            "comentario": _TXT,
        },
        "required": ["numero_remision", "recuadro", "sello_cliente", "fecha_junto_a_firma_cliente",
                     "observaciones", "novedad"],
    },
}


class LectorPODError(Exception):
    pass


def _estricto(esquema: dict) -> dict:
    """Formato de salida estructurada: todo objeto con additionalProperties=false y todos sus campos requeridos."""
    e = dict(esquema)
    if e.get("type") == "object":
        e["properties"] = {k: _estricto(v) for k, v in e.get("properties", {}).items()}
        e["required"] = list(e["properties"])
        e["additionalProperties"] = False
    return e


FORMATO_JSON = {"type": "json_schema", "schema": _estricto(HERRAMIENTA["input_schema"])}


def _llamar_api(pdf: bytes, docnum, intentos: int = 4) -> dict:
    clave = os.getenv("ANTHROPIC_API_KEY", "").strip()
    if not clave:
        raise LectorPODError("Falta ANTHROPIC_API_KEY en el .env")
    cuerpo = {
        "model": MODELO,
        "max_tokens": 2000,
        # Salida estructurada: la API garantiza un JSON valido con este esquema (este modelo no
        # admite forzar una herramienta con tool_choice).
        "output_config": {"format": FORMATO_JSON},
        "messages": [{"role": "user", "content": [
            {"type": "document", "source": {"type": "base64", "media_type": "application/pdf",
                                            "data": base64.b64encode(pdf).decode()}},
            {"type": "text", "text": INSTRUCCIONES.format(docnum=docnum or "")},
        ]}],
    }
    cab = {"x-api-key": clave, "anthropic-version": "2023-06-01", "content-type": "application/json"}
    for intento in range(1, intentos + 1):
        try:
            r = requests.post(API_URL, headers=cab, json=cuerpo, timeout=120)
        except (requests.ConnectionError, requests.Timeout) as exc:
            if intento == intentos:
                raise LectorPODError(f"Error de red con la API de Anthropic: {exc}")
            time.sleep(15 * intento)        # cortes de red/DNS del equipo: esperar y reintentar
            continue
        if r.status_code in (429, 500, 502, 503, 529) and intento < intentos:
            time.sleep(10 * intento)
            continue
        if r.status_code == 400 and "output_config" in cuerpo and "output_config" in r.text:
            logger.warning("La API no acepto la salida estructurada; se pide el JSON como texto")
            cuerpo.pop("output_config")
            continue
        if r.status_code != 200:
            raise LectorPODError(f"API de Anthropic respondio {r.status_code}: {r.text[:300]}")
        return r.json()
    raise LectorPODError("Sin respuesta de la API de Anthropic")


def _extraer_json(respuesta: dict) -> dict:
    for bloque in respuesta.get("content", []):     # respuesta estructurada (herramienta)
        if bloque.get("type") == "tool_use" and isinstance(bloque.get("input"), dict):
            return bloque["input"]
    texto = "".join(b.get("text", "") for b in respuesta.get("content", []) if b.get("type") == "text")
    m = re.search(r"\{.*\}", texto, re.S)
    if not m:
        raise LectorPODError(f"La respuesta no trae JSON: {texto[:200]}")
    return json.loads(m.group(0))


def _digitos(s) -> str:
    return re.sub(r"\D", "", str(s or ""))


def _es_celular(numero: str) -> bool:
    return len(numero) == 10 and numero.startswith("3")


def evaluar(lectura: dict) -> dict:
    """Aplica la regla de Logistica a lo leido. Devuelve una decision con las mismas columnas
    de decisiones_pod.csv: U_POD_decision, Motivo, Estado_por_POD, VolNovedad, Motivo_VolNovedad."""
    rec = lectura.get("recuadro") or {}
    sel = lectura.get("sello_cliente") or {}
    fjf = lectura.get("fecha_junto_a_firma_cliente") or {}
    fue = lectura.get("fuera_del_recuadro") if isinstance(lectura.get("fuera_del_recuadro"), dict) else {}
    # Datos a mano fuera del recuadro y lejos del sello de Firplak: cuentan (Edgar, 2026-11-25)
    fuera_ok = bool(fue.get("hay")) and not fue.get("cerca_sello_firplak")
    nov = lectura.get("novedad") or {}
    # Sello de quien recibe: cuenta aunque el NIT no se lea completo (criterio 2026-11-23)
    sello_ok = bool(sel.get("hay")) and not sel.get("sobre_sello_firplak")
    # Sello del cliente con nombre y fecha: no se exige NIT ni cedula (Edgar, 2026-11-23)
    sello_completo = sello_ok and bool((sel.get("nombre") or "").strip()) and bool((sel.get("fecha") or "").strip())

    fuentes, faltan = {}, []
    if (rec.get("nombre") or "").strip() and rec.get("nombre_legible") and not rec.get("nombre_es_solo_firma"):
        fuentes["nombre"] = "recuadro"
    elif sello_ok and (sel.get("nombre") or "").strip():
        fuentes["nombre"] = "sello del cliente"
    elif (fuera_ok and (fue.get("nombre") or "").strip() and fue.get("nombre_legible")
          and not fue.get("nombre_es_solo_firma")):
        fuentes["nombre"] = "escrito fuera del recuadro"
    ced = _digitos(rec.get("cedula"))
    ident = _digitos(sel.get("identificacion"))
    ced_txt = str(rec.get("cedula") or "")
    ced_completa = len(ced) >= 5 and rec.get("cedula_legible") and "?" not in ced_txt
    # Nombre legible en el recuadro + cedula escrita: cuenta aunque haya digitos dudosos (2026-11-23)
    # (Edgar, 2026-11-23: "que tenga cedula por lo menos, asi no sea legible")
    ced_escrita = fuentes.get("nombre") == "recuadro" and bool(rec.get("cedula_escrita"))
    if (ced_completa or ced_escrita) and not _es_celular(ced):
        fuentes["cedula"] = "recuadro" if ced_completa else "recuadro, escrita pero no del todo legible"
    elif sello_ok and (len(ident) >= 6 or sel.get("tiene_identificacion")) and not _es_celular(ident):
        fuentes["cedula"] = "sello del cliente"
    elif sello_completo:
        fuentes["cedula"] = "no se exige: hay sello del cliente con nombre y fecha"
    elif (fuera_ok and fuentes.get("nombre") in ("recuadro", "escrito fuera del recuadro")
          and fue.get("cedula_escrita") and not _es_celular(_digitos(fue.get("cedula")))):
        fuentes["cedula"] = "escrita fuera del recuadro"
    if (rec.get("fecha") or "").strip() and rec.get("fecha_legible"):
        fuentes["fecha"] = "recuadro"
    elif (fuentes.get("nombre") == "recuadro" and str(fuentes.get("cedula", "")).startswith("recuadro")
          and fjf.get("hay") and (fjf.get("fecha") or "").strip() and fjf.get("fecha_legible")
          and fjf.get("misma_persona_del_recuadro") and not fjf.get("sobre_sello_firplak")):
        fuentes["fecha"] = "junto a la firma del cliente"   # criterio 2026-11-23
    elif sello_ok and (sel.get("fecha") or "").strip():
        fuentes["fecha"] = "sello del cliente"
    elif fuera_ok and (fue.get("fecha") or "").strip() and fue.get("fecha_legible"):
        fuentes["fecha"] = "escrita fuera del recuadro"
    faltan = [c for c in ("nombre", "cedula", "fecha") if c not in fuentes]

    if faltan:
        detalle = []
        if "nombre" in faltan and rec.get("nombre_es_solo_firma"):
            detalle.append("el nombre es solo una firma")
        if "cedula" in faltan and _es_celular(ced):
            detalle.append("la cedula parece un celular")
        if fue.get("hay") and fue.get("cerca_sello_firplak"):
            detalle.append("lo escrito fuera del recuadro esta junto al sello de Firplak (es del transportador)")
        if sel.get("hay") and sel.get("sobre_sello_firplak"):
            detalle.append("el sello del cliente esta sobre el de Firplak (no cuenta)")
        motivo = "falta o no legible: " + ", ".join(faltan) + (f" ({'; '.join(detalle)})" if detalle else "")
    else:
        motivo = "nombre, cedula y fecha legibles (" + ", ".join(f"{k}: {v}" for k, v in fuentes.items()) + ")"

    decision = {"U_POD_decision": "3" if faltan else "2", "Motivo": motivo,
                "Estado_por_POD": "", "VolNovedad": "", "Motivo_VolNovedad": ""}
    if nov.get("hay"):
        total = (nov.get("alcance") or "").lower() == "total" or bool(nov.get("rechazo_total"))
        decision["Estado_por_POD"] = "9" if nov.get("rechazo_total") else "8"
        decision["VolNovedad"] = "2" if total else "1"
        decision["Motivo_VolNovedad"] = ("Total" if total else "Parcial") + ": " + \
            (nov.get("descripcion") or lectura.get("observaciones") or "")
    return decision


def leer_pod(pdf: bytes, docnum: Optional[int] = None) -> dict:
    """Lee el POD con la API y aplica la regla.
    Retorna {'decision': {...} o None, 'lectura': {...}, 'uso': {tokens}, 'error': str|None}."""
    resp = _llamar_api(pdf, docnum)
    try:
        lectura = _extraer_json(resp)
    except (ValueError, LectorPODError):      # JSON mal formado (sin salida estructurada): un reintento
        resp = _llamar_api(pdf, docnum)
        lectura = _extraer_json(resp)
    uso = resp.get("usage", {})
    leido = _digitos(lectura.get("numero_remision"))
    if docnum is not None and leido and leido != str(docnum):
        return {"decision": None, "lectura": lectura, "uso": uso,
                "error": f"el escaneo es de la remision {leido}, no de la {docnum}"}
    return {"decision": evaluar(lectura), "lectura": lectura, "uso": uso, "error": None}
