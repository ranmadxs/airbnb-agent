"""CRUD de calendarios creados por admin (logo + color propios).

TDD RED: DatabaseService.listar/guardar/eliminar_calendario y los endpoints
POST/DELETE /api/calendarios no existen aun.
"""
from __future__ import annotations

import io
from unittest.mock import MagicMock

import pytest

from airbnb_agent.services.database import DatabaseService


def make_svc(monkeypatch):
    svc = DatabaseService.__new__(DatabaseService)
    svc.uri = ""
    svc.client = None
    svc.db = None
    svc.calendarios = MagicMock()
    svc.connected = False
    monkeypatch.setattr(svc, "connect", lambda: True)
    return svc


def test_guardar_calendario_requiere_nombre(monkeypatch):
    svc = make_svc(monkeypatch)
    r = svc.guardar_calendario({"nombre": "   ", "source": "airbnb"})
    assert r["success"] is False


def test_guardar_calendario_genera_slug_y_valida_color(monkeypatch):
    svc = make_svc(monkeypatch)
    svc.calendarios.find_one.return_value = None
    svc.calendarios.update_one.return_value = MagicMock(upserted_id=None)
    r = svc.guardar_calendario({
        "nombre": "Casa Lago", "source": "airbnb",
        "url": "https://example.com/x.ics", "color": "#ff0000",
        "thumbnail": "images/calendarios/casa_lago.png",
    })
    assert r["success"] is True
    assert r["calendario_id"] == "casa_lago"
    args, _ = svc.calendarios.update_one.call_args
    assert args[0] == {"calendario_id": "casa_lago"}
    assert args[1]["$set"]["color"] == "#ff0000"


def test_guardar_calendario_color_invalido_se_limpia(monkeypatch):
    svc = make_svc(monkeypatch)
    svc.calendarios.find_one.return_value = None
    svc.calendarios.update_one.return_value = MagicMock(upserted_id=None)
    r = svc.guardar_calendario({"nombre": "Casa Lago", "color": "rojo"})
    assert r["success"] is True
    args, _ = svc.calendarios.update_one.call_args
    assert args[1]["$set"]["color"] == ""


def test_guardar_calendario_slug_duplicado_agrega_sufijo(monkeypatch):
    svc = make_svc(monkeypatch)
    svc.calendarios.find_one.side_effect = lambda q: {"calendario_id": q["calendario_id"]} if q["calendario_id"] in ("casa_lago",) else None
    svc.calendarios.update_one.return_value = MagicMock(upserted_id=None)
    r = svc.guardar_calendario({"nombre": "Casa Lago"})
    assert r["calendario_id"] == "casa_lago_2"


def test_listar_calendarios(monkeypatch):
    svc = make_svc(monkeypatch)
    cursor = MagicMock()
    cursor.sort.return_value = [
        {"_id": "x", "calendario_id": "casa_lago", "nombre": "Casa Lago",
         "source": "airbnb", "url": "", "color": "#ff0000",
         "thumbnail": "images/calendarios/casa_lago.png", "logo": ""},
    ]
    svc.calendarios.find.return_value = cursor
    cals = svc.listar_calendarios()
    assert len(cals) == 1
    assert cals[0]["calendario_id"] == "casa_lago"
    assert cals[0]["color"] == "#ff0000"


def test_eliminar_calendario(monkeypatch):
    svc = make_svc(monkeypatch)
    svc.calendarios.delete_one.return_value = MagicMock(deleted_count=1)
    assert svc.eliminar_calendario("casa_lago") is True
    svc.calendarios.delete_one.return_value = MagicMock(deleted_count=0)
    assert svc.eliminar_calendario("inexistente") is False


def test_fetch_ignora_calendario_sin_url():
    from airbnb_agent.services.airbnb_calendar import CalendarService
    svc = CalendarService.__new__(CalendarService)
    svc.calendars = [
        {"calendario_id": "manual", "nombre": "Manual", "source": "admin", "url": ""},
    ]
    svc.last_fetch = None
    svc.cached_events = []
    svc.status = {}
    assert svc.fetch_events() == []


