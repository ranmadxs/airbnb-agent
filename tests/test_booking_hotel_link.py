"""Hotel ID de Booking por calendario + link de reservas filtrado por fecha.

Booking no entrega URL ni número de reserva en su iCal. Como el panel de
reservas de Booking permite filtrar por fecha de llegada, guardamos el
`booking_hotel_id` del calendario y generamos un link a la lista filtrada
por el check-in de cada reserva.
"""
from __future__ import annotations

from unittest.mock import MagicMock

from airbnb_agent.services.database import DatabaseService


def _make_svc(monkeypatch):
    svc = DatabaseService.__new__(DatabaseService)
    svc.uri = ""
    svc.client = None
    svc.db = None
    svc.calendarios = MagicMock()
    svc.alojamientos = MagicMock()
    svc.connected = False
    monkeypatch.setattr(svc, "connect", lambda: True)
    return svc


def _evento_booking(**overrides):
    data = {
        "id": "booking-bernardita",
        "start": "2026-12-18",
        "end": "2026-12-19",
        "days": 1,
        "summary": "Reservado por usuarios de Booking",
        "reservation_url": None,
        "codigo_reserva": None,
        "source": "booking",
        "calendario_id": "santiago_magno_booking",
        "alojamiento_id": "santiago_magno",
        "estado": "reservado",
        "readonly": True,
        "checkout": None,
        "hora_checkin": "",
        "hora_checkout": "18:00",
        "nombre_huesped": "Bernardita Almonacid Navarro",
        "adultos": 2,
        "ninos": 0,
        "mascotas": 0,
        "notas": "",
        "precio": 34958,
        "extra_concepto": "",
        "extra_valor": 0,
        "extra_pago_confirmado": False,
        "comuna": "",
        "pais": "",
    }
    data.update(overrides)
    return data


class TestBookingHotelIdDB:
    def test_listar_calendarios_expone_booking_hotel_id(self, monkeypatch):
        svc = _make_svc(monkeypatch)
        cursor = MagicMock()
        cursor.sort.return_value = [
            {
                "_id": "x",
                "calendario_id": "santiago_magno_booking",
                "nombre": "Santiago Magno Booking",
                "source": "booking",
                "url": "",
                "color": "",
                "alojamiento_id": "santiago_magno",
                "booking_closed_es_reserva": True,
                "booking_hotel_id": "17819902",
            },
        ]
        svc.calendarios.find.return_value = cursor

        cals = svc.listar_calendarios()

        assert cals[0]["booking_hotel_id"] == "17819902"

    def test_guardar_calendario_persiste_booking_hotel_id(self, monkeypatch):
        svc = _make_svc(monkeypatch)
        svc.calendarios.find_one.return_value = None
        svc.calendarios.update_one.return_value = MagicMock(upserted_id=None)

        r = svc.guardar_calendario({
            "nombre": "Santiago Magno Booking",
            "source": "booking",
            "alojamiento_id": "santiago_magno",
            "booking_closed_es_reserva": True,
            "booking_hotel_id": " 17819902 ",
        })

        assert r["success"] is True
        assert r["booking_hotel_id"] == "17819902"
        guardado = svc.calendarios.update_one.call_args.args[1]["$set"]
        assert guardado["booking_hotel_id"] == "17819902"

    def test_guardar_calendario_rechaza_hotel_id_no_numerico(self, monkeypatch):
        svc = _make_svc(monkeypatch)
        svc.calendarios.find_one.return_value = None

        r = svc.guardar_calendario({
            "nombre": "Booking Malo",
            "source": "booking",
            "booking_hotel_id": "abc123",
        })

        assert r["success"] is False
        assert "Hotel ID" in r["error"]
        svc.calendarios.update_one.assert_not_called()

    def test_guardar_calendario_sin_campo_conserva_hotel_id_previo(self, monkeypatch):
        svc = _make_svc(monkeypatch)
        svc.calendarios.find_one.side_effect = [
            {"calendario_id": "santiago_magno_booking",
             "booking_hotel_id": "17819902"},
            {"calendario_id": "santiago_magno_booking",
             "booking_hotel_id": "17819902"},
        ]
        svc.calendarios.update_one.return_value = MagicMock(upserted_id=None)

        r = svc.guardar_calendario({
            "nombre": "Santiago Magno Booking",
            "source": "booking",
        }, calendario_id="santiago_magno_booking")

        assert r["success"] is True
        assert r["booking_hotel_id"] == "17819902"
        guardado = svc.calendarios.update_one.call_args.args[1]["$set"]
        assert guardado["booking_hotel_id"] == "17819902"


