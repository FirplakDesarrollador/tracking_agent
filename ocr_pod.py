"""OCR local de los escaneos de POD (sin IA, sin costo, nada sale del equipo). Motor: RapidOCR.

Dos usos (Logistica, 2026-11-17):
 1. numero_remision(pagina): lee el numero IMPRESO "REMISION - <n>" para quedarse solo con
    el escaneo de la remision de la entrega consultada (y descartar la guia del transportador
    o remisiones de otras entregas de la misma guia).
 2. analizar_recibo(pagina): ubica el recuadro "RECIBI CONFORME" por sus etiquetas impresas y
    mide si Nombre, Cedula y Fecha de recibo tienen ALGO escrito. No juzga legibilidad (eso
    requiere IA): solo sirve para detectar campos obligatorios VACIOS -> U_POD 3 No Conforme.
    Un dato que falta en el recuadro pero esta en un SELLO DEL CLIENTE cuenta como lleno
    (el sello de Firplak no cuenta).
"""
import io
import logging
import re
from typing import List, Optional

from PIL import Image, ImageOps

logger = logging.getLogger(__name__)

_MOTOR = None
MAX_ANCHO_OCR = 900  # px


def _motor():
    global _MOTOR
    if _MOTOR is None:
        from rapidocr_onnxruntime import RapidOCR
        _MOTOR = RapidOCR()
    return _MOTOR


def paginas(contenido: bytes) -> List[Image.Image]:
    """Imagenes de las paginas de un PDF escaneado (o la imagen si ya es JPG/PNG)."""
    if contenido[:5] != b"%PDF-":
        return [Image.open(io.BytesIO(contenido)).convert("RGB")]
    from pypdf import PdfReader
    salida = []
    for pag in PdfReader(io.BytesIO(contenido)).pages:
        imgs = list(pag.images)
        if imgs:
            mayor = max(imgs, key=lambda x: len(x.data))
            salida.append(Image.open(io.BytesIO(mayor.data)).convert("RGB"))
    return salida


def a_pdf(imagenes: List[Image.Image]) -> bytes:
    b = io.BytesIO()
    imagenes[0].save(b, "PDF", save_all=True, append_images=imagenes[1:], resolution=150)
    return b.getvalue()


def _ocr(img: Image.Image, caja, max_ancho: int = MAX_ANCHO_OCR) -> list:
    """OCR de una region; devuelve [(x0, y0, x1, y1, texto)] en coordenadas de la pagina."""
    x0, y0, x1, y1 = [int(v) for v in caja]
    x0, y0 = max(0, x0), max(0, y0)
    x1, y1 = min(img.width, x1), min(img.height, y1)
    if x1 - x0 < 10 or y1 - y0 < 10:
        return []
    recorte = img.crop((x0, y0, x1, y1))
    escala = 1.0
    if recorte.width > max_ancho:              # mas pequeno = mas rapido (el texto impreso sigue legible)
        escala = max_ancho / recorte.width
        recorte = recorte.resize((max_ancho, max(1, int(recorte.height * escala))))
    b = io.BytesIO(); recorte.save(b, "JPEG", quality=90)
    res, _ = _motor()(b.getvalue(), use_cls=False)   # sin clasificador de texto rotado: no hace falta
    out = []
    for poly, texto, _conf in res or []:
        xs = [p[0] / escala for p in poly]; ys = [p[1] / escala for p in poly]
        out.append((x0 + min(xs), y0 + min(ys), x0 + max(xs), y0 + max(ys), texto))
    return out


_PAT_REMISION = re.compile(r"R\s*E\s*M\s*[A-Z0-9ÓÍ]{0,4}\s*N\s*[-–—.:_]?\s*(\d{5,8})", re.I)


def numero_remision(img: Image.Image) -> Optional[int]:
    """Numero impreso en el titulo 'REMISION - <n>'. None si no es remision Firplak.
    El titulo esta arriba a la izquierda. Si el primer intento no lo lee pero la pagina
    parece de Firplak (NIT / FIRPLAK), se reintenta con otro recorte; si no (p.ej. la guia
    del transportador) se descarta de una vez."""
    texto = ""
    for caja in ((0, 0, img.width * 0.62, img.height * 0.16),
                 (0, 0, img.width, img.height * 0.24)):
        texto = " ".join(t[4] for t in _ocr(img, caja))
        m = _PAT_REMISION.search(texto)
        if m:
            return int(m.group(1))
        if not re.search(r"FIRPLAK|890927404|REMI", texto, re.I):
            return None
    return None