def test_fetch_calendar_descarga_solo_el_calendario_pedido():
    from airbnb_agent.services.airbnb_calendar import CalendarService
    svc = CalendarService.__new__(CalendarService)
    svc.calendars = [
        {"calendario_id": "nuevo", "nombre": "Nuevo", "source": "airbnb",
         "url": "https://example.com/nuevo.ics"},
        {"calendario_id": "otro", "nombre": "Otro", "source": "airbnb",
         "url": "https://example.com/otro.ics"},
    ]
    svc.last_fetch = None
    svc.cached_events = []
    svc.status = {"global": {}, "per_calendar": {}}
    llamados = []

    def fake_fetch_one(cfg):
        llamados.append(cfg["calendario_id"])
        return [{"start": "2099-06-10", "end": "2099-06-12",
                 "source": "airbnb", "calendario_id": "nuevo"}]

    svc._fetch_one = fake_fetch_one
    events = svc.fetch_calendar("nuevo")

    assert llamados == ["nuevo"]
    assert events[0]["calendario_id"] == "nuevo"
    assert svc.status["per_calendar"]["nuevo"]["connected"] is True
    assert svc.status["per_calendar"]["nuevo"]["events_count"] == 1
    assert "otro" not in svc.status["per_calendar"]


def test_fetch_calendar_sin_url_no_descarga():
    from airbnb_agent.services.airbnb_calendar import CalendarService
    svc = CalendarService.__new__(CalendarService)
    svc.calendars = [
        {"calendario_id": "manual", "nombre": "Manual", "source": "otro", "url": ""},
    ]
    svc.last_fetch = None
    svc.cached_events = []
    svc.status = {"global": {}, "per_calendar": {}}
    svc._fetch_one = lambda cfg: pytest.fail("no debe descargar un calendario sin URL")

    assert svc.fetch_calendar("manual") is None
    assert "manual" not in svc.status["per_calendar"]


def test_request_carga_calendarios_dinamicos_antes_de_fetch(
    flask_client, app_module
):
    """Un calendario recién creado en Atlas debe estar en memoria antes del fetch."""
    app_module.airbnb_service.calendars = [
        {"calendario_id": "env_uno", "nombre": "Env", "source": "airbnb",
         "url": "https://example.com/env.ics"},
    ]
    app_module.db_service.listar_calendarios.return_value = [
        {"calendario_id": "nuevo", "nombre": "Nuevo", "source": "airbnb",
         "url": "https://example.com/nuevo.ics", "dinamico": True},
    ]
    vistos = {}

    def fake_fetch():
        vistos["ids"] = [c["calendario_id"] for c in app_module.airbnb_service.calendars]
        return []

    app_module.airbnb_service.fetch_events.side_effect = fake_fetch
    response = flask_client.get("/api/events")

    assert response.status_code == 200
    assert "nuevo" in vistos["ids"]


def test_api_status_incluye_calendarios_dinamicos(flask_client, app_module):
    app_module.airbnb_service.calendars = [
        {"calendario_id": "env_uno", "nombre": "Env", "source": "airbnb",
         "url": "https://example.com/env.ics"},
    ]
    app_module.db_service.listar_calendarios.return_value = [
        {"calendario_id": "nuevo", "nombre": "Nuevo", "source": "airbnb",
         "url": "https://example.com/nuevo.ics", "dinamico": True},
    ]
    app_module.db_service.get_status.return_value = {
        "configured": False, "connected": False,
    }

    response = flask_client.get("/api/status")

    assert response.status_code == 200
    ids = [c["calendario_id"] for c in app_module.airbnb_service.calendars]
    assert "nuevo" in ids


