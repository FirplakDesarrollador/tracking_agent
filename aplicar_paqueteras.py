"""Aplica en SAP TODO lo revisado (Logistica, 2026-11-30): un solo plan y una sola confirmacion.

  1. OLA y Blu (aplicar_pods): estados, fecha real, novedades, remisiones (POD), U_FechaRetPOD, U_POD.
  2. SODIMAC (aplicar_sodimac): estados de Envia y DIC desde el HUB, fecha real, novedades y
     Referencia Recepcion (Aviso de Recibo) de todas las entregas de SODIMAC.
Muestra los dos planes y solo escribe si se confirma con SI. Cada parte deja su registro en logs/.
Viene despues de revisar_paqueteras.bat.
"""
import aplicar_pods
import aplicar_sodimac
import config
from sap_client import SAPClient


def main():
    sap = SAPClient(config.SAP_BASE_URL, config.SAP_COMPANY_DB, config.SAP_USERNAME, config.SAP_PASSWORD, config.SAP_VERIFY_SSL)
    sap.login()
    try:
        print("===== 1/2 OLA y Blu: estados, remisiones y U_POD =====", flush=True)
        pods = aplicar_pods.planear(sap)
        aplicar_pods.mostrar(pods)
        print("\n===== 2/2 SODIMAC: Envia, DIC y Referencia Recepcion =====", flush=True)
        sodi = aplicar_sodimac.planear(sap)
        aplicar_sodimac.mostrar(sodi)
        total = len(pods["plan"]) + len(sodi["plan"])
        print(f"\nTOTAL: {total} entregas con cambios ({len(pods['plan'])} OLA/Blu + {len(sodi['plan'])} SODIMAC)")
        if total and input("\nEscriba SI para escribir TODO en SAP (cualquier otra cosa cancela): ").strip().upper() == "SI":
            errores = aplicar_pods.ejecutar(sap, pods) if pods["plan"] else 0
            if not pods["plan"] and not pods["solo"] and pods["abiertas"]:
                aplicar_pods.avisos_pod.actualizar(pods["avisos"], list(pods["abiertas"].values()))
            errores += aplicar_sodimac.ejecutar(sap, sodi) if sodi["plan"] else 0
            print(f"\nListo. Errores: {errores}.")
        else:
            print("Cancelado. No se escribio nada en SAP." if total else "No hay nada que escribir.")
    finally:
        sap.logout()


if __name__ == "__main__":
    main()
