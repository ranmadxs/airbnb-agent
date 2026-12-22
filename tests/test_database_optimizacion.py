"""Optimizaciones DB para ranking: sin ping por operación, pagos y gastos en una pasada."""
from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from airbnb_agent.services.database import DatabaseService


pytestmark = pytest.mark.filterwarnings("ignore::DeprecationWarning")


def make_db_service():
    svc = DatabaseService.__new__(DatabaseService)
    svc.uri = ""
    svc.client = None
    svc.db = None
    svc.db_bci = None
    svc.reservas = None
    svc.dias = None
    svc.calendarios = None
    svc.alojamientos = None
    svc.connected = False
    svc.ultima_sync = None
    svc.sync_interval = 300
    return svc


def _cursor(docs):
    cursor = MagicMock()
    cursor.sort.return_value = cursor
    cursor.__iter__ = lambda self: iter(docs)
    return cursor


class TestConnectSinPingPorOperacion:
    def test_connect_no_hace_ping_al_reutilizar_cliente(self, monkeypatch):
        svc = make_db_service()
        svc.uri = "mongodb://fake-host:27017/test"

        fake_client = MagicMock()
        fake_client.admin.command = MagicMock(side_effect=AssertionError("no debe hacer ping"))
        fake_client.__getitem__.return_value = MagicMock()
        fake_client.admin.command.return_value = {"ok": 1}
        fake_db = MagicMock()
        fake_client.__getitem__.side_effect = lambda name: fake_db

        class FakeMongoClient:
            def __new__(cls, *args, **kwargs):
                return fake_client

        monkeypatch.setattr("pymongo.MongoClient", FakeMongoClient)
        assert svc.connect() is True
        assert fake_client.admin.command.call_count == 0
        # segunda llamada reutiliza cliente, sin ping
        assert svc.connect() is True
        assert fake_client.admin.command.call_count == 0

    def test_get_status_sigue_haciendo_ping(self, monkeypatch):
        svc = make_db_service()
        svc.uri = "mongodb://fake-host:27017/test"
        svc.client = MagicMock()
        svc.connected = True
        svc.client.admin.command.return_value = {"ok": 1}
        status = svc.get_status()
        assert status["connected"] is True
        svc.client.admin.command.assert_called_once_with("ping")


class TestPagosArriendoOptimizados:
    def _docs(self):
        return [
            {"_id": "a1", "fecha": "05-03-2026", "descripcion": "TRANSF ARRIENDO X",
             "abono": 500000.0, "cargo": 0.0, "trx_key": "k-arriendo"},
            {"_id": "a2", "fecha": "10-11-2026", "descripcion": "TRANSF ARRIENDO X",
             "abono": 250000.0, "cargo": 0.0, "trx_key": "k-arriendo-2"},
            {"_id": "s1", "fecha": "06-03-2026", "descripcion": "SUELDO Y",
             "abono": 900000.0, "cargo": 0.0, "trx_key": "k-sueldo"},
        ]

    def test_obtener_pagos_arriendo_anio_escanea_una_vez_y_aliases_una_vez(self, monkeypatch):
        svc = make_db_service()
        monkeypatch.setattr(svc, "connect", lambda: True)
        svc.transacciones_bci = MagicMock()
        svc.transacciones_bci.find.return_value = _cursor(self._docs())
        alias_map = MagicMock(return_value={
            "TRANSF ARRIENDO X": {"alias": "Arriendo X", "categoria": "arriendo",
                                   "calendario_id": "casa_costa"},
            "SUELDO Y": {"alias": "Mi Sueldo", "categoria": "sueldo", "calendario_id": ""},
        })
        monkeypatch.setattr(svc, "obtener_alias_map", alias_map)

        pagos = svc.obtener_pagos_arriendo_anio(2026)
        assert len(pagos) == 2
        assert [p["start"] for p in pagos] == ["2026-03-05", "2026-11-10"]
        assert svc.transacciones_bci.find.call_count == 1
        alias_map.assert_called_once()
        query = svc.transacciones_bci.find.call_args[0][0]
        assert "2026" in str(query)

    def test_obtener_pagos_arriendo_todos_escanea_una_vez(self, monkeypatch):
        svc = make_db_service()
        monkeypatch.setattr(svc, "connect", lambda: True)
        svc.transacciones_bci = MagicMock()
        svc.transacciones_bci.find.return_value = _cursor(self._docs())
        alias_map = MagicMock(return_value={
            "TRANSF ARRIENDO X": {"alias": "Arriendo X", "categoria": "arriendo",
                                   "calendario_id": "casa_costa"},
        })
        monkeypatch.setattr(svc, "obtener_alias_map", alias_map)
        pagos = svc.obtener_pagos_arriendo_todos()
        assert len(pagos) == 2
        assert svc.transacciones_bci.find.call_count == 1
        alias_map.assert_called_once()


