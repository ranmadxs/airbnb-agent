"""Tests de extras dinámicos: Tinaja, Estacionamiento y Otro.

El extra sigue siendo uno solo por reserva y se guarda en `extra_concepto`.
La UI debe mostrar el concepto elegido, su emoji y el monto solo para admin.
"""
from __future__ import annotations

from datetime import timedelta


def _evento(concepto="Tinaja", valor=19_000, **overrides):
    data = {
        "id": "r1",
        "start": "2030-06-10",
        "end": "2030-06-12",
        "days": 2,
        "summary": "Reserva",
        "reservation_url": None,
        "codigo_reserva": "ABC123",
        "source": "airbnb",
        "calendario_id": "casa_costa",
        "estado": "reservado",
        "readonly": False,
        "checkout": None,
        "hora_checkin": "",
        "hora_checkout": "18:00",
        "nombre_huesped": "Ana",
        "adultos": 2,
        "ninos": 0,
        "mascotas": 0,
        "notas": "",
        "precio": 46_740,
        "extra_concepto": concepto,
        "extra_valor": valor,
        "extra_pago_confirmado": True,
        "comuna": "",
        "pais": "",
    }
    data.update(overrides)
    return data


def _reserva_db(concepto="Tinaja", valor=8_000, **overrides):
    data = {
        "_id": "abc123",
        "event_start": "2030-06-10",
        "event_end": "2030-06-12",
        "estado": "reservado",
        "summary": "Reserva",
        "source": "airbnb",
        "readonly": False,
        "precio": 46_740,
        "extra_concepto": concepto,
        "extra_valor": valor,
        "extra_pago_confirmado": True,
    }
    data.update(overrides)
    return data


def _reserva_tinaja_publica(app_module, concepto, valor=5_000):
    hoy = app_module._now_local().date()
    return {
        "_id": "abc123",
        "event_start": (hoy + timedelta(days=30)).isoformat(),
        "event_end": (hoy + timedelta(days=32)).isoformat(),
        "estado": "reservado",
        "codigo_reserva": "ABC123",
        "nombre_huesped": "Ana",
        "extra_concepto": concepto,
        "extra_valor": valor,
        "extra_pago_confirmado": True,
    }


class TestExtraMeta:
    def test_tinaja(self, app_module):
        meta = app_module.extra_meta("Tinaja")

        assert meta["tipo"] == "tinaja"
        assert meta["label"] == "Tinaja"
        assert meta["emoji"] == "🛁"
        assert meta["reservado"] == "Tinaja reservada"
        assert meta["es_tinaja"] is True

    def test_estacionamiento(self, app_module):
        meta = app_module.extra_meta("Estacionamiento")

        assert meta["tipo"] == "estacionamiento"
        assert meta["label"] == "Estacionamiento"
        assert meta["emoji"] == "🚗"
        assert meta["reservado"] == "Estacionamiento reservado"
        assert meta["es_tinaja"] is False

    def test_otro_con_texto(self, app_module):
        meta = app_module.extra_meta("Lavandería")

        assert meta["tipo"] == "otro"
        assert meta["label"] == "Lavandería"
        assert meta["emoji"] == "✨"
        assert meta["reservado"] == "Reservado: Lavandería"
        assert meta["es_tinaja"] is False

    def test_concepto_vacio_es_tinaja_legacy(self, app_module):
        meta = app_module.extra_meta("")

        assert meta["tipo"] == "tinaja"
        assert meta["label"] == "Tinaja"
        assert meta["reservado"] == "Tinaja reservada"


