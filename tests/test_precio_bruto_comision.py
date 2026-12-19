"""Precio neto, valor bruto y comisión (%) en reservas.

Reglas:
- Precio = Bruto * (1 - comisión/100).
- Comisión por defecto: Booking 15%, Airbnb 15,5% (editable).
- `precio_bruto` y `comision_porcentaje` son atributos opcionales en MongoDB;
  las pantallas existentes siguen mostrando solo `precio`.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from airbnb_agent.services.database import DatabaseService

pytestmark = pytest.mark.filterwarnings("ignore::DeprecationWarning")

REPO_ROOT = Path(__file__).resolve().parent.parent
JS_PRECIO = REPO_ROOT / "airbnb_agent" / "static" / "js" / "reserva_precio.js"
TEMPLATE_CALENDAR = REPO_ROOT / "airbnb_agent" / "templates" / "calendar.html"


def make_db(monkeypatch):
    svc = DatabaseService.__new__(DatabaseService)
    svc.uri = ""
    svc.client = None
    svc.db = None
    svc.db_bci = None
    svc.reservas = MagicMock()
    svc.dias = MagicMock()
    svc.connected = False
    monkeypatch.setattr(svc, "connect", lambda: True)
    monkeypatch.setattr(svc, "_actualizar_dias_reserva", lambda *a, **kw: None)
    return svc


def _datos_base(**overrides):
    data = {
        "event_start": "2030-06-10",
        "event_end": "2030-06-12",
        "estado": "reservado",
        "precio": 100_000,
    }
    data.update(overrides)
    return data


class TestCalculosPrecio:
    def test_comision_por_canal_y_formulas(self):
        if not JS_PRECIO.exists():
            pytest.fail("Falta airbnb_agent/static/js/reserva_precio.js")
        if shutil.which("node") is None:
            pytest.skip("node no disponible")

        script = JS_PRECIO.read_text(encoding="utf-8") + """
const out = {
  booking: comisionPorCanal('booking'),
  airbnb: comisionPorCanal('airbnb'),
  admin: comisionPorCanal('admin'),
  bruto15: calcularBruto(100000, 15),
  precio15: calcularPrecio(100000, 15),
  ida15: calcularPrecio(117647, 15),
  bruto155: calcularBruto(100000, 15.5),
  precio155: calcularPrecio(100000, 15.5),
  comisionDerivada: calcularComisionPorcentaje(117647, 100000),
  invalida: calcularBruto(100000, 100),
  vacia: calcularPrecio(100000, ''),
};
console.log(JSON.stringify(out));
"""
        proc = subprocess.run(
            ["node", "-e", script],
            capture_output=True,
            text=True,
            check=True,
        )
        out = json.loads(proc.stdout)
        assert out["booking"] == 15
        assert out["airbnb"] == 15.5
        assert out["admin"] is None
        assert out["bruto15"] == 117647
        assert out["precio15"] == 85000
        assert out["ida15"] == 100000
        assert out["bruto155"] == 118343
        assert out["precio155"] == 84500
        assert out["comisionDerivada"] == 15
        assert out["invalida"] is None
        assert out["vacia"] is None


class TestBackendPrecioBrutoComision:
    def test_reserva_to_json_expone_campos_opcionales(self, app_module):
        con_datos = app_module._reserva_to_json({
            "precio": 100_000,
            "precio_bruto": 117_647,
            "comision_porcentaje": 15,
        })
        assert con_datos["precio"] == 100_000
        assert con_datos["precio_bruto"] == 117_647
        assert con_datos["comision_porcentaje"] == 15

        sin_datos = app_module._reserva_to_json({"precio": 100_000})
        assert sin_datos["precio"] == 100_000
        assert sin_datos["precio_bruto"] is None
        assert sin_datos["comision_porcentaje"] is None

    def test_api_guardar_envia_campos_opcionales(
        self, app_module, logged_in_flask_client
    ):
        app_module.db_service.guardar_reserva_manual.return_value = {
            "success": True, "id": "r1",
        }
        r = logged_in_flask_client.post(
            "/api/reserva/guardar",
            json={
                "event_start": "2030-06-10",
                "event_end": "2030-06-12",
                "estado": "reservado",
                "precio": 100_000,
                "precio_bruto": 117_647,
                "comision_porcentaje": 15,
            },
        )
        assert r.status_code == 200
        datos = app_module.db_service.guardar_reserva_manual.call_args.args[1]
        assert datos["precio_bruto"] == 117_647
        assert datos["comision_porcentaje"] == 15

    def test_api_guardar_sin_campos_opcionales_no_falla(
        self, app_module, logged_in_flask_client
    ):
        app_module.db_service.guardar_reserva_manual.return_value = {
            "success": True, "id": "r2",
        }
        r = logged_in_flask_client.post(
            "/api/reserva/guardar",
            json={
                "event_start": "2030-06-10",
                "event_end": "2030-06-12",
                "estado": "reservado",
                "precio": 100_000,
            },
        )
        assert r.status_code == 200
        datos = app_module.db_service.guardar_reserva_manual.call_args.args[1]
        assert "precio_bruto" not in datos
        assert "comision_porcentaje" not in datos

    def test_guardar_reserva_manual_persiste_y_omite_opcionales(self, monkeypatch):
        svc = make_db(monkeypatch)
        insertados = []

        def fake_insert(doc):
            insertados.append(dict(doc))
            return MagicMock(inserted_id="abc")

        svc.reservas.insert_one.side_effect = fake_insert

        res = svc.guardar_reserva_manual(
            "",
            _datos_base(
                precio_bruto=117_647,
                comision_porcentaje=15,
            ),
            audit=None,
        )
        assert res["success"] is True
        assert insertados[-1]["precio_bruto"] == 117_647
        assert insertados[-1]["comision_porcentaje"] == 15

        svc.guardar_reserva_manual("", _datos_base(), audit=None)
        assert "precio_bruto" not in insertados[-1]
        assert "comision_porcentaje" not in insertados[-1]


class TestModalPrecioBrutoComision:
    def test_modal_incluye_inputs_y_conecta_helpers(self):
        html = TEMPLATE_CALENDAR.read_text(encoding="utf-8")
        assert 'id="reserva-precio-bruto"' in html
        assert 'id="reserva-comision"' in html
        assert html.index('id="reserva-precio-bruto"') < html.index('id="reserva-precio"')
        assert html.index('id="reserva-comision"') < html.index('id="reserva-precio"')
        assert "Valor Bruto" in html
        assert "Comisión (%)" in html
        assert "js/reserva_precio.js" in html
        assert "precio_bruto" in html
        assert "comision_porcentaje" in html
        assert "recalcularReservaPorPrecio" in html
        assert "recalcularReservaPorBruto" in html
        assert "recalcularReservaPorComision" in html
        assert "sugerirComisionReserva" in html
