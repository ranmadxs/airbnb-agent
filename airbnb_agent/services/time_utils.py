"""Utilidades centrales de fecha/hora en la zona horaria de la propiedad.

Toda la lógica de negocio (qué día es "hoy", ventas, checkouts, sync, etc.)
debe usar estos helpers en vez de ``datetime.now()``/``date.today()``, porque
en Vercel el proceso corre en UTC y Chile está 3 o 4 horas detrás.
"""
from __future__ import annotations

import os
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

load_dotenv()

TIMEZONE = os.getenv("TIMEZONE", "America/Santiago")
ZONA_HORARIA = ZoneInfo(TIMEZONE)


def ahora_local(momento: datetime | None = None) -> datetime:
    """Devuelve la fecha/hora actual (o ``momento``) en la zona de Chile.

    Si se entrega un datetime "naive" se interpreta como UTC, que es como se
    guardaban históricamente los timestamps del proyecto.
    """
    if momento is None:
        momento = datetime.now(timezone.utc)
    elif momento.tzinfo is None:
        momento = momento.replace(tzinfo=timezone.utc)
    return momento.astimezone(ZONA_HORARIA)


def hoy_local(momento: datetime | None = None) -> date:
    """Fecha actual en la zona horaria de la propiedad."""
    return ahora_local(momento).date()


def fecha_hoy_local(momento: datetime | None = None) -> str:
    """Fecha actual en formato ISO ``YYYY-MM-DD`` en la zona de la propiedad."""
    return hoy_local(momento).isoformat()