def _tinta(img: Image.Image, caja, mascaras=()) -> float:
    """Fraccion de pixeles oscuros en la region, sin contar renglones ni separadores
    impresos (lineas largas horizontales o verticales) ni las cajas en 'mascaras'."""
    x0, y0, x1, y1 = [int(v) for v in caja]
    x0, y0 = max(0, x0), max(0, y0)
    x1, y1 = min(img.width, x1), min(img.height, y1)
    if x1 - x0 < 5 or y1 - y0 < 5:
        return 0.0
    g = ImageOps.grayscale(img.crop((x0, y0, x1, y1)))
    w, h = g.size
    px = g.load()
    osc = [[px[x, y] < 120 for x in range(w)] for y in range(h)]
    for mx0, my0, mx1, my1 in mascaras:            # p.ej. letras guia DD MM AAAA impresas
        for y in range(max(0, int(my0 - y0) - 2), min(h, int(my1 - y0) + 3)):
            for x in range(max(0, int(mx0 - x0) - 2), min(w, int(mx1 - x0) + 3)):
                osc[y][x] = False
    filas_linea = {y for y in range(h) if sum(osc[y]) > 0.55 * w}
    cols_linea = {x for x in range(w) if sum(osc[y][x] for y in range(h)) > 0.60 * h}
    oscuros = total = 0
    for y in range(h):
        if y in filas_linea:
            continue
        for x in range(w):
            if x in cols_linea:
                continue
            total += 1
            oscuros += osc[y][x]
    return oscuros / total if total else 0.0


def _buscar(items, patron):
    for it in items:
        if re.search(patron, it[4], re.I):
            return it
    return None


# Umbrales calibrados con POD reales de EXXE y OLA (2026-11-17). Ver calibrar_recibo.py
UMBRAL_TINTA_CAMPO = 0.012   # cedula: menos que esto = vacio
UMBRAL_TINTA_NOMBRE = 0.004  # nombre: las firmas de trazo fino marcan poca tinta (0.007-0.011);
                             # los nombres vacios miden ~0.000 (revision de 83 POD, 2026-11-17)
UMBRAL_TINTA_FECHA = 0.012   # campo fecha, despues de tapar las letras guia impresas


# ---------------------------------------------------------------------------------------
# Sello del cliente (regla de Edgar, 2026-11-17): si a la remision le falta Nombre, Cedula o
# Fecha en el recuadro pero ese dato esta en un SELLO DEL CLIENTE, cuenta como lleno.
# El sello de FIRPLAK ("FIRPLAK Inspirando hogares DESPACHO <fecha>") NO cuenta.
# Del sello se toma: nombre = nombre de la empresa o persona; cedula = NIT o numero de >= 6
# digitos; fecha = fecha numerica o con mes en letras ("27 OCT 2026", "2026 NOV 13").
# Si hay sello del cliente pero un dato no se alcanza a leer, ese campo queda "sin medir"
# (no se marca No Conforme): lo revisa una persona.
# ---------------------------------------------------------------------------------------
_PLANTILLA = re.compile(
    r"VERIFIQUE|SATISFACCI|CONSTANCIA|MENCIONADAS|Observaci|RECIB.{0,3}\s*CONF|"
    r"(?-i:^\W*(Nombre|Nomb|Nombr|C.?dula|Cedua|Ceduta|Cargo|Carge)\W*$)|"
    r"\bDD\b|AAAA|HH.?MM|FECHA\W*Y|HORA\W*DE\W*RECIB|Con\s*la\s*f|Personales|"
    r"pol.tica|F[il1]rpl[ae]k\W*S|4441771|noresponder|ITAG|COLOMBIA|Original|Impreso|\bSAP\b|P.gina|"
    r"^\W*F[il]rma\W*$|Productos\s*en|Los\s*Kit|cuentan|privacy|1581|derechos|mecanismos|Calle\s*29", re.I)
