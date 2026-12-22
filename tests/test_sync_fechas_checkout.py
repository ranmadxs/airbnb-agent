"""Regresiones de sync cuando Booking cambia fechas o llega el día de checkout.

Booking exporta solo las noches aún disponibles: recorta el check-in de una
estadía en curso y elimina el evento en el día de checkout. El sync no debe
borrar una reserva vigente/finalizada ni perder los datos manuales cuando
cambian las fechas de una reserva existente.
"""
from __future__ import annotations

import copy
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pytest

from airbnb_agent.services.database import DatabaseService

pytestmark = pytest.mark.filterwarnings("ignore::DeprecationWarning")


def _dia(offset: int) -> str:
    from airbnb_agent.services.time_utils import hoy_local
    return (hoy_local() + timedelta(days=offset)).isoformat()


def _coincide(valor, condicion) -> bool:
    if isinstance(condicion, dict):
        for op, esperado in condicion.items():
            if op == "$gte" and not (valor is not None and valor >= esperado):
                return False
            if op == "$gt" and not (valor is not None and valor > esperado):
                return False
            if op == "$lte" and not (valor is not None and valor <= esperado):
                return False
            if op == "$lt" and not (valor is not None and valor < esperado):
                return False
            if op == "$ne" and valor == esperado:
                return False
            if op == "$in" and valor not in esperado:
                return False
            if op == "$nin" and valor in esperado:
                return False
        return True
    return valor == condicion


class _FakeCollection:
    """Colección en memoria con las operaciones que usa guardar_eventos."""

    def __init__(self, docs=None):
        self.docs = [copy.deepcopy(d) for d in (docs or [])]
        self._secuencia = 0

    def _match(self, doc, filtro):
        return all(_coincide(doc.get(k), v) for k, v in (filtro or {}).items())

    def find(self, filtro=None, proyeccion=None):
        return [copy.deepcopy(d) for d in self.docs if self._match(d, filtro)]

    def find_one(self, filtro=None, proyeccion=None):
        for d in self.docs:
            if self._match(d, filtro):
                return copy.deepcopy(d)
        return None

    def update_many(self, filtro, update):
        cambios = 0
        for d in self.docs:
            if self._match(d, filtro):
                d.update(update.get("$set", {}))
                cambios += 1
        return SimpleNamespace(modified_count=cambios, matched_count=cambios)

    def delete_many(self, filtro):
        antes = len(self.docs)
        self.docs = [d for d in self.docs if not self._match(d, filtro)]
        return SimpleNamespace(deleted_count=antes - len(self.docs))

    def bulk_write(self, ops):
        insertados = modificados = 0
        for op in ops:
            filtro = op._filter
            update = op._doc
            existentes = [d for d in self.docs if self._match(d, filtro)]
            if existentes:
                existentes[0].update(update.get("$set", {}))
                modificados += 1
                continue
            if not getattr(op, "_upsert", False):
                continue
            nuevo = {}
            for k, v in filtro.items():
                if not isinstance(v, dict):
                    nuevo[k] = v
            self._secuencia += 1
            nuevo.setdefault("_id", f"nuevo-{self._secuencia}")
            nuevo.update(update.get("$setOnInsert", {}))
            nuevo.update(update.get("$set", {}))
            self.docs.append(nuevo)
            insertados += 1
        return SimpleNamespace(upserted_count=insertados, modified_count=modificados)


def _svc(reservas=None, dias=None) -> DatabaseService:
    svc = DatabaseService.__new__(DatabaseService)
    svc.uri = ""
    svc.client = None
    svc.db = None
    svc.db_bci = None
    svc.reservas = _FakeCollection(reservas)
    svc.dias = _FakeCollection(dias)
    svc.connected = False
    svc.ultima_sync = None
    svc.sync_interval = 300
    svc.connect = lambda: True
    return svc


def _booking_event(start: str, end: str, uid: str) -> dict:
    return {
        "start": start,
        "end": end,
        "days": (date.fromisoformat(end) - date.fromisoformat(start)).days,
        "summary": "CLOSED - Not available",
        "reservation_url": None,
        "codigo_reserva": None,
        "source": "booking",
        "calendario_id": "santiago_magno_booking",
        "alojamiento_id": "santiago_magno",
        "ical_uid": uid,
        "es_reserva": True,
    }


def _reserva_doc(**overrides) -> dict:
    doc = {
        "_id": "reserva-bernardita",
        "event_start": _dia(-2),
        "event_end": _dia(0),
        "days": 2,
        "estado": "reservado",
        "source": "booking",
        "calendario_id": "santiago_magno_booking",
        "alojamiento_id": "santiago_magno",
        "ical_uid": "bernardita@booking.com",
        "codigo_reserva": None,
        "summary": "Reservado por usuarios de Booking",
        "nombre_huesped": "Bernardita Almonacid Navarro",
        "precio": 40000,
        "readonly": False,
        "created_at": datetime(2026, 12, 15, 12, 0, 0),
        "updated_at": datetime(2026, 12, 19, 19, 0, 0),
    }
    doc.update(overrides)
    return doc