class TestCalendarioExtras:
    def test_logueado_muestra_concepto_valor_y_emoji(self, app_module, logged_in_flask_client):
        app_module.db_service.obtener_eventos_formato_ical.return_value = [
            _evento("Tinaja", 19_000, id="r1", nombre_huesped="Ana"),
            _evento("Estacionamiento", 5_000, id="r2", nombre_huesped="Beto",
                    extra_pago_confirmado=False),
            _evento("Lavandería", 8_000, id="r3", nombre_huesped="Carla"),
        ]

        html = logged_in_flask_client.get("/").get_data(as_text=True)

        assert "Tinaja: $19.000 🛁" in html
        assert "Estacionamiento: $5.000 🚗" in html
        assert "Lavandería: $8.000 ✨" in html
        assert 'title="Pago confirmado"' in html
        assert 'title="Pago pendiente"' in html

    def test_estacionamiento_con_valor_cero_se_muestra_igual_que_con_valor(self, app_module, logged_in_flask_client):
        """Un Estacionamiento de $0 sigue siendo un extra reservado, no Ninguno."""
        app_module.db_service.obtener_eventos_formato_ical.return_value = [
            _evento("Estacionamiento", 0, id="r0", nombre_huesped="Beto",
                    extra_pago_confirmado=False),
        ]

        html = logged_in_flask_client.get("/").get_data(as_text=True)

        assert "Estacionamiento: $0 🚗" in html
        assert 'title="Pago pendiente"' in html

    def test_anonimo_muestra_estacionamiento_con_valor_cero(self, app_module, flask_client):
        app_module.db_service.obtener_eventos_formato_ical.return_value = [
            _evento("Estacionamiento", 0, id="r0", nombre_huesped="Beto"),
        ]

        html = flask_client.get("/").get_data(as_text=True)

        assert "🚗 Estacionamiento reservado" in html

    def test_anonimo_muestra_concepto_reservado_sin_montos(self, app_module, flask_client):
        app_module.db_service.obtener_eventos_formato_ical.return_value = [
            _evento("Tinaja", 19_000, id="r1", nombre_huesped="Ana"),
            _evento("Estacionamiento", 5_000, id="r2", nombre_huesped="Beto"),
            _evento("Lavandería", 8_000, id="r3", nombre_huesped="Carla"),
        ]

        html = flask_client.get("/").get_data(as_text=True)

        assert "🛁 Tinaja reservada" in html
        assert "🚗 Estacionamiento reservado" in html
        assert "✨ Reservado: Lavandería" in html
        assert "$19.000" not in html
        assert "$5.000" not in html
        assert "$8.000" not in html

    def test_tarjeta_muestra_nombre_alojamiento_y_color_en_boton_airbnb(
        self, app_module, logged_in_flask_client
    ):
        # La tarjeta muestra el nombre del ALOJAMIENTO (documento propio),
        # nunca el nombre actual del calendario.
        app_module.airbnb_service.calendars = [
            {
                "calendario_id": "paraiso_estacion_2",
                "nombre": "Paraíso Estación 2",
                "source": "airbnb",
                "url": "https://example.com/p.ics",
                "color": "#0ea5e9",
                "alojamiento_id": "paraiso_estacion_2",
            },
        ]
        app_module.db_service.listar_alojamientos.return_value = [
            {"alojamiento_id": "paraiso_estacion_2",
             "nombre": "Paraíso Estación 2", "color": "#0ea5e9"},
        ]
        app_module.db_service.listar_calendarios.return_value = []
        app_module.db_service.obtener_eventos_formato_ical.return_value = [
            _evento(
                id="r-cal",
                nombre_huesped="Camila",
                calendario_id="paraiso_estacion_2",
                reservation_url="https://www.airbnb.com/hosting/reservations/details/ABC123",
            ),
        ]

        html = logged_in_flask_client.get("/").get_data(as_text=True)

        assert '<span class="calendar-badge">Paraíso Estación 2</span>' in html
        assert 'class="reservation-link-btn" style="--cal-color: #0ea5e9;"' in html

    def test_evento_manual_en_calendario_airbnb_muestra_logo_airbnb(
        self, app_module, logged_in_flask_client
    ):
        # Bug: eventos con source="admin" sobre un calendario Airbnb no
        # mostraban el logo de Airbnb (Booking sí, porque su source propio
        # viene en el evento). El canal debe salir del calendario del evento.
        app_module.airbnb_service.calendars = [
            {
                "calendario_id": "paraiso_estacion_2",
                "nombre": "Paraíso Estación 2",
                "source": "airbnb",
                "url": "https://example.com/p.ics",
                "color": "#0ea5e9",
                "alojamiento_id": "paraiso_estacion_2",
            },
        ]
        app_module.db_service.listar_alojamientos.return_value = [
            {"alojamiento_id": "paraiso_estacion_2",
             "nombre": "Paraíso Estación 2", "color": "#0ea5e9"},
        ]
        app_module.db_service.listar_calendarios.return_value = []
        app_module.db_service.obtener_eventos_formato_ical.return_value = [
            _evento(
                id="r-manual",
                nombre_huesped="Gabriel Sánchez Puerta",
                source="admin",
                calendario_id="paraiso_estacion_2",
                reservation_url=None,
            ),
        ]

        html = logged_in_flask_client.get("/").get_data(as_text=True)

        assert 'images/channels/airbnb-logo.svg' in html
        assert 'class="channel-logo-inline"' in html

    def test_modal_incluye_selector_y_texto_otro(self, app_module, logged_in_flask_client):
        app_module.db_service.obtener_eventos_formato_ical.return_value = []

        html = logged_in_flask_client.get("/").get_data(as_text=True)

        assert 'id="reserva-extra-concepto-tipo"' in html
        assert 'value="ninguno"' in html
        assert 'value="tinaja"' in html
        assert 'value="estacionamiento"' in html
        assert 'value="otro"' in html
        assert 'id="reserva-extra-concepto-otro"' in html
        assert 'id="reserva-extra-pago-label"' in html
        assert "Pago confirmado (Ninguno)" in html


