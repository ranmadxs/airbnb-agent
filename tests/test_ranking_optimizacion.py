"""Ranking: resumen de totales por alojamiento y optimización de llamadas."""
from __future__ import annotations

from pathlib import Path


def _gastos_mensuales(total_mes: int):
    return {m: {"agua": total_mes, "internet": 0, "gasolina": 0, "aseo": 0,
                "otros": 0, "electricidad": 0} for m in range(1, 13)}


def _gastos_cero():
    return _gastos_mensuales(0)


def test_ranking_anual_expone_totales_de_todos_los_alojamientos_antes_del_top15():
    from airbnb_agent.app import _ranking_anual

    # 16 alojamientos con ingresos crecientes; el top15 omite uno, pero el
    # resumen debe sumar los 16 ("todos los alojamientos").
    eventos = []
    gastos_reales = {}
    for i in range(16):
        cid = f"aloj_{i:02d}"
        eventos.append({
            "start": "2026-03-10", "end": "2026-03-10", "estado": "reservado",
            "precio": 1000 * (i + 1), "extra_valor": 0,
            "calendario_id": cid, "alojamiento_id": cid,
            "nombre_huesped": f"Cli {i}",
        })
        gastos_reales[cid] = 100 * (i + 1)
    d = _ranking_anual(2026, eventos, _gastos_cero(), gastos_reales)
    assert len(d["calendarios_top"]) == 15
    total_bruto = sum(1000 * (i + 1) for i in range(16))
    total_gastos = sum(100 * (i + 1) for i in range(16))
    assert d["totales_alojamientos"] == {
        "bruto": total_bruto,
        "gastos": total_gastos,
        "neto": total_bruto - total_gastos,
    }
    # El neto de cada fila coincide con bruto - gastos
    for c in d["calendarios_top"]:
        assert c["neto"] == c["ingresos"] - c["gastos"]


def test_api_ranking_anual_incluye_totales_alojamientos(logged_in_flask_client, app_module):
    app_module.airbnb_service.calendars = [
        {"calendario_id": "paraiso_los_quinquelles_1", "nombre": "Paraíso",
         "source": "airbnb", "url": "", "alojamiento_id": "paraiso_los_quinquelles_1"},
        {"calendario_id": "santiago_magno", "nombre": "Santiago",
         "source": "airbnb", "url": "", "alojamiento_id": "santiago_magno"},
    ]
    app_module.db_service.listar_calendarios.return_value = []
    app_module.db_service.listar_alojamientos.return_value = []
    app_module.db_service.obtener_eventos_formato_ical.return_value = [
        {"start": "2026-01-05", "end": "2026-01-06", "estado": "reservado",
         "precio": 500000, "extra_valor": 50000,
         "calendario_id": "paraiso_los_quinquelles_1",
         "alojamiento_id": "paraiso_los_quinquelles_1", "nombre_huesped": "A"},
        {"start": "2026-02-05", "end": "2026-02-06", "estado": "reservado",
         "precio": 300000, "extra_valor": 0,
         "calendario_id": "santiago_magno",
         "alojamiento_id": "santiago_magno", "nombre_huesped": "B"},
    ]
    app_module.db_service.obtener_pagos_arriendo_anio.return_value = []
    app_module.db_service.obtener_gastos_detalle_anios.return_value = {
        2026: {
            "por_mes": _gastos_mensuales(1000),
            "por_calendario": {
                "paraiso_los_quinquelles_1": 9000,
                "santiago_magno": 3000,
            },
        }
    }
    r = logged_in_flask_client.get("/api/ranking?year=2026")
    assert r.status_code == 200
    totales = r.get_json()["totales_alojamientos"]
    assert totales == {
        "bruto": 850000,
        "gastos": 12000,
        "neto": 850000 - 12000,
    }


def test_api_ranking_usa_metodos_optimizados_de_pagos_y_gastos(logged_in_flask_client, app_module):
    app_module.airbnb_service.calendars = [
        {"calendario_id": "casa_costa", "nombre": "Casa Costa",
         "source": "airbnb", "url": "", "alojamiento_id": "casa_costa"},
    ]
    app_module.db_service.listar_calendarios.return_value = []
    app_module.db_service.listar_alojamientos.return_value = []
    app_module.db_service.obtener_eventos_formato_ical.return_value = [
        {"start": "2026-01-05", "end": "2026-01-06", "estado": "reservado",
         "precio": 100000, "extra_valor": 0, "calendario_id": "casa_costa",
         "alojamiento_id": "casa_costa"},
    ]
    app_module.db_service.obtener_pagos_arriendo_anio.return_value = [
        {"start": "2026-02-01", "end": "2026-02-01", "estado": "reservado",
         "precio": 50000, "extra_valor": 0, "calendario_id": "casa_costa",
         "alojamiento_id": "casa_costa", "source": "arriendo",
         "tipo": "pago_arriendo"},
    ]
    app_module.db_service.obtener_gastos_detalle_anios.return_value = {
        2026: {
            "por_mes": _gastos_mensuales(500),
            "por_calendario": {"casa_costa": 6000},
        }
    }

    r = logged_in_flask_client.get("/api/ranking?year=2026")
    assert r.status_code == 200
    app_module.db_service.obtener_pagos_arriendo_anio.assert_called_once_with(2026)
    app_module.db_service.obtener_pagos_arriendo_mes.assert_not_called()
    app_module.db_service.obtener_eventos_formato_ical.assert_called_once_with(ligero=True)
    app_module.db_service.obtener_gastos_detalle_anios.assert_called_once_with([2026])
    app_module.db_service.obtener_gastos_agregados_anio.assert_not_called()