class TestSyncBookingCheckout:
    def test_evento_que_termina_manana_en_chile_se_sincroniza(self, monkeypatch):
        from datetime import datetime as datetime_base, timezone
        import airbnb_agent.services.database as database_module

        class _RelojServidorUTC(datetime_base):
            @classmethod
            def now(cls, tz=None):
                # 22-dic 02:30 UTC == 21-dic 23:30 en Chile
                instante = datetime_base(2026, 12, 22, 2, 30, tzinfo=timezone.utc)
                if tz is None:
                    return instante.replace(tzinfo=None)
                return instante.astimezone(tz)

        monkeypatch.setattr(database_module, "datetime", _RelojServidorUTC)
        # El helper central debe devolver la fecha local de Chile (2026-12-21).
        monkeypatch.setattr(
            database_module,
            "fecha_hoy_local",
            lambda: "2026-12-21",
            raising=False,
        )
        activo = _booking_event("2026-12-21", "2026-12-22", "hmfd4rscw8@airbnb.com")
        finalizado = _booking_event("2026-12-20", "2026-12-21", "hmviejo@airbnb.com")
        svc = _svc()

        svc.guardar_eventos([activo, finalizado], audit={"user_origin": "t", "user_agent": "t"})

        guardado = svc.reservas.find_one({"ical_uid": "hmfd4rscw8@airbnb.com"})
        assert guardado is not None, "la reserva 21→22 se omitió por usar la fecha UTC"
        assert guardado["event_start"] == "2026-12-21"
        assert guardado["event_end"] == "2026-12-22"
        assert svc.reservas.find_one({"ical_uid": "hmviejo@airbnb.com"}) is None

    def test_reserva_que_termina_hoy_no_se_borra_si_booking_ya_no_la_exporta(self):
        actual = _reserva_doc()
        otro_evento = _booking_event(_dia(20), _dia(27), "gaby@booking.com")
        svc = _svc(reservas=[actual], dias=[
            {"fecha": _dia(-2), "source": "booking", "calendario_id": "santiago_magno_booking",
             "event_start": _dia(-2), "event_end": _dia(0), "estado": "reservado"}
        ])

        svc.guardar_eventos([otro_evento], audit={"user_origin": "t", "user_agent": "t"})

        guardada = svc.reservas.find_one({"_id": "reserva-bernardita"})
        assert guardada is not None, "la reserva de Bernardita desapareció en su día de checkout"
        assert guardada["event_start"] == _dia(-2)
        assert guardada["event_end"] == _dia(0)
        assert guardada["nombre_huesped"] == "Bernardita Almonacid Navarro"
        assert guardada["precio"] == 40000
        assert guardada["readonly"] is False

    def test_sync_actualiza_fechas_sin_perder_datos_manuales_de_la_reserva(self):
        inicio_viejo, fin_viejo = _dia(30), _dia(34)
        inicio_nuevo, fin_nuevo = _dia(30), _dia(33)
        actual = _reserva_doc(
            event_start=inicio_viejo,
            event_end=fin_viejo,
            ical_uid="bernardita@booking.com",
        )
        evento_actualizado = _booking_event(
            inicio_nuevo, fin_nuevo, "bernardita-rekey@booking.com"
        )
        svc = _svc(reservas=[actual])

        svc.guardar_eventos([evento_actualizado], audit={"user_origin": "t", "user_agent": "t"})

        activas = [d for d in svc.reservas.docs if d.get("source") == "booking"]
        assert len(activas) == 1, f"debe quedar una sola reserva vigente, docs={activas}"
        guardada = activas[0]
        assert guardada["_id"] == "reserva-bernardita"
        assert guardada["event_start"] == inicio_nuevo
        assert guardada["event_end"] == fin_nuevo
        assert guardada["nombre_huesped"] == "Bernardita Almonacid Navarro"
        assert guardada["precio"] == 40000

    def test_booking_recorta_checkin_en_curso_y_preserva_la_reserva_original(self):
        inicio_original, fin = _dia(-2), _dia(2)
        actual = _reserva_doc(event_start=inicio_original, event_end=fin)
        # Booking re-exporta la estadía en curso solo con las noches restantes
        # (hoy → checkout) y con un UID nuevo.
        recortado = _booking_event(_dia(0), fin, "bernardita-trim@booking.com")
        svc = _svc(reservas=[actual])

        svc.guardar_eventos([recortado], audit={"user_origin": "t", "user_agent": "t"})

        activas = [d for d in svc.reservas.docs if d.get("source") == "booking"]
        assert len(activas) == 1
        guardada = activas[0]
        assert guardada["_id"] == "reserva-bernardita"
        assert guardada["event_start"] == inicio_original
        assert guardada["event_end"] == fin
        assert guardada["nombre_huesped"] == "Bernardita Almonacid Navarro"
        assert guardada["precio"] == 40000

    def test_reserva_futura_no_protegida_que_desaparece_del_ical_si_se_elimina(self):
        futura_inicio, futura_fin = _dia(35), _dia(38)
        actual = _reserva_doc(
            _id="reserva-futura",
            event_start=futura_inicio,
            event_end=futura_fin,
            ical_uid="futura@booking.com",
        )
        otro_evento = _booking_event(_dia(20), _dia(27), "gaby@booking.com")
        svc = _svc(reservas=[actual])

        svc.guardar_eventos([otro_evento], audit={"user_origin": "t", "user_agent": "t"})

        assert svc.reservas.find_one({"_id": "reserva-futura"}) is None
