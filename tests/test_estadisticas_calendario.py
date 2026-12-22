"""Estadísticas de widgets del calendario (ocupación y CLP/HRS).

La ocupación debe medirse sobre la capacidad real de alojamientos activos
(días del mes × alojamientos, no por canal) y sin duplicar días cuando hay
dos reservas/canales sobre el mismo alojamiento. El valor CLP/HRS es la suma
del valor por hora (estadía total / 24 h por día) de las reservas activas hoy.
"""
from datetime import date

from airbnb_agent import app as _app


CALENDARIOS = [
    {"calendario_id": "aloj_a", "alojamiento_id": "aloj_a"},
    {"calendario_id": "aloj_a_booking", "alojamiento_id": "aloj_a"},
    {"calendario_id": "aloj_b", "alojamiento_id": "aloj_b"},
    {"calendario_id": "aloj_c", "alojamiento_id": "aloj_c"},
]


def _evento(start, end, *, calendario_id="aloj_a", alojamiento_id=None,
            precio=0, extra=0, estado="reservado", source="airbnb",
            checkout=False):
    return {
        "start": start,
        "end": end,
        "calendario_id": calendario_id,
        "alojamiento_id": alojamiento_id or calendario_id,
        "precio": precio,
        "extra_valor": extra,
        "estado": estado,
        "source": source,
        "checkout": checkout,
    }


def _patch_calendarios(monkeypatch, calendarios=None):
    monkeypatch.setattr(_app, "obtener_todos_calendarios",
                        lambda: list(calendarios if calendarios is not None else CALENDARIOS))


def test_stats_ocupacion_deduplica_por_alojamiento_y_dia(monkeypatch):
    _patch_calendarios(monkeypatch)
    eventos = [
        # 5 días en aloj_a (canal principal)
        _evento("2025-06-01", "2025-06-05", calendario_id="aloj_a",
                alojamiento_id="aloj_a"),
        # 2 días superpuestos del mismo alojamiento en otro canal
        _evento("2025-06-03", "2025-06-04", calendario_id="aloj_a_booking",
                alojamiento_id="aloj_a", source="booking"),
        # 3 días en aloj_b
        _evento("2025-06-10", "2025-06-12", calendario_id="aloj_b",
                alojamiento_id="aloj_b"),
        # Bloqueo y pago de arriendo no ocupan noches
        _evento("2025-06-15", "2025-06-16", calendario_id="aloj_c",
                alojamiento_id="aloj_c", estado="bloqueado"),
        _evento("2025-06-16", "2025-06-16", calendario_id="aloj_c",
                alojamiento_id="aloj_c", source="arriendo"),
    ]
    monkeypatch.setattr(_app.db_service, "obtener_eventos_formato_ical",
                        lambda **kwargs: eventos)

    result = _app.get_month_calendar(2025, 6, include_events=True)
    stats = result["stats"]

    # Ocupados únicos: aloj_a 5 días + aloj_b 3 días = 8.
    # Capacidad: 30 días × 3 alojamientos (aloj_a, aloj_b, aloj_c) = 90.
    assert stats["total_reservas"] == 3
    assert stats["ocupacion"] == round(8 / 90 * 100)
    assert stats["clp_hora"] == 0


def test_stats_ocupacion_respeta_filtro_y_canales_del_mismo_alojamiento(monkeypatch):
    # Filtro por ambos canales de aloj_a (1 alojamiento físico, 2 calendarios)
    cals_filtrados = [c for c in CALENDARIOS
                      if c["calendario_id"] in ("aloj_a", "aloj_a_booking")]
    _patch_calendarios(monkeypatch, cals_filtrados)
    eventos = [
        _evento("2025-06-01", "2025-06-05", calendario_id="aloj_a",
                alojamiento_id="aloj_a"),
        _evento("2025-06-03", "2025-06-04", calendario_id="aloj_a_booking",
                alojamiento_id="aloj_a", source="booking"),
    ]
    monkeypatch.setattr(_app.db_service, "obtener_eventos_formato_ical",
                        lambda **kwargs: eventos)

    result = _app.get_month_calendar(
        2025, 6, include_events=True,
        calendario_ids=["aloj_a", "aloj_a_booking"],
    )
    stats = result["stats"]
    # 5 días ocupados / (30 días × 1 alojamiento) = 17%
    assert stats["ocupacion"] == round(5 / 30 * 100)


