"""
Servicio para operaciones de base de datos MongoDB
"""
import os
import re
import threading
from datetime import datetime, timedelta
from dotenv import load_dotenv

from .airbnb_calendar import _slugify
from .time_utils import ahora_local, fecha_hoy_local

load_dotenv()

MONGODB_URI = os.getenv("MONGODB_URI", "")


class DatabaseService:
    """Servicio para operaciones de MongoDB."""
    
    def __init__(self):
        self.uri = MONGODB_URI
        self.client = None
        self.db = None
        self.db_bci = None
        self.reservas = None
        self.dias = None
        self.calendarios = None
        self.alojamientos = None
        self.connected = False
        self.ultima_sync = None
        self.sync_interval = 300  # 5 minutos
        
        # Intentar conectar al inicializar si está configurado
        if self.uri:
            self.connect()
    
    def connect(self):
        """Conecta a MongoDB (sin ping en cada operación).

        El ping por operación agregaba un round-trip a Atlas en cada consulta.
        La verificación explícita de conexión se mantiene en `get_status()`;
        las operaciones normales reutilizan el cliente de PyMongo, que se
        reconecta solo si es necesario.
        """
        if not self.uri:
            return False
        if self.connected and self.client is not None:
            return True

        try:
            from pymongo import MongoClient

            if self.client is None:
                self.client = MongoClient(self.uri, serverSelectionTimeoutMS=2000)
                self.db = self.client["airbnb-db"]
                self.reservas = self.db["reservas"]
                self.dias = self.db["dias"]
                self.personas = self.db["personas"]
                self.transacciones = self.db["transacciones"]
                self.webhook_logs = self.db["webhook_logs"]
                self.mercadopago_webhooks = self.db["mercadopago_webhooks"]
                
                # Base de datos BCI (transacciones) - misma instancia MongoDB
                self.db_bci = self.client["bci"]
                self.transacciones_bci = self.db_bci["transacciones"]
                self.alias_descripcion = self.db_bci["alias_descripcion"]
                try:
                    self.alias_descripcion.create_index("descripcion", unique=True)
                except Exception:
                    pass

                # Calendarios creados por admin (logo + color propios).
                self.calendarios = self.db["calendarios"]
                try:
                    self.calendarios.create_index("calendario_id", unique=True)
                except Exception:
                    pass
                try:
                    self.calendarios.create_index("alojamiento_id")
                except Exception:
                    pass

                # Alojamientos: agrupan uno o más calendarios/canales
                # (ej. Santiago Magno = Airbnb + Booking).
                self.alojamientos = self.db["alojamientos"]
                try:
                    self.alojamientos.create_index("alojamiento_id", unique=True)
                except Exception:
                    pass
                try:
                    self.reservas.create_index("alojamiento_id")
                except Exception:
                    pass
                
                # Crear índices
                # 3.5.1: índice único incluye calendario_id para permitir la misma
                # fecha en 2 propiedades (ej. paraiso 10→12 y santiago 10→14).
                # Sin esto, 2 airbnb misma fecha colisionan y una se pierde.
                # Drop de índices viejos (idempotente).
                try:
                    self.reservas.drop_index("event_start_1_event_end_1")
                    print("🗑️  Índice viejo (event_start, event_end) eliminado")
                except Exception:
                    pass  # El índice viejo no existía (instalación nueva)
                try:
                    self.reservas.drop_index("source_1_event_start_1_event_end_1")
                    print("🗑️  Índice viejo (source, start, end) eliminado")
                except Exception:
                    pass
                self.reservas.create_index(
                    [("source", 1), ("calendario_id", 1), ("event_start", 1), ("event_end", 1)],
                    unique=True
                )
                self.dias.create_index("fecha", unique=True)
            
            self.connected = True
            return True
        except Exception as e:
            print(f"❌ Error MongoDB: {e}")
            self.connected = False
            return False
    
    def _ping(self) -> bool:
        """Verifica conexión con ping rápido."""
        if self.client is None:
            return False
        try:
            self.client.admin.command('ping')
            return True
        except:
            return False
    
    def get_status(self) -> dict:
        """Retorna el estado de la conexión."""
        if not self.uri:
            return {"configured": False, "connected": False}
        
        if self.connected:
            # Verificar que sigue conectado
            if not self._ping():
                self.connected = False
        else:
            # Intentar reconectar
            self.connect()
        
        return {
            "configured": True,
            "connected": self.connected
        }
    
    def necesita_sync(self) -> bool:
        """Verifica si necesita sincronizar."""
        if self.ultima_sync is None:
            return True
        ultima = self.ultima_sync
        if ultima.tzinfo is None:
            # Compatibilidad con valores naive de tests/código previo.
            ultima = ultima.astimezone()
        return (ahora_local() - ultima).total_seconds() > self.sync_interval
    
    def sync_en_background(self, eventos: list, audit: dict = None):
        """Sincroniza en segundo plano sin bloquear."""
        if not self.necesita_sync():
            return
        
        thread = threading.Thread(
            target=self._sync_worker,
            args=(eventos, audit),
            daemon=True
        )
        thread.start()
    
    def _sync_worker(self, eventos: list, audit: dict = None):
        """Worker que hace la sincronización real."""
        try:
            self.guardar_eventos(eventos, audit)
            self.ultima_sync = ahora_local()
            print(f"✅ Sync completado: {len(eventos)} eventos")
        except Exception as e:
            print(f"❌ Error en sync: {e}")
    
    def guardar_eventos(self, eventos: list, audit: dict = None):
        """Guarda eventos en airbnb-dias y días en 'dias' usando bulk operations.

        3.0.0: soporta múltiples calendarios de múltiples sources (Airbnb, Booking, ...).
        3.5.1: scope por calendario_id — sin esto, 2 propiedades con fechas que se
        solapan colisionan (ej. paraiso 10→12 protegida omitía santiago 10→14 HMK33ZWYJ9):
        - event_key = (source, calendario_id, start, end).
        - protegidas y overlap solo dentro del mismo calendario_id (paralelas legítimas).
        - source y calendario_id se leen del evento entrante (taggeados por airbnb_calendar.py).
        - Cache stale se marca y elimina por (source, calendario_id).
        - Reservas readonly=True nunca se tocan (dentro de su calendario).
        - Reservas con checkout hoy o anterior están finalizadas: no se borran
          aunque iCal deje de exportarlas (Booking las quita el día de checkout).
        - Si cambian las fechas de una reserva existente, se actualiza el mismo
          documento conservando huésped/precio/notas manuales.
        - NUNCA ejecutar con lista vacía: podría marcar todo como stale.
        """
        from pymongo import UpdateOne

        # Guard crítico: nunca sincronizar con lista vacía (indicaría fallo de iCal)
        if not eventos:
            print("⚠️ guardar_eventos: lista vacía, abortando sync para proteger datos")
            return 0

        if not self.connect():
            return 0

        if audit is None:
            audit = {"user_origin": "system", "user_agent": "system"}

        hoy = fecha_hoy_local()

        # Determinar pares (source, calendario_id) presentes en este sync.
        sources_in_sync = {e.get("source", "airbnb") for e in eventos}
        pares_in_sync = {(e.get("source", "airbnb"), e.get("calendario_id", "default")) for e in eventos}
        print(f"🔄 Sync multi-source: sources={sources_in_sync} eventos={len(eventos)}")

        # 1. Obtener eventos actuales de iCal (claves (source, calendario_id, start, end))
        #    Solo noches futuras (checkout > hoy): un checkout hoy ya está finalizado.
        eventos_ical_keys = set()
        for event in eventos:
            if event["end"] > hoy:
                src = event.get("source", "airbnb")
                cid = event.get("calendario_id", "default")
                eventos_ical_keys.add((src, cid, event["start"], event["end"]))

        # 2. Obtener reservas protegidas (readonly=True) para no sobrescribirlas.
        # 3.5.1: scope por calendario_id — una protegida de paraiso no bloquea
        # a santiago (paralelas legítimas). Solo bloquea su mismo calendario.
        reservas_protegidas_rangos = []
        try:
            for doc in self.reservas.find({"readonly": True}, {"event_start": 1, "event_end": 1, "calendario_id": 1, "codigo_reserva": 1, "estado": 1}):
                cid_p = doc.get('calendario_id')
                prot_start = datetime.strptime(doc['event_start'], "%Y-%m-%d")
                prot_end = datetime.strptime(doc['event_end'], "%Y-%m-%d")
                reservas_protegidas_rangos.append((
                    cid_p, prot_start, prot_end,
                    (doc.get('codigo_reserva') or '').strip(),
                    doc.get('estado') or '',
                ))
        except Exception as e:
            print(f"❌ Error obteniendo reservas protegidas: {e}")

        def superpone_con_protegida(start_str, end_str, calendario_id=None, codigo=None):
            try:
                start = datetime.strptime(start_str, "%Y-%m-%d")
                end = datetime.strptime(end_str, "%Y-%m-%d")
                for cid_p, prot_start, prot_end, prot_codigo, prot_estado in reservas_protegidas_rangos:
                    if cid_p != calendario_id:
                        continue
                    if start < prot_end and end > prot_start:
                        # Una reserva nueva de iCal con OTRO código es una
                        # re-reserva distinta, no la misma reserva protegida.
                        # Si la protegida fue eliminada/cancelada, debe poder
                        # entrar aunque sus fechas se superpongan (bug 2027-01:
                        # Carla eliminada 16→23 ocultaba HMJSQZXJMS 17→21).
                        if (codigo and prot_codigo and codigo != prot_codigo
                                and prot_estado in ('eliminado', 'cancelado')):
                            continue
                        print(f"🚫 Evento {start_str}->{end_str} superpone con protegida {prot_start.strftime('%Y-%m-%d')}->{prot_end.strftime('%Y-%m-%d')}")
                        return True
            except:
                pass
            return False

        # 4. Preparar bulk para eventos de iCal (solo futuros, no protegidos)
        eventos_ops = []
        eventos_unicos = {}
        ids_emparejados = set()
        rangos_fechas_cambiadas = []

        for event in eventos:
            # Checkout hoy o anterior = estadía finalizada: no la toca el sync.
            if event["end"] <= hoy:
                continue

            src = event.get("source", "airbnb")
            cid = event.get("calendario_id", "default")
            event_key = (src, cid, event["start"], event["end"])
            codigo_ev = (event.get("codigo_reserva") or "").strip()

            # NO crear eventos que se superponen con reservas protegidas del
            # MISMO calendario (otra propiedad puede solaparse libremente).
            # Excepción: si la protegida está eliminada/cancelada y el iCal
            # trae otro código, es una re-reserva nueva y debe entrar.
            if superpone_con_protegida(event["start"], event["end"], cid, codigo_ev):
                print(f"⚠️ Se superpone con reserva protegida, omitiendo: {event_key}")
                continue

            # 3.5.2: NO duplicar por código. Si el iCal trae un código que ya
            # existe como reserva manual (admin, con huésped y precio), se
            # omite aunque no tenga candado: el código es la identidad real
            # (bug Julián 7-oct: manual sin readonly + gemelo airbnb).
            if codigo_ev:
                try:
                    dup = self.reservas.find_one({
                        "codigo_reserva": codigo_ev,
                        "source": "admin",
                        "estado": "reservado",
                    })
                except Exception:
                    dup = None
                if dup:
                    print(f"⚠️ Duplicado por código {codigo_ev}, omitiendo iCal (ya existe manual)")
                    continue

            if event_key in eventos_unicos:
                continue

            summary_ical = event.get("summary", "")
            # El parser iCal decide con el flag del calendario si un
            # CLOSED de Booking es reserva o bloqueo. Si no viene el dato
            # (compatibilidad), se mantiene la heurística histórica.
            if "es_reserva" in event:
                es_reserva = bool(event.get("es_reserva"))
            else:
                es_reserva = bool(event.get("reservation_url")) or "reserved" in summary_ical.lower()
            estado = "reservado" if es_reserva else "bloqueado"
            alojamiento_id = (event.get("alojamiento_id")
                              or event.get("calendario_id")
                              or None)
            ical_uid = event.get("ical_uid") or None

            # Descripción basada en source + estado
            source_label = src.capitalize()  # Airbnb, Booking, ...
            if estado == "reservado":
                summary = f"Reservado por usuarios de {source_label}"
            else:
                summary = f"Bloqueado por propietario en {source_label}"

            eventos_unicos[event_key] = {"event": event, "estado": estado, "source": src, "calendario_id": cid}

            # 1) Misma reserva con las mismas fechas.
            existente = self.reservas.find_one({
                "source": src,
                "calendario_id": cid,
                "event_start": event["start"],
                "event_end": event["end"]
            })
            cambio_fechas = False
            pin_trim_en_curso = False

            # 2) Misma reserva con fechas cambiadas pero mismo ical_uid.
            if not existente and ical_uid:
                try:
                    candidato_uid = self.reservas.find_one({
                        "source": src,
                        "calendario_id": cid,
                        "ical_uid": ical_uid,
                        "readonly": {"$ne": True},
                    })
                except Exception:
                    candidato_uid = None
                if candidato_uid:
                    existente = candidato_uid
                    cambio_fechas = (
                        existente.get("event_start") != event["start"]
                        or existente.get("event_end") != event["end"]
                    )
                    pin_trim_en_curso = (
                        (existente.get("event_start") or "") < hoy
                        and event["start"] == hoy
                        and existente.get("event_end") == event["end"]
                    )

            # 3) Booking cambia el UID al modificar fechas: buscar una única
            # reserva del mismo calendario que se solape o comparta inicio/fin.
            if not existente:
                candidatos = []
                try:
                    for d in self.reservas.find({
                        "source": src,
                        "calendario_id": cid,
                        "readonly": {"$ne": True},
                        "event_end": {"$gt": hoy},
                    }):
                        if d.get("_id") in ids_emparejados:
                            continue
                        if (src, cid, d.get("event_start"), d.get("event_end")) in eventos_ical_keys:
                            continue
                        d_start = d.get("event_start") or ""
                        d_end = d.get("event_end") or ""
                        se_solapa = d_start < event["end"] and d_end > event["start"]
                        comparte_inicio = d_start == event["start"]
                        comparte_fin = d_end == event["end"]
                        if se_solapa or comparte_inicio or comparte_fin:
                            candidatos.append(d)
                except Exception:
                    candidatos = []
                if len(candidatos) == 1:
                    existente = candidatos[0]
                    cambio_fechas = True
                    pin_trim_en_curso = (
                        (existente.get("event_start") or "") < hoy
                        and event["start"] == hoy
                        and existente.get("event_end") == event["end"]
                    )

            if existente:
                existente_id = existente.get("_id")
                if existente_id is not None:
                    ids_emparejados.add(existente_id)

                if cambio_fechas or pin_trim_en_curso:
                    # Actualizar la MISMA reserva conservando huésped, precio,
                    # notas y demás datos manuales.
                    campos = {
                        "source": src,
                        "calendario_id": cid,
                        "alojamiento_id": alojamiento_id,
                        "ical_uid": ical_uid or existente.get("ical_uid"),
                        "reservation_url": event.get("reservation_url") or existente.get("reservation_url"),
                        "codigo_reserva": event.get("codigo_reserva") or existente.get("codigo_reserva"),
                        "updated_at": ahora_local(),
                    }
                    if not pin_trim_en_curso:
                        campos.update({
                            "event_start": event["start"],
                            "event_end": event["end"],
                            "days": event.get("days"),
                        })
                    if existente.get("estado") != "reservado":
                        campos.update({
                            "estado": estado,
                            "summary": summary,
                            "user_origin": audit.get("user_origin", "system"),
                            "user_agent": audit.get("user_agent", "system"),
                        })
                    if existente_id is not None:
                        filtro_actualizar = {"_id": existente_id}
                    else:
                        filtro_actualizar = {
                            "source": src,
                            "calendario_id": cid,
                            "event_start": existente.get("event_start"),
                            "event_end": existente.get("event_end"),
                        }
                    eventos_ops.append(UpdateOne(
                        filtro_actualizar,
                        {"$set": campos},
                        upsert=False
                    ))
                    if cambio_fechas and not pin_trim_en_curso:
                        rangos_fechas_cambiadas.append((
                            existente.get("event_start"),
                            existente.get("event_end"),
                            cid,
                        ))
                elif existente.get("estado") == "reservado":
                    codigo = event.get("codigo_reserva") or existente.get("codigo_reserva")
                    eventos_ops.append(UpdateOne(
                        {"source": src, "calendario_id": cid, "event_start": event["start"], "event_end": event["end"]},
                        {"$set": {
                            "source": src,
                            "calendario_id": cid,
                            "alojamiento_id": alojamiento_id,
                            "ical_uid": ical_uid or existente.get("ical_uid"),
                            "reservation_url": event.get("reservation_url") or existente.get("reservation_url"),
                            "codigo_reserva": codigo,
                            "days": event.get("days"),
                            "updated_at": ahora_local(),
                        }},
                        upsert=False
                    ))
                else:
                    eventos_ops.append(UpdateOne(
                        {"source": src, "calendario_id": cid, "event_start": event["start"], "event_end": event["end"]},
                        {"$set": {
                            "event_start": event["start"],
                            "event_end": event["end"],
                            "estado": estado,
                            "source": src,
                            "calendario_id": cid,
                            "alojamiento_id": alojamiento_id,
                            "ical_uid": ical_uid,
                            "summary": summary,
                            "reservation_url": event.get("reservation_url"),
                            "codigo_reserva": event.get("codigo_reserva"),
                            "days": event.get("days"),
                            "updated_at": ahora_local(),
                            "user_origin": audit.get("user_origin", "system"),
                            "user_agent": audit.get("user_agent", "system")
                        }, "$setOnInsert": {"created_at": ahora_local()}},
                        upsert=True
                    ))
            else:
                eventos_ops.append(UpdateOne(
                    {"source": src, "calendario_id": cid, "event_start": event["start"], "event_end": event["end"]},
                    {"$set": {
                        "event_start": event["start"],
                        "event_end": event["end"],
                        "estado": estado,
                        "source": src,
                        "calendario_id": cid,
                        "alojamiento_id": alojamiento_id,
                        "ical_uid": ical_uid,
                        "summary": summary,
                        "reservation_url": event.get("reservation_url"),
                        "codigo_reserva": event.get("codigo_reserva"),
                        "days": event.get("days"),
                        "updated_at": ahora_local(),
                        "user_origin": audit.get("user_origin", "system"),
                        "user_agent": audit.get("user_agent", "system")
                    }, "$setOnInsert": {"created_at": ahora_local()}},
                    upsert=True
                ))

        # 5. Marcar eventos futuros no emparejados como cache_<source>.
        #    Solo checkout futuro (> hoy), no readonly y no pares fuera del sync.
        for src, cid_marca in sorted(pares_in_sync):
            try:
                filtro_cache = {
                    "event_end": {"$gt": hoy},
                    "source": src,
                    "calendario_id": cid_marca,
                    "readonly": {"$ne": True},
                }
                if ids_emparejados:
                    filtro_cache["_id"] = {"$nin": list(ids_emparejados)}
                result = self.reservas.update_many(
                    filtro_cache,
                    {"$set": {"source": f"cache_{src}"}}
                )
                if result.modified_count:
                    print(f"   ↳ {result.modified_count} eventos {src}/{cid_marca} marcados como cache_{src}")
            except Exception as e:
                print(f"❌ Error marcando cache {src}: {e}")

        # 6. Ejecutar bulk eventos
        eventos_guardados = 0
        try:
            if eventos_ops:
                resultado = self.reservas.bulk_write(eventos_ops)
                eventos_guardados = resultado.upserted_count + resultado.modified_count
        except Exception as e:
            print(f"❌ Error bulk eventos: {e}")
            return 0

        # Limpiar días futuros de las fechas anteriores cuando una reserva se movió.
        for old_start, old_end, old_cid in rangos_fechas_cambiadas:
            try:
                self.dias.delete_many({
                    "fecha": {"$gte": hoy},
                    "event_start": old_start,
                    "event_end": old_end,
                    "calendario_id": old_cid,
                    "readonly": {"$ne": True}
                })
            except Exception as e:
                print(f"❌ Error limpiando días de fechas anteriores: {e}")

        # 6. Marcar días futuros como cache_<source> por (source, calendario_id).
        for src, cid_marca in sorted(pares_in_sync):
            try:
                self.dias.update_many(
                    {
                        "fecha": {"$gte": hoy},
                        "source": src,
                        "calendario_id": cid_marca,
                        "readonly": {"$ne": True}
                    },
                    {"$set": {"source": f"cache_{src}"}}
                )
            except Exception as e:
                print(f"❌ Error marcando días cache {src}/{cid_marca}: {e}")

        # 7. Obtener días protegidos (readonly=True)
        dias_protegidos = set()
        try:
            for doc in self.dias.find({"readonly": True, "fecha": {"$gte": hoy}}, {"fecha": 1}):
                dias_protegidos.add(doc['fecha'])
        except Exception as e:
            print(f"❌ Error obteniendo días protegidos: {e}")

        # 8. Preparar bulk para días (solo días >= hoy, no protegidos)
        dias_ops = []
        dias_unicos = set()

        for event_key, info in eventos_unicos.items():
            event = info["event"]
            estado = info["estado"]
            src = info["source"]
            cid = info["calendario_id"]
            start = datetime.strptime(event["start"], "%Y-%m-%d")
            end = datetime.strptime(event["end"], "%Y-%m-%d")
            current = start

            while current < end:
                fecha_str = current.strftime("%Y-%m-%d")
                if fecha_str >= hoy and fecha_str not in dias_unicos and fecha_str not in dias_protegidos:
                    dias_unicos.add(fecha_str)
                    partes = fecha_str.split("-")

                    dias_ops.append(UpdateOne(
                        {"fecha": fecha_str},
                        {"$set": {
                            "anio": int(partes[0]),
                            "mes": int(partes[1]),
                            "dia": int(partes[2]),
                            "fecha": fecha_str,
                            "estado": estado,
                            "source": src,
                            "calendario_id": cid,
                            "alojamiento_id": event.get("alojamiento_id") or cid,
                            "event_start": event["start"],
                            "event_end": event["end"],
                            "updated_at": ahora_local(),
                            "user_origin": audit.get("user_origin", "system"),
                            "user_agent": audit.get("user_agent", "system")
                        }, "$setOnInsert": {"created_at": ahora_local()}},
                        upsert=True
                    ))
                current += timedelta(days=1)

        # 9. Ejecutar bulk días
        try:
            if dias_ops:
                self.dias.bulk_write(dias_ops)
        except Exception as e:
            print(f"❌ Error bulk días: {e}")

        # 10. Borrar físicamente los que quedaron como cache_<source> (ya no están en iCal).
        # 3.5.1: por (source, calendario_id) para no borrar santiago cuando solo
        # cambió paraiso (mismo source airbnb, distinta propiedad).
        # Solo checkout futuro (> hoy): una reserva que termina hoy ya es historial.
        for src, cid_stale in sorted(pares_in_sync):
            try:
                stale = list(self.reservas.find(
                    {"event_end": {"$gt": hoy}, "source": f"cache_{src}", "calendario_id": cid_stale, "readonly": {"$ne": True}},
                    {"_id": 1, "event_start": 1, "event_end": 1, "calendario_id": 1}
                ))
                # Doble verificación: solo borrar si (source, calendario, start, end) realmente no está en iCal
                realmente_stale = [
                    d for d in stale
                    if (src, d.get('calendario_id', cid_stale), d['event_start'], d['event_end']) not in eventos_ical_keys
                ]
                if realmente_stale:
                    ids = [d["_id"] for d in realmente_stale]
                    rangos = [(d["event_start"], d["event_end"]) for d in realmente_stale]
                    self.reservas.delete_many({"_id": {"$in": ids}})
                    for ev_start, ev_end in rangos:
                        self.dias.delete_many({
                            "fecha": {"$gte": hoy},
                            "event_start": ev_start,
                            "event_end": ev_end,
                            "calendario_id": cid_stale,
                            "readonly": {"$ne": True}
                        })
                    print(f"🗑️ Eliminados {len(ids)} eventos {src}/{cid_stale} obsoletos (no están en iCal)")
            except Exception as e:
                print(f"❌ Error eliminando stale {src}/{cid_stale}: {e}")

        return eventos_guardados
    
    def obtener_dias(self, anio: int = None, mes: int = None) -> list:
        """Obtiene días desde MongoDB."""
        if not self.connect():
            return []
        
        try:
            query = {"source": {"$not": {"$regex": "^cache_"}}, "estado": {"$ne": "eliminado"}}
            if anio and mes:
                query["anio"] = anio
                query["mes"] = mes

            cursor = self.dias.find(query, {"_id": 0}).sort("fecha", 1)
            
            dias = []
            for doc in cursor:
                if "updated_at" in doc and doc["updated_at"]:
                    doc["updated_at"] = doc["updated_at"].isoformat()
                if "created_at" in doc and doc["created_at"]:
                    doc["created_at"] = doc["created_at"].isoformat()
                if "reserva_id" in doc and doc["reserva_id"]:
                    doc["reserva_id"] = str(doc["reserva_id"])
                dias.append(doc)
            
            return dias
        except Exception as e:
            print(f"❌ Error obteniendo días: {e}")
            return []
    
    def obtener_eventos(self) -> list:
        """Obtiene eventos desde MongoDB (formato interno)."""
        if not self.connect():
            return []
        
        try:
            cursor = self.reservas.find({}, {"_id": 0}).sort("event_start", 1)
            
            eventos = []
            for doc in cursor:
                if "updated_at" in doc and doc["updated_at"]:
                    doc["updated_at"] = doc["updated_at"].isoformat()
                if "created_at" in doc and doc["created_at"]:
                    doc["created_at"] = doc["created_at"].isoformat()
                eventos.append(doc)
            
            return eventos
        except Exception as e:
            print(f"❌ Error obteniendo eventos: {e}")
            return []
    
    def obtener_eventos_formato_ical(self, calendario_ids: list = None,
                                     ligero: bool = False) -> list:
        """Obtiene eventos desde MongoDB en formato compatible con iCal/frontend.

        Args:
            calendario_ids: Lista de calendario_id a incluir (None = todos).
                            Lista vacía = sin resultados.
                            '__legacy__' en la lista = incluye docs sin calendario_id
                            (útil para mostrar históricos aún no migrados).
            ligero: True proyecta/serializa solo los campos que necesita el
                    ranking (menos transferencia desde Atlas). El calendario
                    sigue usando el formato completo.
        """
        if not self.connect():
            return []

        if calendario_ids is not None and not calendario_ids:
            return []  # filtro explícito vacío = sin resultados

        try:
            query = {
                "source": {"$not": {"$regex": "^cache_"}},
                "estado": {"$ne": "eliminado"}
            }
            if calendario_ids is not None:
                if '__legacy__' in calendario_ids:
                    others = [c for c in calendario_ids if c != '__legacy__']
                    if others:
                        query["$or"] = [
                            {"calendario_id": {"$in": others}},
                            {"calendario_id": None},
                            {"calendario_id": {"$exists": False}},
                        ]
                    # si solo __legacy__ → no filtrar por calendario_id
                else:
                    query["calendario_id"] = {"$in": calendario_ids}

            if ligero:
                proyeccion = {
                    "event_start": 1, "event_end": 1, "summary": 1,
                    "source": 1, "calendario_id": 1, "alojamiento_id": 1,
                    "estado": 1, "precio": 1, "extra_valor": 1,
                    "nombre_huesped": 1,
                }
            else:
                proyeccion = {
                    "event_start": 1, "event_end": 1, "days": 1, "summary": 1,
                    "reservation_url": 1, "codigo_reserva": 1, "source": 1,
                    "calendario_id": 1, "alojamiento_id": 1, "ical_uid": 1,
                    "estado": 1, "readonly": 1, "checkout": 1, "hora_checkin": 1,
                    "hora_checkout": 1, "nombre_huesped": 1, "adultos": 1,
                    "ninos": 1, "mascotas": 1, "notas": 1, "precio": 1,
                    "extra_concepto": 1, "extra_valor": 1,
                    "extra_pago_confirmado": 1, "comuna": 1, "pais": 1,
                }
            # batch_size alto evita decenas de getMore con latencia Atlas.
            cursor = self.reservas.find(
                query, proyeccion, batch_size=1000
            ).sort("event_start", 1)
            
            eventos = []
            for doc in cursor:
                if ligero:
                    eventos.append({
                        "start": doc.get("event_start"),
                        "end": doc.get("event_end"),
                        "summary": doc.get("summary", "Cached"),
                        "source": doc.get("source", "airbnb"),
                        "calendario_id": doc.get("calendario_id"),
                        "alojamiento_id": doc.get("alojamiento_id") or doc.get("calendario_id"),
                        "estado": doc.get("estado", "bloqueado"),
                        "precio": doc.get("precio", 0),
                        "extra_valor": doc.get("extra_valor", 0),
                        "nombre_huesped": doc.get("nombre_huesped", ""),
                    })
                    continue
                eventos.append({
                    "id": str(doc.get("_id")),
                    "start": doc.get("event_start"),
                    "end": doc.get("event_end"),
                    "days": doc.get("days", 1),
                    "summary": doc.get("summary", "Cached"),
                    "reservation_url": doc.get("reservation_url"),
                    "codigo_reserva": doc.get("codigo_reserva"),
                    "source": doc.get("source", "airbnb"),
                    "calendario_id": doc.get("calendario_id"),
                    "alojamiento_id": doc.get("alojamiento_id") or doc.get("calendario_id"),
                    "ical_uid": doc.get("ical_uid", ""),
                    "estado": doc.get("estado", "bloqueado"),
                    "readonly": doc.get("readonly", False),
                    "checkout": doc.get("checkout"),
                    "hora_checkin": doc.get("hora_checkin", ""),
                    "hora_checkout": doc.get("hora_checkout") or "18:00",
                    "nombre_huesped": doc.get("nombre_huesped", ""),
                    "adultos": doc.get("adultos", 0),
                    "ninos": doc.get("ninos", 0),
                    "mascotas": doc.get("mascotas", 0),
                    "notas": doc.get("notas", ""),
                    "precio": doc.get("precio", 0),
                    "extra_concepto": doc.get("extra_concepto", ""),
                    "extra_valor": doc.get("extra_valor", 0),
                    "extra_pago_confirmado": doc.get("extra_pago_confirmado", False),
                    "comuna": doc.get("comuna", ""),
                    "pais": doc.get("pais", "")
                })

            return eventos
        except Exception as e:
            print(f"❌ Error obteniendo eventos: {e}")
            return []
    
    def forzar_sync(self, eventos: list, audit: dict = None) -> dict:
        """Fuerza sincronización inmediata (bloqueante)."""
        try:
            guardados = self.guardar_eventos(eventos, audit)
            self.ultima_sync = ahora_local()
            return {"guardados": guardados, "cancelados": 0}
        except Exception as e:
            return {"error": str(e), "guardados": 0, "cancelados": 0}
    
    def obtener_reserva_por_id(self, reserva_id: str) -> dict:
        """Obtiene una reserva por su ID."""
        if not self.connect():
            return None
        
        try:
            from bson import ObjectId
            doc = self.reservas.find_one({"_id": ObjectId(reserva_id)})
            if doc:
                doc['_id'] = str(doc['_id'])
            return doc
        except Exception as e:
            print(f"❌ Error obteniendo reserva: {e}")
            return None
    
    def obtener_reserva_por_codigo(self, codigo_reserva: str) -> dict:
        """Obtiene una reserva por su código (ej: HM123456789)."""
        if not self.connect() or not (codigo_reserva or '').strip():
            return None
        try:
            doc = self.reservas.find_one({"codigo_reserva": (codigo_reserva or '').strip()})
            if doc:
                doc['_id'] = str(doc['_id'])
            return doc
        except Exception as e:
            print(f"❌ Error obteniendo reserva por código: {e}")
            return None

    def buscar_reserva_por_fecha(self, fecha: str) -> dict:
        """Busca una reserva que incluya la fecha dada (la primera que matchea)."""
        if not self.connect():
            return None

        try:
            doc = self.reservas.find_one({
                "event_start": {"$lte": fecha},
                "event_end": {"$gt": fecha}
            })
            if doc:
                doc['_id'] = str(doc['_id'])
            return doc
        except Exception as e:
            print(f"❌ Error buscando reserva: {e}")
            return None

    def buscar_reservas_por_fecha(self, fecha: str) -> list:
        """Busca TODAS las reservas que incluyen la fecha dada.

        Para el flujo multi-calendario: si caen N reservas el mismo día,
        retorna la lista completa ordenada por event_start.

        Excluye cache_* (reservas stale que no volvieron en iCal).
        """
        if not self.connect():
            return []

        try:
            cursor = self.reservas.find({
                "event_start": {"$lte": fecha},
                "event_end": {"$gt": fecha},
                "source": {"$not": {"$regex": "^cache_"}},
                "estado": {"$ne": "eliminado"}
            }).sort("event_start", 1)

            reservas = []
            for doc in cursor:
                doc['_id'] = str(doc['_id'])
                reservas.append(doc)
            return reservas
        except Exception as e:
            print(f"❌ Error buscando reservas por fecha: {e}")
            return []
    
    def guardar_reserva_manual(self, reserva_id: str, datos: dict, audit: dict = None) -> dict:
        """Guarda una reserva creada/editada manualmente."""
        if not self.connect():
            return {"success": False, "error": "No hay conexión a MongoDB"}
        
        if audit is None:
            audit = {"user_origin": "admin", "user_agent": "admin"}
        
        try:
            from bson import ObjectId
            
            # Calcular días
            start = datetime.strptime(datos['event_start'], "%Y-%m-%d")
            end = datetime.strptime(datos['event_end'], "%Y-%m-%d")
            days = (end - start).days
            
            codigo_reserva = (datos.get('codigo_reserva') or '').strip()
            if not reserva_id and not codigo_reserva:
                codigo_reserva = f"RES-{ahora_local().strftime('%Y%m%d%H%M')}"
            
            doc = {
                "event_start": datos['event_start'],
                "event_end": datos['event_end'],
                "days": days,
                "estado": datos['estado'],
                "summary": datos.get('summary', 'Manual'),
                "reservation_url": datos.get('reservation_url'),
                "codigo_reserva": codigo_reserva or None,
                "source": datos.get('source', 'admin'),
                "readonly": datos.get('readonly', False),
                "hora_checkin": datos.get('hora_checkin', ''),
                "hora_checkout": datos.get('hora_checkout', ''),
                "nombre_huesped": datos.get('nombre_huesped', ''),
                "adultos": datos.get('adultos', 0),
                "ninos": datos.get('ninos', 0),
                "mascotas": datos.get('mascotas', 0),
                "notas": datos.get('notas', ''),
                "precio": datos.get('precio', 0),
                "extra_concepto": datos.get('extra_concepto', ''),
                "extra_valor": datos.get('extra_valor', 0),
                "extra_pago_confirmado": bool(datos.get('extra_pago_confirmado', False)),
                "comuna": datos.get('comuna', ''),
                "pais": datos.get('pais', ''),
                "updated_at": ahora_local(),
                "user_origin": audit.get("user_origin", "admin"),
                "user_agent": audit.get("user_agent", "admin")
            }
            # Atributos opcionales de precio bruto/comisión (MongoDB).
            if datos.get('precio_bruto') is not None:
                doc["precio_bruto"] = datos.get('precio_bruto')
            if datos.get('comision_porcentaje') is not None:
                doc["comision_porcentaje"] = datos.get('comision_porcentaje')
            # calendario_id: se setea en creación (None si no se eligió).
            # En edición se permite SOLO la primera asignación (legacy sin
            # calendario): con calendario ya seteado se preserva el original.
            if not reserva_id and 'calendario_id' in datos:
                doc["calendario_id"] = datos.get('calendario_id') or None
            # alojamiento_id: mismo criterio; permite completar docs legacy.
            if not reserva_id and 'alojamiento_id' in datos:
                doc["alojamiento_id"] = datos.get('alojamiento_id') or None
            if not reserva_id and datos.get('ical_uid'):
                doc["ical_uid"] = datos.get('ical_uid')

            if reserva_id:
                # Primera asignación: si no tenía calendario y viene uno válido.
                if 'calendario_id' in datos and datos.get('calendario_id'):
                    try:
                        existente = self.reservas.find_one(
                            {"_id": ObjectId(reserva_id)},
                            {"calendario_id": 1, "alojamiento_id": 1}
                        )
                        if existente is not None and not existente.get("calendario_id"):
                            doc["calendario_id"] = datos.get('calendario_id')
                        if (existente is not None and not existente.get("alojamiento_id")
                                and datos.get('alojamiento_id')):
                            doc["alojamiento_id"] = datos.get('alojamiento_id')
                    except Exception:
                        pass
                # Actualizar existente
                result = self.reservas.update_one(
                    {"_id": ObjectId(reserva_id)},
                    {"$set": doc}
                )
                success = result.modified_count > 0 or result.matched_count > 0
            else:
                # Crear nueva
                doc["created_at"] = ahora_local()
                result = self.reservas.insert_one(doc)
                success = result.inserted_id is not None
                reserva_id = str(result.inserted_id)
            
            # Actualizar colección dias
            if success:
                self._actualizar_dias_reserva(datos, audit)
            
            return {"success": success, "id": reserva_id}
        except Exception as e:
            print(f"❌ Error guardando reserva: {e}")
            return {"success": False, "error": str(e)}

    def crear_o_buscar_persona(self, email: str = None, whatsapp: str = None, nombre: str = None):
        """Busca persona por email o whatsapp; si no existe, la crea. Retorna persona_id o None."""
        if not self.connect():
            return None
        try:
            from bson import ObjectId
            email = (email or "").strip()
            whatsapp = (whatsapp or "").strip()
            if not email and not whatsapp:
                return None
            # Buscar por email o whatsapp
            or_conds = []
            if email:
                or_conds.append({"email": email})
            if whatsapp:
                or_conds.append({"whatsapp": whatsapp})
            if not or_conds:
                return None
            persona = self.personas.find_one({"$or": or_conds})
            if persona:
                return str(persona["_id"])
            # Crear nueva persona
            doc = {
                "nombre": (nombre or "").strip() or "Huésped",
                "email": email,
                "whatsapp": whatsapp,
                "created_at": ahora_local(),
                "updated_at": ahora_local(),
            }
            r = self.personas.insert_one(doc)
            return str(r.inserted_id)
        except Exception as e:
            print(f"❌ Error crear/buscar persona: {e}")
            return None

    def registrar_transaccion_tinaja(self, reserva_id: str, persona_id: str, valor: int,
                                     concepto: str = "Tinaja", forma_pago: str = "transferencia",
                                     extra_email: str = None, extra_whatsapp: str = None) -> dict:
        """Crea una transacción de tinaja asociada a reserva y persona."""
        if not self.connect():
            return {"success": False, "error": "No hay conexión a MongoDB"}
        try:
            from bson import ObjectId
            doc = {
                "fecha": ahora_local(),
                "valor": valor,
                "concepto": concepto,
                "forma_pago": forma_pago or "transferencia",
                "estado": "pendiente",
                "reserva_id": reserva_id,
                "persona_id": persona_id,
                "extra_email": (extra_email or "").strip(),
                "extra_whatsapp": (extra_whatsapp or "").strip(),
                "created_at": ahora_local(),
                "updated_at": ahora_local(),
            }
            r = self.transacciones.insert_one(doc)
            return {"success": True, "id": str(r.inserted_id)}
        except Exception as e:
            print(f"❌ Error registrando transacción: {e}")
            return {"success": False, "error": str(e)}

    def actualizar_tinaja_reserva(self, reserva_id: str, valor: int, concepto: str = "Tinaja",
                                   email: str = None, whatsapp: str = None) -> dict:
        """Actualiza el pago de tinaja en una reserva (extra_valor, extra_concepto, extra_email, extra_whatsapp)."""
        if not self.connect():
            return {"success": False, "error": "No hay conexión a MongoDB"}
        try:
            from bson import ObjectId
            update = {
                "extra_valor": valor,
                "extra_concepto": concepto,
                "extra_pago_confirmado": True,
                "updated_at": ahora_local()
            }
            if email is not None:
                update["extra_email"] = (email or "").strip()
            if whatsapp is not None:
                update["extra_whatsapp"] = (whatsapp or "").strip()
            result = self.reservas.update_one(
                {"_id": ObjectId(reserva_id)},
                {"$set": update}
            )
            return {"success": result.matched_count > 0}
        except Exception as e:
            print(f"❌ Error actualizando tinaja: {e}")
            return {"success": False, "error": str(e)}

    def cancelar_tinaja_reserva(self, reserva_id: str) -> dict:
        """Cancela la tinaja de una reserva (extra_valor=0, extra_pago_confirmado=False)."""
        if not self.connect():
            return {"success": False, "error": "No hay conexión a MongoDB"}
        try:
            from bson import ObjectId
            result = self.reservas.update_one(
                {"_id": ObjectId(reserva_id)},
                {"$set": {
                    "extra_valor": 0,
                    "extra_pago_confirmado": False,
                    "updated_at": ahora_local()
                }}
            )
            return {"success": result.matched_count > 0}
        except Exception as e:
            print(f"❌ Error cancelando tinaja: {e}")
            return {"success": False, "error": str(e)}

    def confirmar_pago_mercadopago(self, valor: int, email: str = None, external_reference: str = None,
                                   mp_payment_id: str = None) -> dict:
        """Busca transacción pendiente MP y la marca como pagada. Criterios: valor, email, última 48h."""
        if not self.connect():
            return {"success": False, "error": "No hay conexión a MongoDB"}
        try:
            from bson import ObjectId
            desde = ahora_local() - timedelta(hours=48)
            query = {
                "forma_pago": "mercadopago",
                "estado": "pendiente",
                "valor": valor,
                "created_at": {"$gte": desde},
            }
            if external_reference:
                reserva = self.reservas.find_one({"codigo_reserva": external_reference})
                if reserva:
                    query["reserva_id"] = str(reserva["_id"])
            if email and email.strip():
                em = email.strip().lower()
                query["$or"] = [
                    {"extra_email": {"$regex": em, "$options": "i"}},
                    {"extra_email": em},
                ]
            tx = self.transacciones.find_one(query, sort=[("created_at", -1)])
            if not tx:
                return {"success": False, "error": "No se encontró transacción para vincular"}
            reserva_id = tx.get("reserva_id")
            self.transacciones.update_one(
                {"_id": tx["_id"]},
                {"$set": {
                    "estado": "pagado",
                    "mp_payment_id": mp_payment_id or "",
                    "mp_pagado_at": ahora_local(),
                    "updated_at": ahora_local(),
                }}
            )
            self.reservas.update_one(
                {"_id": ObjectId(reserva_id)},
                {"$set": {"extra_pago_confirmado": True, "updated_at": ahora_local()}}
            )
            return {"success": True, "reserva_id": reserva_id}
        except Exception as e:
            print(f"❌ Error confirmando pago MP: {e}")
            return {"success": False, "error": str(e)}

    def guardar_webhook_mercadopago(self, mp_payment_id: str, raw_payload: dict, query_params: dict,
                                   headers: dict) -> bool:
        """
        Guarda el webhook crudo de MercadoPago en mercadopago_webhooks (historial, sin relaciones).
        mp_payment_id: ID de pago de MercadoPago (para consultas).
        """
        if not self.connect():
            return False
        try:
            doc = {
                "mp_payment_id": mp_payment_id,
                "raw_payload": raw_payload,
                "query_params": dict(query_params) if query_params else {},
                "headers": dict(headers) if headers else {},
                "created_at": ahora_local(),
            }
            self.mercadopago_webhooks.insert_one(doc)
            return True
        except Exception as e:
            print(f"❌ Error guardar webhook MP: {e}")
            return False

    def log_webhook_mp(self, payment_id: str, raw_body: dict, payment: dict, status: str,
                       matched: bool, error_msg: str = None) -> bool:
        """Guarda un log del webhook recibido para debugging (webhook_logs)."""
        if not self.connect():
            return False
        try:
            doc = {
                "payment_id": payment_id,
                "raw_body": raw_body,
                "payment_status": status,
                "payment_valor": payment.get("transaction_amount") if payment else None,
                "payment_email": (payment.get("payer", {}).get("email") or "") if payment else "",
                "matched": matched,
                "error_msg": error_msg,
                "created_at": ahora_local(),
            }
            self.webhook_logs.insert_one(doc)
            return True
        except Exception as e:
            print(f"❌ Error log webhook: {e}")
            return False
    
    def _actualizar_dias_reserva(self, datos: dict, audit: dict):
        """Actualiza la colección dias para una reserva."""
        try:
            from pymongo import UpdateOne
            
            start = datetime.strptime(datos['event_start'], "%Y-%m-%d")
            end = datetime.strptime(datos['event_end'], "%Y-%m-%d")
            current = start
            
            ops = []
            while current < end:
                fecha_str = current.strftime("%Y-%m-%d")
                partes = fecha_str.split("-")
                
                cambios_dia = {
                    "anio": int(partes[0]),
                    "mes": int(partes[1]),
                    "dia": int(partes[2]),
                    "fecha": fecha_str,
                    "estado": datos['estado'],
                    "source": datos.get('source', 'admin'),
                    "readonly": datos.get('readonly', False),
                }
                # No borrar la asignación de canal/alojamiento de un día ya
                # vinculado si el formulario no envía esos campos.
                if datos.get('calendario_id'):
                    cambios_dia["calendario_id"] = datos['calendario_id']
                if datos.get('alojamiento_id'):
                    cambios_dia["alojamiento_id"] = datos['alojamiento_id']
                if datos.get('ical_uid'):
                    cambios_dia["ical_uid"] = datos['ical_uid']
                ops.append(UpdateOne(
                    {"fecha": fecha_str},
                    {"$set": {
                        **cambios_dia,
                        "event_start": datos['event_start'],
                        "event_end": datos['event_end'],
                        "updated_at": ahora_local(),
                        "user_origin": audit.get("user_origin", "admin"),
                        "user_agent": audit.get("user_agent", "admin")
                    }, "$setOnInsert": {"created_at": ahora_local()}},
                    upsert=True
                ))
                current += timedelta(days=1)
            
            if ops:
                self.dias.bulk_write(ops)
        except Exception as e:
            print(f"❌ Error actualizando días: {e}")
    
    def eliminar_reserva(self, reserva_id: str, audit: dict = None) -> bool:
        """Eliminación LÓGICA: marca estado='eliminado' y readonly=True."""
        if not self.connect():
            return False
        
        if audit is None:
            audit = {"user_origin": "admin", "user_agent": "admin"}
        
        try:
            from bson import ObjectId
            
            # Guardar estado anterior antes de eliminar
            reserva = self.reservas.find_one({"_id": ObjectId(reserva_id)})
            if not reserva:
                return False
            
            # Eliminación lógica
            result = self.reservas.update_one(
                {"_id": ObjectId(reserva_id)},
                {"$set": {
                    "estado": "eliminado",
                    "estado_anterior": reserva.get("estado"),
                    "readonly": True,
                    "updated_at": ahora_local(),
                    "user_origin": audit.get("user_origin", "admin"),
                    "user_agent": audit.get("user_agent", "admin")
                }}
            )
            
            # Marcar días como eliminados también
            if result.modified_count > 0:
                self.dias.update_many(
                    {
                        "event_start": reserva['event_start'],
                        "event_end": reserva['event_end']
                    },
                    {"$set": {
                        "estado": "eliminado",
                        "readonly": True,
                        "updated_at": ahora_local()
                    }}
                )
            
            return result.modified_count > 0
        except Exception as e:
            print(f"❌ Error eliminando reserva: {e}")
            return False
    
    def restaurar_reserva(self, reserva_id: str, audit: dict = None) -> bool:
        """Restaura una reserva eliminada a su estado anterior."""
        if not self.connect():
            return False
        
        if audit is None:
            audit = {"user_origin": "admin", "user_agent": "admin"}
        
        try:
            from bson import ObjectId
            
            reserva = self.reservas.find_one({"_id": ObjectId(reserva_id)})
            if not reserva or reserva.get("estado") != "eliminado":
                return False
            
            # Restaurar al estado anterior
            estado_anterior = reserva.get("estado_anterior", "bloqueado")
            
            result = self.reservas.update_one(
                {"_id": ObjectId(reserva_id)},
                {
                    "$set": {
                        "estado": estado_anterior,
                        "readonly": False,
                        "updated_at": ahora_local(),
                        "user_origin": audit.get("user_origin", "admin"),
                        "user_agent": audit.get("user_agent", "admin")
                    },
                    "$unset": {"estado_anterior": ""}
                }
            )
            
            # Restaurar días también
            if result.modified_count > 0:
                self.dias.update_many(
                    {
                        "event_start": reserva['event_start'],
                        "event_end": reserva['event_end']
                    },
                    {"$set": {
                        "estado": estado_anterior,
                        "readonly": False,
                        "updated_at": ahora_local()
                    }}
                )
            
            return result.modified_count > 0
        except Exception as e:
            print(f"❌ Error restaurando reserva: {e}")
            return False
    
    def cancelar_reserva(self, reserva_id: str, audit: dict = None) -> dict:
        """Cancela una reserva: estado='cancelado', readonly=True, y crea gasto de devolución."""
        if not self.connect():
            return {"success": False, "error": "No hay conexión a MongoDB"}
        
        if audit is None:
            audit = {"user_origin": "admin", "user_agent": "admin"}
        
        try:
            from bson import ObjectId
            
            reserva = self.reservas.find_one({"_id": ObjectId(reserva_id)})
            if not reserva:
                return {"success": False, "error": "Reserva no encontrada"}
            
            if reserva.get("estado") != "reservado":
                return {"success": False, "error": "Solo se pueden cancelar reservas activas"}
            
            # Total del arriendo: precio + extra_valor
            total = (reserva.get("precio") or 0) + (reserva.get("extra_valor") or 0)
            
            # Crear gasto de devolución en gastos_otros
            if total > 0:
                gasto = {
                    'razon': f"Devolución reserva {reserva.get('codigo_reserva', reserva_id[:8])}",
                    'nombre': reserva.get('nombre_huesped', '') or 'Huésped',
                    'tipo': 'devolucion',
                    'fecha_pago': fecha_hoy_local(),
                    'valor': total,
                    'descripcion': f"Cancelación reserva {reserva.get('event_start', '')} - {reserva.get('event_end', '')}",
                    'reserva_id': reserva_id,
                    'pagado': True,
                    'calendario_id': (reserva.get('calendario_id') or '').strip(),
                }
                self.guardar_gasto_otros(gasto)
            
            # Marcar reserva como cancelada
            result = self.reservas.update_one(
                {"_id": ObjectId(reserva_id)},
                {"$set": {
                    "estado": "cancelado",
                    "readonly": True,
                    "updated_at": ahora_local(),
                    "user_origin": audit.get("user_origin", "admin"),
                    "user_agent": audit.get("user_agent", "admin")
                }}
            )
            
            # Marcar días como bloqueado (para que el calendario siga mostrando ocupado)
            if result.modified_count > 0:
                self.dias.update_many(
                    {
                        "event_start": reserva['event_start'],
                        "event_end": reserva['event_end']
                    },
                    {"$set": {
                        "estado": "bloqueado",
                        "readonly": True,
                        "updated_at": ahora_local(),
                        "reserva_cancelada": True
                    }}
                )
            
            return {"success": result.modified_count > 0}
        except Exception as e:
            print(f"❌ Error cancelando reserva: {e}")
            return {"success": False, "error": str(e)}
    
    def finalizar_estadia(self, reserva_id: str, audit: dict = None) -> dict:
        """Marca checkout de una estadía (cliente se retiró). No cambia el estado."""
        if not self.connect():
            return {"success": False, "error": "No hay conexión a MongoDB"}
        
        if audit is None:
            audit = {"user_origin": "admin", "user_agent": "admin"}
        
        try:
            from bson import ObjectId
            
            reserva = self.reservas.find_one({"_id": ObjectId(reserva_id)})
            if not reserva:
                return {"success": False, "error": "Reserva no encontrada"}
            
            if reserva.get("estado") != "reservado":
                return {"success": False, "error": "Solo se pueden marcar checkout en reservas activas"}
            
            if reserva.get("checkout"):
                return {"success": False, "error": "Esta reserva ya tiene checkout registrado"}
            
            hoy = fecha_hoy_local()
            
            result = self.reservas.update_one(
                {"_id": ObjectId(reserva_id)},
                {"$set": {
                    "checkout": hoy,
                    "updated_at": ahora_local(),
                    "user_origin": audit.get("user_origin", "admin"),
                    "user_agent": audit.get("user_agent", "admin")
                }}
            )
            
            return {"success": result.modified_count > 0}
        except Exception as e:
            print(f"❌ Error registrando checkout: {e}")
            return {"success": False, "error": str(e)}
    
    # ============================================================
    # GASTOS AGREGADOS POR AÑO (optimizado para desempeño)
    # ============================================================

    GASTOS_COLECCIONES = (
        'gastos_agua', 'gastos_internet', 'gastos_gasolina',
        'gastos_aseo', 'gastos_otros', 'gastos_electricidad',
    )

    @staticmethod
    def _filtro_calendario_gastos(calendario_ids: list | None) -> dict:
        """Filtro Mongo por calendario_id para gastos.

        None = sin filtro (todos). Lista vacía = sin resultados (se maneja
        en el llamante). '__legacy__' incluye docs sin calendario_id.
        """
        if calendario_ids is None:
            return {}
        if not calendario_ids:
            return {'_id': None}  # no matchea nada
        if '__legacy__' in calendario_ids:
            others = [c for c in calendario_ids if c != '__legacy__']
            if not others:
                return {}
            return {'$or': [
                {'calendario_id': {'$in': others}},
                {'calendario_id': None},
                {'calendario_id': {'$exists': False}},
                {'calendario_id': ''},
            ]}
        return {'calendario_id': {'$in': calendario_ids}}

    def obtener_gastos_agregados_anio(self, year: int, calendario_ids: list = None) -> dict:
        """Obtiene gastos agregados por mes para un año. 4 queries en lugar de 48."""
        if not self.connect():
            return {m: {'agua': 0, 'internet': 0, 'gasolina': 0, 'aseo': 0, 'otros': 0, 'electricidad': 0, 'pagado': 0, 'proximos': 0} for m in range(1, 13)}
        inicio = f"{year}-01-01"
        fin = f"{year + 1}-01-01"
        meses = {m: {'agua': 0, 'internet': 0, 'gasolina': 0, 'aseo': 0, 'otros': 0, 'electricidad': 0, 'pagado': 0, 'proximos': 0} for m in range(1, 13)}
        try:
            filtro_cal = self._filtro_calendario_gastos(calendario_ids)
            for coll_name, key in [('gastos_agua', 'agua'), ('gastos_internet', 'internet'), ('gastos_gasolina', 'gasolina'), ('gastos_aseo', 'aseo'), ('gastos_otros', 'otros'), ('gastos_electricidad', 'electricidad')]:
                coll = self.db[coll_name]
                query = {'fecha_pago': {'$gte': inicio, '$lt': fin}, **filtro_cal}
                cursor = coll.find(query, {'fecha_pago': 1, 'valor': 1, 'pagado': 1})
                for doc in cursor:
                    fp = doc.get('fecha_pago', '') or ''
                    try:
                        mes = int(fp[5:7]) if len(fp) >= 7 else 1
                    except (ValueError, TypeError):
                        mes = 1
                    if 1 <= mes <= 12:
                        val = doc.get('valor', 0) or 0
                        meses[mes][key] += val
                        if doc.get('pagado', True):
                            meses[mes]['pagado'] += val
                        else:
                            meses[mes]['proximos'] += val
        except Exception as e:
            print(f"❌ Error obteniendo gastos agregados: {e}")
        return meses

    @staticmethod
    def _meses_gastos_vacios() -> dict:
        return {m: {'agua': 0, 'internet': 0, 'gasolina': 0, 'aseo': 0,
                    'otros': 0, 'electricidad': 0, 'pagado': 0,
                    'proximos': 0} for m in range(1, 13)}

    def obtener_gastos_detalle_anios(self, years: list) -> dict:
        """Gastos por mes y por calendario para varios años en una pasada.

        Recorre las 6 colecciones de gastos una sola vez (rango min..max de
        años) y agrega en memoria:
          {
            year: {
              'por_mes': {1..12: {agua, internet, ..., pagado, proximos}},
              'por_calendario': {calendario_id|'__legacy__': total_anual}
            }
          }
        Devuelve todos los años pedidos, incluso si no tienen docs.
        """
        anios = sorted({int(y) for y in (years or []) if str(y).lstrip('-').isdigit()})
        if not anios:
            return {}
        out = {y: {'por_mes': self._meses_gastos_vacios(), 'por_calendario': {}} for y in anios}
        if not self.connect():
            return out

        inicio = f"{anios[0]}-01-01"
        fin = f"{anios[-1] + 1}-01-01"
        try:
            for coll_name, key in [('gastos_agua', 'agua'), ('gastos_internet', 'internet'),
                                   ('gastos_gasolina', 'gasolina'), ('gastos_aseo', 'aseo'),
                                   ('gastos_otros', 'otros'), ('gastos_electricidad', 'electricidad')]:
                coll = self.db[coll_name]
                cursor = coll.find(
                    {'fecha_pago': {'$gte': inicio, '$lt': fin}},
                    {'fecha_pago': 1, 'valor': 1, 'pagado': 1, 'calendario_id': 1},
                    batch_size=1000,
                )
                for doc in cursor:
                    fp = doc.get('fecha_pago', '') or ''
                    try:
                        year_doc = int(fp[:4]) if len(fp) >= 4 else None
                        mes = int(fp[5:7]) if len(fp) >= 7 else 1
                    except (ValueError, TypeError):
                        continue
                    if year_doc not in out or not (1 <= mes <= 12):
                        continue
                    val = doc.get('valor', 0) or 0
                    slot = out[year_doc]['por_mes'][mes]
                    slot[key] += val
                    if doc.get('pagado', True):
                        slot['pagado'] += val
                    else:
                        slot['proximos'] += val
                    cid = (doc.get('calendario_id') or '').strip() or '__legacy__'
                    por_cal = out[year_doc]['por_calendario']
                    por_cal[cid] = por_cal.get(cid, 0) + val
        except Exception as e:
            print(f"❌ Error obteniendo detalle de gastos: {e}")
        return out
    
    def obtener_gastos_mes(self, year: int, month: int, calendario_ids: list = None) -> dict:
        """Obtiene todos los gastos del mes en un solo llamado. Retorna dict con agua, internet, gasolina, aseo, otros, electricidad."""
        return {
            'agua': self.obtener_gastos_agua(year, month, calendario_ids=calendario_ids),
            'internet': self.obtener_gastos_internet(year, month, calendario_ids=calendario_ids),
            'gasolina': self.obtener_gastos_gasolina(year, month, calendario_ids=calendario_ids),
            'aseo': self.obtener_gastos_aseo(year, month, calendario_ids=calendario_ids),
            'otros': self.obtener_gastos_otros(year, month, calendario_ids=calendario_ids),
            'electricidad': self.obtener_gastos_electricidad(year, month, calendario_ids=calendario_ids),
        }
    
    # ============================================================
    # GASTOS DE AGUA
    # ============================================================
    
    def obtener_gastos_agua(self, year: int, month: int, calendario_ids: list = None) -> list:
        """Obtiene gastos de agua del mes especificado."""
        if not self.connect():
            return []
        
        try:
            # Buscar por año y mes de fecha_pago
            inicio_mes = f"{year}-{str(month).zfill(2)}-01"
            if month == 12:
                fin_mes = f"{year + 1}-01-01"
            else:
                fin_mes = f"{year}-{str(month + 1).zfill(2)}-01"
            
            cursor = self.db.gastos_agua.find({
                'fecha_pago': {'$gte': inicio_mes, '$lt': fin_mes},
                **self._filtro_calendario_gastos(calendario_ids),
            }).sort('fecha_pago', -1)
            
            gastos = []
            for doc in cursor:
                gastos.append({
                    'id': str(doc.get('_id')),
                    'razon': doc.get('razon', ''),
                    'nombre': doc.get('nombre', ''),
                    'tipo': doc.get('tipo', ''),
                    'fecha_pago': doc.get('fecha_pago', ''),
                    'fecha_creacion': doc.get('fecha_creacion', ''),
                    'valor': doc.get('valor', 0),
                    'descripcion': doc.get('descripcion', ''),
                    'whatsapp': doc.get('whatsapp', ''),
                    'pagado': doc.get('pagado', True),
                    'proveedor_id': doc.get('proveedor_id', ''),
                    'calendario_id': doc.get('calendario_id', ''),
                })
            
            return gastos
        except Exception as e:
            print(f"❌ Error obteniendo gastos agua: {e}")
            return []
    
    def guardar_gasto_agua(self, gasto: dict) -> dict:
        """Guarda un nuevo gasto de agua."""
        if not self.connect():
            return {"success": False, "error": "No se pudo conectar a la base de datos"}
        
        try:
            doc = {
                'razon': gasto.get('razon', ''),
                'nombre': gasto.get('nombre', ''),
                'tipo': gasto.get('tipo', 'consumo'),
                'fecha_pago': gasto.get('fecha_pago', ''),
                'fecha_creacion': ahora_local().isoformat(),
                'valor': gasto.get('valor', 0),
                'descripcion': gasto.get('descripcion', ''),
                'whatsapp': gasto.get('whatsapp', ''),
                'pagado': gasto.get('pagado', True),
                'proveedor_id': gasto.get('proveedor_id', ''),
                'calendario_id': (gasto.get('calendario_id') or '').strip(),
            }
            
            result = self.db.gastos_agua.insert_one(doc)
            
            return {"success": result.inserted_id is not None, "id": str(result.inserted_id)}
        except Exception as e:
            print(f"❌ Error guardando gasto agua: {e}")
            return {"success": False, "error": str(e)}
    
    def toggle_pagado_gasto(self, coleccion: str, gasto_id: str) -> dict:
        """Alterna el estado pagado de un gasto."""
        if not self.connect():
            return {"success": False, "error": "No hay conexión"}
        try:
            from bson import ObjectId
            coll = self.db[coleccion]
            doc = coll.find_one({"_id": ObjectId(gasto_id)})
            if not doc:
                return {"success": False, "error": "Gasto no encontrado"}
            nuevo = not doc.get("pagado", True)
            coll.update_one({"_id": ObjectId(gasto_id)}, {"$set": {"pagado": nuevo}})
            return {"success": True, "pagado": nuevo}
        except Exception as e:
            print(f"❌ Error toggle pagado: {e}")
            return {"success": False, "error": str(e)}
    
    def eliminar_gasto(self, coleccion: str, gasto_id: str) -> dict:
        """Elimina un gasto por ID."""
        if not self.connect():
            return {"success": False, "error": "No hay conexión"}
        try:
            from bson import ObjectId
            coll = self.db[coleccion]
            r = coll.delete_one({"_id": ObjectId(gasto_id)})
            return {"success": r.deleted_count > 0}
        except Exception as e:
            print(f"❌ Error eliminando gasto: {e}")
            return {"success": False, "error": str(e)}

    GASTOS_EDITABLES = (
        'razon', 'nombre', 'tipo', 'fecha_pago', 'valor',
        'descripcion', 'whatsapp', 'pagado', 'proveedor_id',
        'calendario_id', 'reserva_id',
    )

    def actualizar_gasto(self, coleccion: str, gasto_id: str, datos: dict) -> dict:
        """Edita un gasto existente (incluye reasignar calendario_id).

        Solo permite keys en GASTOS_EDITABLES. calendario_id se normaliza
        con strip ('' = sin asignar / legacy).
        """
        if coleccion not in self.GASTOS_COLECCIONES:
            return {"success": False, "error": f"Colección inválida: {coleccion}"}
        if not self.connect():
            return {"success": False, "error": "No hay conexión"}
        try:
            from bson import ObjectId
            coll = self.db[coleccion]
            update = {}
            for k in self.GASTOS_EDITABLES:
                if k in (datos or {}):
                    v = datos.get(k)
                    if k == 'calendario_id':
                        update[k] = (v or '').strip()
                    elif k == 'valor':
                        try:
                            update[k] = int(v or 0)
                        except (TypeError, ValueError):
                            update[k] = 0
                    elif k == 'pagado':
                        update[k] = bool(v)
                    else:
                        update[k] = v
            if not update:
                return {"success": False, "error": "Nada que actualizar"}
            r = coll.update_one({"_id": ObjectId(gasto_id)}, {"$set": update})
            return {"success": r.matched_count > 0}
        except Exception as e:
            print(f"❌ Error actualizando gasto: {e}")
            return {"success": False, "error": str(e)}
    
    # ============================================================
    # GASTOS DE INTERNET
    # ============================================================
    
    def obtener_gastos_internet(self, year: int, month: int, calendario_ids: list = None) -> list:
        """Obtiene gastos de internet del mes especificado."""
        if not self.connect():
            return []
        
        try:
            inicio_mes = f"{year}-{str(month).zfill(2)}-01"
            if month == 12:
                fin_mes = f"{year + 1}-01-01"
            else:
                fin_mes = f"{year}-{str(month + 1).zfill(2)}-01"
            
            cursor = self.db.gastos_internet.find({
                'fecha_pago': {'$gte': inicio_mes, '$lt': fin_mes},
                **self._filtro_calendario_gastos(calendario_ids),
            }).sort('fecha_pago', -1)
            
            gastos = []
            for doc in cursor:
                gastos.append({
                    'id': str(doc.get('_id')),
                    'razon': doc.get('razon', ''),
                    'nombre': doc.get('nombre', ''),
                    'tipo': doc.get('tipo', ''),
                    'fecha_pago': doc.get('fecha_pago', ''),
                    'fecha_creacion': doc.get('fecha_creacion', ''),
                    'valor': doc.get('valor', 0),
                    'descripcion': doc.get('descripcion', ''),
                    'whatsapp': doc.get('whatsapp', ''),
                    'pagado': doc.get('pagado', True),
                    'proveedor_id': doc.get('proveedor_id', ''),
                    'calendario_id': doc.get('calendario_id', ''),
                })
            
            return gastos
        except Exception as e:
            print(f"❌ Error obteniendo gastos internet: {e}")
            return []
    
    def guardar_gasto_internet(self, gasto: dict) -> dict:
        """Guarda un nuevo gasto de internet."""
        if not self.connect():
            return {"success": False, "error": "No se pudo conectar a la base de datos"}
        
        try:
            doc = {
                'razon': gasto.get('razon', ''),
                'nombre': gasto.get('nombre', ''),
                'tipo': gasto.get('tipo', 'mensualidad'),
                'fecha_pago': gasto.get('fecha_pago', ''),
                'fecha_creacion': ahora_local().isoformat(),
                'valor': gasto.get('valor', 0),
                'descripcion': gasto.get('descripcion', ''),
                'whatsapp': gasto.get('whatsapp', ''),
                'pagado': gasto.get('pagado', True),
                'proveedor_id': gasto.get('proveedor_id', ''),
                'calendario_id': (gasto.get('calendario_id') or '').strip(),
            }
            
            result = self.db.gastos_internet.insert_one(doc)
            
            return {"success": result.inserted_id is not None, "id": str(result.inserted_id)}
        except Exception as e:
            print(f"❌ Error guardando gasto internet: {e}")
            return {"success": False, "error": str(e)}
    
    # ============================================================
    # GASTOS DE GASOLINA
    # ============================================================
    
    def obtener_gastos_gasolina(self, year: int, month: int, calendario_ids: list = None) -> list:
        """Obtiene gastos de gasolina/transporte del mes especificado."""
        if not self.connect():
            return []
        
        try:
            inicio_mes = f"{year}-{str(month).zfill(2)}-01"
            if month == 12:
                fin_mes = f"{year + 1}-01-01"
            else:
                fin_mes = f"{year}-{str(month + 1).zfill(2)}-01"
            
            cursor = self.db.gastos_gasolina.find({
                'fecha_pago': {'$gte': inicio_mes, '$lt': fin_mes},
                **self._filtro_calendario_gastos(calendario_ids),
            }).sort('fecha_pago', -1)
            
            gastos = []
            for doc in cursor:
                gastos.append({
                    'id': str(doc.get('_id')),
                    'razon': doc.get('razon', ''),
                    'nombre': doc.get('nombre', ''),
                    'tipo': doc.get('tipo', ''),
                    'fecha_pago': doc.get('fecha_pago', ''),
                    'fecha_creacion': doc.get('fecha_creacion', ''),
                    'valor': doc.get('valor', 0),
                    'descripcion': doc.get('descripcion', ''),
                    'whatsapp': doc.get('whatsapp', ''),
                    'pagado': doc.get('pagado', True),
                    'proveedor_id': doc.get('proveedor_id', ''),
                    'calendario_id': doc.get('calendario_id', ''),
                })
            
            return gastos
        except Exception as e:
            print(f"❌ Error obteniendo gastos gasolina: {e}")
            return []
    
    def guardar_gasto_gasolina(self, gasto: dict) -> dict:
        """Guarda un nuevo gasto de gasolina/transporte."""
        if not self.connect():
            return {"success": False, "error": "No se pudo conectar a la base de datos"}
        
        try:
            doc = {
                'razon': gasto.get('razon', ''),
                'nombre': gasto.get('nombre', ''),
                'tipo': gasto.get('tipo', 'combustible'),
                'fecha_pago': gasto.get('fecha_pago', ''),
                'fecha_creacion': ahora_local().isoformat(),
                'valor': gasto.get('valor', 0),
                'descripcion': gasto.get('descripcion', ''),
                'whatsapp': gasto.get('whatsapp', ''),
                'pagado': gasto.get('pagado', True),
                'proveedor_id': gasto.get('proveedor_id', ''),
                'calendario_id': (gasto.get('calendario_id') or '').strip(),
            }
            
            result = self.db.gastos_gasolina.insert_one(doc)
            
            return {"success": result.inserted_id is not None, "id": str(result.inserted_id)}
        except Exception as e:
            print(f"❌ Error guardando gasto gasolina: {e}")
            return {"success": False, "error": str(e)}
    
    # ============================================================
    # GASTOS DE ASEO
    # ============================================================
    
    def obtener_gastos_aseo(self, year: int, month: int, calendario_ids: list = None) -> list:
        """Obtiene gastos de aseo del mes especificado."""
        if not self.connect():
            return []
        
        try:
            inicio_mes = f"{year}-{str(month).zfill(2)}-01"
            if month == 12:
                fin_mes = f"{year + 1}-01-01"
            else:
                fin_mes = f"{year}-{str(month + 1).zfill(2)}-01"
            
            cursor = self.db.gastos_aseo.find({
                'fecha_pago': {'$gte': inicio_mes, '$lt': fin_mes},
                **self._filtro_calendario_gastos(calendario_ids),
            }).sort('fecha_pago', -1)
            
            gastos = []
            for doc in cursor:
                gastos.append({
                    'id': str(doc.get('_id')),
                    'razon': doc.get('razon', ''),
                    'nombre': doc.get('nombre', ''),
                    'tipo': doc.get('tipo', ''),
                    'fecha_pago': doc.get('fecha_pago', ''),
                    'fecha_creacion': doc.get('fecha_creacion', ''),
                    'valor': doc.get('valor', 0),
                    'descripcion': doc.get('descripcion', ''),
                    'whatsapp': doc.get('whatsapp', ''),
                    'pagado': doc.get('pagado', True),
                    'proveedor_id': doc.get('proveedor_id', ''),
                    'calendario_id': doc.get('calendario_id', ''),
                })
            
            return gastos
        except Exception as e:
            print(f"❌ Error obteniendo gastos aseo: {e}")
            return []
    
    def guardar_gasto_aseo(self, gasto: dict) -> dict:
        """Guarda un nuevo gasto de aseo."""
        if not self.connect():
            return {"success": False, "error": "No se pudo conectar a la base de datos"}
        
        try:
            doc = {
                'razon': gasto.get('razon', ''),
                'nombre': gasto.get('nombre', ''),
                'tipo': gasto.get('tipo', 'limpieza'),
                'fecha_pago': gasto.get('fecha_pago', ''),
                'fecha_creacion': ahora_local().isoformat(),
                'valor': gasto.get('valor', 0),
                'descripcion': gasto.get('descripcion', ''),
                'whatsapp': gasto.get('whatsapp', ''),
                'pagado': gasto.get('pagado', True),
                'proveedor_id': gasto.get('proveedor_id', ''),
                'calendario_id': (gasto.get('calendario_id') or '').strip(),
            }
            
            result = self.db.gastos_aseo.insert_one(doc)
            
            return {"success": result.inserted_id is not None, "id": str(result.inserted_id)}
        except Exception as e:
            print(f"❌ Error guardando gasto aseo: {e}")
            return {"success": False, "error": str(e)}
    
    # ============================================================
    # GASTOS OTROS (devoluciones, electricidad, etc.)
    # ============================================================
    
    def obtener_gastos_otros(self, year: int, month: int, calendario_ids: list = None) -> list:
        """Obtiene gastos de otros del mes especificado."""
        if not self.connect():
            return []
        try:
            inicio_mes = f"{year}-{str(month).zfill(2)}-01"
            if month == 12:
                fin_mes = f"{year + 1}-01-01"
            else:
                fin_mes = f"{year}-{str(month + 1).zfill(2)}-01"
            cursor = self.db.gastos_otros.find({
                'fecha_pago': {'$gte': inicio_mes, '$lt': fin_mes},
                **self._filtro_calendario_gastos(calendario_ids),
            }).sort('fecha_pago', -1)
            gastos = []
            for doc in cursor:
                gastos.append({
                    'id': str(doc.get('_id')),
                    'razon': doc.get('razon', ''),
                    'nombre': doc.get('nombre', ''),
                    'tipo': doc.get('tipo', ''),
                    'fecha_pago': doc.get('fecha_pago', ''),
                    'fecha_creacion': doc.get('fecha_creacion', ''),
                    'valor': doc.get('valor', 0),
                    'descripcion': doc.get('descripcion', ''),
                    'whatsapp': doc.get('whatsapp', ''),
                    'pagado': doc.get('pagado', True),
                    'proveedor_id': doc.get('proveedor_id', ''),
                    'calendario_id': doc.get('calendario_id', ''),
                })
            return gastos
        except Exception as e:
            print(f"❌ Error obteniendo gastos otros: {e}")
            return []
    
    def guardar_gasto_otros(self, gasto: dict) -> dict:
        """Guarda un gasto en categoría otros (devolución, electricidad, etc.)."""
        if not self.connect():
            return {"success": False, "error": "No se pudo conectar a la base de datos"}
        try:
            doc = {
                'razon': gasto.get('razon', ''),
                'nombre': gasto.get('nombre', ''),
                'tipo': gasto.get('tipo', 'devolucion'),
                'fecha_pago': gasto.get('fecha_pago', ''),
                'fecha_creacion': ahora_local().isoformat(),
                'valor': gasto.get('valor', 0),
                'descripcion': gasto.get('descripcion', ''),
                'whatsapp': gasto.get('whatsapp', ''),
                'pagado': gasto.get('pagado', True),
                'proveedor_id': gasto.get('proveedor_id', ''),
                'calendario_id': (gasto.get('calendario_id') or '').strip(),
                'reserva_id': gasto.get('reserva_id', '')
            }
            result = self.db.gastos_otros.insert_one(doc)
            return {"success": result.inserted_id is not None, "id": str(result.inserted_id)}
        except Exception as e:
            print(f"❌ Error guardando gasto otros: {e}")
            return {"success": False, "error": str(e)}
    
    # ============================================================
    # GASTOS ELECTRICIDAD
    # ============================================================
    
    def obtener_gastos_electricidad(self, year: int, month: int, calendario_ids: list = None) -> list:
        """Obtiene gastos de electricidad del mes especificado."""
        if not self.connect():
            return []
        try:
            inicio_mes = f"{year}-{str(month).zfill(2)}-01"
            if month == 12:
                fin_mes = f"{year + 1}-01-01"
            else:
                fin_mes = f"{year}-{str(month + 1).zfill(2)}-01"
            cursor = self.db.gastos_electricidad.find({
                'fecha_pago': {'$gte': inicio_mes, '$lt': fin_mes},
                **self._filtro_calendario_gastos(calendario_ids),
            }).sort('fecha_pago', -1)
            gastos = []
            for doc in cursor:
                gastos.append({
                    'id': str(doc.get('_id')),
                    'razon': doc.get('razon', ''),
                    'nombre': doc.get('nombre', ''),
                    'tipo': doc.get('tipo', ''),
                    'fecha_pago': doc.get('fecha_pago', ''),
                    'fecha_creacion': doc.get('fecha_creacion', ''),
                    'valor': doc.get('valor', 0),
                    'descripcion': doc.get('descripcion', ''),
                    'whatsapp': doc.get('whatsapp', ''),
                    'pagado': doc.get('pagado', True),
                    'proveedor_id': doc.get('proveedor_id', ''),
                    'calendario_id': doc.get('calendario_id', ''),
                })
            return gastos
        except Exception as e:
            print(f"❌ Error obteniendo gastos electricidad: {e}")
            return []
    
    def guardar_gasto_electricidad(self, gasto: dict) -> dict:
        """Guarda un nuevo gasto de electricidad."""
        if not self.connect():
            return {"success": False, "error": "No se pudo conectar a la base de datos"}
        try:
            doc = {
                'razon': gasto.get('razon', ''),
                'nombre': gasto.get('nombre', ''),
                'tipo': gasto.get('tipo', 'consumo'),
                'fecha_pago': gasto.get('fecha_pago', ''),
                'fecha_creacion': ahora_local().isoformat(),
                'valor': gasto.get('valor', 0),
                'descripcion': gasto.get('descripcion', ''),
                'whatsapp': gasto.get('whatsapp', ''),
                'pagado': gasto.get('pagado', True),
                'proveedor_id': gasto.get('proveedor_id', ''),
                'calendario_id': (gasto.get('calendario_id') or '').strip(),
            }
            result = self.db.gastos_electricidad.insert_one(doc)
            return {"success": result.inserted_id is not None, "id": str(result.inserted_id)}
        except Exception as e:
            print(f"❌ Error guardando gasto electricidad: {e}")
            return {"success": False, "error": str(e)}
    
    # ============================================================
    # PROVEEDORES
    # ============================================================
    
    def obtener_proveedores(self, tipo: str = None) -> list:
        """Obtiene lista de proveedores, opcionalmente filtrado por tipo."""
        if not self.connect():
            return []
        
        try:
            filtro = {}
            if tipo:
                filtro['tipo'] = tipo
            
            cursor = self.db.proveedores.find(filtro).sort('nombre', 1)
            
            proveedores = []
            for doc in cursor:
                proveedores.append({
                    'id': str(doc.get('_id')),
                    'nombre': doc.get('nombre', ''),
                    'servicio': doc.get('servicio', ''),
                    'tipo': doc.get('tipo', ''),
                    'banco': doc.get('banco', ''),
                    'rut': doc.get('rut', ''),
                    'tipo_cuenta': doc.get('tipo_cuenta', ''),
                    'numero_cuenta': doc.get('numero_cuenta', ''),
                    'email': doc.get('email', ''),
                    'whatsapp': doc.get('whatsapp', '')
                })
            
            return proveedores
        except Exception as e:
            print(f"❌ Error obteniendo proveedores: {e}")
            return []
    
    def guardar_proveedor(self, proveedor: dict) -> dict:
        """Guarda un nuevo proveedor."""
        if not self.connect():
            return {"success": False, "error": "No se pudo conectar"}
        
        try:
            doc = {
                'nombre': proveedor.get('nombre', ''),
                'servicio': proveedor.get('servicio', ''),
                'tipo': proveedor.get('tipo', ''),
                'banco': proveedor.get('banco', ''),
                'rut': proveedor.get('rut', ''),
                'tipo_cuenta': proveedor.get('tipo_cuenta', ''),
                'numero_cuenta': proveedor.get('numero_cuenta', ''),
                'email': proveedor.get('email', ''),
                'whatsapp': proveedor.get('whatsapp', ''),
                'fecha_creacion': ahora_local().isoformat()
            }
            
            result = self.db.proveedores.insert_one(doc)
            return {"success": True, "id": str(result.inserted_id)}
        except Exception as e:
            print(f"❌ Error guardando proveedor: {e}")
            return {"success": False, "error": str(e)}

    def seed_proveedores_otros(self):
        if not self.connect():
            return
        try:
            defaults = [
                {'nombre': 'GAS', 'servicio': 'gas'},
                {'nombre': 'Hernan Harce', 'servicio': 'mantencion'},
            ]
            for p in defaults:
                if not self.db.proveedores.find_one({'nombre': p['nombre'], 'tipo': 'otros'}):
                    self.db.proveedores.insert_one({
                        'nombre': p['nombre'],
                        'servicio': p['servicio'],
                        'tipo': 'otros',
                        'banco': '', 'rut': '', 'tipo_cuenta': '',
                        'numero_cuenta': '', 'email': '', 'whatsapp': '',
                        'fecha_creacion': ahora_local().isoformat()
                    })
                    print(f"✅ Proveedor '{p['nombre']}' creado")
        except Exception as e:
            print(f"❌ Error seeding proveedores: {e}")

    def seed_proveedores_gastos(self):
        """Seed idempotente v3.7.0: Comunidad Edificio Santiago Magno (otros)
        + Tur Bus (gasolinera/transporte). No duplica si ya existen."""
        if not self.connect():
            return
        try:
            defaults = [
                {'nombre': 'Comunidad Edificio Santiago Magno', 'servicio': 'Gasto Común', 'tipo': 'otros'},
                {'nombre': 'Tur Bus', 'servicio': 'transporte', 'tipo': 'gasolinera'},
            ]
            for p in defaults:
                if not self.db.proveedores.find_one({'nombre': p['nombre'], 'tipo': p['tipo']}):
                    self.db.proveedores.insert_one({
                        'nombre': p['nombre'],
                        'servicio': p['servicio'],
                        'tipo': p['tipo'],
                        'banco': '', 'rut': '', 'tipo_cuenta': '',
                        'numero_cuenta': '', 'email': '', 'whatsapp': '',
                        'fecha_creacion': ahora_local().isoformat()
                    })
                    print(f"✅ Proveedor '{p['nombre']}' creado")
        except Exception as e:
            print(f"❌ Error seeding proveedores gastos: {e}")
    
    def obtener_transacciones_mes(self, year: int, month: int) -> list:
        """Obtiene transacciones BCI del mes especificado desde la base de datos 'bci'.
        
        Las fechas están en formato DD-MM-YYYY. Se filtra por el mes/año correspondiente.
        - abono: monto del ingreso (crédito)
        - cargo: monto del egreso (débito)
        """
        if not self.connect():
            return []
        if self.transacciones_bci is None:
            return []
        
        try:
            # fecha formato DD-MM-YYYY → regex: ^.*-MM-YYYY$
            mes_str = str(month).zfill(2)
            regex = f"^(.{{2}})-{mes_str}-{year}$"
            
            cursor = self.transacciones_bci.find({
                'fecha': {'$regex': regex}
            }).sort('fecha', 1)

            try:
                alias_map = self.obtener_alias_map()
            except Exception:
                alias_map = {}
            
            transacciones = []
            for doc in cursor:
                desc_raw = doc.get('descripcion', '') or ''
                entry = alias_map.get(desc_raw.strip()) or {}
                if isinstance(entry, str):
                    entry = {"alias": entry, "categoria": "", "calendario_id": ""}
                transacciones.append({
                    'id': str(doc.get('_id')),
                    'fecha': doc.get('fecha', ''),
                    'descripcion': desc_raw,
                    'alias': entry.get("alias", ""),
                    'alias_categoria': entry.get("categoria", ""),
                    'alias_calendario_id': entry.get("calendario_id", ""),
                    'abono': doc.get('abono', 0.0) or 0.0,
                    'cargo': doc.get('cargo', 0.0) or 0.0,
                    'saldo': doc.get('saldo', 0.0) or 0.0,
                    'cartola_id': doc.get('cartola_id', ''),
                    'fecha_creacion': doc.get('fecha_creacion', ''),
                    'trx_key': doc.get('trx_key', ''),
                })
            
            return transacciones
        except Exception as e:
            print(f"❌ Error obteniendo transacciones BCI: {e}")
            return []

    ALIAS_CATEGORIAS = ('arriendo', 'sueldo', 'transferencia', 'airbnb')

    def obtener_alias_map(self) -> dict:
        """Retorna {descripcion: {"alias": str, "categoria": str, "calendario_id": str}} solo con alias no vacíos."""
        if not self.connect():
            return {}
        try:
            coll = getattr(self, "alias_descripcion", None)
            if coll is None:
                coll = self.db_bci["alias_descripcion"]
                self.alias_descripcion = coll
            out = {}
            for doc in coll.find({}, {"descripcion": 1, "alias": 1, "categoria": 1, "calendario_id": 1}):
                desc = (doc.get("descripcion") or "").strip()
                alias = (doc.get("alias") or "").strip()
                cat = (doc.get("categoria") or "").strip()
                if cat not in self.ALIAS_CATEGORIAS:
                    cat = ""
                cid = (doc.get("calendario_id") or "").strip()
                if desc and alias:
                    out[desc] = {"alias": alias, "categoria": cat, "calendario_id": cid}
            return out
        except Exception as e:
            print(f"❌ Error obteniendo alias: {e}")
            return {}

    def guardar_alias(self, descripcion: str, alias: str, categoria: str = "", calendario_id: str = "") -> dict:
        """Upsert de alias por descripción exacta. Alias vacío => borra el doc."""
        desc = (descripcion or "").strip()
        val = (alias or "").strip()[:60]
        cat = (categoria or "").strip()
        if cat not in self.ALIAS_CATEGORIAS:
            cat = ""
        cid = (calendario_id or "").strip()
        if not desc:
            return {"success": False, "error": "Descripción vacía"}
        if not self.connect():
            return {"success": False, "error": "Sin conexión a DB"}
        try:
            coll = getattr(self, "alias_descripcion", None)
            if coll is None:
                coll = self.db_bci["alias_descripcion"]
                self.alias_descripcion = coll
            if not val:
                coll.delete_one({"descripcion": desc})
                return {"success": True, "descripcion": desc, "alias": "", "categoria": "", "calendario_id": "", "deleted": True}
            coll.update_one(
                {"descripcion": desc},
                {"$set": {"descripcion": desc, "alias": val, "categoria": cat, "calendario_id": cid, "updated_at": ahora_local().isoformat()}},
                upsert=True,
            )
            return {"success": True, "descripcion": desc, "alias": val, "categoria": cat, "calendario_id": cid}
        except Exception as e:
            print(f"❌ Error guardando alias: {e}")
            return {"success": False, "error": str(e)}

    CALENDARIO_SOURCES = ('airbnb', 'booking', 'otro')

    @staticmethod
    def _validar_color_calendario(color: str) -> str:
        """Acepta '#rrggbb' (hex). Cualquier otra cosa => '' (usa paleta)."""
        c = (color or '').strip().lower()
        if re.fullmatch(r'#[0-9a-f]{6}', c):
            return c
        return ''

    @staticmethod
    def _alojamiento_id(valor: str) -> str:
        """Normaliza un alojamiento_id; si viene vacío, devuelve ''."""
        return _slugify((valor or '').strip()) if (valor or '').strip() else ''

    def _asegurar_alojamiento(self, alojamiento_id: str, datos: dict = None) -> None:
        """Crea el documento mínimo del alojamiento si aún no existe.

        El nombre del alojamiento es propio y estable: viene del editor
        (`alojamiento_nombre`) o, si no viene, del alojamiento_id. Nunca se
        usa el nombre del calendario: renombrarlo no debe cambiar el filtro.
        """
        coll = getattr(self, "alojamientos", None)
        if coll is None or not alojamiento_id:
            return
        try:
            if coll.find_one({"alojamiento_id": alojamiento_id}):
                return
            nombre_aloj = ((datos or {}).get("alojamiento_nombre") or "").strip()
            if not isinstance(nombre_aloj, str):
                nombre_aloj = ""
            if not nombre_aloj:
                nombre_aloj = " ".join(
                    p[:1].upper() + p[1:]
                    for p in alojamiento_id.replace("_", " ").split() if p
                )
            ahora = ahora_local().isoformat()
            coll.insert_one({
                "alojamiento_id": alojamiento_id,
                "nombre": nombre_aloj,
                "color": self._validar_color_calendario((datos or {}).get("color", "")),
                "created_at": ahora,
                "updated_at": ahora,
            })
        except Exception:
            pass

    @staticmethod
    def _flag_booleano(valor) -> bool:
        """Acepta bool, 1/0, on/off, true/false, si/no desde JSON o form."""
        if isinstance(valor, bool):
            return valor
        if valor is None:
            return False
        return str(valor).strip().lower() in ('1', 'true', 'yes', 'si', 'sí', 'on')

    def listar_alojamientos(self) -> list:
        """Retorna los alojamientos creados en MongoDB."""
        if not self.connect():
            return []
        try:
            coll = getattr(self, "alojamientos", None)
            if coll is None:
                coll = self.db["alojamientos"]
                self.alojamientos = coll
            out = []
            for doc in coll.find({}).sort("nombre", 1):
                out.append({
                    "alojamiento_id": doc.get("alojamiento_id", ""),
                    "nombre": doc.get("nombre", ""),
                    "color": doc.get("color", ""),
                })
            return out
        except Exception as e:
            print(f"❌ Error listando alojamientos: {e}")
            return []

    def guardar_alojamiento(self, datos: dict, alojamiento_id: str = None) -> dict:
        """Crea o actualiza un alojamiento (agrupa calendarios/canales)."""
        nombre = ((datos or {}).get("nombre") or "").strip()
        if not nombre:
            return {"success": False, "error": "Nombre requerido"}
        color = self._validar_color_calendario((datos or {}).get("color", ""))
        if not self.connect():
            return {"success": False, "error": "Sin conexión a DB"}
        try:
            coll = getattr(self, "alojamientos", None)
            if coll is None:
                coll = self.db["alojamientos"]
                self.alojamientos = coll
            aid = self._alojamiento_id(alojamiento_id)
            if not aid:
                base = _slugify(nombre)
                aid = base
                suffix = 2
                while coll.find_one({"alojamiento_id": aid}):
                    aid = f"{base}_{suffix}"
                    suffix += 1
            campos = {
                "alojamiento_id": aid,
                "nombre": nombre,
                "color": color,
                "updated_at": ahora_local().isoformat(),
            }
            coll.update_one(
                {"alojamiento_id": aid},
                {"$set": campos, "$setOnInsert": {"created_at": ahora_local().isoformat()}},
                upsert=True,
            )
            return {"success": True, "alojamiento_id": aid,
                    "nombre": nombre, "color": color}
        except Exception as e:
            print(f"❌ Error guardando alojamiento: {e}")
            return {"success": False, "error": str(e)}

    def contar_calendarios_alojamiento(self, alojamiento_id: str) -> int:
        """Cuenta calendarios asociados; se usa antes de borrar un alojamiento."""
        if not self.connect():
            return 0
        try:
            coll = getattr(self, "calendarios", None)
            if coll is None:
                coll = self.db["calendarios"]
                self.calendarios = coll
            return int(coll.count_documents({"alojamiento_id": (alojamiento_id or "").strip()}))
        except Exception as e:
            print(f"❌ Error contando calendarios del alojamiento: {e}")
            return 0

    def eliminar_alojamiento(self, alojamiento_id: str) -> bool:
        """Elimina un alojamiento vacío (sin calendarios)."""
        if not self.connect():
            return False
        try:
            coll = getattr(self, "alojamientos", None)
            if coll is None:
                coll = self.db["alojamientos"]
                self.alojamientos = coll
            res = coll.delete_one({"alojamiento_id": (alojamiento_id or "").strip()})
            return bool(res.deleted_count)
        except Exception as e:
            print(f"❌ Error eliminando alojamiento: {e}")
            return False

    def listar_calendarios(self) -> list:
        """Retorna calendarios creados por admin desde MongoDB."""
        if not self.connect():
            return []
        try:
            coll = getattr(self, "calendarios", None)
            if coll is None:
                coll = self.db["calendarios"]
                self.calendarios = coll
            # Los logos de admin se guardan como binario en MongoDB y pueden
            # pesar hasta 2 MB. No traer `logo_bin` en cada listado (se llama
            # en before_request de cada request): solo calcular si existe.
            proyeccion = {
                "calendario_id": 1,
                "nombre": 1,
                "source": 1,
                "url": 1,
                "color": 1,
                "imagen": 1,
                "thumbnail": 1,
                "logo": 1,
                "alojamiento_id": 1,
                "booking_closed_es_reserva": 1,
                "booking_hotel_id": 1,
                "tiene_logo": {
                    "$cond": [
                        {"$eq": [{"$type": "$logo_bin"}, "binData"]},
                        {"$gt": [{"$binarySize": "$logo_bin"}, 0]},
                        False,
                    ]
                },
            }
            out = []
            for doc in coll.find({}, proyeccion).sort("nombre", 1):
                cid = doc.get("calendario_id", "")
                out.append({
                    "id": str(doc.get("_id")),
                    "calendario_id": cid,
                    "nombre": doc.get("nombre", ""),
                    "source": doc.get("source", "airbnb"),
                    "url": doc.get("url", ""),
                    "color": doc.get("color", ""),
                    "imagen": doc.get("imagen", ""),
                    "thumbnail": doc.get("thumbnail", ""),
                    "logo": doc.get("logo", ""),
                    "tiene_logo": bool(doc.get("tiene_logo")),
                    "alojamiento_id": doc.get("alojamiento_id") or cid,
                    "booking_closed_es_reserva": bool(doc.get("booking_closed_es_reserva")),
                    "booking_hotel_id": str(doc.get("booking_hotel_id") or "").strip(),
                    "dinamico": True,
                })
            return out
        except Exception as e:
            print(f"❌ Error listando calendarios: {e}")
            return []

    def guardar_calendario(self, datos: dict, calendario_id: str = None) -> dict:
        """Crea o actualiza un calendario de admin. Genera slug desde el nombre
        (con sufijo si colisiona). El logo viaja como bytes y se guarda en
        MongoDB (Binary) para que funcione en serverless sin disco escribible.
        Retorna {success, calendario_id, tiene_logo, ...}."""
        from bson import Binary

        nombre = ((datos or {}).get("nombre") or "").strip()
        if not nombre:
            return {"success": False, "error": "Nombre requerido"}
        source = ((datos or {}).get("source") or "airbnb").strip().lower()
        if source not in self.CALENDARIO_SOURCES:
            source = "airbnb"
        url = ((datos or {}).get("url") or "").strip()
        if url and not url.lower().startswith("http"):
            return {"success": False, "error": "URL iCal inválida"}
        color = self._validar_color_calendario((datos or {}).get("color", ""))
        thumbnail = ((datos or {}).get("thumbnail") or "").strip()
        logo = ((datos or {}).get("logo") or "").strip()
        imagen = ((datos or {}).get("imagen") or "").strip() or thumbnail
        logo_bytes = (datos or {}).get("logo_bytes") or b''
        logo_mime = ((datos or {}).get("logo_mime") or "").strip()
        logo_nombre = ((datos or {}).get("logo_nombre") or "").strip()
        booking_hotel_id = None
        if "booking_hotel_id" in (datos or {}):
            booking_hotel_id = str((datos or {}).get("booking_hotel_id") or "").strip()
            if booking_hotel_id and not booking_hotel_id.isdigit():
                return {"success": False, "error": "Hotel ID de Booking inválido (solo números)"}
        if logo_bytes and len(logo_bytes) > 2 * 1024 * 1024:
            return {"success": False, "error": "La imagen supera los 2 MB"}
        if not self.connect():
            return {"success": False, "error": "Sin conexión a DB"}
        try:
            coll = getattr(self, "calendarios", None)
            if coll is None:
                coll = self.db["calendarios"]
                self.calendarios = coll
            slug = (calendario_id or "").strip()
            previo = None
            if slug:
                try:
                    previo = coll.find_one({"calendario_id": slug}) or None
                except Exception:
                    previo = None
            if not slug:
                base = _slugify(nombre)
                slug = base
                suffix = 2
                while coll.find_one({"calendario_id": slug}):
                    slug = f"{base}_{suffix}"
                    suffix += 1
            alojamiento_id = (
                self._alojamiento_id((datos or {}).get("alojamiento_id"))
                or (previo or {}).get("alojamiento_id")
                or slug
            )
            # El alojamiento padre siempre tiene documento con nombre propio.
            self._asegurar_alojamiento(alojamiento_id, datos)
            if "booking_closed_es_reserva" in (datos or {}):
                flag_booking = self._flag_booleano(datos.get("booking_closed_es_reserva"))
            else:
                flag_booking = bool((previo or {}).get("booking_closed_es_reserva"))
            if booking_hotel_id is None:
                booking_hotel_id = str((previo or {}).get("booking_hotel_id") or "").strip()
            if source != "booking":
                booking_hotel_id = ""
            campos = {"calendario_id": slug, "nombre": nombre,
                      "source": source, "url": url, "color": color,
                      "imagen": imagen, "thumbnail": thumbnail,
                      "logo": logo,
                      "alojamiento_id": alojamiento_id,
                      "booking_closed_es_reserva": flag_booking,
                      "booking_hotel_id": booking_hotel_id,
                      "updated_at": ahora_local().isoformat()}
            if logo_bytes:
                campos["logo_bin"] = Binary(logo_bytes)
                campos["logo_mime"] = logo_mime or "application/octet-stream"
                campos["logo_nombre"] = logo_nombre
            coll.update_one(
                {"calendario_id": slug},
                {"$set": campos},
                upsert=True,
            )
            tiene_logo = bool(logo_bytes)
            if not logo_bytes:
                # Update sin logo nuevo: conservar el flag del logo previo.
                try:
                    previo = coll.find_one({"calendario_id": slug}, {"logo_bin": 1})
                    tiene_logo = bool((previo or {}).get("logo_bin"))
                except Exception:
                    pass
            return {"success": True, "calendario_id": slug, "nombre": nombre,
                    "source": source, "url": url, "color": color,
                    "thumbnail": thumbnail, "logo": logo,
                    "alojamiento_id": alojamiento_id,
                    "booking_closed_es_reserva": flag_booking,
                    "booking_hotel_id": booking_hotel_id,
                    "tiene_logo": tiene_logo}
        except Exception as e:
            print(f"❌ Error guardando calendario: {e}")
            return {"success": False, "error": str(e)}

    def obtener_logo_calendario(self, calendario_id: str):
        """Retorna (bytes, mime) del logo guardado en MongoDB, o None."""
        if not self.connect():
            return None
        try:
            coll = getattr(self, "calendarios", None)
            if coll is None:
                coll = self.db["calendarios"]
                self.calendarios = coll
            doc = coll.find_one({"calendario_id": (calendario_id or "").strip()})
            if not doc or not doc.get("logo_bin"):
                return None
            return bytes(doc["logo_bin"]), doc.get("logo_mime") or "application/octet-stream"
        except Exception as e:
            print(f"❌ Error obteniendo logo: {e}")
            return None

    def eliminar_calendario(self, calendario_id: str) -> bool:
        """Elimina un calendario de admin. Retorna True si existía."""
        if not self.connect():
            return False
        try:
            coll = getattr(self, "calendarios", None)
            if coll is None:
                coll = self.db["calendarios"]
                self.calendarios = coll
            res = coll.delete_one({"calendario_id": (calendario_id or "").strip()})
            return bool(res.deleted_count)
        except Exception as e:
            print(f"❌ Error eliminando calendario: {e}")
            return False

    def _pagos_arriendo_a_eventos(self, cursor, alias_map: dict) -> list:
        """Convierte docs BCI con alias de arriendo en eventos de calendario."""
        pagos = []
        for doc in cursor:
            desc_raw = (doc.get('descripcion', '') or '').strip()
            entry = alias_map.get(desc_raw) or {}
            if isinstance(entry, str):
                entry = {"alias": entry, "categoria": "", "calendario_id": ""}
            if not entry.get("alias"):
                continue
            if (entry.get("categoria") or "") != "arriendo":
                continue
            cid = (entry.get("calendario_id") or "").strip()
            if not cid:
                continue
            try:
                abono = float(doc.get('abono', 0.0) or 0.0)
            except Exception:
                abono = 0.0
            if abono <= 0:
                continue
            fecha_raw = (doc.get('fecha', '') or '').strip()
            try:
                dd, mm, yyyy = fecha_raw.split('-')
                fecha_iso = f"{int(yyyy):04d}-{int(mm):02d}-{int(dd):02d}"
            except Exception:
                continue
            alias = entry.get("alias", "")
            pagos.append({
                "id": f"arriendo-{doc.get('trx_key') or doc.get('_id')}",
                "start": fecha_iso,
                "end": fecha_iso,
                "days": 1,
                "summary": f"Pago arriendo {alias}",
                "source": "arriendo",
                "calendario_id": cid,
                "estado": "reservado",
                "readonly": True,
                "tipo": "pago_arriendo",
                "precio": round(abono),
                "extra_valor": 0,
                "alias": alias,
                "descripcion": desc_raw,
                "abono": abono,
                "fecha_pago": fecha_iso,
                "trx_key": doc.get('trx_key', ''),
            })
        return pagos

    def _alias_map_seguro(self) -> dict:
        try:
            return self.obtener_alias_map()
        except Exception:
            return {}

    @staticmethod
    def _descripciones_arriendo(alias_map: dict) -> list:
        """Descripciones con alias de arriendo y calendario asignado.

        Precargar BCI completo para filtrar en Python transfería miles de
        documentos (la parte más lenta del ranking). Filtrando por estas
        descripciones en Mongo solo viajan las transacciones de arriendo.
        """
        descs = []
        for desc, entry in (alias_map or {}).items():
            if isinstance(entry, str):
                entry = {"alias": entry, "categoria": "", "calendario_id": ""}
            if not entry.get("alias"):
                continue
            if (entry.get("categoria") or "") != "arriendo":
                continue
            if not (entry.get("calendario_id") or "").strip():
                continue
            descs.append(desc)
        return descs

    def obtener_pagos_arriendo_mes(self, year: int, month: int) -> list:
        """Deriva eventos de calendario desde transacciones BCI con alias categoria==arriendo.

        Solo entran transacciones con alias no vacío, categoria arriendo,
        calendario_id mapeado y abono > 0. Otras categorías (sueldo,
        transferencia, airbnb) y sin alias se excluyen. No persiste nada:
        se calcula en vivo para que antiguas y nuevas aparezcan igual.
        Retorna eventos de 1 día {start==end==fecha pago ISO}.
        """
        if not self.connect():
            return []
        if self.transacciones_bci is None:
            return []
        try:
            alias_map = self._alias_map_seguro()
            descs = self._descripciones_arriendo(alias_map)
            if not descs:
                return []
            mes_str = str(month).zfill(2)
            regex = f"^(.{{2}})-{mes_str}-{year}$"
            cursor = self.transacciones_bci.find(
                {'fecha': {'$regex': regex}, 'descripcion': {'$in': descs}},
                {'fecha': 1, 'descripcion': 1, 'abono': 1, 'trx_key': 1},
                batch_size=1000,
            ).sort('fecha', 1)
            return self._pagos_arriendo_a_eventos(cursor, alias_map)
        except Exception as e:
            print(f"❌ Error obteniendo pagos arriendo: {e}")
            return []

    def obtener_pagos_arriendo_anio(self, year: int) -> list:
        """Pagos de arriendo de un año completo en una sola lectura BCI.

        Antes se hacían 12 queries (una por mes) y se recargaba 12 veces el
        mapa de alias. Ahora: 1 query de transacciones + 1 lectura de alias.
        """
        if not self.connect():
            return []
        if self.transacciones_bci is None:
            return []
        try:
            if not str(year).lstrip('-').isdigit():
                return []
            alias_map = self._alias_map_seguro()
            descs = self._descripciones_arriendo(alias_map)
            if not descs:
                return []
            regex = f"^\\d{{2}}-\\d{{2}}-{int(year):04d}$"
            cursor = self.transacciones_bci.find(
                {'fecha': {'$regex': regex}, 'descripcion': {'$in': descs}},
                {'fecha': 1, 'descripcion': 1, 'abono': 1, 'trx_key': 1},
                batch_size=1000,
            ).sort('fecha', 1)
            return self._pagos_arriendo_a_eventos(cursor, alias_map)
        except Exception as e:
            print(f"❌ Error obteniendo pagos arriendo del año: {e}")
            return []

    def obtener_pagos_arriendo_todos(self) -> list:
        """Pagos de arriendo de todos los años en una sola lectura BCI.

        Usado por el ranking global para no repetir 12 queries por cada año.
        """
        if not self.connect():
            return []
        if self.transacciones_bci is None:
            return []
        try:
            alias_map = self._alias_map_seguro()
            descs = self._descripciones_arriendo(alias_map)
            if not descs:
                return []
            cursor = self.transacciones_bci.find(
                {'fecha': {'$regex': r'^\d{2}-\d{2}-\d{4}$'},
                 'descripcion': {'$in': descs}},
                {'fecha': 1, 'descripcion': 1, 'abono': 1, 'trx_key': 1},
                batch_size=1000,
            ).sort('fecha', 1)
            return self._pagos_arriendo_a_eventos(cursor, alias_map)
        except Exception as e:
            print(f"❌ Error obteniendo pagos arriendo: {e}")
            return []


# Instancia singleton
db_service = DatabaseService()
