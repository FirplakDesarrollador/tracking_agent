"""Lectura del HUB de proveedores de SODIMAC (https://hub.homecenter.co) -- SOLO LECTURA.

Explorado el 2026-11-30 con Edgar Aguilar (ver claude/sodimac-hub.md en las notas del proyecto).

Como funciona
  - El HUB no tiene una API abierta: cada aplicacion es una pagina dentro de un iframe
    (staticweb-soco-prod.sodhc.co) que pide sus datos a apim-prod-proxy.sodhc.co con
    parametros cifrados por la propia pagina. Este modulo NO replica ese cifrado: maneja la
    pagina como una persona (Playwright con el navegador Edge del equipo) y lee las
    respuestas que la pagina recibe.
  - Solo consulta: escribe numeros de OC en los buscadores y pulsa "Consultar". Nunca usa
    "Generar la guia / rotulo", cargues masivos, novedades ni nada que cambie datos.
  - Ingreso: el boton "Ingresar" abre la ventana del sistema de identidad de SODIMAC (con
    reCAPTCHA). La primera vez una persona inicia sesion en la ventana que abre el agente; el
    perfil del navegador queda guardado (HUB_PERFIL_DIR, fuera de OneDrive) para que las
    siguientes veces se complete solo si el sistema de identidad lo permite. Si el HUB pide
    verificacion, el agente espera a la persona o se detiene y avisa: nunca la salta.

Datos que entrega
  - ordenes(ocs): por OC, el registro de Gestion de Ordenes (ESTADO, ESTADO_SAPS = estado de la
    nota de pedido, FECHA_REAL_ENTREGA, TRANSPORTADORA [DIC aparece como "LYT SMART"], GUIA, ...).
  - tracking(oc): eventos "Tracking OC Transportadora" (ID_ESTADO_OC, DESCRIPCION_ESTADO_OC,
    FECHA_EVENTO "dd/mm/aaaa hh:mm:ss", ...), del mas nuevo al mas viejo.
  - recibos(oc): filas de Recibo Sodimac (fechaRecibo, sesionRecibo, cantidadPedida,
    cantidadRecibida, novedades, ...).
"""
import json
import logging
import time
from pathlib import Path

logger = logging.getLogger(__name__)

HUB_HOME = "https://hub.homecenter.co/hub/home"
API_HOST = "apim-prod-proxy.sodhc.co"
APP_ORDENES = ("Gestión De Órdenes", "/apps/oc/")
APP_RECIBO = ("Recibo Sodimac", "/apps/recibo_sodimac/")
MAX_OC_POR_CONSULTA = 50
# Copia, dentro de cada pagina del HUB, las respuestas del API que la propia pagina recibe
# (window.__hubLog). Asi el agente no depende de que el navegador le entregue el cuerpo de la
# respuesta por otra via (fallo visto el 2026-12-01 con el iframe del HUB). Solo lee.
INIT_JS = r"""(() => {
  if (window.__hubHook) return; window.__hubHook = true; window.__hubLog = [];
  const guardar = (u, t) => { if (String(u).includes('apim-prod-proxy')) window.__hubLog.push({u: String(u), t: t || ''}); };
  const o = XMLHttpRequest.prototype.open, s = XMLHttpRequest.prototype.send;
  XMLHttpRequest.prototype.open = function (m, u) { this.__u = u; return o.apply(this, arguments); };
  XMLHttpRequest.prototype.send = function () {
    const x = this; this.addEventListener('loadend', () => { try { guardar(x.__u, x.responseText); } catch (e) {} });
    return s.apply(this, arguments);
  };
  if (window.fetch) { const f = window.fetch; window.fetch = async function (u, opt) {
    const r = await f.apply(this, arguments);
    try { const url = (u && u.url) || u; if (String(url).includes('apim-prod-proxy')) guardar(url, await r.clone().text()); } catch (e) {}
    return r; }; }
})();"""


class HubError(Exception):
    pass


