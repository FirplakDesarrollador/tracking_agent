"""Catalogo de estados de U_StatusEntrega y mapeo desde el texto que
devuelve cada paquetera al codigo SAP correspondiente.

El catalogo (1-11) es el autorizado, definido en la ficha del UDF en SAP
(consultado con el API de definicion de campos). No inventar codigos nuevos:
si una paquetera devuelve un estado que no calza con esta lista, se debe
loguear como "sin mapeo" en vez de adivinar.
"""
import unicodedata
from typing import Optional


def _normalizar(texto: str) -> str:
    texto = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode("ascii")
    return texto.strip().upper()


SAP_STATUS_CODES = {
    "1": "En Embarque",
    "2": "En Transito",
    "3": "En Novedad",
    "4": "Redireccionada",
    "5": "Cita Programada",
    "6": "Cliente Recoge",
    "7": "Entregada",
    "8": "Entregada con Novedad",
    "9": "Rechazada",
    "10": "Novedad en Sln",
    "11": "Pago Pendiente",
}

# Confirmado con pruebas reales (2026-08-18, contra las 12 entregas OLA
# abiertas en SAP en ese momento): "ENTREGADA" -> 7, "DESPACHO NACIONAL" -> 2,
# "DIRECCION ERRADA" -> 3.
# Aprobado por Logistica (Edgar Aguilar, 2026-11-09) para los estados que
# devuelve la API de OLA: GUIA ELABORADA -> 1; RECOGIDA URBANA, EN PROCESO DE
# CARGUE, RECIBIDA EN BODEGA -> 2; CLIENTE CON CITA -> 5; LISTA PARA FACTURAR -> 7.
# El resto son mapeos razonables PENDIENTES DE CONFIRMAR contra casos reales.
# Las claves van sin tildes porque el matching normaliza acentos.
OLA_STATUS_MAP = {
    "GUIA ELABORADA": "1",
    "GENERADA": "1",            # guia recien creada (ej. 95074) [APROBADO 2026-11-18]
    "RECOGIDA URBANA": "2",
    "EN PROCESO DE CARGUE": "2",
    "RECIBIDA EN BODEGA": "2",
    "DESPACHO NACIONAL": "2",
    "EN TRANSITO": "2",
    "EN REPARTO": "2",
    "DIRECCION ERRADA": "3",
    "EN NOVEDAD": "3",
    "NOVEDAD": "3",
    "CLIENTE CON CITA": "5",
    "ENTREGADA": "7",
    "LISTA PARA FACTURAR": "7",
    "RECHAZADA": "9",
    "DEVUELTA": "9",
}

# REGLA DE LA HERRAMIENTA (Logistica, 2026-11-09): el status SAP SIEMPRE sale del
# ULTIMO estado de la guia en la paquetera (nunca de uno intermedio).
#
# Blu Logistics = EXXE. Catalogo de estados visto en el portal Solex (2026-11-09,
# 142 guias reales de Firplak). [APROBADO] = aprobado por Logistica (Edgar Aguilar,
# 2026-11-09); [PROPUESTA] = pendiente de aprobacion.
# Las claves van sin tildes ni '*' (el scraper quita '*'; el matching normaliza acentos).
# Eventos administrativos (CERRAR GUIA, ENTRADA/SALIDA MALLA, GUIA DESASIGNADA DE LA
# PLANILLA) no son estado: el scraper los ignora y toma el evento real anterior,
# porque su significado depende de los estados previos. [APROBADO 2026-11-13]
BLU_LOGISTICS_STATUS_MAP = {
    # 1 En Embarque [APROBADO]
    "EN PREDESPACHO": "1",
    "GUIA CREADA": "1",
    # 2 En Transito [APROBADO]
    "EN BODEGA ORIGEN": "2",
    "GUIA EN VEHICULO NACIONAL": "2",
    "GUIA EN VIAJE TRONCAL": "2",
    "EN BODEGA DESTINO": "2",
    "GUIA EN REPARTO": "2",
    "LLEGO AL PUNTO DE ENTREGA": "2",
    "CLIENTE RECOGE EN BODEGA EXXE": "2",  # aun no recogido: sigue en transito
    # Estas dos NO son novedad: la paquetera vuelve a ofrecer la entrega el siguiente
    # dia habil automaticamente (normal en la operacion) [APROBADO]
    "DESTINATARIO NO RECIBE EL SABADO": "2",
    "HORARIO DE RECIBO LIMITADO": "2",
    # Mucho turno en el punto o sin autorizacion de ingreso al parque empresarial: la
    # paquetera reintenta la entrega -> sigue en transito (ej. 94192/94193) [APROBADO 2026-11-17]
    "MUCHO TURNO PARA LA ENTREGA O NO HAY AUTOR INGR PARQUE EMPRES": "2",
    # La guia pasa a otra transportadora (reexpedidora) para la entrega final: sigue en
    # transito (ej. 95319) [APROBADO 2026-11-23]
    "ENTREGADO A REEXPEDIDORA": "2",
    # 3 En Novedad [APROBADO]
    "GUIA DEVUELTA A BODEGA": "3",
    "DIRECCION ERRADA": "3",
    "FALTAN DATOS EN LA DIRECCION": "3",
    "NO RESIDE": "3",
    # La guia ya fue recogida y va en camino, pero no encuentran al destinatario (ej. 95432,
    # ayer en viaje troncal) [APROBADO 2026-11-25]
    "DESTINATARIO DESCONOCIDO": "3",
    "RESTRICCION VEHICULAR": "3",
    "NOVEDAD EN CARRETERA": "3",
    "EVENTOS NACIONALES O REGIONALES / PROBLEMAS DE ORDEN PUBLICO": "3",
    "RETRASO POR INPECCION DE LAS AUTORIDADES": "3",
    "DEVOLUCION POR NO ESTAR DESTINATARIO": "3",
    # Rehusado / pedido rechazado: mientras NO exista guia de devolucion, NO esta
    # rechazada; queda en novedad (puede reintentarse). Rechazada (9) solo con
    # REDIRECCIONADA "Guia Devolucion: <n>" (lo resuelve el scraper). [APROBADO]
    "REHUSADO": "3",
    "PEDIDO RECHAZADO POR INCOMPLETO O NO CORRESPONDE": "3",
    # REDIRECCIONADA no va aqui: el scraper la resuelve segun la observacion [APROBADO]
    #   "Guia Devolucion: <n>" -> 9 Rechazada; "Segunda Guia: <n>" -> estado de la guia <n>.
    # 5 Cita Programada [APROBADO] (solo mientras sea el ultimo evento)
    "INGRESO DE CITA": "5",
    # 7 Entregada [APROBADO]
    "ENTREGA EXXE": "7",
    "ENTREGADO, PEND RECUPERACION DE LA DOCUMENTACION": "7",
    # 8 Entregada con Novedad [APROBADO]
    "ENTREGA PARCIAL": "8",
    # El cliente recibe pero devuelve parte (ej. 93521 / 808813342: unidad doblada;
    # la remision firmada dice "se hace devolucion de la pieza, llega averiada") [APROBADO 2026-11-13]
    "NOVEDAD CON LA FACTURA DEL CLIENTE": "8",
}


def map_ola_status(estado_web: str) -> Optional[str]:
    return OLA_STATUS_MAP.get(_normalizar(estado_web))


def map_blu_logistics_status(estado_web: str) -> Optional[str]:
    estado = _normalizar(estado_web)
    if estado.startswith("MUCHO TURNO PARA LA ENTREGA"):   # el portal recorta el texto de distintas formas
        return "2"
    return BLU_LOGISTICS_STATUS_MAP.get(estado)