def test_post_calendario_sincroniza_solo_el_calendario_nuevo(
    logged_in_flask_client, app_module
):
    app_module.airbnb_service.calendars = [
        {"calendario_id": "env_uno", "nombre": "Env", "source": "airbnb",
         "url": "https://example.com/env.ics"},
    ]
    app_module.db_service.listar_calendarios.return_value = [
        {"calendario_id": "casa_lago", "nombre": "Casa Lago", "source": "airbnb",
         "url": "https://example.com/x.ics", "dinamico": True},
    ]
    app_module.db_service.guardar_calendario.return_value = {
        "success": True, "calendario_id": "casa_lago", "nombre": "Casa Lago",
        "tiene_logo": False,
    }
    evento = {
        "start": "2099-06-10", "end": "2099-06-12", "source": "airbnb",
        "calendario_id": "casa_lago",
    }
    app_module.airbnb_service.fetch_calendar.return_value = [evento]
    app_module.db_service.forzar_sync.return_value = {
        "guardados": 1, "cancelados": 0,
    }

    response = logged_in_flask_client.post(
        "/api/calendarios",
        json={"nombre": "Casa Lago", "source": "airbnb",
              "url": "https://example.com/x.ics", "color": "#ff0000"},
    )

    assert response.status_code == 200
    data = response.get_json()
    assert data["sync"]["success"] is True
    assert data["sync"]["eventos"] == 1
    app_module.airbnb_service.fetch_calendar.assert_called_once_with("casa_lago")
    app_module.db_service.forzar_sync.assert_called_once()
    assert app_module.db_service.forzar_sync.call_args.args[0] == [evento]


def test_guardar_calendario_con_logo_binario(monkeypatch):
    svc = make_svc(monkeypatch)
    svc.calendarios.find_one.return_value = None
    svc.calendarios.update_one.return_value = MagicMock(upserted_id=None)
    r = svc.guardar_calendario({
        "nombre": "Casa Lago", "source": "airbnb",
        "logo_bytes": b"\x89PNG...",
        "logo_mime": "image/png",
        "logo_nombre": "logo.png",
    })
    assert r["success"] is True
    assert r["tiene_logo"] is True
    args, _ = svc.calendarios.update_one.call_args
    guardado = args[1]["$set"]
    assert bytes(guardado["logo_bin"]) == b"\x89PNG..."
    assert guardado["logo_mime"] == "image/png"


def test_listar_calendarios_no_transfiere_logo_bin(monkeypatch):
    """Los logos binarios no deben viajar en cada listado de calendarios.

    `listar_calendarios()` se ejecuta en cada request (before_request); si
    trae `logo_bin` completo, cada request tarda ~24s contra MongoDB.
    """
    svc = make_svc(monkeypatch)
    cursor = MagicMock()
    cursor.sort.return_value = [
        {"_id": "x", "calendario_id": "con_logo", "nombre": "Con Logo",
         "source": "airbnb", "url": "", "color": "", "tiene_logo": True},
        {"_id": "y", "calendario_id": "sin_logo", "nombre": "Sin Logo",
         "source": "airbnb", "url": "", "color": "", "tiene_logo": False},
    ]
    svc.calendarios.find.return_value = cursor
    cals = {c["calendario_id"]: c for c in svc.listar_calendarios()}

    args, _ = svc.calendarios.find.call_args
    proyeccion = args[1] if len(args) > 1 else {}
    assert "logo_bin" not in proyeccion
    assert "$logo_bin" in str(proyeccion.get("tiene_logo", ""))
    assert cals["con_logo"]["tiene_logo"] is True
    assert cals["sin_logo"]["tiene_logo"] is False
    assert "logo_bin" not in cals["con_logo"]


def test_listar_calendarios_con_tiene_logo(monkeypatch):
    svc = make_svc(monkeypatch)
    cursor = MagicMock()
    cursor.sort.return_value = [
        {"_id": "x", "calendario_id": "con_logo", "nombre": "Con Logo",
         "source": "airbnb", "url": "", "color": "",
         "tiene_logo": True, "logo_mime": "image/png"},
        {"_id": "y", "calendario_id": "sin_logo", "nombre": "Sin Logo",
         "source": "airbnb", "url": "", "color": "", "tiene_logo": False},
    ]
    svc.calendarios.find.return_value = cursor
    cals = {c["calendario_id"]: c for c in svc.listar_calendarios()}
    assert cals["con_logo"]["tiene_logo"] is True
    assert cals["sin_logo"]["tiene_logo"] is False