def test_stats_clp_hora_suma_reservas_activas_hoy_con_extras_y_24h(monkeypatch):
    _patch_calendarios(monkeypatch)
    monkeypatch.setattr(_app, "_hoy_local", lambda: date(2025, 6, 10))
    eventos = [
        # Activa hoy: 3 días (72 h), total 79.200 → 1.100,0 por hora
        _evento("2025-06-08", "2025-06-10", calendario_id="aloj_a",
                alojamiento_id="aloj_a", precio=72_000, extra=7_200),
        # Activa hoy: 1 día (24 h), total 24.000 → 1.000,0 por hora
        _evento("2025-06-10", "2025-06-10", calendario_id="aloj_b",
                alojamiento_id="aloj_b", precio=24_000),
        # Futura, pasada, bloqueada y pago de arriendo: no cuentan
        _evento("2025-06-11", "2025-06-12", calendario_id="aloj_c",
                alojamiento_id="aloj_c", precio=99_999),
        _evento("2025-06-01", "2025-06-02", calendario_id="aloj_c",
                alojamiento_id="aloj_c", precio=99_999),
        _evento("2025-06-10", "2025-06-10", calendario_id="aloj_c",
                alojamiento_id="aloj_c", precio=99_999, estado="bloqueado"),
        _evento("2025-06-10", "2025-06-10", calendario_id="aloj_c",
                alojamiento_id="aloj_c", precio=99_999, source="arriendo"),
    ]
    monkeypatch.setattr(_app.db_service, "obtener_eventos_formato_ical",
                        lambda **kwargs: eventos)

    result = _app.get_month_calendar(2025, 6, include_events=True)
    assert result["stats"]["clp_hora"] == 2100.0


def test_stats_clp_hora_respeta_filtro_de_calendario(monkeypatch):
    cals_filtrados = [c for c in CALENDARIOS
                      if c["calendario_id"] in ("aloj_a", "aloj_a_booking")]
    _patch_calendarios(monkeypatch, cals_filtrados)
    monkeypatch.setattr(_app, "_hoy_local", lambda: date(2025, 6, 10))
    evento_a = _evento("2025-06-08", "2025-06-10", calendario_id="aloj_a",
                       alojamiento_id="aloj_a", precio=72_000, extra=7_200)
    evento_b = _evento("2025-06-10", "2025-06-10", calendario_id="aloj_b",
                       alojamiento_id="aloj_b", precio=24_000)
    # Simula que la DB ya filtró por los calendarios activos
    monkeypatch.setattr(_app.db_service, "obtener_eventos_formato_ical",
                        lambda **kwargs: [evento_a])

    result = _app.get_month_calendar(
        2025, 6, include_events=True,
        calendario_ids=["aloj_a", "aloj_a_booking"],
    )
    assert result["stats"]["clp_hora"] == 1100.0
    assert "clp_hora" in result["stats"]


def test_stats_clp_hora_sin_reserva_hoy_es_cero(monkeypatch):
    _patch_calendarios(monkeypatch)
    monkeypatch.setattr(_app, "_hoy_local", lambda: date(2025, 6, 10))
    eventos = [
        _evento("2025-06-20", "2025-06-21", calendario_id="aloj_a",
                alojamiento_id="aloj_a", precio=100_000),
    ]
    monkeypatch.setattr(_app.db_service, "obtener_eventos_formato_ical",
                        lambda **kwargs: eventos)

    result = _app.get_month_calendar(2025, 6, include_events=True)
    assert result["stats"]["clp_hora"] == 0


def test_api_month_incluye_stats_backend_para_widgets(logged_in_flask_client, app_module, monkeypatch):
    app_module.airbnb_service.calendars = [
        {"calendario_id": "aloj_a", "nombre": "Aloj A", "source": "airbnb",
         "url": "", "alojamiento_id": "aloj_a"},
    ]
    app_module.airbnb_service.get_status.return_value = {"global": {}, "per_calendar": {}}
    app_module.db_service.listar_calendarios.return_value = []
    app_module.db_service.listar_alojamientos.return_value = []
    app_module.db_service.obtener_eventos_formato_ical.return_value = [
        _evento("2025-06-01", "2025-06-05", calendario_id="aloj_a",
                alojamiento_id="aloj_a", precio=10_000),
    ]
    app_module.db_service.obtener_pagos_arriendo_mes.return_value = []

    res = logged_in_flask_client.get("/api/month?year=2025&month=6")
    assert res.status_code == 200
    data = res.get_json()
    assert data["stats"]["total_reservas"] == 1
    assert data["stats"]["ocupacion"] == round(5 / 30 * 100)
    assert "clp_hora" in data["stats"]


def test_template_calendario_tiene_widget_clp_hrs_y_usa_stats_backend():
    from pathlib import Path
    html = (Path(__file__).resolve().parent.parent / "airbnb_agent" / "templates" / "calendar.html").read_text(encoding="utf-8")
    assert 'id="stat-clp-hrs"' in html
    assert "CLP/HRS" in html
    # El widget debe quedar a la derecha de Ocupación
    idx_ocu = html.find('id="stat-ocupacion"')
    idx_clp = html.find('id="stat-clp-hrs"')
    assert 0 < idx_ocu < idx_clp
    # El JS debe usar las estadísticas calculadas por el backend
    assert "data.stats" in html
    assert "statsMesCache" in html or "statsMes" in html