class HubSodimac:
    def __init__(self, perfil_dir, headless: bool = False, espera_login_seg: int = 600, carpeta_debug=None):
        self.perfil_dir = Path(perfil_dir)
        self.carpeta_debug = Path(carpeta_debug) if carpeta_debug else None
        self.headless = headless
        self.espera_login_seg = espera_login_seg
        self._pw = self.ctx = self.page = None
        self._resp, self._json, self._fallos = [], {}, {}

    # ------------------------------------------------------------ navegador
    def __enter__(self):
        self.abrir()
        return self

    def __exit__(self, *exc):
        self.cerrar()

    def abrir(self):
        """Abre Edge oculto (si headless) con el perfil del HUB. Si la sesion guardada no alcanza
        y el HUB pide iniciar sesion, cierra el oculto y abre la ventana para que una persona ingrese."""
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as exc:
            raise HubError("Falta Playwright: ejecute 'pip install playwright' en el entorno del agente") from exc
        self._sync_playwright = sync_playwright
        self.perfil_dir.mkdir(parents=True, exist_ok=True)
        self._lanzar(self.headless)
        self.page.goto(HUB_HOME)
        if self.headless:
            if self._entrar_solo():
                print("Sesion del HUB iniciada (Edge trabajando oculto).", flush=True)
                return
            print("\n>>> El HUB pide iniciar sesion: se abre la ventana de Edge para ingresar.", flush=True)
            self.cerrar()
            self.headless = False
            self._lanzar(False)
            self.page.goto(HUB_HOME)
        self._esperar_login()

    def _lanzar(self, headless: bool):
        self._pw = self._sync_playwright().start()
        kw = dict(user_data_dir=str(self.perfil_dir), headless=headless,
                  viewport={"width": 1366, "height": 900}, locale="es-CO")

        def abrir_ctx(**extra):
            try:
                return self._pw.chromium.launch_persistent_context(channel="msedge", **kw, **extra)
            except Exception as exc:  # noqa: BLE001 - sin Edge se intenta con el Chromium de Playwright
                logger.warning("No se pudo abrir Edge (%s); se intenta con Chromium", exc)
                try:
                    return self._pw.chromium.launch_persistent_context(**kw, **extra)
                except Exception as exc2:  # noqa: BLE001
                    raise HubError("No se pudo abrir el navegador. Instale Edge o ejecute "
                                   "'python -m playwright install chromium'.") from exc2

        self.ctx = abrir_ctx()
        if headless:   # el navegador oculto se anuncia como "Headless": se presenta como Edge normal
            try:
                pg = self.ctx.pages[0] if self.ctx.pages else self.ctx.new_page()
                ua = pg.evaluate("navigator.userAgent")
                if "Headless" in ua:
                    self.ctx.close()
                    self.ctx = abrir_ctx(user_agent=ua.replace("Headless", ""))
            except HubError:
                raise
            except Exception:  # noqa: BLE001 - si no se puede, sigue con el agente original
                pass
        self.ctx.add_init_script(INIT_JS)
        self.ctx.on("response", self._guardar_respuesta)
        self.page = self.ctx.pages[0] if self.ctx.pages else self.ctx.new_page()
        self.page.set_default_timeout(30000)

    def _entrar_solo(self, espera_seg: int = 60) -> bool:
        """Con el navegador oculto: entra si el perfil recuerda la sesion (sin que nadie escriba nada)."""
        self.page.wait_for_timeout(4000)
        if self._logueado():
            return True
        try:
            self.page.get_by_role("button", name="Ingresar").click(timeout=8000)
        except Exception:  # noqa: BLE001
            pass
        fin = time.time() + espera_seg
        while time.time() < fin:
            if self._logueado():
                return True
            self.page.wait_for_timeout(2000)
        return False

    def cerrar(self):
        for f in (lambda: self.ctx and self.ctx.close(), lambda: self._pw and self._pw.stop()):
            try:
                f()
            except Exception:  # noqa: BLE001
                pass
        self.ctx = self._pw = self.page = None

    def _guardar_respuesta(self, resp):
        if API_HOST in resp.url:
            self._resp.append(resp)

    def _logueado(self) -> bool:
        try:
            return "/hub/" in self.page.url and self.page.get_by_text("Aplicaciones", exact=True).count() > 0
        except Exception:  # noqa: BLE001
            return False

    def _esperar_login(self):
        self.page.wait_for_timeout(4000)
        if self._logueado():
            return
        try:   # abre la ventana del sistema de identidad; si el perfil recuerda la sesion, entra solo
            self.page.get_by_role("button", name="Ingresar").click(timeout=8000)
        except Exception:  # noqa: BLE001
            pass
        limite = self.espera_login_seg
        print(f"\n>>> Si se abrio la ventana de ingreso del HUB, inicie sesion ahi "
              f"(espero hasta {limite // 60} min)...", flush=True)
        fin = time.time() + limite
        while time.time() < fin:
            if self._logueado():
                print("Sesion del HUB iniciada.", flush=True)
                return
            self.page.wait_for_timeout(2000)
        raise HubError("No se pudo iniciar sesion en el HUB (nadie completo el ingreso o el HUB pidio "
                       "verificacion). No se consulto nada.")

    # ------------------------------------------------------------ utilidades
    def _app(self, nombre: str, fragmento: str, intentos: int = 3):
        """Abre una aplicacion del HUB desde el menu Aplicaciones y devuelve su iframe.
        El HUB a veces se queda cargando: espera hasta 90 s y, si no abre, recarga el HUB y reintenta."""
        p = self.page
        for intento in range(1, intentos + 1):
            if "/hub/" not in p.url or intento > 1:
                p.goto(HUB_HOME)
                p.wait_for_timeout(4000)
            try:
                p.get_by_text("Aplicaciones", exact=True).first.click()
                p.locator("a.items-menu-list", has_text=nombre).first.click()
            except Exception as exc:  # noqa: BLE001 - menu aun sin cargar: siguiente intento
                print(f"  HUB: no se pudo abrir el menu ({type(exc).__name__}); intento {intento}/{intentos}", flush=True)
                continue
            for _ in range(180):          # hasta 90 s para que aparezca el iframe de la aplicacion
                fr = next((f for f in p.frames if fragmento in f.url), None)
                if fr:
                    try:
                        fr.wait_for_load_state("domcontentloaded")
                        fr.wait_for_selector("button", timeout=60000)
                    except Exception:  # noqa: BLE001
                        pass
                    p.wait_for_timeout(2000)
                    return fr
                p.wait_for_timeout(500)
            if intento < intentos:
                print(f"  HUB: '{nombre}' no cargo en 90 s; se recarga el HUB (intento {intento + 1}/{intentos})", flush=True)
        raise HubError(f"No abrio la aplicacion '{nombre}' del HUB despues de {intentos} intentos "
                       "(el HUB se quedo cargando). Intente de nuevo en unos minutos.")

    def _frame(self, app):
        """Iframe de la aplicacion, reabriendola si el HUB ya muestra otra."""
        fr = self._frames.get(app[1]) if hasattr(self, "_frames") else None
        if fr is None or fr.is_detached() or app[1] not in fr.url:
            self._frames = getattr(self, "_frames", {})
            fr = self._frames[app[1]] = self._app(*app)
        return fr

    def _parsed(self, i):
        """JSON de la respuesta i (None si aun no se puede leer; se reintenta hasta 3 veces)."""
        if i in self._json:
            return self._json[i]
        try:
            self._json[i] = self._resp[i].json()
            return self._json[i]
        except Exception:  # noqa: BLE001
            self._fallos[i] = self._fallos.get(i, 0) + 1
            if self._fallos[i] >= 3:
                self._json[i] = None
            return None

    @staticmethod
    def _log_len(fr) -> int:
        try:
            return fr.evaluate("window.__hubLog ? window.__hubLog.length : 0")
        except Exception:  # noqa: BLE001
            return 0

    def _marca(self, fr):
        return (len(self._resp), self._log_len(fr))

    def _esperar(self, fr, marca, cond, timeout: int = 60):
        """Espera una respuesta del API posterior a 'marca' que cumpla cond(url, json). La busca en
        la copia que guarda la pagina (window.__hubLog) y, de respaldo, en las respuestas del navegador."""
        desde_resp, desde_log = marca
        fin = time.time() + timeout
        while time.time() < fin:
            try:
                nuevas = fr.evaluate("(i) => (window.__hubLog || []).slice(i).map(x => [x.u, x.t])", desde_log)
            except Exception:  # noqa: BLE001
                nuevas = []
            for url, texto in nuevas:
                try:
                    j = json.loads(texto)
                except ValueError:
                    continue
                if cond(url, j):
                    return j
            for i in range(desde_resp, len(self._resp)):
                j = self._parsed(i)
                if j is not None and cond(self._resp[i].url, j):
                    return j
            self.page.wait_for_timeout(700)
        return None

    def _captura(self, nombre: str):
        """Guarda una imagen de la pantalla para diagnosticar (logs/)."""
        if not self.carpeta_debug:
            return None
        try:
            ruta = self.carpeta_debug / f"{nombre}_{time.strftime('%Y%m%d_%H%M%S')}.png"
            self.page.screenshot(path=str(ruta), full_page=True)
            return ruta
        except Exception:  # noqa: BLE001
            return None

    @staticmethod
    def _filas(j, campo):
        v = j.get("Value") if isinstance(j, dict) else None
        return v if isinstance(v, list) and v and isinstance(v[0], dict) and campo in v[0] else None

    def _ir_a_filtros(self, fr):
        """Deja Gestion de Ordenes en la pestana Filtros (con el campo de OC visible) y devuelve el iframe.
        Despues de una consulta el HUB queda en 'Ordenes de Compra': se vuelve con la ruta, con la
        pestana Filtros o, si nada funciona, reabriendo la aplicacion."""
        sel = 'input[formcontrolname="ORDEN"]'
        primero = getattr(self, "_modo_filtros", "ruta")      # la forma que funciono la ultima vez va primero
        orden = [primero] + [x for x in ("ruta", "pestana") if x != primero] + ["reabrir", "pestana"]
        for paso in orden:
            try:
                if paso == "ruta":
                    fr.evaluate("location.hash = '#/home'")
                elif paso == "pestana":
                    fr.get_by_text("Filtros", exact=True).first.click(timeout=10000)
                else:
                    print("  HUB: no aparece el campo de OC; se reabre Gestion de Ordenes", flush=True)
                    fr = self._frames[APP_ORDENES[1]] = self._app(*APP_ORDENES)
                fr.locator(sel).first.wait_for(state="visible", timeout=30000 if paso == "reabrir" else 15000)
                self.page.wait_for_timeout(800)
                if paso != "reabrir":
                    self._modo_filtros = paso
                return fr
            except HubError:
                raise
            except Exception:  # noqa: BLE001 - siguiente forma de volver a Filtros
                continue
        raise HubError("Gestion de Ordenes no muestra el campo para escribir las OC (pestana Filtros)")

    def _consultar_ordenes(self, fr, ocs):
        fr = self._ir_a_filtros(fr)
        fr.locator('input[formcontrolname="ORDEN"]').first.fill(",".join(str(o) for o in ocs))
        marca = self._marca(fr)
        fr.locator("button", has_text="Consultar").first.click()
        j = self._esperar(fr, marca, lambda u, j: u.endswith("/ProFncStoreProcedureTagDt")
                          and self._filas(j, "PMG_PO_NUMBER") is not None, timeout=90)
        return self._filas(j, "PMG_PO_NUMBER") or [] if j else []

    # ------------------------------------------------------------ consultas
    def ordenes(self, ocs) -> dict:
        """OC (str) -> registro de Gestion de Ordenes. Las que el HUB no encuentra no aparecen."""
        fr = self._frame(APP_ORDENES)
        res, ocs = {}, [str(o) for o in ocs]
        for i in range(0, len(ocs), MAX_OC_POR_CONSULTA):
            lote = ocs[i:i + MAX_OC_POR_CONSULTA]
            filas = self._consultar_ordenes(fr, lote)
            fr = self._frames.get(APP_ORDENES[1], fr)
            if not filas:   # un reintento, reabriendo la aplicacion
                print("  HUB: la consulta no devolvio ordenes; se reintenta...", flush=True)
                fr = self._frames[APP_ORDENES[1]] = self._app(*APP_ORDENES)
                filas = self._consultar_ordenes(fr, lote)
                if not filas:
                    ruta = self._captura("hub_sin_ordenes")
                    print(f"  HUB: tampoco en el reintento{f' (pantalla guardada en {ruta})' if ruta else ''}", flush=True)
            for f in filas:
                res[str(int(f["PMG_PO_NUMBER"]))] = f
            print(f"  HUB ordenes: {min(i + len(lote), len(ocs))}/{len(ocs)} consultadas, "
                  f"{len(res)} encontradas", flush=True)
        return res

    def tracking(self, oc) -> list:
        """Eventos de tracking de la OC (del mas nuevo al mas viejo). [] si no hay o no cargan."""
        fr = self._frame(APP_ORDENES)
        oc = str(oc)
        if not self._consultar_ordenes(fr, [oc]):
            return []
        fr = self._frames.get(APP_ORDENES[1], fr)
        self.page.wait_for_timeout(1500)
        marca = self._marca(fr)
        try:   # el numero de la OC en la lista de resultados abre el tracking
            fr.get_by_text(oc, exact=True).first.click(timeout=10000)
        except Exception:  # noqa: BLE001 - p. ej. ordenes Mkp: el numero va dentro de otro texto
            try:
                fr.get_by_text(oc).first.click(timeout=5000)
            except Exception as exc:  # noqa: BLE001
                ruta = self._captura(f"hub_tracking_{oc}")
                raise HubError(f"no se encontro la OC {oc} para abrir su tracking"
                               + (f" (pantalla en {ruta})" if ruta else "")) from exc
        j = self._esperar(fr, marca, lambda u, j: u.endswith("/ProFncStoreProcedureTagDt")
                          and self._filas(j, "ID_ESTADO_OC") is not None, timeout=20)
        return self._filas(j, "ID_ESTADO_OC") or [] if j else []

    def recibos(self, oc) -> list:
        """Filas de Recibo Sodimac para la OC ([] si aun no hay recibo)."""
        fr = self._frame(APP_RECIBO)
        oc = str(oc)
        fr.locator('input[formcontrolname="ordenCompra"]').fill(oc)
        marca = self._marca(fr)
        fr.locator("button", has_text="Consultar").first.click()
        j = self._esperar(fr, marca, lambda u, j: "ObtenerResumenEntregas" in u and f"ordenCompra={oc}" in u, timeout=45)
        if j is None:
            raise HubError(f"Recibo Sodimac no respondio para la OC {oc}")
        return j.get("result") or []
