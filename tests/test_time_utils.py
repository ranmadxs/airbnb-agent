"""Tests del helper central de zona horaria (America/Santiago)."""
from __future__ import annotations

from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

from airbnb_agent.services.time_utils import (
    TIMEZONE,
    ahora_local,
    fecha_hoy_local,
    hoy_local,
)


def test_servidor_utc_ya_es_manana_pero_en_chile_sigue_siendo_hoy():
    # 22-dic 02:30 UTC == 21-dic 23:30 en Chile (UTC-3)
    instante = datetime(2026, 12, 22, 2, 30, tzinfo=timezone.utc)

    ahora = ahora_local(instante)
    assert ahora.tzinfo == ZoneInfo(TIMEZONE)
    assert ahora.hour == 23
    assert ahora.minute == 30

    assert hoy_local(instante) == date(2026, 12, 21)
    assert fecha_hoy_local(instante) == "2026-12-21"


def test_hoy_local_por_defecto_entrega_fecha_de_chile():
    ahora = ahora_local()
    assert ahora.tzinfo == ZoneInfo(TIMEZONE)
    assert hoy_local() == ahora.date()
    assert fecha_hoy_local() == ahora.date().isoformat()