class TestBookingHotelIdAPI:
    def test_api_calendarios_expone_booking_hotel_id(
        self, app_module, flask_client
    ):
        app_module.airbnb_service.calendars = [
            {
                "calendario_id": "santiago_magno_booking",
                "nombre": "Santiago Magno Booking",
                "source": "booking",
                "url": "https://ical.booking.com/v1/export?t=x",
                "alojamiento_id": "santiago_magno",
                "booking_hotel_id": "17819902",
            },
        ]
        app_module.db_service.listar_calendarios.return_value = []
        app_module.db_service.connect.return_value = False

        res = flask_client.get("/api/calendarios")

        assert res.status_code == 200
        c0 = res.get_json()["configured"][0]
        assert c0["booking_hotel_id"] == "17819902"

    def test_api_crear_calendario_reenvia_booking_hotel_id(
        self, logged_in_flask_client, app_module
    ):
        app_module.airbnb_service.calendars = []
        app_module.db_service.listar_calendarios.return_value = []
        app_module.db_service.guardar_calendario.return_value = {
            "success": True,
            "calendario_id": "booking_nuevo",
            "nombre": "Booking Nuevo",
            "tiene_logo": False,
        }
        app_module.airbnb_service.fetch_calendar.return_value = []
        app_module.db_service.forzar_sync.return_value = {"guardados": 0}

        res = logged_in_flask_client.post(
            "/api/calendarios",
            json={
                "nombre": "Booking Nuevo",
                "source": "booking",
                "url": "https://ical.booking.com/v1/export?t=x",
                "booking_hotel_id": "17869569",
            },
        )

        assert res.status_code == 200
        args, _ = app_module.db_service.guardar_calendario.call_args
        assert args[0]["booking_hotel_id"] == "17869569"

    def test_api_editar_calendario_reenvia_booking_hotel_id(
        self, logged_in_flask_client, app_module
    ):
        app_module.airbnb_service.calendars = []
        app_module.db_service.listar_calendarios.return_value = [
            {"calendario_id": "santiago_magno_booking",
             "nombre": "Santiago Magno Booking", "source": "booking",
             "dinamico": True},
        ]
        app_module.db_service.guardar_calendario.return_value = {
            "success": True,
            "calendario_id": "santiago_magno_booking",
            "nombre": "Santiago Magno Booking",
            "booking_hotel_id": "17819902",
            "tiene_logo": False,
        }
        app_module.airbnb_service.fetch_calendar.return_value = []
        app_module.db_service.forzar_sync.return_value = {"guardados": 0}

        res = logged_in_flask_client.put(
            "/api/calendarios/santiago_magno_booking",
            data={
                "nombre": "Santiago Magno Booking",
                "source": "booking",
                "url": "https://ical.booking.com/v1/export?t=x",
                "booking_closed_es_reserva": "true",
                "booking_hotel_id": "17819902",
            },
            content_type="multipart/form-data",
        )

        assert res.status_code == 200
        args, kwargs = app_module.db_service.guardar_calendario.call_args
        assert args[0]["booking_hotel_id"] == "17819902"
        assert kwargs.get("calendario_id") == "santiago_magno_booking"

    def test_api_crear_calendario_rechaza_booking_hotel_id_invalido(
        self, logged_in_flask_client, app_module
    ):
        res = logged_in_flask_client.post(
            "/api/calendarios",
            json={
                "nombre": "Booking Malo",
                "source": "booking",
                "booking_hotel_id": "abc",
            },
        )

        assert res.status_code == 400
        data = res.get_json()
        assert data["success"] is False
        assert "Hotel ID" in data["error"]
        app_module.db_service.guardar_calendario.assert_not_called()