class TestGastosDetalleAnios:
    def _svc_con_gastos(self, monkeypatch, docs_por_coleccion):
        svc = make_db_service()
        monkeypatch.setattr(svc, "connect", lambda: True)
        db = MagicMock()

        def getitem(name):
            coll = MagicMock()
            coll.find.return_value = _cursor(docs_por_coleccion.get(name, []))
            return coll

        db.__getitem__.side_effect = getitem
        svc.db = db
        return svc

    def test_reserva_ligera_proyecta_solo_campos_del_ranking(self, monkeypatch):
        svc = make_db_service()
        monkeypatch.setattr(svc, "connect", lambda: True)
        svc.reservas = MagicMock()
        svc.reservas.find.return_value = _cursor([{
            "_id": "r1", "event_start": "2026-03-10", "event_end": "2026-03-12",
            "estado": "reservado", "source": "airbnb", "precio": 100000,
            "extra_valor": 5000, "calendario_id": "casa_costa",
            "alojamiento_id": "casa_costa", "nombre_huesped": "Ana",
        }])
        eventos = svc.obtener_eventos_formato_ical(ligero=True)
        proj = svc.reservas.find.call_args[0][1]
        assert set(proj) == {
            "event_start", "event_end", "summary", "source", "calendario_id",
            "alojamiento_id", "estado", "precio", "extra_valor", "nombre_huesped",
        }
        assert eventos[0]["start"] == "2026-03-10"
        assert eventos[0]["precio"] == 100000
        assert eventos[0]["nombre_huesped"] == "Ana"
        assert "reservation_url" not in eventos[0]

    def test_detalle_un_anio_agrega_por_mes_y_por_calendario(self, monkeypatch):
        docs = {
            "gastos_agua": [
                {"fecha_pago": "2026-03-05", "valor": 10000, "pagado": True,
                 "calendario_id": "paraiso_los_quinquelles_1"},
                {"fecha_pago": "2026-04-10", "valor": 5000, "pagado": False,
                 "calendario_id": None},
            ],
            "gastos_internet": [
                {"fecha_pago": "2026-03-15", "valor": 20000, "pagado": True,
                 "calendario_id": "santiago_magno"},
            ],
        }
        svc = self._svc_con_gastos(monkeypatch, docs)
        detalle = svc.obtener_gastos_detalle_anios([2026])
        d = detalle[2026]
        assert d["por_mes"][3]["agua"] == 10000
        assert d["por_mes"][3]["internet"] == 20000
        assert d["por_mes"][4]["agua"] == 5000
        assert d["por_mes"][4]["proximos"] == 5000
        assert d["por_calendario"]["paraiso_los_quinquelles_1"] == 10000
        assert d["por_calendario"]["santiago_magno"] == 20000
        assert d["por_calendario"]["__legacy__"] == 5000

    def test_detalle_varios_anios_una_sola_lectura_por_coleccion(self, monkeypatch):
        docs = {
            "gastos_agua": [
                {"fecha_pago": "2025-06-05", "valor": 7000, "pagado": True,
                 "calendario_id": "casa_costa"},
                {"fecha_pago": "2026-06-05", "valor": 9000, "pagado": True,
                 "calendario_id": "casa_costa"},
            ],
        }
        svc = self._svc_con_gastos(monkeypatch, docs)
        detalle = svc.obtener_gastos_detalle_anios([2026, 2025])
        assert set(detalle.keys()) == {2025, 2026}
        assert detalle[2025]["por_mes"][6]["agua"] == 7000
        assert detalle[2026]["por_mes"][6]["agua"] == 9000
        assert detalle[2025]["por_calendario"]["casa_costa"] == 7000
        assert detalle[2026]["por_calendario"]["casa_costa"] == 9000
        # 6 colecciones, no 6 por año
        assert svc.db.__getitem__.call_count == 6
