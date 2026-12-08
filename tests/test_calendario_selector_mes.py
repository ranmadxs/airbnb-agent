"""Tests del selector rápido de mes/año en los calendarios.

El selector se renderiza desde el servidor (Jinja) y su interacción se
resuelve en JS. Aquí verificamos que ambas páginas lo incluyan completo:
botón del título, panel, input de año y los 12 meses en español.
"""
from __future__ import annotations

MESES_ABREV = [
    "Ene",
    "Feb",
    "Mar",
    "Abr",
    "May",
    "Jun",
    "Jul",
    "Ago",
    "Sep",
    "Oct",
    "Nov",
    "Dic",
]


def _assert_selector_mes_anio(html: str) -> None:
    # Botón que abre el panel desde el título del mes.
    assert 'id="month-title-btn"' in html
    assert 'aria-haspopup="dialog"' in html
    assert 'aria-expanded="false"' in html
    assert 'aria-controls="month-picker"' in html

    # Panel con año editable y grilla de meses.
    assert 'id="month-picker"' in html
    assert 'role="dialog"' in html
    assert 'id="month-picker-year"' in html
    assert 'id="month-picker-year-prev"' in html
    assert 'id="month-picker-year-next"' in html
    assert 'id="month-picker-grid"' in html

    # Los 12 meses, abreviados en español y con su número para el JS.
    assert html.count('class="month-picker-month"') == 12
    for numero, mes in enumerate(MESES_ABREV, start=1):
        assert f'data-month="{numero}"' in html
        assert f">{mes}</button>" in html


class TestSelectorMesAnio:
    def test_calendario_principal_incluye_selector(self, app_module, flask_client):
        app_module.db_service.obtener_eventos_formato_ical.return_value = []

        resp = flask_client.get("/")

        assert resp.status_code == 200
        _assert_selector_mes_anio(resp.get_data(as_text=True))

    def test_calendario_tinaja_incluye_selector(self, app_module, flask_client):
        app_module.db_service.obtener_eventos_formato_ical.return_value = []

        resp = flask_client.get("/tinaja")

        assert resp.status_code == 200
        _assert_selector_mes_anio(resp.get_data(as_text=True))