_SELLO_FIRPLAK = re.compile(r"DESPA|SPACH|^\W*\w{0,3}CHO\W*$|Ins.?pir|hogares|[FV]?IRPLAK|FIRPL", re.I)
_CLAVE_SELLO = re.compile(
    r"[RS]?ECI.?ID[OA]|ENTREGAD|CORRESPONDENC|BODEGA|\bNIT\b|S\.?\s?A\.?\s?S\b|\bS\.\s?A\b|LTDA|ALMAC|"
    r"MERCANC|RECEPCI|RESPONSABLE|SEGURIDAD|PORTER|VIGILAN|\bOBRA\b|CONSTRUC|URBANIZ|CONJUNTO|"
    r"EDIFICIO|RESERVA|CARRERA|\bCALLE\b|\bTEL\b|(?-i:NOMBRE\s*:|FIRMA\s*:)|^\W*(Fecha|Hora)s?\W*$", re.I)
_PALABRAS_GENERICAS = {
    "RECIBIDO", "RECIBIDA", "RECIBO", "ENTREGADO", "ENTREGADA", "BODEGA", "NOMBRE", "FIRMA", "FECHA",
    "HORA", "RESPONSABLE", "MERCANCIA", "MERCANCÍA", "SEGURIDAD", "OBRA", "AUTORIZADO", "PORTERIA",
    "PORTERÍA", "RECEPCION", "RECEPCIÓN", "CEDULA", "CÉDULA", "CARGO", "LTDA", "VIGILANCIA", "ALMACEN",
    "ALMACÉN", "FIRPLAK", "DESPACHO", "CLIENTE", "CORRESPONDENCIA"}
_MESES = r"(ENE|FEB|MAR|ABR|MAY|JUN|JUL|AGO|SEP|[O0]C[TI]|N[O0]V|DIC)[A-Z]*"
# fecha con mes en letras y ano (tipica de sello): "17 OCT 2026", "2026 NOV 13"
_PAT_MES = re.compile(r"\d{1,2}\s*[-/.,]?\s*" + _MESES + r"\.?\s*[-/.,]?\s*(20)?\d{2}|"
                      r"(20)?\d{2}\s*[-/.,]?\s*" + _MESES + r"\.?\s*[-/.,]?\s*\d{1,2}", re.I)
_PAT_FECHA_SELLO = re.compile(
    r"\b(20)?\d{2}\s*[-/.,]?\s*" + _MESES + r"\.?\s*[-/.,]?\s*\d{1,2}\b|"
    r"\b\d{1,2}\s*[-/.|]\s*\d{1,2}\s*[-/.|]\s*(20)?\d{2}\b|"
    r"\b\d{1,2}\s*[-/.]?\s*" + _MESES + r"\.?\s*[-/.]?\s*(20)?\d{2}\b", re.I)
ANCHO_OCR_SELLO = 1300  # px: los sellos tienen letra pequena