def test_obtener_logo_calendario(monkeypatch):
    from bson import Binary
    svc = make_svc(monkeypatch)
    svc.calendarios.find_one.return_value = {
        "calendario_id": "casa_lago",
        "logo_bin": Binary(b"\x89PNG..."), "logo_mime": "image/png",
    }
    contenido, mime = svc.obtener_logo_calendario("casa_lago")
    assert bytes(contenido) == b"\x89PNG..."
    assert mime == "image/png"
    svc.calendarios.find_one.return_value = {"calendario_id": "otro"}
    assert svc.obtener_logo_calendario("otro") is None


def test_get_logo_endpoint(logged_in_flask_client, app_module):
    app_module.db_service.obtener_logo_calendario.return_value = (b"\x89PNG...", "image/png")
    r = logged_in_flask_client.get("/api/calendarios/casa_lago/logo")
    assert r.status_code == 200
    assert r.content_type == "image/png"
    assert r.get_data() == b"\x89PNG..."
    app_module.db_service.obtener_logo_calendario.return_value = None
    r2 = logged_in_flask_client.get("/api/calendarios/sin_logo/logo")
    assert r2.status_code == 404


def test_post_calendario_con_logo_y_color(logged_in_flask_client, app_module):
    app_module.db_service.listar_calendarios.return_value = []
    app_module.db_service.guardar_calendario.return_value = {
        "success": True, "calendario_id": "casa_lago", "nombre": "Casa Lago",
        "tiene_logo": True,
    }
    png = (
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
        b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\x0f\x00"
        b"\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82"
    )
    r = logged_in_flask_client.post(
        "/api/calendarios",
        data={"nombre": "Casa Lago", "source": "airbnb",
              "url": "https://example.com/x.ics", "color": "#ff0000",
              "imagen": (io.BytesIO(png), "logo.png")},
        content_type="multipart/form-data",
    )
    assert r.status_code == 200
    data = r.get_json()
    assert data["success"] is True
    assert data["calendario_id"] == "casa_lago"
    assert data["logo_url"] == "/api/calendarios/casa_lago/logo"
    args, _ = app_module.db_service.guardar_calendario.call_args
    assert args[0]["color"] == "#ff0000"
    assert args[0]["logo_bytes"] == png
    assert args[0]["logo_mime"] == "image/png"


def test_post_calendario_logo_invalido_devuelve_json(logged_in_flask_client, app_module, monkeypatch):
    """Extensión no soportada o tamaño excedido => 400 JSON (nunca HTML)."""
    app_module.db_service.listar_calendarios.return_value = []
    r = logged_in_flask_client.post(
        "/api/calendarios",
        data={"nombre": "Casa Lago", "imagen": (io.BytesIO(b"exe..."), "logo.exe")},
        content_type="multipart/form-data",
    )
    assert r.status_code == 400
    assert r.content_type.startswith("application/json")
    assert r.get_json()["success"] is False

    monkeypatch.setattr(app_module, "CALENDARIO_IMAGEN_MAX_BYTES", 10)
    r2 = logged_in_flask_client.post(
        "/api/calendarios",
        data={"nombre": "Casa Lago",
              "imagen": (io.BytesIO(b"0" * 100), "logo.png")},
        content_type="multipart/form-data",
    )
    assert r2.status_code == 400
    assert r2.get_json()["success"] is False


def test_post_calendario_requiere_login(flask_client, app_module):
    r = flask_client.post("/api/calendarios", data={"nombre": "X"})
    assert r.status_code == 401


def test_api_calendarios_incluye_url(logged_in_flask_client, app_module, monkeypatch):
    from unittest.mock import MagicMock
    app_module.airbnb_service.calendars = [
        {"calendario_id": "env_uno", "nombre": "Env", "source": "airbnb",
         "url": "https://x.ics", "imagen": "", "thumbnail": "", "logo": ""},
    ]
    app_module.db_service.listar_calendarios.return_value = []
    monkeypatch.setattr(app_module.db_service, "connect", MagicMock(return_value=False))
    c0 = logged_in_flask_client.get("/api/calendarios").get_json()["configured"][0]
    assert c0["url"] == "https://x.ics"


