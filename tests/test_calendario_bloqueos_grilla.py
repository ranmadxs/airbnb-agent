"""La grilla del calendario solo muestra reservas, no bloqueos.

Los bloqueos siguen existiendo en el panel de ocupación, pero ya no se
pintan como días gris oscuro ni tienen leyenda propia en la grilla.
"""
from __future__ import annotations

from pathlib import Path


def test_grilla_no_pinta_bloqueos_ni_leyenda(app_module, flask_client):
    app_module.db_service.obtener_eventos_formato_ical.return_value = []

    resp = flask_client.get("/")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)

    assert 'class="legend-color blocked"' not in html
    assert ">Bloqueado<" not in html
    assert "cell.classList.add('blocked')" not in html

    css = (Path(__file__).resolve().parents[1] / "airbnb_agent/static/css/style.css").read_text()
    assert ".day-cell.blocked" not in css
    assert ".legend-color.blocked" not in css