def sello_cliente(img: Image.Image, y0: float, filas=(), previos=()) -> dict:
    """Busca un sello del cliente desde y0 hasta el pie de la pagina (sin el sello de Firplak,
    sin el texto impreso de la plantilla y sin lo escrito en los renglones del recuadro 'filas').
    'previos': textos ya leidos arriba de y0 (el OCR del recuadro), para no leer dos veces.
    Devuelve {'sello': bool, 'nombre', 'cedula', 'fecha': bool, 'texto': str}."""
    W, H = img.size
    u = W / 1000.0
    items = [t for t in previos if (t[1] + t[3]) / 2 < y0] + \
        _ocr(img, (0, y0, W, H * 0.96), max_ancho=ANCHO_OCR_SELLO)
    firplak = [t for t in items if _SELLO_FIRPLAK.search(t[4]) and not _PLANTILLA.search(t[4])]
    centro = lambda t: ((t[0] + t[2]) / 2, (t[1] + t[3]) / 2)

    def de_firplak(t):        # el sello de Firplak: logo, "DESPACHO" y la fecha debajo
        cx, cy = centro(t)
        for a in firplak:
            w, h = a[2] - a[0], a[3] - a[1]
            mx = max(0.4 * w, 60 * u)
            if a[0] - mx <= cx <= a[2] + mx and a[1] - 2.5 * h <= cy <= a[3] + 3.0 * h:
                return True
        return False

    # Renglon "Firma:" del sello de Firplak: ahi firma el TRANSPORTADOR que recibe el despacho
    # (nombre, cedula, fecha y hora). Nada de lo escrito en el sello de Firplak ni muy cerca
    # de el cuenta como dato del cliente (regla de Edgar, 2026-11-17).
    zonas = []
    firmas = [t for t in items if re.match(r"^\W*F[il1]?r?m[ae]\W*[:.]?", t[4], re.I) and t[1] > H * 0.6]
    if firplak:
        ax0, ax1 = min(a[0] for a in firplak), max(a[2] for a in firplak)
        ay0, ay1 = min(a[1] for a in firplak), max(a[3] for a in firplak)
        # el "Firma:" del sello de Firplak esta debajo del logo/DESPACHO y alineado con el
        bajo = [t for t in firmas if t[1] >= ay1 - 20 * u and ax0 - 120 * u <= t[0] <= ax1 + 60 * u]
        if bajo:
            f = min(bajo, key=lambda t: t[1])
            fx, fy0, fy1 = f[0], f[1], f[3]
        else:           # no se leyo el "Firma:": se asume el renglon justo debajo del sello
            fx, fy0, fy1 = ax0 - 30 * u, ay1 + 40 * u, ay1 + 60 * u
        zonas.append((fx - 10 * u, fy0 - 90 * u, fx + 330 * u, fy1 + 90 * u))
        zonas.append((ax0 - 60 * u, ay0 - 30 * u, ax1 + 60 * u, fy1 + 90 * u))
    elif firmas:
        f = max(firmas, key=lambda t: t[1])
        zonas.append((f[0] - 10 * u, f[1] - 90 * u, f[0] + 330 * u, f[3] + 90 * u))

    def en_zona(t, cajas):
        cx, cy = centro(t)
        return any(z[0] <= cx <= z[2] and z[1] <= cy <= z[3] for z in cajas)

    otros = [t for t in items if len(t[4]) <= 60          # renglones largos = texto legal impreso
             and not _PLANTILLA.search(t[4]) and not de_firplak(t)
             and not en_zona(t, filas) and not en_zona(t, zonas)]
    claves = [t for t in otros if _CLAVE_SELLO.search(t[4]) or _PAT_MES.search(t[4])]
    if not claves:
        return {"sello": False, "nombre": False, "cedula": False, "fecha": False, "texto": ""}
    R = 170 * u

    def cerca(t):
        cx, cy = centro(t)
        return any(g[0] - R <= cx <= g[2] + R and g[1] - R <= cy <= g[3] + R for g in claves)

    texto = " | ".join(t[4] for t in otros if cerca(t))
    fecha = bool(_PAT_FECHA_SELLO.search(texto))
    resto = re.sub(r"TEL\W*[\d\s.,/-]+", " ", _PAT_FECHA_SELLO.sub(" ", texto), flags=re.I)  # sin telefonos
    cedula = any(len(re.sub(r"\D", "", m)) >= 6 for m in re.findall(r"\d[\d.,\s-]{4,}\d", resto))
    nombre = any(w.upper() not in _PALABRAS_GENERICAS
                 for w in re.findall(r"[A-Za-zÁÉÍÓÚÑáéíóúñ]{4,}", texto))
    return {"sello": True, "nombre": nombre, "cedula": cedula, "fecha": fecha, "texto": texto}