class TestAdminReservaExtras:
    def test_formulario_sin_extra_muestra_ninguno(self, app_module, logged_in_flask_client):
        """Una reserva sin extra no debe aparecer como Tinaja por legacy."""
        app_module.db_service.obtener_reserva_por_id.return_value = _reserva_db(
            "", 0, extra_pago_confirmado=False,
        )

        html = logged_in_flask_client.get("/admin/reserva?id=abc123").get_data(as_text=True)

        assert 'value="ninguno" selected' in html
        assert 'value="tinaja" selected' not in html

    def test_formulario_legacy_con_valor_sigue_siendo_tinaja(self, app_module, logged_in_flask_client):
        """`extra_concepto` vacío + valor > 0 es Tinaja legacy, no Ninguno."""
        app_module.db_service.obtener_reserva_por_id.return_value = _reserva_db(
            "", 5_000, extra_pago_confirmado=False,
        )

        html = logged_in_flask_client.get("/admin/reserva?id=abc123").get_data(as_text=True)

        assert 'value="tinaja" selected' in html
        assert 'value="ninguno" selected' not in html

    def test_ninguno_limpia_concepto_valor_y_pago(self, app_module, logged_in_flask_client):
        """Elegir Ninguno debe borrar el extra completo, no conservar datos viejos."""
        app_module.db_service.obtener_reserva_por_id.return_value = _reserva_db()
        app_module.db_service.guardar_reserva_manual.return_value = {"success": True}

        resp = logged_in_flask_client.post("/admin/reserva", data={
            "event_start": "2030-06-10",
            "event_end": "2030-06-12",
            "estado": "reservado",
            "extra_concepto_tipo": "ninguno",
            "extra_valor": "8000",
            "extra_pago_confirmado": "on",
        })

        assert resp.status_code == 302
        datos = app_module.db_service.guardar_reserva_manual.call_args.args[1]
        assert datos["extra_concepto"] == ""
        assert datos["extra_valor"] == 0
        assert datos["extra_pago_confirmado"] is False

    def test_formulario_infiere_otro_y_texto(self, app_module, logged_in_flask_client):
        app_module.db_service.obtener_reserva_por_id.return_value = _reserva_db("Lavandería")

        html = logged_in_flask_client.get("/admin/reserva?id=abc123").get_data(as_text=True)

        assert 'value="otro" selected' in html
        assert 'value="Lavandería"' in html
        assert "Pago confirmado (Lavandería)" in html

    def test_otro_guarda_el_texto_tipeado(self, app_module, logged_in_flask_client):
        app_module.db_service.guardar_reserva_manual.return_value = {"success": True}

        resp = logged_in_flask_client.post("/admin/reserva", data={
            "event_start": "2030-06-10",
            "event_end": "2030-06-12",
            "estado": "reservado",
            "extra_concepto_tipo": "otro",
            "extra_concepto_otro": "Lavandería",
            "extra_valor": "8000",
            "extra_pago_confirmado": "on",
        })

        assert resp.status_code == 302
        datos = app_module.db_service.guardar_reserva_manual.call_args.args[1]
        assert datos["extra_concepto"] == "Lavandería"
        assert datos["extra_valor"] == 8_000


class TestTinajaSoloTinaja:
    def test_pagina_tinaja_excluye_estacionamiento_y_otro(self, app_module, flask_client):
        app_module.db_service.obtener_eventos_formato_ical.return_value = [
            _evento("Tinaja", 19_000, id="t", nombre_huesped="Ana Tinaja"),
            _evento("Estacionamiento", 5_000, id="e", nombre_huesped="Beto Parking"),
            _evento("Lavandería", 8_000, id="o", nombre_huesped="Carla Otro"),
        ]

        html = flask_client.get("/tinaja").get_data(as_text=True)

        assert "Ana Tinaja" in html
        assert "Beto Parking" not in html
        assert "Carla Otro" not in html

    def test_api_month_tinaja_excluye_otros_extras(self, app_module):
        app_module.db_service.obtener_eventos_formato_ical.return_value = [
            _evento("Tinaja", 19_000, id="t"),
            _evento("Estacionamiento", 5_000, id="e"),
            _evento("Lavandería", 8_000, id="o"),
        ]

        result = app_module.get_month_calendar_tinaja(2030, 6, include_events=True)

        assert [ev["id"] for ev in result["events"]] == ["t"]


