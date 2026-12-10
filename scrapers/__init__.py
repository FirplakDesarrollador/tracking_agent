"""Registro de scrapers por transportador.

La importacion de Blu Logistics es perezosa porque su scraper puede
depender de Playwright, que es una dependencia pesada y opcional.
"""
from scrapers.base import CourierScraper, TrackingResult
from scrapers.ola import OlaScraper

SCRAPERS_BY_TRANSPORTADOR = {
    "OLA": OlaScraper,
}


def get_scraper(transportador: str) -> CourierScraper:
    if transportador == "Blu Logistics":
        from scrapers.blu_logistics import BluLogisticsScraper

        return BluLogisticsScraper()

    scraper_cls = SCRAPERS_BY_TRANSPORTADOR.get(transportador)
    if not scraper_cls:
        raise ValueError(f"No hay scraper registrado para el transportador '{transportador}'")
    return scraper_cls()