def test_api_ranking_global_incluye_totales_y_una_sola_consulta_gastos(
    logged_in_flask_client, app_module
):
    app_module.airbnb_service.calendars = [
        {"calendario_id": "casa_costa", "nombre": "Casa Costa",
         "source": "airbnb", "url": "", "alojamiento_id": "casa_costa"},
    ]
    app_module.db_service.listar_calendarios.return_value = []
    app_module.db_service.listar_alojamientos.return_value = []
    app_module.db_service.obtener_eventos_formato_ical.return_value = [
        {"start": "2025-01-05", "end": "2025-01-06", "estado": "reservado",
         "precio": 900000, "extra_valor": 0, "calendario_id": "casa_costa",
         "alojamiento_id": "casa_costa"},
        {"start": "2026-05-10", "end": "2026-05-11", "estado": "reservado",
         "precio": 100000, "extra_valor": 0, "calendario_id": "casa_costa",
         "alojamiento_id": "casa_costa"},
    ]
    app_module.db_service.obtener_pagos_arriendo_todos.return_value = []
    app_module.db_service.obtener_gastos_detalle_anios.return_value = {
        2025: {"por_mes": _gastos_mensuales(0), "por_calendario": {}},
        2026: {"por_mes": _gastos_mensuales(0), "por_calendario": {}},
    }
    r = logged_in_flask_client.get("/api/ranking-global")
    assert r.status_code == 200
    body = r.get_json()
    assert body["totales_alojamientos"] == {
        "bruto": 1000000,
        "gastos": 0,
        "neto": 1000000,
    }
    assert app_module.db_service.obtener_gastos_detalle_anios.call_count == 1
    app_module.db_service.obtener_gastos_agregados_anio.assert_not_called()


def test_api_ranking_reutiliza_metadatos_en_una_sola_consulta_por_request(
    logged_in_flask_client, app_module
):
    app_module.airbnb_service.calendars = [
        {"calendario_id": "casa_costa", "nombre": "Casa Costa",
         "source": "airbnb", "url": "", "alojamiento_id": "casa_costa"},
    ]
    app_module.db_service.listar_calendarios.return_value = []
    app_module.db_service.listar_alojamientos.return_value = []
    app_module.db_service.obtener_eventos_formato_ical.return_value = [
        {"start": "2026-01-05", "end": "2026-01-06", "estado": "reservado",
         "precio": 100000, "extra_valor": 0, "calendario_id": "casa_costa",
         "alojamiento_id": "casa_costa"},
    ]
    app_module.db_service.obtener_pagos_arriendo_anio.return_value = []
    app_module.db_service.obtener_gastos_detalle_anios.return_value = {
        2026: {"por_mes": _gastos_cero(), "por_calendario": {}},
    }
    r = logged_in_flask_client.get("/api/ranking?year=2026")
    assert r.status_code == 200
    assert app_module.db_service.listar_calendarios.call_count == 1
    assert app_module.db_service.listar_alojamientos.call_count == 1


def test_api_ranking_global_reutiliza_metadatos_entre_todos_los_anios(
    logged_in_flask_client, app_module
):
    app_module.airbnb_service.calendars = [
        {"calendario_id": "casa_costa", "nombre": "Casa Costa",
         "source": "airbnb", "url": "", "alojamiento_id": "casa_costa"},
    ]
    app_module.db_service.listar_calendarios.return_value = []
    app_module.db_service.listar_alojamientos.return_value = []
    app_module.db_service.obtener_eventos_formato_ical.return_value = [
        {"start": f"{y}-01-05", "end": f"{y}-01-06", "estado": "reservado",
         "precio": 100000, "extra_valor": 0, "calendario_id": "casa_costa",
         "alojamiento_id": "casa_costa"}
        for y in (2025, 2026)
    ]
    app_module.db_service.obtener_pagos_arriendo_todos.return_value = []
    app_module.db_service.obtener_gastos_detalle_anios.return_value = {
        2025: {"por_mes": _gastos_cero(), "por_calendario": {}},
        2026: {"por_mes": _gastos_cero(), "por_calendario": {}},
    }
    r = logged_in_flask_client.get("/api/ranking-global")
    assert r.status_code == 200
    assert app_module.db_service.listar_calendarios.call_count == 1
    assert app_module.db_service.listar_alojamientos.call_count == 1
    app_module.db_service.obtener_gastos_detalle_anios.assert_called_once_with([2025, 2026])


def test_ranking_html_tiene_resumen_totales_y_carga_paralela_cacheada():
    html = (Path(__file__).resolve().parent.parent
            / "airbnb_agent" / "templates" / "ranking.html").read_text(encoding="utf-8")
    assert "ranking-totales-anual" in html
    assert "ranking-totales-global" in html
    assert "totales_alojamientos" in html
    assert "renderTotalesAlojamientos" in html
    # /api/calendarios y /api/ranking deben pedirse en paralelo, no en serie
    assert "Promise.all" in html
    assert "loadCalLogos().finally(loadAnual)" not in html
    # Caché por año/global para no repetir requests
    assert "rankingCache" in html
    assert "globalPromise" in html or "globalData" in html