def analizar_recibo(img: Image.Image) -> dict:
    """Mide si Nombre, Cedula y Fecha de recibo tienen escritura. Devuelve un dict con
    'recuadro' (bool: se ubico el recuadro), 'nombre', 'cedula', 'fecha' (True lleno /
    False vacio / None no se pudo medir) y las mediciones."""
    W, H = img.size
    u = W / 1000.0
    items = _ocr(img, (W * 0.30, H * 0.38, W, H * 0.75))
    recibi = _buscar(items, r"RECIB.{0,3}\s*CONF")
    lbl_fecha = _buscar(items, r"FECHA\s*Y?\s*HORA")
    nombre = _buscar(items, r"^\W*Nomb")
    cedula = _buscar(items, r"^\W*C.?dul")
    cargo = _buscar(items, r"^\W*Carg")
    r = {"recuadro": bool(recibi or nombre or cargo), "nombre": None, "cedula": None, "fecha": None}
    if not r["recuadro"]:
        return r

    # Renglones del recuadro (centro vertical de cada etiqueta)
    cy = lambda it: (it[1] + it[3]) / 2
    paso = 31 * u
    if nombre and cargo:
        c_nom, c_car = cy(nombre), cy(cargo)
        paso = (c_car - c_nom) / 2
    elif nombre:
        c_nom = cy(nombre); c_car = c_nom + 2 * paso
    elif cargo:
        c_car = cy(cargo); c_nom = c_car - 2 * paso
    else:
        c_nom = recibi[3] + 31 * u; c_car = c_nom + 2 * paso
    c_ced = cy(cedula) if cedula else (c_nom + c_car) / 2
    x_lbl = min(it[0] for it in (nombre, cedula, cargo) if it) if (nombre or cedula or cargo) else recibi[0] - 115 * u
    x_ini, x_fin = x_lbl + 62 * u, min(W - 3, x_lbl + 300 * u)

    def campo(c):
        return (x_ini, c - 24 * u, x_fin, c + 9 * u)

    r["tinta_nombre"] = round(_tinta(img, campo(c_nom)), 4)
    r["tinta_cedula"] = round(_tinta(img, campo(c_ced)), 4)
    r["nombre"] = r["tinta_nombre"] >= UMBRAL_TINTA_NOMBRE
    r["cedula"] = r["tinta_cedula"] >= UMBRAL_TINTA_CAMPO

    # Fecha. El campo trae letras guia IMPRESAS "DD | MM | AAAA | HH:MM" (en algunos escaneos
    # salen oscuras). Se reconocen con OCR, se tapan, y se mide la tinta que queda.
    # Se considera LLENA si: hay >=4 digitos, o queda tinta, o hay una fecha escrita en la
    # linea de Cargo / en otra parte de la zona del recibo (pasa: 'Oct 19/2026', fechas en
    # diagonal). Se considera VACIA solo si las letras guia se leen limpias y no queda tinta.
    patron_fecha = re.compile(r"\b\d{1,2}\s*[-/.|]\s*\d{1,2}\s*[-/.|]\s*(20)?\d{2}\b")
    def dentro(caja):   # textos ya leidos por el OCR del recuadro cuyo centro cae en 'caja'
        x0, y0, x1, y1 = caja
        return [t for t in items if x0 <= (t[0] + t[2]) / 2 <= x1 and y0 <= (t[1] + t[3]) / 2 <= y1]

    texto_cargo = " ".join(t[4] for t in dentro(campo(c_car)))
    fecha_en_cargo = bool(re.search(r"20\d{2}|\d{1,2}\s*[/-]\s*\d{1,2}", texto_cargo))
    # sellos de recibido con fecha, p.ej. "27 OCT 2026"
    patron_sello = re.compile(r"\b\d{1,2}\s*[-/.]?\s*(ENE|FEB|MAR|ABR|MAY|JUN|JUL|AGO|SEP|OCT|NOV|DIC)[A-Z]*\.?\s*[-/.]?\s*(20)?\d{2}\b", re.I)
    fecha_en_zona = any(patron_fecha.search(t[4]) or patron_sello.search(t[4]) for t in items)
    if lbl_fecha:
        caja_f = (lbl_fecha[0] - 45 * u, lbl_fecha[1] - 46 * u, lbl_fecha[2] + 75 * u, lbl_fecha[1] - 3 * u)
        leidos = dentro(caja_f)
        guia = [t for t in leidos if re.fullmatch(r"[\sDMAHdmah:|IlL1]+", t[4]) and re.search(r"[DMAH]", t[4])]
        otros = [t for t in leidos if t not in guia]
        digitos = len(re.sub(r"\D", "", " ".join(t[4] for t in otros)))
        letras_guia = len(re.findall(r"DD|MM|AAAA|HH", " ".join(t[4] for t in guia).upper()))
        r["tinta_fecha"] = round(_tinta(img, caja_f, mascaras=[t[:4] for t in guia]), 4)
        r["digitos_fecha"] = digitos
        r["letras_guia_fecha"] = letras_guia
        if digitos >= 4 or r["tinta_fecha"] >= UMBRAL_TINTA_FECHA or fecha_en_cargo or fecha_en_zona:
            r["fecha"] = True
        elif letras_guia >= 3:
            r["fecha"] = False          # letras guia intactas y sin escritura: vacia
        else:
            r["fecha"] = None           # no se pudo medir con seguridad
    elif fecha_en_cargo or fecha_en_zona:
        r["fecha"] = True
    r["fecha_en_zona"] = fecha_en_zona
    r["fecha_en_cargo"] = fecha_en_cargo

    # Datos que faltan en el recuadro: se buscan en un sello del cliente.
    faltan = [c for c in ("nombre", "cedula", "fecha") if r[c] is not True]
    r["sello_cliente"] = False
    if faltan:
        filas = [(x_ini - 5 * u, c - 24 * u, x_fin + 40 * u, c + 9 * u) for c in (c_nom, c_ced, c_car)]
        y_box = (recibi[1] if recibi else c_nom - 60 * u)
        # Texto extrano dentro del recuadro (fuera de los renglones) = posible sello encima del
        # recuadro: se relee esa zona con mas resolucion. Si no, solo se lee lo de abajo.
        extrano = [t for t in items if y_box - 10 * u <= (t[1] + t[3]) / 2 <= c_car + 30 * u
                   and len(re.findall(r"[A-Za-z]", t[4])) >= 4 and not _PLANTILLA.search(t[4])
                   and not any(f[0] <= (t[0] + t[2]) / 2 <= f[2] and f[1] <= (t[1] + t[3]) / 2 <= f[3]
                               for f in filas)]
        if extrano:
            s = sello_cliente(img, y_box - 50 * u, filas)
        else:
            s = sello_cliente(img, c_car + 45 * u, filas, previos=items)
        if s["sello"]:
            r["sello_cliente"] = True
            r["sello_texto"] = s["texto"][:200]
            r["en_sello"] = []
            for c in faltan:
                if s[c]:
                    r[c] = True
                    r["en_sello"].append(c)
                else:
                    r[c] = None     # hay sello pero el dato no se alcanza a leer: revisar
    r["cajas"] = {"nombre": campo(c_nom), "cedula": campo(c_ced), "cargo": campo(c_car),
                  "fecha": caja_f if lbl_fecha else None}
    return r