class TestReservatinajaNoPisaOtrosExtras:
    def test_estacionamiento_corta_el_flujo_con_error_temprano(self, app_module, flask_client):
        app_module.db_service.obtener_reserva_por_codigo.return_value = (
            _reserva_tinaja_publica(app_module, "Estacionamiento")
        )

        html = flask_client.get("/reservatinaja/ABC123").get_data(as_text=True)

        assert "ya tiene registrado: Estacionamiento" in html
        # No se renderiza el flujo de pasos ni el selector de fechas.
        assert 'id="paso-1"' not in html
        assert 'id="fechas-grid"' not in html

    def test_helper_no_confunde_legacy_vacio_con_otro_extra(self, app_module):
        assert app_module._tiene_extra_no_tinaja(
            {"extra_concepto": "", "extra_valor": 5_000}
        ) is False
        assert app_module._tiene_extra_no_tinaja(
            {"extra_concepto": "Estacionamiento", "extra_valor": 0}
        ) is True
        assert app_module._tiene_extra_no_tinaja(
            {"extra_concepto": "Lavandería", "extra_valor": 0}
        ) is True

    def test_cancelar_no_afecta_estacionamiento(self, app_module, flask_client):
        app_module.db_service.obtener_reserva_por_codigo.return_value = (
            _reserva_tinaja_publica(app_module, "Estacionamiento")
        )
        app_module.db_service.cancelar_tinaja_reserva.return_value = {"success": True}

        resp = flask_client.post("/api/reservatinaja/ABC123/cancelar")

        assert resp.get_json()["success"] is False
        app_module.db_service.cancelar_tinaja_reserva.assert_not_called()

    def test_confirmar_no_pisa_estacionamiento(self, app_module, flask_client):
        app_module.db_service.obtener_reserva_por_codigo.return_value = (
            _reserva_tinaja_publica(app_module, "Estacionamiento")
        )
        app_module.db_service.crear_o_buscar_persona.return_value = "persona-1"
        app_module.db_service.registrar_transaccion_tinaja.return_value = {"success": True}
        app_module.db_service.actualizar_tinaja_reserva.return_value = {"success": True}

        resp = flask_client.post("/api/reservatinaja/ABC123/confirmar", json={
            "valor": 19_500,
            "email": "ana@example.com",
            "concepto": "Tinaja",
        })

        assert resp.get_json()["success"] is False
        app_module.db_service.registrar_transaccion_tinaja.assert_not_called()
        app_module.db_service.actualizar_tinaja_reserva.assert_not_called()

    def test_confirmar_bloquea_otro_extra_sin_pago(self, app_module, flask_client):
        """Aunque no haya pago confirmado, un Estacionamiento no se pisa."""
        app_module.db_service.obtener_reserva_por_codigo.return_value = (
            _reserva_tinaja_publica(app_module, "Estacionamiento", valor=0)
        )

        resp = flask_client.post("/api/reservatinaja/ABC123/confirmar", json={
            "valor": 19_500,
            "email": "ana@example.com",
            "concepto": "Tinaja",
        })

        assert resp.get_json()["success"] is False
        app_module.db_service.registrar_transaccion_tinaja.assert_not_called()
        app_module.db_service.actualizar_tinaja_reserva.assert_not_called()

    def test_confirmar_fuerza_concepto_tinaja_del_servidor(self, app_module, flask_client):
        """No confiar en `concepto` del cliente en el endpoint público."""
        app_module.db_service.obtener_reserva_por_codigo.return_value = (
            _reserva_tinaja_publica(app_module, "Tinaja", valor=0)
        )
        app_module.db_service.crear_o_buscar_persona.return_value = "persona-1"
        app_module.db_service.registrar_transaccion_tinaja.return_value = {"success": True}
        app_module.db_service.actualizar_tinaja_reserva.return_value = {"success": True}

        resp = flask_client.post("/api/reservatinaja/ABC123/confirmar", json={
            "valor": 19_500,
            "email": "ana@example.com",
            "concepto": "Estacionamiento",
        })

        assert resp.get_json()["success"] is True
        assert app_module.db_service.registrar_transaccion_tinaja.call_args.kwargs["concepto"] == "Tinaja"
        assert app_module.db_service.actualizar_tinaja_reserva.call_args.args[2] == "Tinaja"
