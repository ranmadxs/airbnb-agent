"""Tests del deep link ranking → calendario.

El ranking enlaza cada mes a `/?year=YYYY&month=M`. El servidor debe
renderizar ese mes (título, grilla y estado JS) en vez del mes actual.
"""
from __future__ import annotations

import re


def _estado_navegacion(html: str) -> tuple[int, int]:
    match = re.search(
        r"let currentYear = (\d+);\s*let currentMonth = (\d+);",
        html,
    )
    assert match, "No se encontró el estado de navegación en el HTML"
    return int(match.group(1)), int(match.group(2))


class TestDeepLinkMesCalendario:
    def test_year_month_lleva_al_mes_pedido(self, app_module, flask_client):
        app_module.db_service.obtener_eventos_formato_ical.return_value = []

        resp = flask_client.get("/?year=2026&month=1")
        html = resp.get_data(as_text=True)

        assert resp.status_code == 200
        assert _estado_navegacion(html) == (2026, 1)
        assert "Enero 2026" in html

    def test_permite_anios_fuera_del_rango_anterior(self, app_module, flask_client):
        app_module.db_service.obtener_eventos_formato_ical.return_value = []

        resp = flask_client.get("/?year=2030&month=3")
        html = resp.get_data(as_text=True)

        assert resp.status_code == 200
        assert _estado_navegacion(html) == (2030, 3)
        assert "Marzo 2030" in html

    def test_parametros_invalidos_caen_al_mes_actual(self, app_module, flask_client):
        app_module.db_service.obtener_eventos_formato_ical.return_value = []
        mes_actual = _estado_navegacion(flask_client.get("/").get_data(as_text=True))

        for query in (
            "/?year=0&month=1",
            "/?year=2026&month=13",
            "/?year=abc&month=1",
            "/?year=2026",
            "/?month=1",
        ):
            html = flask_client.get(query).get_data(as_text=True)
            assert _estado_navegacion(html) == mes_actual, query