class TestBookingLinkCalendario:
    def test_home_muestra_link_de_booking_filtrado_por_checkin(
        self, app_module, logged_in_flask_client
    ):
        app_module.airbnb_service.calendars = [
            {
                "calendario_id": "santiago_magno_booking",
                "nombre": "Santiago Magno Booking",
                "source": "booking",
                "url": "https://ical.booking.com/v1/export?t=x",
                "alojamiento_id": "santiago_magno",
                "booking_closed_es_reserva": True,
                "booking_hotel_id": "17819902",
            },
        ]
        app_module.db_service.listar_calendarios.return_value = []
        app_module.db_service.listar_alojamientos.return_value = [
            {"alojamiento_id": "santiago_magno",
             "nombre": "Santiago Magno", "color": "#2563eb"},
        ]
        app_module.db_service.obtener_eventos_formato_ical.return_value = [
            _evento_booking(),
        ]

        html = logged_in_flask_client.get("/").get_data(as_text=True)

        assert (
            'href="https://admin.booking.com/hotel/hoteladmin/extranet_ng/manage/'
            'search_reservations.html?hotel_id=17819902&amp;lang=es&amp;'
            'date_from=2026-12-18&amp;date_to=2026-12-18&amp;date_type=arrival"'
        ) in html
        assert "Ver en Booking ↗" in html
        assert "Bernardita Almonacid Navarro" in html

    def test_home_no_genera_link_booking_sin_hotel_id_configurado(
        self, app_module, logged_in_flask_client
    ):
        app_module.airbnb_service.calendars = [
            {
                "calendario_id": "santiago_magno_booking",
                "nombre": "Santiago Magno Booking",
                "source": "booking",
                "url": "https://ical.booking.com/v1/export?t=x",
                "alojamiento_id": "santiago_magno",
                "booking_closed_es_reserva": True,
            },
        ]
        app_module.db_service.listar_calendarios.return_value = []
        app_module.db_service.listar_alojamientos.return_value = [
            {"alojamiento_id": "santiago_magno",
             "nombre": "Santiago Magno", "color": "#2563eb"},
        ]
        app_module.db_service.obtener_eventos_formato_ical.return_value = [
            _evento_booking(),
        ]

        html = logged_in_flask_client.get("/").get_data(as_text=True)

        assert "search_reservations.html" not in html
        assert "Ver en Booking ↗" not in html
        assert "Bernardita Almonacid Navarro" in html

    def test_home_reserva_booking_prioriza_reservation_url_manual(
        self, app_module, logged_in_flask_client
    ):
        app_module.airbnb_service.calendars = [
            {
                "calendario_id": "santiago_magno_booking",
                "nombre": "Santiago Magno Booking",
                "source": "booking",
                "url": "https://ical.booking.com/v1/export?t=x",
                "alojamiento_id": "santiago_magno",
                "booking_closed_es_reserva": True,
                "booking_hotel_id": "17819902",
            },
        ]
        app_module.db_service.listar_calendarios.return_value = []
        app_module.db_service.listar_alojamientos.return_value = [
            {"alojamiento_id": "santiago_magno",
             "nombre": "Santiago Magno", "color": "#2563eb"},
        ]
        app_module.db_service.obtener_eventos_formato_ical.return_value = [
            _evento_booking(
                reservation_url="https://admin.booking.com/reserva/manual/123",
            ),
        ]

        html = logged_in_flask_client.get("/").get_data(as_text=True)

        assert 'href="https://admin.booking.com/reserva/manual/123"' in html
        assert "search_reservations.html" not in html
        assert "Ver en Booking ↗" in html
        assert "Bernardita Almonacid Navarro" in html

    def test_home_airbnb_mantiene_boton_y_reemplaza_nombre(
        self, app_module, logged_in_flask_client
    ):
        app_module.airbnb_service.calendars = [
            {
                "calendario_id": "santiago_magno",
                "nombre": "Santiago Magno",
                "source": "airbnb",
                "url": "https://airbnb.com/calendar.ics",
                "alojamiento_id": "santiago_magno",
            },
        ]
        app_module.db_service.listar_calendarios.return_value = []
        app_module.db_service.listar_alojamientos.return_value = [
            {"alojamiento_id": "santiago_magno",
             "nombre": "Santiago Magno", "color": "#2563eb"},
        ]
        app_module.db_service.obtener_eventos_formato_ical.return_value = [
            _evento_booking(
                source="airbnb",
                calendario_id="santiago_magno",
                nombre_huesped="Camila Pérez",
                reservation_url="https://www.airbnb.com/hosting/reservations/details/ABC123",
            ),
        ]

        html = logged_in_flask_client.get("/").get_data(as_text=True)

        assert "Ver en Airbnb ↗" in html
        assert "Ver en Booking ↗" not in html
        assert 'href="https://www.airbnb.com/hosting/reservations/details/ABC123"' in html

    def test_home_incluye_campo_hotel_id_en_editor_de_calendario(
        self, app_module, logged_in_flask_client
    ):
        app_module.db_service.listar_calendarios.return_value = []
        app_module.db_service.listar_alojamientos.return_value = []
        app_module.db_service.obtener_eventos_formato_ical.return_value = []

        html = logged_in_flask_client.get("/").get_data(as_text=True)

        assert 'id="cal-booking-hotel-id"' in html
        assert 'name="booking_hotel_id"' in html
