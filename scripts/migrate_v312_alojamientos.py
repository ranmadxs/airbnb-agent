#!/usr/bin/env python3
"""
Migración v3.12.0: agrega alojamiento_id a reservas/días existentes.

Contexto:
- v3.12.0 agrupa varios calendarios/canales (Airbnb + Booking) bajo un
  `alojamiento_id`. Los calendarios de .env pueden definir su alojamiento_id;
  si no lo definen, cada calendario es su propio alojamiento.
- Las reservas nuevas de iCal ya guardan alojamiento_id. Este script completa
  los documentos históricos para que filtros, ingresos y ranking puedan agrupar
  por alojamiento sin depender del fallback.

Comportamiento:
- Lee los calendarios configurados en .env (sin descargar iCal) y los
  calendarios dinámicos de MongoDB para construir {calendario_id: alojamiento_id}.
- Backfill en `reservas` y `dias`: docs sin alojamiento_id (o null) que tengan
  calendario_id. Si un calendario no aparece en la config, usa su propio
  calendario_id como alojamiento (mismo fallback que la app).
- Crea documentos mínimos en `alojamientos` para los alojamientos detectados
  que aún no existan (no pisa nombres/colores existentes).
- Es idempotente: correrlo dos veces no modifica nada la segunda vez.

Uso:
    python scripts/migrate_v312_alojamientos.py [--dry-run]
"""
import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from airbnb_agent.services.time_utils import ahora_local

env_path = ROOT / ".env"
if env_path.exists():
    from dotenv import load_dotenv
    load_dotenv(env_path)

MONGODB_URI = os.getenv("MONGODB_URI")
if not MONGODB_URI:
    print("❌ MONGODB_URI no configurado en .env")
    sys.exit(1)


def _mapa_calendarios(db):
    """Retorna {calendario_id: alojamiento_id} de .env + dinámicos."""
    mapa = {}
    try:
        from airbnb_agent.services.airbnb_calendar import CalendarService
        for cal in CalendarService()._load_calendars():
            cid = cal.get("calendario_id")
            if cid:
                mapa[cid] = cal.get("alojamiento_id") or cid
    except Exception as e:
        print(f"⚠️ No se pudieron leer calendarios .env: {e}")
    try:
        for doc in db["calendarios"].find({}, {"calendario_id": 1, "alojamiento_id": 1}):
            cid = (doc.get("calendario_id") or "").strip()
            if cid:
                mapa[cid] = (doc.get("alojamiento_id") or cid).strip()
    except Exception as e:
        print(f"⚠️ No se pudieron leer calendarios dinámicos: {e}")
    return mapa


def main():
    parser = argparse.ArgumentParser(
        description="Migración v3.12.0: alojamiento_id en reservas/días")
    parser.add_argument("--dry-run", action="store_true",
                        help="Solo mostrar, no escribir")
    args = parser.parse_args()

    from pymongo import MongoClient

    client = MongoClient(MONGODB_URI, serverSelectionTimeoutMS=5000)
    client.admin.command("ping")
    db = client["airbnb-db"]

    mapa = _mapa_calendarios(db)
    if not mapa:
        print("⚠️ No se encontraron calendarios configurados; nada que agrupar.")
    else:
        for cid, aid in sorted(mapa.items()):
            if cid != aid:
                print(f"   canal {cid} → alojamiento {aid}")

    total_res = 0
    total_dias = 0
    for coleccion in ("reservas", "dias"):
        coll = db[coleccion]
        print(f"\n📦 {coleccion}")
        for cid, aid in sorted(mapa.items()):
            query = {
                "calendario_id": cid,
                "$or": [
                    {"alojamiento_id": None},
                    {"alojamiento_id": {"$exists": False}},
                    {"alojamiento_id": ""},
                ],
            }
            n = coll.count_documents(query)
            if not n:
                continue
            print(f"  {cid}: {n} docs → alojamiento_id='{aid}'")
            if not args.dry_run:
                coll.update_many(query, {"$set": {"alojamiento_id": aid}})
            if coleccion == "reservas":
                total_res += n
            else:
                total_dias += n

    # Documentos mínimos de alojamiento (sin pisar los existentes).
    if not args.dry_run and mapa:
        desde = {v for v in mapa.values() if v}
        for aid in sorted(desde):
            if db["alojamientos"].find_one({"alojamiento_id": aid}):
                continue
            # Nombre/color del calendario principal (id == alojamiento_id) si existe.
            from airbnb_agent.services.airbnb_calendar import CalendarService
            cals = [c for c in CalendarService()._load_calendars()
                    if c.get("calendario_id") == aid]
            nombre = cals[0]["nombre"] if cals else aid.replace("_", " ").title()
            color = (cals[0].get("color") if cals else "") or ""
            db["alojamientos"].insert_one({
                "alojamiento_id": aid,
                "nombre": nombre,
                "color": color,
                "created_at": ahora_local().isoformat(),
                "updated_at": ahora_local().isoformat(),
            })
            print(f"\n🏠 Alojamiento creado: {aid} ({nombre})")

    if args.dry_run:
        print(f"\n[DRY-RUN] reservas a migrar: {total_res}, días: {total_dias}. NO se escribió nada.")
    else:
        print(f"\n✅ Reservas migradas: {total_res}; días migrados: {total_dias}.")
        print("   Idempotente: correr de nuevo no modifica docs ya migrados.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
