"""Alojamientos + Booking: agrupación, sync y logos oficiales.

Reglas de negocio:
- Un alojamiento agrupa N calendarios (ej. Santiago Magno: Airbnb + Booking).
- Las reservas de Booking se guardan en MongoDB con source='booking',
  alojamiento_id y ical_uid; CLOSED se interpreta como reserva sólo si el
  calendario tiene booking_closed_es_reserva=True.
- Airbnb y Booking pueden solaparse en fechas: ambas reservas se conservan.
- Filtros/ranking/ingresos agrupan por alojamiento, no por calendario.
- Logos oficiales locales de Airbnb y Booking viven en resources/ y static/.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from airbnb_agent.services.airbnb_calendar import CalendarService
from airbnb_agent.services.database import DatabaseService

pytestmark = pytest.mark.filterwarnings("ignore::DeprecationWarning")


def make_db(monkeypatch):
    svc = DatabaseService.__new__(DatabaseService)
    svc.uri = ""
    svc.client = None
    svc.db = None
    svc.db_bci = None
    svc.reservas = None
    svc.dias = None
    svc.calendarios = MagicMock()
    svc.alojamientos = MagicMock()
    svc.connected = False
    monkeypatch.setattr(svc, "connect", lambda: True)
    return svc


def future(days_from_now: int) -> str:
    from airbnb_agent.services.time_utils import hoy_local
    return (hoy_local() + timedelta(days=days_from_now)).isoformat()


def make_dt(year, month, day):
    return SimpleNamespace(dt=datetime(year, month, day))


def make_event_component(**kwargs):
    data = {
        "dtstart": make_dt(2027, 1, 12),
        "dtend": make_dt(2027, 1, 19),
        "summary": "CLOSED - Not available",
        "description": "",
        "uid": "4be06f1135e6c33c3d99768a6cf949b0@booking.com",
    }
    data.update(kwargs)
    return SimpleNamespace(**{"get": lambda key, default=None: data.get(key, default)})


# ============================================================
# Alojamientos CRUD
# ============================================================
class TestAlojamientosDB:
    def test_guardar_alojamiento_genera_slug_y_valida_color(self, monkeypatch):
        svc = make_db(monkeypatch)
        svc.alojamientos.find_one.return_value = None
        svc.alojamientos.update_one.return_value = MagicMock(upserted_id=None)
        r = svc.guardar_alojamiento({"nombre": "Santiago Magno", "color": "#123456"})
        assert r["success"] is True
        assert r["alojamiento_id"] == "santiago_magno"
        args, _ = svc.alojamientos.update_one.call_args
        assert args[0] == {"alojamiento_id": "santiago_magno"}
        assert args[1]["$set"]["color"] == "#123456"
        assert args[1]["$set"]["nombre"] == "Santiago Magno"

    def test_guardar_alojamiento_requiere_nombre(self, monkeypatch):
        svc = make_db(monkeypatch)
        r = svc.guardar_alojamiento({"nombre": "  "})
        assert r["success"] is False

    def test_guardar_alojamiento_slug_duplicado_agrega_sufijo(self, monkeypatch):
        svc = make_db(monkeypatch)
        svc.alojamientos.find_one.side_effect = (
            lambda q: {"alojamiento_id": q["alojamiento_id"]}
            if q.get("alojamiento_id") == "casa_lago" else None
        )
        svc.alojamientos.update_one.return_value = MagicMock(upserted_id=None)
        r = svc.guardar_alojamiento({"nombre": "Casa Lago"})
        assert r["alojamiento_id"] == "casa_lago_2"

    def test_listar_alojamientos_devuelve_docs(self, monkeypatch):
        svc = make_db(monkeypatch)
        cursor = MagicMock()
        cursor.sort.return_value = [
            {"_id": "x", "alojamiento_id": "santiago_magno",
             "nombre": "Santiago Magno", "color": "#ff0000"},
        ]
        svc.alojamientos.find.return_value = cursor
        out = svc.listar_alojamientos()
        assert out == [{
            "alojamiento_id": "santiago_magno",
            "nombre": "Santiago Magno",
            "color": "#ff0000",
        }]

    def test_calendario_guarda_alojamiento_y_flag_booking(self, monkeypatch):
        svc = make_db(monkeypatch)
        svc.calendarios.find_one.return_value = None
        svc.calendarios.update_one.return_value = MagicMock(upserted_id=None)
        r = svc.guardar_calendario({
            "nombre": "Santiago Magno Booking",
            "source": "booking",
            "alojamiento_id": "santiago_magno",
            "booking_closed_es_reserva": True,
        })
        assert r["success"] is True
        args, _ = svc.calendarios.update_one.call_args
        guardado = args[1]["$set"]
        assert guardado["alojamiento_id"] == "santiago_magno"
        assert guardado["booking_closed_es_reserva"] is True

    def test_listar_calendarios_expone_alojamiento_id(self, monkeypatch):
        svc = make_db(monkeypatch)
        cursor = MagicMock()
        cursor.sort.return_value = [
            {"_id": "x", "calendario_id": "santiago_magno_booking",
             "nombre": "Santiago Magno Booking", "source": "booking",
             "url": "", "color": "", "alojamiento_id": "santiago_magno",
             "booking_closed_es_reserva": True},
            {"_id": "y", "calendario_id": "casa_lago",
             "nombre": "Casa Lago", "source": "airbnb",
             "url": "", "color": ""},
        ]
        svc.calendarios.find.return_value = cursor
        cals = {c["calendario_id"]: c for c in svc.listar_calendarios()}
        assert cals["santiago_magno_booking"]["alojamiento_id"] == "santiago_magno"
        assert cals["santiago_magno_booking"]["booking_closed_es_reserva"] is True
        # Backward compat: sin campo, el calendario es su propio alojamiento.
        assert cals["casa_lago"]["alojamiento_id"] == "casa_lago"


# ============================================================
# Parser iCal: Booking
# ============================================================
class TestBookingParser:
    @pytest.fixture
    def service(self):
        svc = CalendarService.__new__(CalendarService)
        svc.calendars = []
        svc.last_fetch = None
        svc.cached_events = []
        svc.status = {"global": {}, "per_calendar": {}}
        return svc

    def test_booking_closed_es_reserva_si_flag_activo(self, service):
        cfg = {
            "calendario_id": "santiago_magno_booking",
            "nombre": "Santiago Magno Booking",
            "source": "booking",
            "alojamiento_id": "santiago_magno",
            "booking_closed_es_reserva": True,
        }
        ev = service._parse_event(make_event_component(), cfg)
        assert ev["es_reserva"] is True
        assert ev["ical_uid"] == "4be06f1135e6c33c3d99768a6cf949b0@booking.com"
        assert ev["alojamiento_id"] == "santiago_magno"
        assert ev["source"] == "booking"
        assert ev["start"] == "2027-01-12"
        assert ev["end"] == "2027-01-19"

    def test_booking_closed_es_bloqueo_si_flag_inactivo(self, service):
        cfg = {
            "calendario_id": "otro_booking",
            "nombre": "Otro Booking",
            "source": "booking",
            "alojamiento_id": "otro",
            "booking_closed_es_reserva": False,
        }
        ev = service._parse_event(make_event_component(), cfg)
        assert ev["es_reserva"] is False

    def test_airbnb_reservada_sigue_siendo_reserva(self, service):
        cfg = {
            "calendario_id": "santiago_magno",
            "nombre": "Santiago Magno",
            "source": "airbnb",
            "alojamiento_id": "santiago_magno",
        }
        comp = make_event_component(
            summary="Reserved",
            description="Reservation URL: https://www.airbnb.com/reservations/HM123",
            uid="abc@airbnb.com",
        )
        ev = service._parse_event(comp, cfg)
        assert ev["es_reserva"] is True
        assert ev["ical_uid"] == "abc@airbnb.com"
        assert ev["alojamiento_id"] == "santiago_magno"

    def test_load_calendars_lee_alojamiento_y_flag_booking(self, service, monkeypatch):
        # Booking es solo otro canal más dentro de AIRBNB_CALENDAR_URL (sin
        # variable de entorno propia de Booking).
        monkeypatch.delenv("AIRBNB_CALENDAR_URL", raising=False)
        monkeypatch.setenv(
            "AIRBNB_CALENDAR_URL",
            '[{"nombre":"Santiago Magno Booking","source":"booking",'
            '"url":"https://ical.booking.com/v1/export?t=test",'
            '"alojamiento_id":"santiago_magno",'
            '"booking_closed_es_reserva":true}]',
        )
        cals = service._load_calendars()
        assert len(cals) == 1
        assert cals[0]["calendario_id"] == "santiago_magno_booking"
        # Sin variable propia de Booking, cada calendario legacy es su propio
        # alojamiento (alojamiento_id = calendario_id).
        assert cals[0]["alojamiento_id"] == "santiago_magno_booking"


# ============================================================
# Sync: guardar eventos Booking + solapamiento con Airbnb
# ============================================================
def setup_sync_mocks(svc):
    svc.connect = lambda: True
    svc.reservas = MagicMock()
    svc.dias = MagicMock()
    svc.reservas.update_many.return_value = MagicMock(modified_count=0)
    svc.dias.update_many.return_value = MagicMock(modified_count=0)
    dias_cursor = MagicMock()
    dias_cursor.__iter__ = lambda self: iter([])
    svc.dias.find.return_value = dias_cursor
    svc.dias.bulk_write.return_value = MagicMock()
    svc.dias.delete_many.return_value = MagicMock()
    svc.reservas.find_one.return_value = None
    cur = MagicMock()
    cur.__iter__ = lambda self: iter([])
    svc.reservas.find.return_value = cur
    svc.reservas.delete_many.return_value = MagicMock()
    captured = {}

    def fake_bulk_write(ops, *args, **kwargs):
        captured["ops"] = list(ops)
        res = MagicMock()
        res.upserted_count = len(captured["ops"])
        res.modified_count = 0
        return res

    svc.reservas.bulk_write.side_effect = fake_bulk_write
    return captured


def booking_event(start, end):
    return {
        "start": start,
        "end": end,
        "days": 7,
        "summary": "CLOSED - Not available",
        "reservation_url": None,
        "codigo_reserva": None,
        "source": "booking",
        "calendario_id": "santiago_magno_booking",
        "alojamiento_id": "santiago_magno",
        "ical_uid": "4be06f1135e6c33c3d99768a6cf949b0@booking.com",
        "es_reserva": True,
    }


def airbnb_event(start, end):
    return {
        "start": start,
        "end": end,
        "days": 7,
        "summary": "Reserved",
        "reservation_url": "https://www.airbnb.com/reservations/HM123",
        "codigo_reserva": "HM123",
        "source": "airbnb",
        "calendario_id": "santiago_magno",
        "alojamiento_id": "santiago_magno",
        "ical_uid": "abc@airbnb.com",
        "es_reserva": True,
    }


class TestBookingSync:
    def test_booking_closed_flag_se_guarda_como_reservado_en_mongo(self, monkeypatch):
        svc = make_db(monkeypatch)
        captured = setup_sync_mocks(svc)
        start, end = future(20), future(27)
        svc.guardar_eventos([booking_event(start, end)], audit={"user_origin": "t", "user_agent": "t"})
        ops = captured["ops"]
        assert len(ops) == 1
        doc = ops[0]._doc["$set"]
        assert doc["estado"] == "reservado"
        assert doc["source"] == "booking"
        assert doc["alojamiento_id"] == "santiago_magno"
        assert doc["ical_uid"] == "4be06f1135e6c33c3d99768a6cf949b0@booking.com"

    def test_booking_sin_flag_se_guarda_como_bloqueado(self, monkeypatch):
        svc = make_db(monkeypatch)
        captured = setup_sync_mocks(svc)
        start, end = future(20), future(27)
        ev = booking_event(start, end)
        ev["es_reserva"] = False
        svc.guardar_eventos([ev], audit={"user_origin": "t", "user_agent": "t"})
        ops = captured["ops"]
        assert len(ops) == 1
        doc = ops[0]._doc["$set"]
        assert doc["estado"] == "bloqueado"

    def test_airbnb_y_booking_solapados_se_guardan_ambos(self, monkeypatch):
        """Mismo alojamiento, mismas fechas, distinto canal: no se ocultan."""
        svc = make_db(monkeypatch)
        captured = setup_sync_mocks(svc)
        start, end = future(30), future(37)
        svc.guardar_eventos(
            [airbnb_event(start, end), booking_event(start, end)],
            audit={"user_origin": "t", "user_agent": "t"},
        )
        ops = captured["ops"]
        filtros = {(op._filter.get("source"), op._filter.get("calendario_id")) for op in ops}
        assert filtros == {
            ("airbnb", "santiago_magno"),
            ("booking", "santiago_magno_booking"),
        }


# ============================================================
# Agrupación por alojamiento en API/ranking/ingresos
# ============================================================
class TestAgrupacionAlojamiento:
    def test_api_calendarios_agrupa_santiago_en_un_solo_alojamiento(
        self, logged_in_flask_client, app_module, monkeypatch
    ):
        app_module.airbnb_service.calendars = [
            {"calendario_id": "santiago_magno", "nombre": "Santiago Magno",
             "source": "airbnb", "url": "", "alojamiento_id": "santiago_magno"},
            {"calendario_id": "santiago_magno_booking",
             "nombre": "Santiago Magno Booking", "source": "booking", "url": "",
             "alojamiento_id": "santiago_magno",
             "booking_closed_es_reserva": True},
        ]
        app_module.db_service.listar_calendarios.return_value = []
        app_module.db_service.listar_alojamientos.return_value = []
        app_module.db_service.connect.return_value = False
        r = logged_in_flask_client.get("/api/calendarios")
        assert r.status_code == 200
        data = r.get_json()
        aids = {c["calendario_id"]: c["alojamiento_id"] for c in data["configured"]}
        assert aids == {
            "santiago_magno": "santiago_magno",
            "santiago_magno_booking": "santiago_magno",
        }
        nombres = {c["calendario_id"]: c["alojamiento_nombre"]
                   for c in data["configured"]}
        assert nombres["santiago_magno_booking"] == "Santiago Magno"
        # Un alojamiento Santiago con sus dos calendarios anidados.
        santiago = [a for a in data["alojamientos"]
                    if a["alojamiento_id"] == "santiago_magno"]
        assert len(santiago) == 1
        assert set(santiago[0]["calendarios"]) == {
            "santiago_magno", "santiago_magno_booking",
        }

    def test_ingresos_por_alojamiento_suma_ambos_canales(self):
        from airbnb_agent.app import _calcular_ingresos_por_alojamiento

        events = [
            {"start": "2026-01-10", "end": "2026-01-12", "estado": "reservado",
             "precio": 100000, "extra_valor": 0,
             "calendario_id": "santiago_magno", "alojamiento_id": "santiago_magno"},
            {"start": "2026-01-11", "end": "2026-01-13", "estado": "reservado",
             "precio": 50000, "extra_valor": 10000,
             "calendario_id": "santiago_magno_booking",
             "alojamiento_id": "santiago_magno"},
        ]
        out = _calcular_ingresos_por_alojamiento(events, 2026, 1)
        assert out["santiago_magno"]["total"] == 160000
        assert out["santiago_magno"]["arriendo"] == 150000
        assert out["santiago_magno"]["tinaja"] == 10000

    def test_ranking_agrupa_por_alojamiento_y_suma_canales(
        self, logged_in_flask_client, app_module, monkeypatch
    ):
        app_module.airbnb_service.calendars = [
            {"calendario_id": "santiago_magno", "nombre": "Santiago Magno",
             "source": "airbnb", "url": "", "alojamiento_id": "santiago_magno"},
            {"calendario_id": "santiago_magno_booking",
             "nombre": "Santiago Magno Booking", "source": "booking", "url": "",
             "alojamiento_id": "santiago_magno"},
        ]
        app_module.db_service.listar_calendarios.return_value = []
        app_module.db_service.listar_alojamientos.return_value = []
        app_module.db_service.obtener_eventos_formato_ical.return_value = [
            {"start": "2026-01-10", "end": "2026-01-12", "estado": "reservado",
             "precio": 100000, "extra_valor": 0,
             "calendario_id": "santiago_magno", "alojamiento_id": "santiago_magno",
             "nombre_huesped": "A"},
            {"start": "2026-01-12", "end": "2026-01-15", "estado": "reservado",
             "precio": 50000, "extra_valor": 0,
             "calendario_id": "santiago_magno_booking",
             "alojamiento_id": "santiago_magno", "nombre_huesped": ""},
        ]
        app_module.db_service.obtener_pagos_arriendo_mes.return_value = []
        app_module.db_service.obtener_gastos_agregados_anio.return_value = {
            m: {"agua": 0, "internet": 0, "gasolina": 0, "aseo": 0,
                "otros": 0, "electricidad": 0}
            for m in range(1, 13)
        }
        r = logged_in_flask_client.get("/api/ranking?year=2026")
        assert r.status_code == 200
        top = r.get_json()["calendarios_top"]
        santiago = [c for c in top if c.get("alojamiento_id") == "santiago_magno"]
        assert len(santiago) == 1
        assert santiago[0]["ingresos"] == 150000
        assert santiago[0]["nombre"] == "Santiago Magno"


# ============================================================
# Logos oficiales locales
# ============================================================
class TestLogosCanales:
    def test_assets_oficiales_en_resources_y_static(self):
        for name in ("airbnb-logo.svg", "booking-logo.svg"):
            src = Path("resources") / name
            dst = Path("airbnb_agent/static/images/channels") / name
            assert src.is_file() and src.stat().st_size > 100
            assert dst.is_file() and dst.read_bytes() == src.read_bytes()

    def test_booking_icon_conserva_color_oficial(self):
        svg = Path("resources/booking-logo.svg").read_text(encoding="utf-8")
        assert "#003b95" in svg.lower() or "#00bafc" in svg.lower()
        assert "<script" not in svg.lower()

    def test_airbnb_belo_conserva_color_oficial(self):
        svg = Path("resources/airbnb-logo.svg").read_text(encoding="utf-8")
        assert "#FF5A5F" in svg
        assert "<script" not in svg.lower()

    def test_ui_usa_logos_locales_de_canal(self):
        html = Path("airbnb_agent/templates/calendar.html").read_text(encoding="utf-8")
        assert "images/channels/airbnb-logo.svg" in html or "channelLogoUrl" in html
        assert "images/channels/booking-logo.svg" in html or "channelLogoUrl" in html
        css = Path("airbnb_agent/static/css/style.css").read_text(encoding="utf-8")
        assert "pill-canal-logo" in css
        assert "pill-logo" in css


# ============================================================
# API de alojamientos y edición manual de reservas de canal
# ============================================================
class TestApiAlojamientosYReservaCanal:
    def test_api_crear_y_editar_alojamiento(
        self, logged_in_flask_client, app_module
    ):
        app_module.db_service.guardar_alojamiento.side_effect = [
            {"success": True, "alojamiento_id": "santiago_magno",
             "nombre": "Santiago Magno", "color": "#dc2626"},
            {"success": True, "alojamiento_id": "santiago_magno",
             "nombre": "Santiago Magno Centro", "color": "#2563eb"},
        ]
        r = logged_in_flask_client.post(
            "/api/alojamientos",
            json={"nombre": "Santiago Magno", "color": "#dc2626"},
        )
        assert r.status_code == 200
        assert r.get_json()["alojamiento"]["alojamiento_id"] == "santiago_magno"
        r2 = logged_in_flask_client.put(
            "/api/alojamientos/santiago_magno",
            json={"nombre": "Santiago Magno Centro", "color": "#2563eb"},
        )
        assert r2.status_code == 200
        assert r2.get_json()["nombre"] == "Santiago Magno Centro"
        assert app_module.db_service.guardar_alojamiento.call_args.kwargs["alojamiento_id"] == "santiago_magno"

    def test_api_no_elimina_alojamiento_con_calendarios(
        self, logged_in_flask_client, app_module
    ):
        app_module.db_service.contar_calendarios_alojamiento.return_value = 2
        r = logged_in_flask_client.delete("/api/alojamientos/santiago_magno")
        assert r.status_code == 400
        app_module.db_service.eliminar_alojamiento.assert_not_called()

    def test_api_elimina_alojamiento_vacio(
        self, logged_in_flask_client, app_module
    ):
        app_module.db_service.contar_calendarios_alojamiento.return_value = 0
        app_module.db_service.eliminar_alojamiento.return_value = True
        r = logged_in_flask_client.delete("/api/alojamientos/santiago_magno")
        assert r.status_code == 200
        assert r.get_json()["success"] is True

    def test_completar_reserva_booking_conserva_source_y_alojamiento(
        self, logged_in_flask_client, app_module
    ):
        app_module.airbnb_service.calendars = [
            {"calendario_id": "santiago_magno_booking",
             "nombre": "Santiago Magno Booking", "source": "booking",
             "url": "", "alojamiento_id": "santiago_magno"},
        ]
        app_module.db_service.obtener_reserva_por_id.return_value = {
            "source": "booking",
            "calendario_id": "santiago_magno_booking",
            "alojamiento_id": "santiago_magno",
        }
        app_module.db_service.guardar_reserva_manual.return_value = {
            "success": True, "id": "b1",
        }
        r = logged_in_flask_client.post(
            "/api/reserva/guardar",
            json={
                "id": "b1",
                "event_start": "2027-01-12",
                "event_end": "2027-01-19",
                "estado": "reservado",
                "calendario_id": "santiago_magno_booking",
                "nombre_huesped": "Huésped Booking",
                "precio": 250000,
            },
        )
        assert r.status_code == 200
        datos = app_module.db_service.guardar_reserva_manual.call_args.args[1]
        assert datos["source"] == "booking"
        assert datos["alojamiento_id"] == "santiago_magno"
        assert datos["calendario_id"] == "santiago_magno_booking"

    def test_proxima_estadia_es_una_por_alojamiento(self):
        from airbnb_agent.app import _ids_proximas_por_calendario
        events = [
            {"id": "airbnb", "start": "2099-01-10", "estado": "reservado",
             "calendario_id": "santiago_magno",
             "alojamiento_id": "santiago_magno"},
            {"id": "booking", "start": "2099-01-12", "estado": "reservado",
             "calendario_id": "santiago_magno_booking",
             "alojamiento_id": "santiago_magno"},
            {"id": "otro", "start": "2099-02-01", "estado": "reservado",
             "calendario_id": "casa_lago", "alojamiento_id": "casa_lago"},
        ]
        assert _ids_proximas_por_calendario(events, "2099-01-01") == {
            "airbnb", "otro",
        }


# ============================================================
# Una sola ventana de edición: alojamiento padre, calendarios adentro
# ============================================================
class TestEditorUnaVentana:
    def test_sin_ventana_separada_de_calendario(self):
        html = Path("airbnb_agent/templates/calendar.html").read_text(encoding="utf-8")
        css = Path("airbnb_agent/static/css/style.css").read_text(encoding="utf-8")
        assert 'id="calendario-modal"' not in html
        assert 'id="alojamiento-modal"' in html
        assert 'id="aloj-cal-editor"' in html
        assert "Este calendario pertenece a" in html
        assert 'id="cal-alojamiento-nombre"' not in html
        assert 'id="cal-color"' not in html
        assert "abrirModalCalendario" not in html
        assert "cerrarModalCalendario" not in html
        assert "abrirEditorCalendarioInline" in html
        assert "calendario-modal" not in css

    def test_filtro_solo_por_alojamiento(self):
        html = Path("airbnb_agent/templates/calendar.html").read_text(encoding="utf-8")
        assert 'data-cal-action="toggle-alojamiento"' in html
        assert 'data-cal-action="toggle"' not in html
        assert "action === 'toggle'" not in html

    def test_color_del_alojamiento_en_api_y_home(self):
        from airbnb_agent.app import _color_por_alojamiento
        cals = [
            {"calendario_id": "santiago_magno", "alojamiento_id": "santiago_magno",
             "color": "#2563eb"},
            {"calendario_id": "santiago_magno_booking",
             "alojamiento_id": "santiago_magno", "color": "#059669"},
            {"calendario_id": "casa_lago", "alojamiento_id": "casa_lago",
             "color": "#dc2626"},
        ]
        colores = _color_por_alojamiento(cals, [])
        # Booking asume el color del alojamiento (el del principal), no el propio.
        assert colores["santiago_magno"] == "#2563eb"
        assert colores["casa_lago"] == "#dc2626"
        # El color del documento del alojamiento manda sobre el del calendario.
        colores2 = _color_por_alojamiento(
            cals, [{"alojamiento_id": "santiago_magno", "color": "#7c3aed"}])
        assert colores2["santiago_magno"] == "#7c3aed"

    def test_nombre_alojamiento_estable_ante_rename_calendario(
        self, app_module, monkeypatch
    ):
        # Bug: renombrar un calendario cambiaba el chip del filtro porque el
        # nombre del alojamiento se derivaba del nombre del calendario.
        assert app_module._nombre_desde_alojamiento_id(
            "paraiso_estacion_2") == "Paraiso Estacion 2"
        app_module.airbnb_service.calendars = [
            {"calendario_id": "paraiso_estacion_2",
             "nombre": "Paraíso Estación Calendar22",  # nombre de calendario ya editado
             "source": "api" if False else "airbnb", "url": "",
             "alojamiento_id": "paraiso_estacion_2"},
        ]
        app_module.db_service.listar_calendarios.return_value = []
        app_module.db_service.listar_alojamientos.return_value = []
        alojamientos = app_module.obtener_todos_alojamientos()
        assert len(alojamientos) == 1
        # El chip/filtro usa el alojamiento, NO el nombre actual del calendario.
        assert alojamientos[0]["nombre"] == "Paraiso Estacion 2"
        assert "Calendar22" not in alojamientos[0]["nombre"]

    def test_asegurar_alojamiento_crea_doc_con_nombre_propio(self, monkeypatch):
        svc = make_db(monkeypatch)
        svc.alojamientos.find_one.return_value = None
        svc._asegurar_alojamiento(
            "santiago_magno",
            {"alojamiento_nombre": "Santiago Magno", "color": "#2563eb"},
        )
        svc.alojamientos.insert_one.assert_called_once()
        doc = svc.alojamientos.insert_one.call_args.args[0]
        assert doc["alojamiento_id"] == "santiago_magno"
        assert doc["nombre"] == "Santiago Magno"
        # Sin nombre en el payload: nombre estable desde el id (nunca el
        # nombre del calendario que se está guardando).
        svc.alojamientos.insert_one.reset_mock()
        svc._asegurar_alojamiento("casa_lago", {"color": "#dc2626"})
        doc2 = svc.alojamientos.insert_one.call_args.args[0]
        assert doc2["nombre"] == "Casa Lago"

    def test_logo_canal_sale_del_calendario_si_evento_es_manual(self):
        # Bug: la franja de un evento Airbnb (source="admin") no mostraba el
        # Bélo porque el logo de canal salía solo de ev.source. Booking sí
        # aparecía porque su source propio viene en el evento sincronizado.
        html = Path("airbnb_agent/templates/calendar.html").read_text(encoding="utf-8")
        assert "canalSource" in html
        assert "calCfg.source || cal.source" in html  # franja
        assert "calDelEvento.source" in html  # modal de reserva
        assert "calCfgD.source" in html  # drawer del día
        assert "cal_imagen.get('source')" in html  # lista SSR