def evaluar_paginas(analisis: List[dict]) -> dict:
    """Combina las paginas de UNA remision: un campo cuenta como lleno si esta lleno en
    alguna pagina. Devuelve {'codigo_pod': '3' o None, 'motivo': str}.
    Solo se concluye '3 No Conforme' cuando un obligatorio esta claramente vacio; si los tres
    tienen escritura NO se decide (falta juzgar legibilidad: IA o revision humana)."""
    medidas = [a for a in analisis if a.get("recuadro")]
    if not medidas:
        return {"codigo_pod": None, "motivo": "no se ubico el recuadro 'Recibi conforme'"}
    lleno = {c: any(a.get(c) for a in medidas) for c in ("nombre", "cedula", "fecha")}
    sin_medir = [c for c in lleno if not lleno[c] and all(a.get(c) is None for a in medidas)]
    vacios = [c for c in lleno if not lleno[c] and c not in sin_medir]
    en_sello = sorted({c for a in medidas for c in a.get("en_sello", [])})
    nota = ""
    if any(a.get("sello_cliente") for a in medidas):
        nota = " (sello del cliente" + (": " + ", ".join(en_sello) if en_sello else "") + ")"
    if vacios:
        return {"codigo_pod": "3", "motivo": "vacio: " + ", ".join(vacios) + nota}
    if sin_medir:
        return {"codigo_pod": None, "motivo": "no se pudo medir: " + ", ".join(sin_medir) + nota}
    return {"codigo_pod": None,
            "motivo": "nombre, cedula y fecha con escritura: falta validar legibilidad" + nota}
