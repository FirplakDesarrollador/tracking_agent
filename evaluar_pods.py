"""VALIDACION de la lectura de POD con IA (solo lectura: no escribe en SAP).

Lee con la API de Anthropic las remisiones de revision_pods/ (POD_Remision_<DocNum>.pdf) que ya
tienen decision en decisiones_pod.csv (revision visual hecha por Claude en el chat con las reglas
de Logistica) y compara: U_POD 2/3 y novedad en el POD. Sirve para medir si la IA automatica
decide igual antes de activarla en el agente.

Salida: evaluacion_ia_pods.csv (se abre con Excel) y un resumen en pantalla.
Uso: evaluar_pods.bat                     -> todas
     evaluar_pods_diferencias.bat         -> solo las que en la ultima validacion no coincidieron
                                             o dieron error (mas rapido y barato)
     python evaluar_pods.py 10            -> solo las 10 primeras
"""
import csv
import json
import sys

import config  # carga .env
from lector_pod import MODELO, LectorPODError, leer_pod

args = sys.argv[1:]
solo_diferencias = "diferencias" in args
limite = next((int(a) for a in args if a.isdigit()), None)
with open(config.BASE_DIR / "decisiones_pod.csv", newline="", encoding="utf-8-sig") as fh:
    decisiones = [d for d in csv.DictReader(fh, delimiter=";") if d.get("U_POD_decision") in ("2", "3")]
carpeta = config.BASE_DIR / "revision_pods"
casos = [d for d in decisiones if (carpeta / f"POD_Remision_{d['DocNum']}.pdf").exists()]
salida = config.BASE_DIR / "evaluacion_ia_pods.csv"
if solo_diferencias and salida.exists():
    with open(salida, newline="", encoding="utf-8-sig") as fh:
        repetir = {f["DocNum"] for f in csv.DictReader(fh, delimiter=";")
                   if f.get("Coincide_U_POD") != "SI" or f.get("Coincide_novedad") != "SI"}
    casos = [d for d in casos if d["DocNum"] in repetir]
    salida = config.BASE_DIR / "evaluacion_ia_pods_diferencias.csv"
casos = casos[:limite]
print(f"Modelo: {MODELO} | remisiones a comparar: {len(casos)}\n", flush=True)

filas, tok_in, tok_out = [], 0, 0
for i, d in enumerate(casos, 1):
    docnum = d["DocNum"]
    fila = {"DocNum": docnum, "Cliente": d.get("Cliente"), "Revision_U_POD": d["U_POD_decision"],
            "Revision_motivo": d.get("Motivo"), "Revision_novedad": d.get("Estado_por_POD") or ""}
    try:
        res = leer_pod((carpeta / f"POD_Remision_{docnum}.pdf").read_bytes(), int(docnum))
        tok_in += res["uso"].get("input_tokens", 0)
        tok_out += res["uso"].get("output_tokens", 0)
        fila["Tokens_entrada"] = res["uso"].get("input_tokens", 0)
        fila["Tokens_salida"] = res["uso"].get("output_tokens", 0)
        ia = res["decision"] or {}
        fila.update({
            "IA_U_POD": ia.get("U_POD_decision", ""), "IA_motivo": ia.get("Motivo") or res["error"] or "",
            "IA_novedad": ia.get("Estado_por_POD", ""), "IA_vol_novedad": ia.get("VolNovedad", ""),
            "IA_lectura": json.dumps(res["lectura"], ensure_ascii=False)[:1500]})
    except (LectorPODError, ValueError) as exc:
        fila["IA_motivo"] = f"ERROR: {exc}"
    fila["Coincide_U_POD"] = "SI" if fila.get("IA_U_POD") == d["U_POD_decision"] else "NO"
    fila["Coincide_novedad"] = "SI" if fila.get("IA_novedad", "") == fila["Revision_novedad"] else "NO"
    filas.append(fila)
    print(f"  {i}/{len(casos)} {docnum}: revision {d['U_POD_decision']} | IA {fila.get('IA_U_POD') or '-'}"
          f" {'' if fila['Coincide_U_POD'] == 'SI' else '<-- DIFERENTE'}", flush=True)

campos = ["DocNum", "Cliente", "Revision_U_POD", "IA_U_POD", "Coincide_U_POD", "Revision_motivo", "IA_motivo",
          "Revision_novedad", "IA_novedad", "IA_vol_novedad", "Coincide_novedad", "Tokens_entrada",
          "Tokens_salida", "IA_lectura"]
with open(salida, "w", newline="", encoding="utf-8-sig") as fh:
    w = csv.DictWriter(fh, fieldnames=campos, delimiter=";", extrasaction="ignore")
    w.writeheader()
    w.writerows(filas)

n = len(filas) or 1
ok = sum(1 for f in filas if f["Coincide_U_POD"] == "SI")
ia3_rev2 = sum(1 for f in filas if f["Revision_U_POD"] == "2" and f.get("IA_U_POD") == "3")
ia2_rev3 = sum(1 for f in filas if f["Revision_U_POD"] == "3" and f.get("IA_U_POD") == "2")
nov = sum(1 for f in filas if f["Coincide_novedad"] == "SI")
print(f"\nCoinciden en U_POD: {ok}/{len(filas)} ({100 * ok / n:.0f}%)")
print(f"  IA dice 2 Conforme donde la revision dijo 3 (el error mas delicado): {ia2_rev3}")
print(f"  IA dice 3 No Conforme donde la revision dijo 2: {ia3_rev2}")
print(f"Coinciden en novedad del POD: {nov}/{len(filas)}")
print(f"Tokens usados: entrada {tok_in:,} | salida {tok_out:,} | promedio por remision "
      f"{tok_in // n:,} + {tok_out // n:,} (para estimar el costo con la tarifa del modelo)")
print(f"Detalle: {salida}")