def test_put_calendario_actualiza(logged_in_flask_client, app_module):
    app_module.airbnb_service.calendars = [
        {"calendario_id": "env_uno", "nombre": "Env", "source": "airbnb", "url": "https://x"},
    ]
    app_module.db_service.listar_calendarios.return_value = [
        {"calendario_id": "casa_lago", "nombre": "Casa Lago", "source": "airbnb",
         "url": "", "color": "", "tiene_logo": True, "dinamico": True},
    ]
    app_module.db_service.guardar_calendario.return_value = {
        "success": True, "calendario_id": "casa_lago", "nombre": "Casa Lago Nuevo",
        "tiene_logo": True,
    }
    png = b"\x89PNG" + b"1" * 100
    r = logged_in_flask_client.put(
        "/api/calendarios/casa_lago",
        data={"nombre": "Casa Lago Nuevo", "source": "booking",
              "url": "https://example.com/n.ics", "color": "#00ff00",
              "imagen": (io.BytesIO(png), "nuevo.png")},
        content_type="multipart/form-data",
    )
    assert r.status_code == 200
    data = r.get_json()
    assert data["success"] is True
    assert data["logo_url"] == "/api/calendarios/casa_lago/logo"
    args, kwargs = app_module.db_service.guardar_calendario.call_args
    assert kwargs.get("calendario_id") == "casa_lago" or (len(args) > 1 and args[1] == "casa_lago")
    assert args[0]["nombre"] == "Casa Lago Nuevo"
    assert args[0]["logo_bytes"] == png


def test_put_calendario_sin_logo_conserva_binario(logged_in_flask_client, app_module):
    app_module.airbnb_service.calendars = []
    app_module.db_service.listar_calendarios.return_value = [
        {"calendario_id": "casa_lago", "nombre": "Casa Lago", "dinamico": True,
         "tiene_logo": True},
    ]
    app_module.db_service.guardar_calendario.return_value = {
        "success": True, "calendario_id": "casa_lago", "tiene_logo": True,
    }
    r = logged_in_flask_client.put(
        "/api/calendarios/casa_lago",
        data={"nombre": "Casa Lago Editada"},
        content_type="multipart/form-data",
    )
    assert r.status_code == 200
    args, _ = app_module.db_service.guardar_calendario.call_args
    assert not args[0].get("logo_bytes")


def test_put_calendario_env_rechazado(logged_in_flask_client, app_module):
    app_module.airbnb_service.calendars = [
        {"calendario_id": "env_uno", "nombre": "Env", "source": "airbnb", "url": "https://x"},
    ]
    r = logged_in_flask_client.put("/api/calendarios/env_uno", data={"nombre": "X"})
    assert r.status_code == 400


def test_put_calendario_inexistente_404(logged_in_flask_client, app_module):
    app_module.airbnb_service.calendars = []
    app_module.db_service.listar_calendarios.return_value = []
    r = logged_in_flask_client.put("/api/calendarios/fantasma", data={"nombre": "X"})
    assert r.status_code == 404


def test_delete_calendario_dinamico(logged_in_flask_client, app_module):
    app_module.airbnb_service.calendars = [
        {"calendario_id": "env_uno", "nombre": "Env", "source": "airbnb", "url": "https://x"},
    ]
    app_module.db_service.eliminar_calendario.return_value = True
    r = logged_in_flask_client.delete("/api/calendarios/casa_lago")
    assert r.status_code == 200
    assert r.get_json()["success"] is True


def test_delete_calendario_env_rechazado(logged_in_flask_client, app_module):
    app_module.airbnb_service.calendars = [
        {"calendario_id": "env_uno", "nombre": "Env", "source": "airbnb", "url": "https://x"},
    ]
    r = logged_in_flask_client.delete("/api/calendarios/env_uno")
    assert r.status_code == 400
