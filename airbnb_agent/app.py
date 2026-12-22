"""
Airbnb Agent - Calendario Visual de Reservas
Solo endpoints Flask - lógica en services/
"""
import hashlib
import json
import os
import calendar
import tomllib
from pathlib import Path
from datetime import date, datetime, time as dt_time, timedelta
from functools import wraps
from urllib.parse import urlencode
from flask import Flask, g, has_request_context, render_template, jsonify, request, session, redirect, url_for
from dotenv import load_dotenv

from .services.airbnb_calendar import airbnb_service, _slugify
from .services.database import db_service
from .services.time_utils import TIMEZONE, ZONA_HORARIA, ahora_local, hoy_local

load_dotenv()

# Configurar Flask
BASE_DIR = Path(__file__).resolve().parent
app = Flask(__name__, 
            template_folder=str(BASE_DIR / 'templates'),
            static_folder=str(BASE_DIR / 'static'))

# Secret key FIJA: en serverless (Vercel) cada cold start = nuevo proceso.
# Si SECRET_KEY cambia, la cookie firmada no se puede verificar → logout inesperado.
# Fallback determinista para que la sesión persista entre cold starts.
app.secret_key = os.getenv('SECRET_KEY') or hashlib.sha256(b"airbnb-agent-session-v1").hexdigest()
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
app.config['SESSION_COOKIE_PATH'] = '/'
app.config['SESSION_COOKIE_HTTPONLY'] = True
app.config['SESSION_COOKIE_SECURE'] = bool(os.getenv('VERCEL'))  # HTTPS en Vercel
app.config['PERMANENT_SESSION_LIFETIME'] = timedelta(days=7)

# Autenticación
AUTH_USERNAME = os.getenv('AUTH_USERNAME', 'admin')
AUTH_PASSWORD = os.getenv('AUTH_PASSWORD', 'admin')

# Leer versión desde pyproject.toml
PROJECT_ROOT = BASE_DIR.parent
APP_VERSION = "1.0.0"
try:
    with open(PROJECT_ROOT / "pyproject.toml", "rb") as f:
        pyproject = tomllib.load(f)
        APP_VERSION = pyproject.get("project", {}).get("version") or \
                      pyproject.get("tool", {}).get("poetry", {}).get("version", APP_VERSION)
except Exception:
    pass

# Config
PROPERTY_NAME = os.getenv('PROPERTY_NAME', 'Posada del Bosque')
MERCADOPAGO_ACCESS_TOKEN = os.getenv('MERCADOPAGO_ACCESS_TOKEN', '')
MERCADOPAGO_PUBLIC_KEY = os.getenv('MERCADOPAGO_PUBLIC_KEY', '')
MERCADOPAGO_WEBHOOK_SECRET = os.getenv('MERCADOPAGO_WEBHOOK_SECRET', '')
MERCADOPAGO_LINK = os.getenv('MERCADOPAGO_LINK', 'https://link.mercadopago.cl/posadaenelbosque')
# Botones con valores fijos (modelo híbrido): valor,link por botón. JSON: [{"valor":19500,"link":"https://mpago.la/1sRuP77"},...]
_mp_botones_default = [
    {"valor": 19500, "link": "https://mpago.la/1sRuP77"},
    {"valor": 22400, "link": "https://mpago.la/23E1Z2w"},
    {"valor": 19000, "link": "https://mpago.la/2e9WCsu"},
]
try:
    MERCADOPAGO_BOTONES = json.loads(os.getenv('MERCADOPAGO_BOTONES', '[]')) or _mp_botones_default
except Exception:
    MERCADOPAGO_BOTONES = _mp_botones_default


def _now_local():
    """Fecha/hora actual en la zona horaria de la propiedad (evita desfase en producción UTC)."""
    return ahora_local()


def _hoy_local():
    """Fecha actual en la zona horaria de la propiedad."""
    return hoy_local()

MESES_ES = ['', 'Enero', 'Febrero', 'Marzo', 'Abril', 'Mayo', 'Junio',
             'Julio', 'Agosto', 'Septiembre', 'Octubre', 'Noviembre', 'Diciembre']
# Abreviaturas para la grilla del selector rápido (4 columnas en móvil).
MESES_ABREV = ['', 'Ene', 'Feb', 'Mar', 'Abr', 'May', 'Jun',
                'Jul', 'Ago', 'Sep', 'Oct', 'Nov', 'Dic']

# Extras de una reserva: un solo concepto por reserva. El texto se guarda en
# `extra_concepto`; aquí se resuelve cómo mostrarlo (emoji, etiqueta y texto
# para la vista pública sin montos).
EXTRA_CONCEPTO_META = {
    'tinaja': {'label': 'Tinaja', 'emoji': '🛁', 'reservado': 'Tinaja reservada'},
    'estacionamiento': {
        'label': 'Estacionamiento',
        'emoji': '🚗',
        'reservado': 'Estacionamiento reservado',
    },
    'otro': {'label': 'Extra', 'emoji': '✨', 'reservado': 'Extra reservado'},
}

# Opción explícita para el formulario: una reserva puede no tener extra.
# No se usa para pintar eventos legacy (ahí `extra_meta('')` sigue siendo
# Tinaja para no perder reservas históricas con valor y concepto vacío).
EXTRA_NINGUNO = {
    'tipo': '',
    'label': 'Ninguno',
    'emoji': '',
    'reservado': 'Sin extra',
    'es_tinaja': False,
}


def extra_meta(concepto) -> dict:
    """Normaliza el concepto de un extra para mostrarlo en la UI.

    - Sin concepto o "Tinaja" → Tinaja (compatibilidad con datos legacy).
    - "Estacionamiento" → Estacionamiento.
    - Cualquier otro texto → Otro, conservando el texto tipeado.
    """
    texto = str(concepto or '').strip()
    norm = texto.casefold()
    if not norm or norm == 'tinaja':
        tipo = 'tinaja'
    elif norm == 'estacionamiento':
        tipo = 'estacionamiento'
    else:
        tipo = 'otro'

    base = EXTRA_CONCEPTO_META[tipo]
    if tipo == 'otro':
        label = texto or 'Extra'
        reservado = f'Reservado: {label}' if texto else base['reservado']
    else:
        # Para los conceptos canónicos se usa la etiqueta limpia; los textos
        # legacy que sólo difieren en mayúsculas también quedan normalizados.
        label = base['label']
        reservado = base['reservado']

    return {
        'tipo': tipo,
        'label': label,
        'emoji': base['emoji'],
        'reservado': reservado,
        'es_tinaja': tipo == 'tinaja',
    }


app.jinja_env.globals['extra_meta'] = extra_meta


def extra_meta_formulario(reserva: dict | None) -> dict:
    """Meta del extra para el formulario de edición.

    A diferencia de `extra_meta`, un registro sin concepto, sin valor y sin
    pago confirmado representa "Ninguno", no una Tinaja legacy. Los registros
    antiguos con valor (aunque no tengan concepto) siguen mostrándose Tinaja.
    """
    if not reserva:
        return dict(EXTRA_NINGUNO)

    concepto = (reserva.get('extra_concepto') or '').strip()
    valor = reserva.get('extra_valor') or 0
    confirmado = bool(reserva.get('extra_pago_confirmado'))
    if not concepto and valor <= 0 and not confirmado:
        return dict(EXTRA_NINGUNO)
    return extra_meta(concepto)


app.jinja_env.globals['extra_meta_formulario'] = extra_meta_formulario


def _es_extra_tinaja(evento: dict) -> bool:
    """True si el evento tiene un extra con valor y su concepto es Tinaja."""
    return (
        (evento.get('extra_valor') or 0) > 0
        and extra_meta(evento.get('extra_concepto')).get('tipo') == 'tinaja'
    )


def _tiene_extra_no_tinaja(evento: dict) -> bool:
    """True si la reserva tiene registrado un extra que no es Tinaja.

    No depende de `extra_valor`: un Estacionamiento u Otro sin pago
    confirmado igual debe bloquear el flujo público de Tinaja, que solo
    administra ese concepto. Un `extra_concepto` vacío se considera Tinaja
    legacy.
    """
    concepto = (evento.get('extra_concepto') or '').strip()
    return bool(concepto) and extra_meta(concepto).get('tipo') != 'tinaja'

# Calendarios creados por admin: el logo se guarda como binario en MongoDB
# (funciona en serverless sin disco escribible) y se sirve por
# GET /api/calendarios/<id>/logo.
CALENDARIO_DEFAULT_IMAGEN = 'images/default-calendario.svg'
CALENDARIO_IMAGEN_EXTS = {'.png', '.jpg', '.jpeg', '.webp', '.svg'}
CALENDARIO_IMAGEN_MAX_BYTES = 2 * 1024 * 1024
CALENDARIO_IMAGEN_MIMES = {
    '.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg',
    '.webp': 'image/webp', '.svg': 'image/svg+xml',
}
CALENDARIO_SOURCES = ('airbnb', 'booking', 'otro')
BOOKING_RESERVATIONS_URL = (
    'https://admin.booking.com/hotel/hoteladmin/extranet_ng/manage/'
    'search_reservations.html'
)

# Paleta de colores para calendarios (los creados por admin pueden traer
# color propio; si no, se les asigna por índice como a los de .env).
CAL_PALETTE = [
    "#dc2626", "#2563eb", "#059669", "#d97706",
    "#7c3aed", "#0891b2", "#db2777", "#65a30d",
]


def obtener_todos_calendarios() -> list:
    """Fusiona calendarios de .env + los creados por admin en MongoDB.

    Sincroniza los dinámicos dentro de `airbnb_service.calendars` (reemplazo
    idempotente marcado con `dinamico=True`) para que fetch, validación,
    filtros e ingresos los vean igual que a los de .env. Si un slug dinámico
    colisiona con uno de .env, se le agrega sufijo.

    Cachea el resultado por request (`flask.g`) para no volver a consultar la
    colección de calendarios en cada helper del ranking.
    """
    if has_request_context():
        cached = getattr(g, '_todos_calendarios_cache', None)
        if cached is not None:
            return cached
    base = [c for c in airbnb_service.calendars if not c.get('dinamico')]
    dinamicos = []
    try:
        fn = getattr(db_service, 'listar_calendarios', None)
        if callable(fn):
            res = fn()
            if isinstance(res, list):
                dinamicos = res
    except Exception:
        dinamicos = []
    usados = {c['calendario_id'] for c in base}
    for d in dinamicos:
        slug = (d.get('calendario_id') or '').strip()
        if not slug:
            continue
        if slug in usados:
            base_slug, suffix = slug, 2
            while f"{base_slug}_{suffix}" in usados:
                suffix += 1
            slug = f"{base_slug}_{suffix}"
            d = {**d, 'calendario_id': slug}
        usados.add(slug)
        d.setdefault('dinamico', True)
        d['dinamico'] = True
    airbnb_service.calendars = base + dinamicos
    for c in airbnb_service.calendars:
        c['alojamiento_id'] = (c.get('alojamiento_id') or c.get('calendario_id') or '').strip()
        c['booking_closed_es_reserva'] = bool(c.get('booking_closed_es_reserva'))
        c['booking_hotel_id'] = str(c.get('booking_hotel_id') or '').strip()
    if has_request_context():
        g._todos_calendarios_cache = airbnb_service.calendars
    return airbnb_service.calendars


def _invalidar_cache_metadatos():
    """Limpia cachés por request de calendarios/alojamientos tras mutaciones."""
    if not has_request_context():
        return
    for attr in ('_todos_calendarios_cache', '_todos_alojamientos_cache'):
        try:
            delattr(g, attr)
        except Exception:
            pass


def _booking_reservations_url(hotel_id: str, checkin: str) -> str:
    """Arma el link al listado de reservas de Booking filtrado por llegada.

    Booking no expone URL por reserva en su iCal; su panel permite filtrar por
    fecha de check-in. No se guarda `ses`: Booking lo agrega con la sesión
    activa del administrador.
    """
    hotel_id = str(hotel_id or '').strip()
    checkin = str(checkin or '').strip()
    if not hotel_id.isdigit() or len(checkin) != 10:
        return ''
    try:
        date.fromisoformat(checkin)
    except ValueError:
        return ''
    query = urlencode({
        'hotel_id': hotel_id,
        'lang': 'es',
        'date_from': checkin,
        'date_to': checkin,
        'date_type': 'arrival',
    })
    return f"{BOOKING_RESERVATIONS_URL}?{query}"


def _enriquecer_booking_urls(events: list, calendarios: list | None = None) -> list:
    """Agrega `booking_url` a eventos de calendarios Booking configurados."""
    if not isinstance(events, list) or not events:
        return events
    if calendarios is None:
        calendarios = obtener_todos_calendarios()
    hoteles = {}
    for c in calendarios or []:
        if not isinstance(c, dict):
            continue
        if (c.get('source') or '').strip().lower() != 'booking':
            continue
        hid = str(c.get('booking_hotel_id') or '').strip()
        cid = c.get('calendario_id')
        if hid and cid:
            hoteles[cid] = hid
    if not hoteles:
        return events
    for ev in events:
        if not isinstance(ev, dict) or ev.get('booking_url') or ev.get('reservation_url'):
            continue
        if ev.get('source') in ('arriendo', 'pago_arriendo'):
            continue
        hid = hoteles.get(ev.get('calendario_id'))
        if not hid:
            continue
        checkin = ev.get('start') or ev.get('event_start')
        url = _booking_reservations_url(hid, checkin)
        if url:
            ev['booking_url'] = url
    return events


def _alojamiento_id_calendario(calendario: dict) -> str:
    """ID del alojamiento al que pertenece un calendario (fallback: él mismo)."""
    return (calendario.get('alojamiento_id') or calendario.get('calendario_id') or '').strip()


def _color_valido(valor: str) -> str:
    import re as _re
    c = (valor or '').strip().lower()
    return c if _re.fullmatch(r'#[0-9a-f]{6}', c) else ''


def _nombre_desde_alojamiento_id(aid: str) -> str:
    """Nombre ESTABLE de un alojamiento sin documento, desde su id.

    Nunca usa el nombre actual de un calendario: renombrar un calendario no
    debe cambiar el nombre del alojamiento ni su chip en el filtro (el filtro
    es por alojamiento; los calendarios solo aportan los eventos).
    """
    limpio = (aid or '').strip()
    if not limpio:
        return ''
    return ' '.join(p[:1].upper() + p[1:]
                    for p in limpio.replace('_', ' ').split() if p)


def obtener_todos_alojamientos() -> list:
    """Agrupa los calendarios configurados por alojamiento_id.

    Un alojamiento puede tener 1..N calendarios (canales). El nombre propio
    del alojamiento sale de la colección `alojamientos`; si no existe el doc
    (p. ej. calendarios de .env), se usa un nombre estable derivado del
    alojamiento_id — jamás el nombre actual de un calendario.
    Cachea por request para que ranking/desempeño no consulten la colección
    de alojamientos más de una vez.
    """
    if has_request_context():
        cached = getattr(g, '_todos_alojamientos_cache', None)
        if cached is not None:
            return cached
    calendarios = obtener_todos_calendarios()
    try:
        fn = getattr(db_service, 'listar_alojamientos', None)
        docs = fn() if callable(fn) else []
        if not isinstance(docs, list):
            docs = []
    except Exception:
        docs = []

    por_id: dict = {}
    for doc in docs:
        aid = (doc.get('alojamiento_id') or '').strip()
        if not aid:
            continue
        por_id[aid] = {
            'alojamiento_id': aid,
            'nombre': (doc.get('nombre') or '').strip(),
            'color': _color_valido(doc.get('color') or ''),
            'calendarios': [],
            'calendario_principal': '',
        }

    # Primero los calendarios cuyo id coincide con el alojamiento (principal).
    for c in calendarios:
        aid = _alojamiento_id_calendario(c)
        if not aid:
            continue
        if c['calendario_id'] == aid:
            slot = por_id.setdefault(aid, {
                'alojamiento_id': aid, 'nombre': '', 'color': '',
                'calendarios': [], 'calendario_principal': '',
            })
            if not slot['color']:
                slot['color'] = _color_valido(c.get('color') or '')
            if not slot['calendario_principal']:
                slot['calendario_principal'] = c['calendario_id']

    for c in calendarios:
        aid = _alojamiento_id_calendario(c)
        if not aid:
            continue
        slot = por_id.setdefault(aid, {
            'alojamiento_id': aid, 'nombre': '', 'color': '',
            'calendarios': [], 'calendario_principal': '',
        })
        if not slot['color']:
            slot['color'] = _color_valido(c.get('color') or '')
        if not slot['calendario_principal']:
            slot['calendario_principal'] = c['calendario_id']
        slot['calendarios'].append(c['calendario_id'])

    for a in por_id.values():
        if not a['nombre']:
            a['nombre'] = _nombre_desde_alojamiento_id(a['alojamiento_id'])
    salida = [a for a in por_id.values() if a['nombre'] and a['calendarios']]
    salida.sort(key=lambda a: a['nombre'].lower())
    if has_request_context():
        g._todos_alojamientos_cache = salida
    return salida


def _mapa_alojamiento_calendarios() -> dict:
    """{alojamiento_id: [calendario_id, ...]} desde la configuración actual."""
    mapa: dict = {}
    for c in obtener_todos_calendarios():
        aid = _alojamiento_id_calendario(c)
        if aid:
            mapa.setdefault(aid, []).append(c['calendario_id'])
    return mapa


@app.before_request
def _cargar_calendarios_dinamicos():
    """Refresca desde MongoDB los calendarios creados por admin.

    En Vercel cada instancia tiene su propia memoria. Sin esto, un calendario
    nuevo podía no estar en `airbnb_service.calendars` al hacer el fetch iCal
    (y por eso sus reservas nunca se sincronizaban). Se ejecuta antes de cada
    request; los archivos estáticos no lo necesitan.
    """
    if request.endpoint != 'static':
        obtener_todos_calendarios()


def _color_calendario(calendario: dict, indice: int) -> str:
    """Color propio del calendario si trae uno válido, si no paleta por índice."""
    c = (calendario.get('color') or '').strip().lower()
    import re as _re
    if _re.fullmatch(r'#[0-9a-f]{6}', c):
        return c
    return CAL_PALETTE[indice % len(CAL_PALETTE)]


def _color_por_alojamiento(calendarios: list, alojamientos: list | None = None) -> dict:
    """Color ÚNICO por alojamiento: todos sus calendarios lo asumen.

    Prioridad: color del documento del alojamiento (si es válido), luego el
    del calendario principal (calendario_id == alojamiento_id) y, por último,
    el primer calendario del alojamiento (paleta por índice).
    """
    colores: dict = {}
    for a in (alojamientos or []):
        aid = (a.get('alojamiento_id') or '').strip()
        c = _color_valido(a.get('color') or '')
        if aid and c:
            colores[aid] = c
    for i, cal in enumerate(calendarios):
        aid = _alojamiento_id_calendario(cal)
        if aid and cal.get('calendario_id') == aid and aid not in colores:
            colores[aid] = _color_calendario(cal, i)
    for i, cal in enumerate(calendarios):
        aid = _alojamiento_id_calendario(cal)
        if aid and aid not in colores:
            colores[aid] = _color_calendario(cal, i)
    return colores


def _calcular_ingresos_mes_reservas(
    all_events: list,
    year: int,
    month: int,
) -> tuple[int, int, int, int]:
    """
    Calcula ingresos del mes (arriendo, tinaja, pagado, próximos) usando la misma
    lógica que el calendario (event.end = checkout día INCLUSIVO).
    Devuelve: (ingreso_arriendo, ingreso_tinaja, ingreso_pagado, ingreso_proximos)
    """
    inicio_mes = date(year, month, 1)
    fin_mes = date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)
    hoy = _hoy_local()

    ingreso_arriendo = 0
    ingreso_tinaja = 0
    ingreso_pagado = 0
    ingreso_proximos = 0

    for ev in all_events:
        if ev.get('estado') == 'eliminado' or ev.get('estado') != 'reservado':
            continue
        try:
            ev_start = date.fromisoformat(ev.get('start', ''))
            ev_end = date.fromisoformat(ev.get('end', ''))
            # event.end = checkout día INCLUSIVO (igual que calendario)
            if ev_start >= fin_mes or ev_end < inicio_mes:
                continue
            # dias_totales = (end - start).days + 1 (calendario)
            dias_totales = max(1, (ev_end - ev_start).days + 1)
            # endInclusive = end + 1 día; overlap_end = min(endInclusive, fin_mes)
            ev_end_excl = ev_end + timedelta(days=1)
            overlap_start = max(ev_start, inicio_mes)
            overlap_end = min(ev_end_excl, fin_mes)
            dias_en_mes = max(0, (overlap_end - overlap_start).days)
            proporcion = dias_en_mes / dias_totales
            precio = round((ev.get('precio', 0) or 0) * proporcion)
            extra = round((ev.get('extra_valor', 0) or 0) * proporcion)
            ingreso_arriendo += precio
            ingreso_tinaja += extra
            if ev_end < hoy:
                ingreso_pagado += precio + extra
            else:
                ingreso_proximos += precio + extra
        except Exception:
            pass

    return ingreso_arriendo, ingreso_tinaja, ingreso_pagado, ingreso_proximos


def _ids_proximas_por_calendario(events: list, today_str: str) -> set:
    """IDs de la próxima estadía de CADA alojamiento (una por propiedad).

    El template marca PRÓXIMA ESTADÍA con este set. Con un solo flag global,
    dos check-in el mismo día en distintas propiedades mostraban solo uno
    (ej. santiago_magno sí, paraiso_los_quinquelles_1 no).
    Misma condición que is_upcoming del template: start > hoy, reservado,
    no eliminado/cancelado. Ordenados por start: la primera futura de cada
    alojamiento_id (o calendario_id legacy / '__legacy__') gana, aunque el
    alojamiento tenga canales Airbnb + Booking.
    """
    vistos = set()
    ids = set()
    for ev in sorted(events, key=lambda e: e.get('start', '') or ''):
        if ev.get('estado') != 'reservado':
            continue
        if (ev.get('start', '') or '') <= today_str:
            continue
        clave = (ev.get('alojamiento_id') or ev.get('calendario_id')
                 or '__legacy__')
        if clave in vistos:
            continue
        vistos.add(clave)
        if ev.get('id'):
            ids.add(ev.get('id'))
    return ids


def _calcular_ingresos_por_clave(all_events: list, year: int, month: int,
                                 clave_fn) -> dict:
    """Subtotales de ingresos agrupados por una clave (calendario/alojamiento)."""
    inicio_mes = date(year, month, 1)
    fin_mes = date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)

    by_key = {}
    for ev in all_events:
        if ev.get('estado') != 'reservado':
            continue
        try:
            ev_start = date.fromisoformat(ev.get('start', ''))
            ev_end = date.fromisoformat(ev.get('end', ''))
            if ev_start >= fin_mes or ev_end < inicio_mes:
                continue
            dias_totales = max(1, (ev_end - ev_start).days + 1)
            ev_end_excl = ev_end + timedelta(days=1)
            overlap_start = max(ev_start, inicio_mes)
            overlap_end = min(ev_end_excl, fin_mes)
            dias_en_mes = max(0, (overlap_end - overlap_start).days)
            proporcion = dias_en_mes / dias_totales
            precio = round((ev.get('precio', 0) or 0) * proporcion)
            extra = round((ev.get('extra_valor', 0) or 0) * proporcion)
        except Exception:
            continue

        key = clave_fn(ev) or '__legacy__'
        slot = by_key.setdefault(key, {'arriendo': 0, 'tinaja': 0, 'total': 0})
        slot['arriendo'] += precio
        slot['tinaja'] += extra
        slot['total'] += precio + extra

    return by_key


def _calcular_ingresos_por_calendario(all_events: list, year: int, month: int) -> dict:
    """Subtotales de ingresos por calendario_id (detalle por canal).

    Returns:
        {calendario_id_o_'__legacy__': {'arriendo': int, 'tinaja': int, 'total': int}}
    """
    return _calcular_ingresos_por_clave(
        all_events, year, month,
        lambda ev: ev.get('calendario_id') or '__legacy__',
    )


def _calcular_ingresos_por_alojamiento(all_events: list, year: int, month: int) -> dict:
    """Subtotales de ingresos agrupados por alojamiento (Airbnb + Booking juntos).

    Returns:
        {alojamiento_id_o_'__legacy__': {'arriendo': int, 'tinaja': int, 'total': int}}
    """
    return _calcular_ingresos_por_clave(
        all_events, year, month,
        lambda ev: (ev.get('alojamiento_id') or ev.get('calendario_id')
                    or '__legacy__'),
    )


def _alojamientos_activos_para_filtro(calendario_ids: list = None) -> set:
    """IDs de alojamientos físicos activos según el filtro de calendarios.

    El filtro agrupa por alojamiento, aunque un alojamiento tenga varios
    calendarios/canales (Airbnb + Booking). La ocupación se mide por
    alojamiento físico, no por canal.
    """
    try:
        calendarios = obtener_todos_calendarios()
    except Exception:
        calendarios = []
    if calendario_ids is not None:
        ids = set(calendario_ids)
        calendarios = [c for c in calendarios
                       if (c.get('calendario_id') or '') in ids]
    activos = set()
    for c in calendarios or []:
        aid = _alojamiento_id_calendario(c)
        if aid:
            activos.add(aid)
    return activos


def _calcular_estadisticas_mes(all_events: list, year: int, month: int,
                               calendario_ids: list = None) -> dict:
    """Calcula stats de los widgets del calendario (backend, testeable).

    - total_reservas: reservas activas que tocan el mes.
    - proximas: reservas que tocan el mes, sin checkout y con fin futuro.
    - ocupacion: días-alojamiento únicos ocupados / (días del mes ×
      alojamientos activos) × 100. Deduplica canales/reservas del mismo
      alojamiento el mismo día.
    - clp_hora: suma del valor por hora (total estadía / 24 h por día) de
      las reservas activas HOY, incluyendo extras. 0 si no hay reservas hoy.
    """
    inicio_mes = date(year, month, 1)
    fin_mes = date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)
    dias_en_mes = (fin_mes - inicio_mes).days
    hoy = _hoy_local()

    ids_filtro = set(calendario_ids) if calendario_ids is not None else None

    def _pertenece_al_filtro(ev: dict) -> bool:
        if ids_filtro is None:
            return True
        return (ev.get('calendario_id') or '__legacy__') in ids_filtro

    total_reservas = 0
    proximas = 0
    ocupados = set()
    clp_hora = 0.0

    for ev in all_events or []:
        if not isinstance(ev, dict):
            continue
        if not _pertenece_al_filtro(ev):
            continue
        if ev.get('estado') != 'reservado' or ev.get('source') == 'arriendo':
            continue
        try:
            ev_start = date.fromisoformat(ev.get('start', ''))
            ev_end = date.fromisoformat(ev.get('end', ''))
        except Exception:
            continue

        toca_mes = ev_start < fin_mes and ev_end >= inicio_mes
        if toca_mes:
            total_reservas += 1
            if not ev.get('checkout') and ev_end > hoy:
                proximas += 1

            aid = (ev.get('alojamiento_id') or ev.get('calendario_id')
                   or '__legacy__')
            ini = max(ev_start, inicio_mes)
            fin = min(ev_end + timedelta(days=1), fin_mes)
            dia = ini
            while dia < fin:
                ocupados.add((aid, dia))
                dia += timedelta(days=1)

        # CLP/HRS de hoy: día completo 24 h por día de estadía (end inclusivo)
        if ev_start <= hoy <= ev_end:
            dias_totales = max(1, (ev_end - ev_start).days + 1)
            horas_totales = dias_totales * 24
            monto = float(ev.get('precio') or 0) + float(ev.get('extra_valor') or 0)
            clp_hora += monto / horas_totales

    alojamientos_activos = _alojamientos_activos_para_filtro(calendario_ids)
    if not alojamientos_activos:
        # Fallback defensivo si no hay configuración cargada (p. ej. tests
        # con catálogo vacío): inferir alojamientos desde las reservas.
        alojamientos_activos = {
            (ev.get('alojamiento_id') or ev.get('calendario_id') or '__legacy__')
            for ev in (all_events or [])
            if isinstance(ev, dict)
            and ev.get('estado') == 'reservado'
            and ev.get('source') != 'arriendo'
            and _pertenece_al_filtro(ev)
        }

    capacidad = dias_en_mes * len(alojamientos_activos)
    if capacidad > 0:
        ocupacion = min(100, round(len(ocupados) / capacidad * 100))
    else:
        ocupacion = 0

    return {
        'total_reservas': total_reservas,
        'proximas': proximas,
        'ocupacion': ocupacion,
        'clp_hora': round(clp_hora, 1),
    }


def get_audit_info() -> dict:
    """Obtiene info de auditoría del request."""
    try:
        return {
            "user_origin": request.remote_addr or request.headers.get('X-Forwarded-For', 'unknown'),
            "user_agent": request.headers.get('User-Agent', 'unknown')
        }
    except:
        return {"user_origin": "system", "user_agent": "system"}


def get_month_calendar(year: int, month: int, include_events: bool = False,
                       calendario_ids: list = None, eventos_extra: list = None) -> dict:
    """Genera datos del calendario para un mes.

    Args:
        calendario_ids: Lista de calendario_id a incluir (None = todos).
                       '__legacy__' incluye docs sin calendario_id.
        eventos_extra: Eventos sintéticos (pagos arriendo) ya filtrados por
                       el llamante o sin filtrar (aquí se aplica calendario_ids).
                       Solo se fusionan cuando include_events=True.
    """
    cal = calendar.Calendar(firstweekday=0)
    result = {
        'year': year,
        'month': month,
        'month_name': MESES_ES[month],
        'days': list(cal.itermonthdays2(year, month))
    }

    # Incluir eventos e ingresos si se solicita
    if include_events:
        inicio_mes = date(year, month, 1)
        if month == 12:
            fin_mes = date(year + 1, 1, 1)
        else:
            fin_mes = date(year, month + 1, 1)

        all_events = db_service.obtener_eventos_formato_ical(calendario_ids=calendario_ids)
        if eventos_extra:
            extras = list(eventos_extra)
            if calendario_ids is not None:
                filtrados = []
                for ev in extras:
                    cid = ev.get('calendario_id') or '__legacy__'
                    if cid in calendario_ids:
                        filtrados.append(ev)
                extras = filtrados
            all_events = list(all_events) + extras
        events_mes = []
        for ev in all_events:
            try:
                ev_start = date.fromisoformat(ev.get('start', ''))
                ev_end = date.fromisoformat(ev.get('end', ''))
                if ev_start < fin_mes and ev_end >= inicio_mes:
                    events_mes.append(ev)
            except Exception:
                pass
        result['events'] = events_mes

        # Ingresos del mes (misma lógica que desempeño/calendario)
        arriendo, tinaja, _, _ = _calcular_ingresos_mes_reservas(all_events, year, month)
        result['ingresos'] = {
            'arriendo': arriendo,
            'tinaja': tinaja,
            'total': arriendo + tinaja,
        }
        # v3.0.0: subtotales por calendario (detalle por canal)
        result['ingresos_por_calendario'] = _calcular_ingresos_por_calendario(all_events, year, month)
        # v3.12.0: subtotales por alojamiento (Airbnb + Booking juntos)
        result['ingresos_por_alojamiento'] = _calcular_ingresos_por_alojamiento(all_events, year, month)
        # Widgets del calendario: ocupación real y CLP/HRS de hoy
        result['stats'] = _calcular_estadisticas_mes(all_events, year, month, calendario_ids)

    return result


def get_month_calendar_tinaja(year: int, month: int, include_events: bool = False) -> dict:
    """Genera datos del calendario para un mes, solo con reservas con extra Tinaja."""
    cal = calendar.Calendar(firstweekday=0)
    result = {
        'year': year,
        'month': month,
        'month_name': MESES_ES[month],
        'days': list(cal.itermonthdays2(year, month))
    }

    if include_events:
        inicio_mes = date(year, month, 1)
        fin_mes = date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)

        all_events = db_service.obtener_eventos_formato_ical()
        events_tinaja = [
            ev for ev in all_events
            if ev.get('estado') == 'reservado' and _es_extra_tinaja(ev)
        ]

        events_mes = []
        for ev in events_tinaja:
            try:
                ev_start = date.fromisoformat(ev.get('start', ''))
                ev_end = date.fromisoformat(ev.get('end', ''))
                if ev_start < fin_mes and ev_end >= inicio_mes:
                    events_mes.append(ev)
            except Exception:
                pass
        result['events'] = events_mes

        _, tinaja_ingreso, _, _ = _calcular_ingresos_mes_reservas(events_tinaja, year, month)
        result['ingresos'] = {'tinaja': tinaja_ingreso, 'total': tinaja_ingreso}

    return result


def login_required(f):
    """Decorador para proteger rutas que requieren autenticación."""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not session.get('logged_in'):
            if request.path.startswith('/api/'):
                return jsonify({'error': 'No autorizado'}), 401
            return redirect(url_for('login'))
        return f(*args, **kwargs)
    return decorated_function


# ============================================================
# AUTENTICACIÓN
# ============================================================

@app.route('/login', methods=['GET', 'POST'])
def login():
    """Página de login."""
    error = None
    next_url = request.args.get('next', '').strip()
    if next_url and not next_url.startswith('/'):
        next_url = ''
    if request.method == 'POST':
        username = request.form.get('username', '')
        password = request.form.get('password', '')
        
        if username == AUTH_USERNAME and password == AUTH_PASSWORD:
            session.permanent = True
            session['logged_in'] = True
            session['username'] = username
            next_from_form = request.form.get('next', '').strip()
            if next_from_form and next_from_form.startswith('/'):
                return redirect(next_from_form)
            if next_url:
                return redirect(next_url)
            return redirect(url_for('home'))
        else:
            error = 'Usuario o contraseña incorrectos'
    
    return render_template('login.html',
                         error=error,
                         version=APP_VERSION,
                         next_url=next_url,
                         property_name=PROPERTY_NAME)


@app.route('/logout')
def logout():
    """Cerrar sesión."""
    session.clear()
    return redirect(url_for('home'))


# ============================================================
# ENDPOINTS
# ============================================================

@app.route('/')
def home():
    """Página principal."""
    # v3.10.0: deep link desde ranking: /?year=2026&month=1.
    # Si year/month faltan o son inválidos, se usa el mes actual.
    now = _now_local()
    year_param = request.args.get('year', type=int)
    month_param = request.args.get('month', type=int)
    if (year_param is not None and 1 <= year_param <= 9999
            and month_param is not None and 1 <= month_param <= 12):
        initial_year, initial_month = year_param, month_param
    else:
        initial_year, initial_month = now.year, now.month

    # v3.0.1: Respetar ?cal=... del query string para deep links
    # (ej. https://.../?cal=santiago_magno). Si está, filtramos los
    # eventos desde el render inicial. Si no, dejamos todos.
    cal_param = request.args.get('cal', '').strip()
    calendario_ids_inicial = None
    include_legacy_inicial = False
    if cal_param:
        raw_ids = [c.strip() for c in cal_param.split(',') if c.strip()]
        # Filtrar solo ids válidos contra los calendarios configurados (.env + admin)
        valid_ids = {c['calendario_id'] for c in obtener_todos_calendarios()}
        valid_raw = [cid for cid in raw_ids if cid != '__legacy__' and cid in valid_ids]
        include_legacy_inicial = '__legacy__' in raw_ids
        # Mantener `__legacy__` dentro de la lista para que
        # `obtener_eventos_formato_ical()` lo maneje en su query Mongo.
        calendario_ids_inicial = valid_raw + (['__legacy__'] if include_legacy_inicial else [])

    # 1. Leer MongoDB PRIMERO para evitar race condition con el sync en background.
    #    Si se leyera DESPUÉS de disparar el sync, el thread podría estar escribiendo
    #    simultáneamente y el render mostraría datos inconsistentes.
    events = db_service.obtener_eventos_formato_ical(calendario_ids=calendario_ids_inicial)

    is_logged_in = session.get('logged_in', False)

    # Pagos de arriendo con alias (solo admin, derivados en vivo; antiguas y
    # nuevas aparecen igual sin migración). Respetan ?cal=... como las reservas.
    pagos_inicial = []
    try:
        fn = getattr(db_service, 'obtener_pagos_arriendo_mes', None)
        if is_logged_in and callable(fn):
            res_tmp = fn(initial_year, initial_month)
            pagos_inicial = res_tmp if isinstance(res_tmp, list) else []
    except Exception:
        pagos_inicial = []
    if pagos_inicial:
        if calendario_ids_inicial is not None:
            pagos_inicial = [p for p in pagos_inicial
                             if (p.get('calendario_id') or '__legacy__') in calendario_ids_inicial]
        events = list(events) + pagos_inicial

    # 2. Sincronizar desde iCal en background (actualiza MongoDB para la PRÓXIMA carga)
    ical_events = airbnb_service.fetch_events()
    if ical_events is not None:
        db_service.sync_en_background(ical_events, get_audit_info())

    # 3. Fallback a iCal solo si MongoDB está vacío y el fetch fue exitoso.
    #    Si había filtro activo, aplicarlo también al fallback.
    if not events and ical_events:
        events = ical_events
        if cal_param:
            eventos_filtrados = []
            for ev in ical_events:
                cid = ev.get('calendario_id')
                if cid is None or cid == '':
                    if include_legacy_inicial:
                        eventos_filtrados.append(ev)
                elif calendario_ids_inicial is None or cid in calendario_ids_inicial:
                    eventos_filtrados.append(ev)
            events = eventos_filtrados

    cals_home = obtener_todos_calendarios()
    events = _enriquecer_booking_urls(events, cals_home)
    stats = airbnb_service.get_stats(events)

    current = get_month_calendar(initial_year, initial_month)
    arriendo, tinaja, _, _ = _calcular_ingresos_mes_reservas(events, initial_year, initial_month)
    ingresos_mes_actual = {'arriendo': arriendo, 'tinaja': tinaja, 'total': arriendo + tinaja}

    # Mapa calendario_id -> {nombre, thumbnail, logo, color} para mostrar el logo
    # del arriendo en la lista de reservas y en el modal de edición/creación.
    # Color propio del calendario si trae uno válido, si no paleta por índice.
    # Si un calendario hermano (ej. Booking) no tiene logo propio, hereda el
    # logo/imagen del calendario principal del mismo alojamiento.
    principal_por_aloj = {}
    for _c in cals_home:
        _aid = _alojamiento_id_calendario(_c)
        if _c.get('calendario_id') == _aid:
            principal_por_aloj[_aid] = _c
    aloj_docs = obtener_todos_alojamientos()
    aloj_nombres = {a['alojamiento_id']: a.get('nombre') or a['alojamiento_id']
                    for a in aloj_docs}
    # Todos los calendarios asumen el color de su alojamiento.
    colores_aloj = _color_por_alojamiento(cals_home, aloj_docs)
    calendarios_imagenes = {}
    for _i, _c in enumerate(cals_home):
        _aid = _alojamiento_id_calendario(_c)
        _prim = principal_por_aloj.get(_aid)
        _thumb = _c.get('thumbnail') or ''
        _logo = _c.get('logo') or ''
        if not _thumb and _prim is not None:
            _thumb = _prim.get('thumbnail') or ''
        if not _logo and _prim is not None:
            _logo = _prim.get('logo') or ''
        calendarios_imagenes[_c['calendario_id']] = {
            'nombre': _c['nombre'],
            'source': _c.get('source', ''),
            'thumbnail': _thumb,
            'logo': _logo,
            'logo_url': _logo_url_calendario(_c) or (
                _logo_url_calendario(_prim) if _prim is not None else ''),
            'color': colores_aloj.get(_aid) or _color_calendario(_c, _i),
            'alojamiento_id': _aid,
            'alojamiento_nombre': aloj_nombres.get(_aid)
            or _nombre_desde_alojamiento_id(_aid),
        }

    # PRÓXIMA ESTADÍA por calendario (una por propiedad): dos check-in el
    # mismo día en distintas propiedades deben marcarse ambas como próximas.
    today_str = now.strftime('%Y-%m-%d')
    next_ids = _ids_proximas_por_calendario(events, today_str)

    return render_template('calendar.html',
                         events=events,
                         stats=stats,
                         current=current,
                         meses_abrev=MESES_ABREV,
                         ingresos_mes_actual=ingresos_mes_actual,
                         version=APP_VERSION,
                         property_name=PROPERTY_NAME,
                         is_logged_in=is_logged_in,
                         today=today_str,
                         next_ids=next_ids,
                         now_time=now.strftime('%H:%M'),
                         calendarios_imagenes=calendarios_imagenes)


@app.route('/reservatinaja-ingresar')
@login_required
def reservatinaja_ingresar():
    """Página admin: ingresar código para obtener link de pago tinaja."""
    return render_template('reservatinaja_ingresar.html',
                         version=APP_VERSION,
                         property_name=PROPERTY_NAME)


@app.route('/reservatinaja/<codigo_reserva>')
def reservatinaja(codigo_reserva):
    """Página pública: tutorial 3 pasos para reservar tinaja por código de reserva."""
    reserva = db_service.obtener_reserva_por_codigo(codigo_reserva)
    # Reintentar una vez si falla (p. ej. conexión MongoDB no lista en cold start)
    if not reserva:
        db_service.get_status()  # fuerza reconexión si hace falta
        reserva = db_service.obtener_reserva_por_codigo(codigo_reserva)
    if not reserva or reserva.get('estado') != 'reservado':
        return render_template('reservatinaja.html',
                             reserva=None,
                             fechas=[],
                             error='Reserva no encontrada o no disponible',
                             tinaja_reservada=False,
                             puede_cancelar=False,
                             version=APP_VERSION,
                             property_name=PROPERTY_NAME,
                             mercadopago_botones=MERCADOPAGO_BOTONES,
                             mercadopago_link=MERCADOPAGO_LINK,
                             )

    # Esta página administra únicamente Tinaja. Si la reserva ya tiene
    # Estacionamiento u otro extra, se corta temprano: antes se mostraba el
    # flujo completo y sólo al confirmar se rechazaba.
    if _tiene_extra_no_tinaja(reserva):
        otro = extra_meta(reserva.get('extra_concepto'))
        return render_template('reservatinaja.html',
                             reserva=reserva,
                             fechas=[],
                             error=(f'Esta reserva ya tiene registrado: '
                                    f'{otro["label"]}. La reserva de Tinaja '
                                    f'no está disponible.'),
                             tinaja_reservada=False,
                             puede_cancelar=False,
                             version=APP_VERSION,
                             property_name=PROPERTY_NAME,
                             mercadopago_botones=MERCADOPAGO_BOTONES,
                             mercadopago_link=MERCADOPAGO_LINK,
                             )

    start = date.fromisoformat(reserva['event_start'])
    end = date.fromisoformat(reserva['event_end'])
    noches = (end - start).days
    fechas_todas = [start + timedelta(days=i) for i in range(noches)]

    # Fecha tope: 1 día antes del check-in (último día para reservar)
    fecha_tope = start - timedelta(days=1)
    # Fecha tope para cancelar: 2 días antes del check-in
    fecha_cancelar_tope = start - timedelta(days=2)
    now_local = _now_local()
    hoy = now_local.date()  # Usar zona horaria de la propiedad (evita desfase UTC)

    # Si ya tiene tinaja reservada: mostrar estado y opción de cancelar.
    # Estacionamiento u otro extra no cuentan como tinaja.
    tinaja_reservada = _es_extra_tinaja(reserva)
    puede_cancelar = tinaja_reservada and hoy <= fecha_cancelar_tope

    if tinaja_reservada:
        return render_template('reservatinaja.html',
                             reserva=reserva,
                             fechas=[],
                             noches=noches,
                             tinaja_reservada=True,
                             puede_cancelar=puede_cancelar,
                             fecha_cancelar_tope=fecha_cancelar_tope.strftime('%Y-%m-%d'),
                             fecha_tope=fecha_tope.strftime('%Y-%m-%d'),
                             hoy=hoy.strftime('%Y-%m-%d'),
                             puede_reservar=False,
                             version=APP_VERSION,
                             property_name=PROPERTY_NAME,
                             mercadopago_botones=MERCADOPAGO_BOTONES,
                             mercadopago_link=MERCADOPAGO_LINK,
                             )

    # No permitir reservar si ya pasó la fecha tope
    if hoy > fecha_tope:
        return render_template('reservatinaja.html',
                             reserva=reserva,
                             fechas=[],
                             noches=noches,
                             fecha_tope=fecha_tope.strftime('%Y-%m-%d'),
                             hoy=hoy.strftime('%Y-%m-%d'),
                             puede_reservar=False,
                             tinaja_reservada=False,
                             puede_cancelar=False,
                             error=None,
                             version=APP_VERSION,
                             property_name=PROPERTY_NAME,
                             mercadopago_botones=MERCADOPAGO_BOTONES,
                             mercadopago_link=MERCADOPAGO_LINK,
                             )

    # Filtrar fechas pasadas (solo noches futuras o de hoy)
    fechas = [f for f in fechas_todas if f >= hoy]

    DIAS_SEMANA = ['Lunes', 'Martes', 'Miércoles', 'Jueves', 'Viernes', 'Sábado', 'Domingo']
    fechas_info = []
    for f in fechas:
        fechas_info.append({
            'fecha': f.strftime('%Y-%m-%d'),
            'dia': f.day,
            'mes': MESES_ES[f.month],
            'anio': f.year,
            'dia_semana': DIAS_SEMANA[f.weekday()],
        })

    fecha_tope_dt = datetime.combine(fecha_tope, dt_time(23, 59, 59), tzinfo=ZONA_HORARIA)

    return render_template('reservatinaja.html',
                         reserva=reserva,
                         fechas=fechas_info,
                         noches=noches,
                         paso=1,
                         fecha_tope=fecha_tope.strftime('%Y-%m-%d'),
                         fecha_tope_ms=int(fecha_tope_dt.timestamp() * 1000),
                         server_now_ms=int(now_local.timestamp() * 1000),
                         hoy=hoy.strftime('%Y-%m-%d'),
                         puede_reservar=True,
                         tinaja_reservada=False,
                         puede_cancelar=False,
                         version=APP_VERSION,
                         property_name=PROPERTY_NAME,
                         mercadopago_botones=MERCADOPAGO_BOTONES,
                         mercadopago_link=MERCADOPAGO_LINK,
                         )


def _validate_calendario_id(valor):
    """Devuelve el calendario_id si está en los calendarios (.env + admin);
    si no, devuelve None. Server-side validation contra config."""
    s = (valor or '').strip()
    if not s:
        return None
    valid = {c['calendario_id'] for c in obtener_todos_calendarios()}
    return s if s in valid else None


def _alojamiento_id_para_calendario(calendario_id):
    """Alojamiento al que pertenece un calendario válido, o None."""
    cid = (calendario_id or '').strip()
    if not cid:
        return None
    for c in obtener_todos_calendarios():
        if c.get('calendario_id') == cid:
            return _alojamiento_id_calendario(c) or None
    return None


def _validar_firma_webhook_mp(payment_id: str, x_signature: str, x_request_id: str, secret: str) -> bool:
    """Valida x-signature de MercadoPago. Manifest: id:{id};request-id:{req_id};ts:{ts};"""
    if not secret:
        return True  # Sin secret configurado, no validar
    if not x_signature:
        return False
    import hmac
    import hashlib
    parts = {p.split('=')[0]: p.split('=', 1)[1] for p in x_signature.split(',') if '=' in p}
    ts = parts.get('ts', '')
    v1 = parts.get('v1', '')
    if not ts or not v1:
        return False
    manifest = f"id:{payment_id};request-id:{x_request_id};ts:{ts};"
    expected = hmac.new(secret.encode(), manifest.encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, v1)


@app.route('/api/mercadopago/webhook', methods=['POST'])
def api_mercadopago_webhook():
    """
    Webhook para notificaciones de MercadoPago (payment.created, payment.updated).
    Configurar en Tus integraciones > Webhooks > Pagos.
    URL: https://tudominio.com/api/mercadopago/webhook
    Clave secreta: MERCADOPAGO_WEBHOOK_SECRET en .env
    Logs: webhook_logs (debugging) y mercadopago_webhooks (historial de payload crudo).
    """
    raw_body = request.get_json() or {}
    payment_id = request.args.get('data.id') or raw_body.get('data', {}).get('id')
    if not payment_id:
        return jsonify({"ok": False, "error": "No payment id"}), 400

    # Historial: guardar payload crudo en mercadopago_webhooks (sin relaciones)
    query_params = dict(request.args) if request.args else {}
    headers_sel = {
        "x-signature": request.headers.get("x-signature", ""),
        "x-request-id": request.headers.get("x-request-id", ""),
        "content-type": request.headers.get("content-type", ""),
    }
    db_service.guardar_webhook_mercadopago(
        mp_payment_id=str(payment_id),
        raw_payload=raw_body,
        query_params=query_params,
        headers=headers_sel,
    )

    if MERCADOPAGO_WEBHOOK_SECRET:
        x_sig = request.headers.get('x-signature', '')
        x_req = request.headers.get('x-request-id', '')
        if not _validar_firma_webhook_mp(payment_id, x_sig, x_req, MERCADOPAGO_WEBHOOK_SECRET):
            return jsonify({"ok": False, "error": "Firma inválida"}), 401
    if not MERCADOPAGO_ACCESS_TOKEN:
        db_service.log_webhook_mp(payment_id, raw_body, {}, None, False, "MERCADOPAGO_ACCESS_TOKEN no configurado")
        return jsonify({"ok": True}), 200
    try:
        import mercadopago
        sdk = mercadopago.SDK(MERCADOPAGO_ACCESS_TOKEN)
        result = sdk.payment().get(payment_id)
        payment = result.get("response", {})
        status = payment.get("status")
        if status != "approved":
            db_service.log_webhook_mp(payment_id, raw_body, payment, status or "empty", False, f"status={status}")
            return jsonify({"ok": True, "status": status}), 200
        valor = int(payment.get("transaction_amount", 0) or 0)
        external_ref = (payment.get("external_reference") or "").strip()
        payer = payment.get("payer", {})
        email = (payer.get("email") or "").strip()
        res = db_service.confirmar_pago_mercadopago(
            valor=valor,
            email=email or None,
            external_reference=external_ref or None,
            mp_payment_id=str(payment_id),
        )
        if res.get("success"):
            db_service.log_webhook_mp(payment_id, raw_body, payment, status, True)
            return jsonify({"ok": True, "matched": True, "reserva_id": res.get("reserva_id")}), 200
        err = res.get("error", "No match")
        db_service.log_webhook_mp(payment_id, raw_body, payment, status, False, err)
        return jsonify({"ok": True, "matched": False, "msg": err}), 200
    except Exception as e:
        print(f"❌ Webhook MP error: {e}")
        db_service.log_webhook_mp(payment_id, raw_body, {}, None, False, str(e))
        return jsonify({"ok": False, "error": str(e)}), 500


@app.route('/api/reservatinaja/<codigo_reserva>/cancelar', methods=['POST'])
def api_reservatinaja_cancelar(codigo_reserva):
    """API: Cancela la tinaja de una reserva. Solo si hoy <= check-in - 2 días."""
    reserva = db_service.obtener_reserva_por_codigo(codigo_reserva)
    if not reserva or reserva.get('estado') != 'reservado':
        return jsonify({"success": False, "error": "Reserva no encontrada"})
    if not reserva.get('extra_pago_confirmado') or not _es_extra_tinaja(reserva):
        return jsonify({"success": False, "error": "No hay tinaja reservada para cancelar"})
    start = date.fromisoformat(reserva['event_start'])
    fecha_cancelar_tope = start - timedelta(days=2)
    if _now_local().date() > fecha_cancelar_tope:
        return jsonify({"success": False, "error": "Ya no puedes cancelar. El plazo era hasta 2 días antes del check-in."})
    resultado = db_service.cancelar_tinaja_reserva(str(reserva['_id']))
    return jsonify(resultado)


@app.route('/api/reservatinaja/<codigo_reserva>/confirmar', methods=['POST'])
def api_reservatinaja_confirmar(codigo_reserva):
    """API: Confirma y registra el pago de tinaja: crea/busca persona, transacción, actualiza reserva."""
    data = request.get_json() or {}
    valor = int(data.get('valor', 0) or 0)
    if valor <= 0:
        return jsonify({"success": False, "error": "Valor inválido"})

    reserva = db_service.obtener_reserva_por_codigo(codigo_reserva)
    if not reserva or reserva.get('estado') != 'reservado':
        return jsonify({"success": False, "error": "Reserva no encontrada"})

    # No pisar un extra que no sea Tinaja (Estacionamiento u otro concepto),
    # aunque todavía no tenga pago confirmado. El concepto lo define el
    # servidor: este endpoint público sólo puede registrar Tinaja.
    if _tiene_extra_no_tinaja(reserva):
        return jsonify({"success": False, "error": "La reserva ya tiene otro extra registrado"})

    email = (data.get('email') or '').strip()
    whatsapp = (data.get('whatsapp') or '').strip()
    forma_pago = data.get('forma_pago') or 'transferencia'
    if forma_pago not in ('airbnb', 'transferencia', 'mercadopago'):
        forma_pago = 'transferencia'

    if not email and not whatsapp:
        return jsonify({"success": False, "error": "Indica al menos email o WhatsApp"})

    # 1. Crear o buscar persona (contacto)
    persona_id = db_service.crear_o_buscar_persona(
        email=email or None,
        whatsapp=whatsapp or None,
        nombre=reserva.get('nombre_huesped')
    )
    if not persona_id:
        return jsonify({"success": False, "error": "No se pudo crear el contacto"})

    # 2. Crear transacción
    res_tx = db_service.registrar_transaccion_tinaja(
        reserva_id=str(reserva['_id']),
        persona_id=persona_id,
        valor=valor,
        concepto='Tinaja',
        forma_pago=forma_pago,
        extra_email=email or None,
        extra_whatsapp=whatsapp or None,
    )
    if not res_tx.get('success'):
        return jsonify(res_tx)

    # 3. Actualizar reserva (extra_valor, extra_email, extra_whatsapp)
    resultado = db_service.actualizar_tinaja_reserva(
        str(reserva['_id']), valor, 'Tinaja',
        email=email or None, whatsapp=whatsapp or None
    )
    return jsonify(resultado)


@app.route('/tinaja')
def tinaja():
    """Página pública: calendario de reservas con tinaja (solo las que pagaron extra)."""
    events = db_service.obtener_eventos_formato_ical()
    events_tinaja = [
        ev for ev in events
        if ev.get('estado') == 'reservado' and _es_extra_tinaja(ev)
    ]

    now = _now_local()
    current = get_month_calendar_tinaja(now.year, now.month)
    _, tinaja_ingreso, _, _ = _calcular_ingresos_mes_reservas(events_tinaja, now.year, now.month)
    ingresos_mes_actual = {'tinaja': tinaja_ingreso, 'total': tinaja_ingreso}

    return render_template('tinaja.html',
                         events=events_tinaja,
                         current=current,
                         meses_abrev=MESES_ABREV,
                         ingresos_mes_actual=ingresos_mes_actual,
                         version=APP_VERSION,
                         property_name=PROPERTY_NAME,
                         today=now.strftime('%Y-%m-%d'),
                         now_time=now.strftime('%H:%M'))


@app.route('/desempeno')
@login_required
def desempeno():
    """Vista de desempeño financiero (ingresos/gastos por mes)."""
    now = _now_local()
    return render_template('desempeno.html',
                         version=APP_VERSION,
                         property_name=PROPERTY_NAME,
                         current_year=now.year,
                         current_month=now.month,
                         current_day=now.day,
                         today=now.strftime('%Y-%m-%d'))


@app.route('/ranking')
@login_required
def ranking():
    """Vista ranking admin (anual + global) por ingresos brutos."""
    now = _now_local()
    return render_template('ranking.html',
                         version=APP_VERSION,
                         property_name=PROPERTY_NAME,
                         current_year=now.year)


@app.route('/api/desempeno')
@login_required
def api_desempeno():
    """API: Datos de desempeño mensual (ingresos, gastos, pagado/próximos). Acepta ?calendario_ids= para filtrar gastos."""
    year = request.args.get('year', _now_local().year, type=int)
    calendario_ids = _parse_calendario_ids()

    ical_events = airbnb_service.fetch_events()
    if ical_events is not None:
        db_service.sync_en_background(ical_events, get_audit_info())

    all_events = db_service.obtener_eventos_formato_ical()
    # Pagos arriendo con alias (solo arriendo, derivados en vivo) para que
    # desempeño cuadre con calendario. login_required ya garantiza admin.
    try:
        fn_pagos = getattr(db_service, 'obtener_pagos_arriendo_mes', None)
        if callable(fn_pagos):
            pagos_anio = []
            for _m in range(1, 13):
                _r = fn_pagos(year, _m)
                if isinstance(_r, list) and _r:
                    pagos_anio.extend(_r)
            if pagos_anio:
                all_events = list(all_events) + pagos_anio
    except Exception:
        pass
    gastos_por_mes = db_service.obtener_gastos_agregados_anio(year, calendario_ids=calendario_ids)

    meses_data = []
    for mes in range(1, 13):
        ingreso_arriendo, ingreso_tinaja, ingreso_pagado, ingreso_proximos = _calcular_ingresos_mes_reservas(
            all_events, year, mes
        )

        g = gastos_por_mes.get(mes, {})
        gasto_agua = g.get('agua', 0)
        gasto_internet = g.get('internet', 0)
        gasto_gasolina = g.get('gasolina', 0)
        gasto_aseo = g.get('aseo', 0)
        gasto_otros = g.get('otros', 0)
        gasto_electricidad = g.get('electricidad', 0)
        gasto_pagado = g.get('pagado', 0)
        gasto_proximos = g.get('proximos', 0)

        total_ingresos = ingreso_arriendo + ingreso_tinaja
        total_gastos = gasto_agua + gasto_internet + gasto_gasolina + gasto_aseo + gasto_otros + gasto_electricidad

        # Contar reservas y personas por mes de CHECKIN (evita doble conteo en reservas cruzadas)
        mes_str = f'{year}-{str(mes).zfill(2)}'
        num_reservas = 0
        num_reservas_tinaja = 0
        total_adultos = 0
        total_ninos = 0
        total_mascotas = 0
        for ev in all_events:
            if ev.get('estado') != 'reservado':
                continue
            if (ev.get('start') or '').startswith(mes_str):
                num_reservas += 1
                if (ev.get('extra_valor', 0) or 0) > 0:
                    num_reservas_tinaja += 1
                total_adultos += ev.get('adultos', 0) or 0
                total_ninos += ev.get('ninos', 0) or 0
                total_mascotas += ev.get('mascotas', 0) or 0

        meses_data.append({
            'mes': mes,
            'anio': year,
            'arriendo': ingreso_arriendo,
            'tinaja': ingreso_tinaja,
            # Desglose para el Resumen Anual: cada calendario suma al total.
            'arriendo_por_calendario': _calcular_ingresos_por_calendario(all_events, year, mes),
            'arriendo_por_alojamiento': _calcular_ingresos_por_alojamiento(all_events, year, mes),
            'agua': gasto_agua,
            'internet': gasto_internet,
            'gasolina': gasto_gasolina,
            'aseo': gasto_aseo,
            'otros': gasto_otros,
            'electricidad': gasto_electricidad,
            'num_reservas': num_reservas,
            'num_reservas_tinaja': num_reservas_tinaja,
            'adultos': total_adultos,
            'ninos': total_ninos,
            'mascotas': total_mascotas,
            'ingreso_pagado': ingreso_pagado,
            'ingreso_proximos': ingreso_proximos,
            'gasto_pagado': gasto_pagado,
            'gasto_proximos': gasto_proximos,
            'total_ingresos': total_ingresos,
            'total_gastos': total_gastos,
            'neto': total_ingresos - total_gastos,
        })

    return jsonify({'meses': meses_data, 'year': year})


@app.route('/api/desempeno-dias')
@login_required
def api_desempeno_dias():
    """API: Eventos diarios de ingresos (checkout) y gastos (fecha_pago) para un mes."""
    year = request.args.get('year', _now_local().year, type=int)
    month = request.args.get('month', _now_local().month, type=int)
    inicio_mes = f"{year}-{str(month).zfill(2)}-01"
    fin_mes = f"{year + 1}-01-01" if month == 12 else f"{year}-{str(month + 1).zfill(2)}-01"

    eventos = []

    all_events = db_service.obtener_eventos_formato_ical()
    for ev in all_events:
        if ev.get('estado') != 'reservado':
            continue
        ev_end = ev.get('end', '')
        if ev_end and inicio_mes <= ev_end < fin_mes:
            precio = ev.get('precio', 0) or 0
            extra = ev.get('extra_valor', 0) or 0
            if precio + extra > 0:
                eventos.append({'dia': ev_end, 'tipo': 'ingreso', 'concepto': 'reserva', 'valor': precio + extra})

    gastos_mes = db_service.obtener_gastos_mes(year, month, calendario_ids=_parse_calendario_ids())
    for concepto, lista in gastos_mes.items():
        for g in lista:
            fp = g.get('fecha_pago', '')
            if fp and inicio_mes <= fp < fin_mes:
                val = g.get('valor', 0) or 0
                if val > 0:
                    eventos.append({'dia': fp, 'tipo': 'gasto', 'concepto': concepto, 'valor': val})

    return jsonify({'eventos': eventos, 'year': year, 'month': month})


@app.route('/api/transacciones-mes')
@login_required
def api_transacciones_mes():
    """API: Transacciones BCI de un mes (ingresos/abonos y egresos/cargos)."""
    year = request.args.get('year', _now_local().year, type=int)
    month = request.args.get('month', _now_local().month, type=int)
    
    transacciones = db_service.obtener_transacciones_mes(year, month)
    
    return jsonify({
        'transacciones': transacciones,
        'year': year,
        'month': month
    })


@app.route('/api/transacciones-alias', methods=['GET'])
@login_required
def api_transacciones_alias_get():
    """API: Mapa global descripcion -> alias."""
    return jsonify({'aliases': db_service.obtener_alias_map()})


@app.route('/api/transacciones-alias', methods=['POST'])
@login_required
def api_transacciones_alias_post():
    """API: Crea/actualiza/borra alias. Body {descripcion, alias, categoria, calendario_id}. Alias vacío => borra."""
    data = request.get_json(silent=True) or {}
    descripcion = (data.get('descripcion') or '').strip()
    alias = (data.get('alias') or '').strip()[:60]
    categoria = (data.get('categoria') or '').strip()
    if not descripcion:
        return jsonify({'success': False, 'error': 'Descripción vacía'}), 400
    calendario_id = _validate_calendario_id(data.get('calendario_id')) or ''
    return jsonify(db_service.guardar_alias(descripcion, alias, categoria, calendario_id))


def _parse_calendario_ids() -> list | None:
    """Lee ?calendario_ids=a,b,c y devuelve ['a','b','c'] o None si no se envía."""
    raw = request.args.get('calendario_ids', '').strip()
    if not raw:
        return None
    return [c.strip() for c in raw.split(',') if c.strip()]


def _pagos_arriendo_si_admin(year: int, month: int) -> list:
    """Retorna pagos de arriendo del mes solo si hay sesión admin.

    Defensivo: si db_service está mockeado sin lista real, retorna [].
    """
    try:
        if not session.get('logged_in'):
            return []
        fn = getattr(db_service, 'obtener_pagos_arriendo_mes', None)
        if not callable(fn):
            return []
        res = fn(year, month)
        return res if isinstance(res, list) else []
    except Exception:
        return []


@app.route('/api/month')
def api_month():
    """API: Datos de un mes específico con eventos.

    Query params:
        year, month: año/mes a consultar (default: mes actual)
        calendario_ids: lista separada por comas de calendario_id a incluir
                        (None = todos). '__legacy__' incluye docs sin calendario_id.
    Pagos de arriendo (alias categoria==arriendo) solo se fusionan con
    sesión admin; anónimo recibe solo reservas iCal/manual.
    """
    year = request.args.get('year', _now_local().year, type=int)
    month = request.args.get('month', _now_local().month, type=int)
    calendario_ids = _parse_calendario_ids()
    pagos = _pagos_arriendo_si_admin(year, month)
    return jsonify(get_month_calendar(year, month, include_events=True,
                                      calendario_ids=calendario_ids,
                                      eventos_extra=pagos or None))


@app.route('/api/month/tinaja')
def api_month_tinaja():
    """API: Datos de un mes con solo reservas con extra Tinaja."""
    year = request.args.get('year', _now_local().year, type=int)
    month = request.args.get('month', _now_local().month, type=int)
    return jsonify(get_month_calendar_tinaja(year, month, include_events=True))


@app.route('/api/promedio-anual')
def api_promedio_anual():
    """API: Calcula el promedio de ingresos de meses cerrados (dic anterior + meses hasta hoy)."""
    hoy = _hoy_local()
    anio_hoy = hoy.year
    mes_hoy = hoy.month
    
    # Obtener todos los eventos
    all_events = db_service.obtener_eventos_formato_ical()
    
    # Meses a calcular: diciembre año anterior + meses cerrados del año actual
    meses_cerrados = [{'mes': 12, 'anio': anio_hoy - 1}]
    for m in range(1, mes_hoy):
        meses_cerrados.append({'mes': m, 'anio': anio_hoy})
    
    resultados = []
    
    for mc in meses_cerrados:
        mes = mc['mes']
        anio = mc['anio']
        arriendo, tinaja, _, _ = _calcular_ingresos_mes_reservas(all_events, anio, mes)
        ingresos = arriendo + tinaja
        resultados.append({'mes': mes, 'anio': anio, 'ingresos': ingresos})
    
    total_ingresos = sum(r['ingresos'] for r in resultados)
    promedio = total_ingresos / len(resultados) if resultados else 0
    
    return jsonify({
        'meses_cerrados': resultados,
        'total_ingresos': total_ingresos,
        'promedio': round(promedio),
        'cantidad_meses': len(resultados)
    })


# Todos los gastos históricos del sistema pertenecen a Paraíso (migración
# scripts/migrate_gastos_calendario_id.py). Los docs legacy sin calendario_id
# se cuentan en Paraíso hasta que la migración corra.
PARAISO_CALENDARIO_ID = "paraiso_los_quinquelles_1"


def _gastos_anuales_por_calendario(year: int, calendario_ids: list) -> dict:
    """Gastos reales anuales por calendario_id (sin prorrateo).

    Paraíso incluye docs legacy sin calendario_id. '__legacy__' retorna 0
    para no duplicar con Paraíso.
    """
    totales: dict = {}
    for cid in (calendario_ids or []):
        if cid == '__legacy__':
            totales[cid] = 0
            continue
        try:
            filtro = [cid, '__legacy__'] if cid == PARAISO_CALENDARIO_ID else [cid]
            agg = db_service.obtener_gastos_agregados_anio(year, calendario_ids=filtro)
        except Exception:
            agg = {}
        total = 0
        for mes in range(1, 13):
            g = (agg or {}).get(mes, {})
            total += sum((g.get(k, 0) or 0) for k in ('agua', 'internet', 'gasolina', 'aseo', 'otros', 'electricidad'))
        totales[cid] = total
    return totales


def _gastos_anuales_por_alojamiento(year: int, alojamiento_ids: list) -> dict:
    """Gastos reales anuales agrupados por alojamiento_id.

    Suma los gastos reales de todos los calendarios del alojamiento (una sola
    vez). Paraíso incluye docs legacy sin calendario_id. Para claves que no
    corresponden a un alojamiento configurado (tests/legacy), se usan tal cual
    como calendario_id.
    """
    mapa = _mapa_alojamiento_calendarios()
    totales: dict = {}
    for aid in (alojamiento_ids or []):
        if aid == '__legacy__':
            totales[aid] = 0
            continue
        cids = mapa.get(aid) or [aid]
        total = 0
        for cid in cids:
            if cid == PARAISO_CALENDARIO_ID:
                filtro = [cid, '__legacy__']
            else:
                filtro = [cid]
            try:
                agg = db_service.obtener_gastos_agregados_anio(year, calendario_ids=filtro)
            except Exception:
                agg = {}
            for mes in range(1, 13):
                g = (agg or {}).get(mes, {})
                total += sum((g.get(k, 0) or 0) for k in ('agua', 'internet', 'gasolina', 'aseo', 'otros', 'electricidad'))
        totales[aid] = total
    return totales


def _gastos_anuales_por_alojamiento_desde_detalle(
    mapa: dict, alojamiento_ids: list, por_calendario: dict
) -> dict:
    """Gastos anuales por alojamiento a partir del detalle ya agregado.

    Misma regla que `_gastos_anuales_por_alojamiento` (suma los calendarios
    del alojamiento; Paraíso incluye docs legacy) pero sin consultar Mongo.
    """
    totales: dict = {}
    por_calendario = por_calendario or {}
    for aid in (alojamiento_ids or []):
        if aid == '__legacy__':
            totales[aid] = 0
            continue
        cids = mapa.get(aid) or [aid]
        total = 0
        for cid in cids:
            total += por_calendario.get(cid, 0) or 0
            if cid == PARAISO_CALENDARIO_ID:
                total += por_calendario.get('__legacy__', 0) or 0
        totales[aid] = total
    return totales


def _obtener_gastos_detalle_anios(anios: list) -> dict | None:
    """Intenta leer gastos en una sola pasada; None si el servicio no lo soporta.

    Devuelve None también con servicios mockeados que no implementan el
    método nuevo, para conservar el fallback a `obtener_gastos_agregados_anio`.
    """
    try:
        fn = getattr(db_service, 'obtener_gastos_detalle_anios', None)
        if callable(fn):
            detalle = fn(sorted(set(anios)))
            if isinstance(detalle, dict):
                return detalle
    except Exception:
        pass
    return None


def _gastos_ranking_anual(year: int, alojamiento_ids: list) -> tuple[dict, dict]:
    """(gastos por mes, gastos reales por alojamiento) para un año."""
    detalle = _obtener_gastos_detalle_anios([year])
    d_year = detalle.get(year) if isinstance(detalle, dict) else None
    if isinstance(d_year, dict) and isinstance(d_year.get('por_mes'), dict):
        mapa = _mapa_alojamiento_calendarios()
        gastos_reales = _gastos_anuales_por_alojamiento_desde_detalle(
            mapa, alojamiento_ids, d_year.get('por_calendario') or {}
        )
        return d_year.get('por_mes') or {}, gastos_reales
    # Fallback (tests/mocks o DB sin el método optimizado)
    gastos_por_mes = db_service.obtener_gastos_agregados_anio(year)
    gastos_reales = _gastos_anuales_por_alojamiento(year, alojamiento_ids)
    return gastos_por_mes, gastos_reales


def _ranking_anual(year: int, all_events: list, gastos_por_mes: dict, gastos_anuales_por_cal: dict | None = None) -> dict:
    """Top15 anual por ingresos brutos (arriendo+tinaja) agrupado por alojamiento.

    Un alojamiento suma todos sus canales (Airbnb + Booking).
    gastos_anuales_por_cal: {alojamiento_id: gastos_reales_anio}. Si se entrega,
    se usa gasto real por alojamiento; si no, prorrateo proporcional (legacy tests).
    """
    meses = []
    ing_por_cal: dict = {}
    cli: dict = {}
    for mes in range(1, 13):
        arriendo, tinaja, _, _ = _calcular_ingresos_mes_reservas(all_events, year, mes)
        ingresos = (arriendo or 0) + (tinaja or 0)
        g = (gastos_por_mes or {}).get(mes, {})
        gastos = sum((g.get(k, 0) or 0) for k in ('agua', 'internet', 'gasolina', 'aseo', 'otros', 'electricidad'))
        if ingresos > 0:
            meses.append({'mes': mes, 'nombre_mes': MESES_ES[mes], 'anio': year,
                          'ingresos': ingresos, 'gastos': gastos, 'neto': ingresos - gastos})
        por_cal = _calcular_ingresos_por_alojamiento(all_events, year, mes)
        for cid, v in por_cal.items():
            slot = ing_por_cal.setdefault(cid, {'ingresos': 0})
            slot['ingresos'] += (v.get('arriendo', 0) or 0) + (v.get('tinaja', 0) or 0)
    if gastos_anuales_por_cal is None:
        # fallback prorrateo (tests unitarios sin DB)
        for mes in range(1, 13):
            arriendo, tinaja, _, _ = _calcular_ingresos_mes_reservas(all_events, year, mes)
            ingresos = (arriendo or 0) + (tinaja or 0)
            g = (gastos_por_mes or {}).get(mes, {})
            gastos = sum((g.get(k, 0) or 0) for k in ('agua', 'internet', 'gasolina', 'aseo', 'otros', 'electricidad'))
            por_cal = _calcular_ingresos_por_alojamiento(all_events, year, mes)
            for cid, v in por_cal.items():
                slot = ing_por_cal.setdefault(cid, {'ingresos': 0, 'gastos': 0})
                if ingresos > 0:
                    slot['gastos'] = slot.get('gastos', 0) + round(gastos * ((v.get('total', 0) or 0) / ingresos))
    # clientes: prorrateo por mes igual que calendario (excluye pagos arriendo sintéticos)
    for ev in (all_events or []):
        if ev.get('estado') != 'reservado':
            continue
        if ev.get('source') == 'arriendo' or ev.get('tipo') == 'pago_arriendo':
            continue
        nombre = (ev.get('nombre_huesped') or '').strip() or (ev.get('summary') or '').strip() or 'Huésped'
        try:
            ev_start = date.fromisoformat(ev.get('start', ''))
            ev_end = date.fromisoformat(ev.get('end', ''))
        except Exception:
            continue
        dias_totales = max(1, (ev_end - ev_start).days + 1)
        total_arriendo = 0
        total_extras = 0
        for mes in range(1, 13):
            inicio_mes = date(year, mes, 1)
            fin_mes = date(year + 1, 1, 1) if mes == 12 else date(year, mes + 1, 1)
            if ev_start >= fin_mes or ev_end < inicio_mes:
                continue
            ev_end_excl = ev_end + timedelta(days=1)
            dias_en_mes = max(0, (min(ev_end_excl, fin_mes) - max(ev_start, inicio_mes)).days)
            if dias_en_mes <= 0:
                continue
            prop = dias_en_mes / dias_totales
            total_arriendo += round((ev.get('precio', 0) or 0) * prop)
            total_extras += round((ev.get('extra_valor', 0) or 0) * prop)
        if total_arriendo + total_extras > 0:
            slot = cli.setdefault(nombre, {'arriendo': 0, 'extras': 0, 'reservas': []})
            slot['arriendo'] += total_arriendo
            slot['extras'] += total_extras
            # Si la reserva viene del año anterior, la ficha del ranking debe
            # empezar el 1 de enero: es la parte que se prorratea en este año.
            inicio_visible = max(ev_start, date(year, 1, 1))
            slot['reservas'].append({'inicio': inicio_visible.isoformat(), 'fin': ev.get('end', ''),
                                     'mes': MESES_ES[inicio_visible.month],
                                     'calendario_id': ev.get('calendario_id') or '__legacy__'})
    nombres_cal = {c['calendario_id']: c.get('nombre') or c['calendario_id'] for c in obtener_todos_calendarios()}
    alojamientos = obtener_todos_alojamientos()
    nombres_aloj = {a['alojamiento_id']: a.get('nombre') or a['alojamiento_id'] for a in alojamientos}
    principal_aloj = {a['alojamiento_id']: (a.get('calendario_principal') or a['alojamiento_id'])
                      for a in alojamientos}
    calendarios = []
    for cid, v in ing_por_cal.items():
        if v['ingresos'] <= 0:
            continue
        if gastos_anuales_por_cal is not None and cid in gastos_anuales_por_cal:
            g_real = gastos_anuales_por_cal[cid] or 0
        else:
            g_real = v.get('gastos', 0) or 0
        calendario_principal = principal_aloj.get(cid) or (cid if cid != '__legacy__' else '')
        nombre = nombres_aloj.get(cid) or nombres_cal.get(calendario_principal) or cid
        calendarios.append({
            'calendario_id': calendario_principal or cid,
            'alojamiento_id': None if cid == '__legacy__' else cid,
            'nombre': nombre,
            'ingresos': v['ingresos'], 'gastos': g_real,
            'neto': v['ingresos'] - g_real,
        })
    for _res in cli.values():
        _res['reservas'].sort(key=lambda r: (r['inicio'], r['fin']))
    clientes = [{'cliente': k, 'arriendo': v['arriendo'], 'extras': v['extras'], 'ingresos': v['arriendo'] + v['extras'],
                 'reservas': v['reservas']}
                for k, v in cli.items()]
    total_bruto = sum((c.get('ingresos', 0) or 0) for c in calendarios)
    total_gastos = sum((c.get('gastos', 0) or 0) for c in calendarios)
    meses_top = sorted(meses, key=lambda x: x['neto'], reverse=True)[:15]
    cal_top = sorted(calendarios, key=lambda x: x['neto'], reverse=True)[:15]
    cli_top = sorted(clientes, key=lambda x: x['ingresos'], reverse=True)[:15]
    return {
        'meses_top': meses_top,
        'calendarios_top': cal_top,
        'clientes_top': cli_top,
        'totales_alojamientos': {
            'bruto': total_bruto,
            'gastos': total_gastos,
            'neto': total_bruto - total_gastos,
        },
    }


def _eventos_para_ranking() -> list:
    """Eventos de reservas con proyección ligera (solo campos del ranking)."""
    try:
        return list(db_service.obtener_eventos_formato_ical(ligero=True) or [])
    except TypeError:
        # Compatibilidad con mocks/fakes que no aceptan el parámetro nuevo
        return list(db_service.obtener_eventos_formato_ical() or [])
    except Exception:
        return []


def _pagos_arriendo_anio(year: int) -> list:
    """Pagos de arriendo con alias de un año completo.

    Usa `obtener_pagos_arriendo_anio` (1 lectura BCI + 1 mapa de alias). Si el
    servicio no lo implementa (mocks de tests antiguos), cae a 12 llamadas
    mensuales para mantener compatibilidad.
    """
    try:
        fn_anio = getattr(db_service, 'obtener_pagos_arriendo_anio', None)
        if callable(fn_anio):
            res = fn_anio(year)
            if isinstance(res, list):
                return res
    except Exception:
        pass
    try:
        fn = getattr(db_service, 'obtener_pagos_arriendo_mes', None)
        if not callable(fn):
            return []
        pagos = []
        for _m in range(1, 13):
            _r = fn(year, _m)
            if isinstance(_r, list) and _r:
                pagos.extend(_r)
        return pagos
    except Exception:
        return []


def _pagos_arriendo_global(anios: list) -> list:
    """Pagos de arriendo para el ranking global en una sola lectura si se puede."""
    try:
        fn_todos = getattr(db_service, 'obtener_pagos_arriendo_todos', None)
        if callable(fn_todos):
            res = fn_todos()
            if isinstance(res, list):
                return res
    except Exception:
        pass
    pagos = []
    for y in sorted(anios or []):
        pagos.extend(_pagos_arriendo_anio(y))
    return pagos


@app.route('/api/ranking')
@login_required
def api_ranking():
    """API: ranking anual top15 por ingresos brutos."""
    year = request.args.get('year', _hoy_local().year, type=int)
    if year is None:
        year = _hoy_local().year
    if not 1 <= year <= 9999:
        return jsonify({'error': 'Año inválido'}), 400
    all_events = _eventos_para_ranking()
    pagos_anio = _pagos_arriendo_anio(year)
    if pagos_anio:
        all_events.extend(pagos_anio)
    claves_del_anio = {
        ev.get('alojamiento_id') or ev.get('calendario_id') or '__legacy__'
        for ev in all_events
    }
    gastos_por_mes, gastos_reales = _gastos_ranking_anual(year, sorted(claves_del_anio))
    data = _ranking_anual(year, all_events, gastos_por_mes, gastos_reales)
    return jsonify({'year': year, **data})


@app.route('/api/ranking-global')
@login_required
def api_ranking_global():
    """API: ranking global todos los años top15 meses + establecimientos."""
    all_events = _eventos_para_ranking()
    hoy = _hoy_local().year
    anios = set()
    for ev in all_events:
        try:
            s = (ev.get('start') or '')[:4]
            if s.isdigit():
                anios.add(int(s))
        except Exception:
            pass
    anios.add(hoy)
    # Pagos de arriendo en una sola pasada (o fallback por año)
    pagos_todos = _pagos_arriendo_global(sorted(anios))
    for p in pagos_todos:
        try:
            anio_pago = int((p.get('start') or '')[:4])
        except Exception:
            continue
        if anio_pago in anios:
            all_events.append(p)
    # Re-derivar años por si los pagos aportaron uno nuevo
    anios = set()
    for ev in all_events:
        try:
            s = (ev.get('start') or '')[:4]
            if s.isdigit() and 1 <= int(s) <= 9999:
                anios.add(int(s))
        except Exception:
            pass
    if not anios:
        anios = {hoy}

    anios_ordenados = sorted(anios)
    detalle_gastos = _obtener_gastos_detalle_anios(anios_ordenados)
    mapa_gastos = None
    if isinstance(detalle_gastos, dict):
        mapa_gastos = _mapa_alojamiento_calendarios()
    meses_all = []
    est: dict = {}
    for y in anios_ordenados:
        cals_y = {
            ev.get('alojamiento_id') or ev.get('calendario_id') or '__legacy__'
            for ev in all_events
            if (ev.get('start') or '')[:4] == str(y)
        }
        d_y = detalle_gastos.get(y) if isinstance(detalle_gastos, dict) else None
        if isinstance(d_y, dict) and isinstance(d_y.get('por_mes'), dict):
            gastos = d_y.get('por_mes') or {}
            reales_y = _gastos_anuales_por_alojamiento_desde_detalle(
                mapa_gastos or {}, sorted(cals_y), d_y.get('por_calendario') or {}
            )
        else:
            try:
                gastos = db_service.obtener_gastos_agregados_anio(y)
            except Exception:
                gastos = {}
            reales_y = _gastos_anuales_por_alojamiento(y, sorted(cals_y))
        d = _ranking_anual(y, all_events, gastos or {}, reales_y)
        meses_all.extend(d.get('meses_top', []))
        for c in d.get('calendarios_top', []):
            clave = c.get('alojamiento_id') or c.get('calendario_id') or '__legacy__'
            slot = est.setdefault(clave, {
                'nombre': c.get('nombre') or clave,
                'calendario_id': c.get('calendario_id') or '',
                'alojamiento_id': c.get('alojamiento_id'),
                'ingresos': 0, 'gastos': 0,
            })
            slot['ingresos'] += c.get('ingresos', 0) or 0
            slot['gastos'] += c.get('gastos', 0) or 0
    meses_top = sorted(meses_all, key=lambda x: x.get('neto', 0), reverse=True)[:15]
    establecimientos = [{
        'calendario_id': v.get('calendario_id') or k,
        'alojamiento_id': v.get('alojamiento_id'),
        'nombre': v['nombre'], 'ingresos': v['ingresos'],
        'gastos': v['gastos'], 'neto': v['ingresos'] - v['gastos'],
    } for k, v in est.items()]
    total_bruto = sum((e.get('ingresos', 0) or 0) for e in establecimientos)
    total_gastos = sum((e.get('gastos', 0) or 0) for e in establecimientos)
    establecimientos_top = sorted(establecimientos, key=lambda x: x['neto'], reverse=True)[:15]
    return jsonify({
        'meses_top': meses_top,
        'establecimientos_top': establecimientos_top,
        'totales_alojamientos': {
            'bruto': total_bruto,
            'gastos': total_gastos,
            'neto': total_bruto - total_gastos,
        },
    })


@app.route('/api/estadisticas-total-mes')
@login_required
def api_estadisticas_total_mes():
    """API: Estadísticas de balance por mes para colores y ranking MVP (mean, std, 1° y 2° lugar)."""
    import math
    year = request.args.get('year', _hoy_local().year, type=int)

    all_events = db_service.obtener_eventos_formato_ical()
    # Misma fuente de ingresos que la tarjeta Total del Mes y el ranking anual:
    # los pagos de arriendo también suman al neto del mes.
    pagos_anio = _pagos_arriendo_anio(year)
    if pagos_anio:
        all_events = list(all_events) + pagos_anio
    gastos_por_mes = db_service.obtener_gastos_agregados_anio(year, calendario_ids=_parse_calendario_ids())

    balances = []
    gastos_list = []
    ingresos_list = []
    for mes in range(1, 13):
        arriendo, tinaja, _, _ = _calcular_ingresos_mes_reservas(all_events, year, mes)
        g = gastos_por_mes.get(mes, {})
        total_gastos = (
            g.get('agua', 0) + g.get('internet', 0) + g.get('gasolina', 0)
            + g.get('aseo', 0) + g.get('otros', 0) + g.get('electricidad', 0)
        )
        balance = (arriendo + tinaja) - total_gastos
        balances.append({'mes': mes, 'anio': year, 'balance': balance})
        gastos_list.append({'mes': mes, 'anio': year, 'total_gastos': total_gastos})
        ingresos_list.append({'mes': mes, 'anio': year, 'total_ingresos': arriendo + tinaja})

    valores = [b['balance'] for b in balances]
    n = len(valores)
    media = sum(valores) / n if n else 0
    varianza = sum((v - media) ** 2 for v in valores) / n if n else 0
    std = math.sqrt(varianza) if varianza > 0 else 0

    # Ranking por balance descendente (mayor ingreso neto = 1°)
    ordenado = sorted(balances, key=lambda x: x['balance'], reverse=True)
    ranking = [{'mes': b['mes'], 'anio': b['anio'], 'posicion': i + 1} for i, b in enumerate(ordenado)]

    hoy = _hoy_local()

    def mes_finalizado(m, a):
        return a < hoy.year or (a == hoy.year and m < hoy.month)

    # Ranking por gastos ascendente (menor gasto = mayor eficiencia = 1°), solo meses finalizados
    gastos_finalizados = [g for g in gastos_list if mes_finalizado(g['mes'], g['anio'])]
    ordenado_gastos = sorted(gastos_finalizados, key=lambda x: x['total_gastos'])
    ranking_gastos = [{'mes': b['mes'], 'anio': b['anio'], 'posicion': i + 1} for i, b in enumerate(ordenado_gastos)]

    # Ranking por ingresos descendente (mayor ingreso = 1°), solo meses finalizados
    ingresos_finalizados = [i for i in ingresos_list if mes_finalizado(i['mes'], i['anio'])]
    ordenado_ingresos = sorted(ingresos_finalizados, key=lambda x: x['total_ingresos'], reverse=True)
    ranking_ingresos = [{'mes': b['mes'], 'anio': b['anio'], 'posicion': i + 1} for i, b in enumerate(ordenado_ingresos)]

    return jsonify({
        'year': year,
        'balances': {b['mes']: b['balance'] for b in balances},
        'mean': round(media),
        'std': round(std),
        'ranking': ranking,
        'ranking_gastos': ranking_gastos,
        'ranking_ingresos': ranking_ingresos,
    })


@app.route('/api/events')
def api_events():
    """API: Eventos del calendario."""
    events = airbnb_service.fetch_events()
    return jsonify(events)


@app.route('/api/stats')
def api_stats():
    """API: Estadísticas."""
    events = airbnb_service.fetch_events()
    stats = airbnb_service.get_stats(events)
    return jsonify(stats)


@app.route('/api/status')
def api_status():
    """API: Estado de conexiones."""
    return jsonify({
        "calendar": airbnb_service.get_status(),
        "mongodb": db_service.get_status()
    })


@app.route('/api/calendarios')
def api_calendarios():
    """API: Lista de calendarios (.env + creados por admin) + flag legacy.

    El frontend usa esto para pintar la barra de filtros del header.
    Refresca el estado de conexión antes de responder (para que `connected` esté actualizado).
    """
    todos = obtener_todos_calendarios()
    # Refrescar estado leyendo de los calendarios configurados
    per_cal_status = airbnb_service.get_status().get('per_calendar', {})
    alojamientos = obtener_todos_alojamientos()
    aloj_nombres = {a.get('alojamiento_id'): (a.get('nombre') or a.get('alojamiento_id'))
                    for a in alojamientos}
    # Todos los calendarios asumen el color de su alojamiento.
    colores_aloj = _color_por_alojamiento(todos, alojamientos)
    configured = [
        {
            "calendario_id": c['calendario_id'],
            "nombre": c['nombre'],
            "source": c['source'],
            "url": c.get('url') or '',
            # Por defecto unknown si nunca se hizo fetch; si hubo, refleja el último estado.
            "connected": per_cal_status.get(c['calendario_id'], {}).get('connected', None),
            "imagen": c.get('imagen') or c.get('thumbnail') or CALENDARIO_DEFAULT_IMAGEN,
            "thumbnail": c.get('thumbnail') or CALENDARIO_DEFAULT_IMAGEN,
            "logo": c.get('logo') or c.get('thumbnail') or CALENDARIO_DEFAULT_IMAGEN,
            "logo_url": _logo_url_calendario(c),
            "logo_propio": bool(c.get('logo') or c.get('thumbnail') or c.get('tiene_logo')),
            "color": colores_aloj.get(_alojamiento_id_calendario(c)) or _color_calendario(c, i),
            "dinamico": bool(c.get('dinamico')),
            "alojamiento_id": _alojamiento_id_calendario(c),
            "alojamiento_nombre": aloj_nombres.get(_alojamiento_id_calendario(c))
            or _nombre_desde_alojamiento_id(_alojamiento_id_calendario(c)),
            "booking_closed_es_reserva": bool(c.get('booking_closed_es_reserva')),
            "booking_hotel_id": str(c.get('booking_hotel_id') or '').strip(),
        }
        for i, c in enumerate(todos)
    ]
    # Detectar si hay docs legacy (sin calendario_id) en reservas airbnb
    has_legacy = False
    if db_service.connect():
        has_legacy = db_service.reservas.count_documents({
            "source": "airbnb",
            "$or": [{"calendario_id": None}, {"calendario_id": {"$exists": False}}]
        }) > 0
    return jsonify({
        "configured": configured,
        "alojamientos": alojamientos,
        "has_legacy": has_legacy,
    })


def _validar_logo_subido(archivo):
    """Valida el archivo de logo. Retorna (bytes, mime, nombre).

    Lanza ValueError con mensaje apto para el admin si no sirve.
    Retorna (b'', '', '') si no se adjuntó archivo.
    """
    if archivo is None or not getattr(archivo, 'filename', ''):
        return b'', '', ''
    try:
        archivo.stream.seek(0)
    except Exception:
        pass
    contenido = archivo.read() or b''
    nombre = archivo.filename or ''
    if not contenido:
        return b'', '', ''
    ext = os.path.splitext(nombre)[1].lower()
    if ext not in CALENDARIO_IMAGEN_EXTS:
        raise ValueError(f"Formato no soportado (usa {', '.join(sorted(CALENDARIO_IMAGEN_EXTS))})")
    if len(contenido) > CALENDARIO_IMAGEN_MAX_BYTES:
        raise ValueError("La imagen supera los 2 MB")
    mime = CALENDARIO_IMAGEN_MIMES.get(ext, 'application/octet-stream')
    return contenido, mime, os.path.basename(nombre)


def _logo_url_calendario(calendario: dict) -> str:
    """URL del logo servido desde MongoDB, o '' si no tiene logo propio."""
    if not calendario.get('tiene_logo'):
        return ''
    return f"/api/calendarios/{calendario['calendario_id']}/logo"


def _flag_form(valor) -> bool:
    """Normaliza checkboxes/JSON a bool."""
    if isinstance(valor, bool):
        return valor
    return str(valor or '').strip().lower() in ('1', 'true', 'yes', 'si', 'sí', 'on')


def _leer_campos_calendario():
    """Lee y valida nombre/source/url/color (+archivo opcional) del request.

    Retorna (campos, archivo, error). Si error no es None, es tupla (body, status).
    """
    if request.content_type and 'multipart/form-data' in request.content_type:
        form = request.form
        nombre = (form.get('nombre') or '').strip()
        source = (form.get('source') or 'airbnb').strip().lower()
        url = (form.get('url') or '').strip()
        color = (form.get('color') or '').strip()
        archivo = request.files.get('imagen')
        tiene_alojamiento = 'alojamiento_id' in form
        alojamiento_id = (form.get('alojamiento_id') or '').strip()
        alojamiento_nombre = (form.get('alojamiento_nombre') or '').strip()
        tiene_flag = 'booking_closed_es_reserva' in form
        flag_booking = _flag_form(form.get('booking_closed_es_reserva'))
        tiene_booking_hotel_id = 'booking_hotel_id' in form
        booking_hotel_id = (form.get('booking_hotel_id') or '').strip()
    else:
        data = request.get_json(silent=True) or {}
        nombre = (data.get('nombre') or '').strip()
        source = (data.get('source') or 'airbnb').strip().lower()
        url = (data.get('url') or '').strip()
        color = (data.get('color') or '').strip()
        archivo = None
        tiene_alojamiento = 'alojamiento_id' in data
        alojamiento_id = (data.get('alojamiento_id') or '').strip()
        alojamiento_nombre = (data.get('alojamiento_nombre') or '').strip()
        tiene_flag = 'booking_closed_es_reserva' in data
        flag_booking = _flag_form(data.get('booking_closed_es_reserva'))
        tiene_booking_hotel_id = 'booking_hotel_id' in data
        booking_hotel_id = str(data.get('booking_hotel_id') or '').strip()

    if not nombre:
        return None, None, ({"success": False, "error": "Nombre requerido"}, 400)
    if source not in CALENDARIO_SOURCES:
        return None, None, ({"success": False, "error": "Plataforma inválida"}, 400)
    if url and not url.lower().startswith('http'):
        return None, None, ({"success": False, "error": "URL iCal inválida"}, 400)
    if booking_hotel_id and not booking_hotel_id.isdigit():
        return None, None, ({"success": False, "error": "Hotel ID de Booking inválido (solo números)"}, 400)
    if color:
        import re as _re
        if not _re.fullmatch(r'#[0-9a-fA-F]{6}', color):
            return None, None, ({"success": False, "error": "Color inválido (usa formato #rrggbb)"}, 400)
    campos = {"nombre": nombre, "source": source, "url": url, "color": color}
    if tiene_alojamiento:
        campos["alojamiento_id"] = _slugify(alojamiento_id) if alojamiento_id else ''
        if alojamiento_nombre:
            campos["alojamiento_nombre"] = alojamiento_nombre[:80]
    if tiene_flag:
        campos["booking_closed_es_reserva"] = flag_booking
    if tiene_booking_hotel_id:
        campos["booking_hotel_id"] = booking_hotel_id
    return campos, archivo, None


def _sincronizar_calendario_dinamico(calendario_id: str) -> dict:
    """Sincroniza solo un calendario recién creado/editado.

    No propaga errores al alta: el calendario ya quedó guardado y se puede
    reintentar en la próxima carga. Retorna un resumen para el frontend.
    """
    try:
        obtener_todos_calendarios()
        cfg = next(
            (c for c in airbnb_service.calendars
             if c.get('calendario_id') == calendario_id),
            None,
        )
        if cfg is None:
            return {"success": False, "error": "Calendario no encontrado"}
        if not (cfg.get('url') or '').strip():
            return {"success": True, "omitido": True, "eventos": 0,
                    "guardados": 0}
        eventos = airbnb_service.fetch_calendar(calendario_id)
        if eventos is None:
            return {"success": False,
                    "error": "No se pudo descargar el iCal del calendario"}
        resultado = db_service.forzar_sync(eventos, get_audit_info())
        if resultado.get('error'):
            return {"success": False, "eventos": len(eventos),
                    "error": resultado['error']}
        return {"success": True, "eventos": len(eventos),
                "guardados": resultado.get('guardados', 0)}
    except Exception as e:
        return {"success": False, "error": str(e)}


@app.route('/api/calendarios', methods=['POST'])
@login_required
def api_calendarios_crear():
    """API: Crea un calendario (solo admin). Acepta multipart con logo o JSON.

    Campos: nombre* (requerido), source (airbnb/booking/otro), url iCal
    (opcional), color hex (opcional), imagen (opcional; si no se sube,
    se usa la imagen por defecto).
    """
    campos, archivo, error = _leer_campos_calendario()
    if error:
        body, status = error
        return jsonify(body), status

    contenido_logo, mime_logo, nombre_logo = b'', '', ''
    if archivo is not None:
        try:
            contenido_logo, mime_logo, nombre_logo = _validar_logo_subido(archivo)
        except ValueError as e:
            return jsonify({"success": False, "error": str(e)}), 400

    resultado = db_service.guardar_calendario({
        **campos,
        "logo_bytes": contenido_logo, "logo_mime": mime_logo,
        "logo_nombre": nombre_logo,
    })
    if not resultado.get('success'):
        return jsonify(resultado), 400
    slug = resultado['calendario_id']

    _invalidar_cache_metadatos()
    obtener_todos_calendarios()  # refresca memoria (fetch/validación/filtros)
    respuesta = {"success": True, **resultado}
    respuesta["sync"] = _sincronizar_calendario_dinamico(slug)
    if resultado.get('tiene_logo'):
        respuesta["logo_url"] = f"/api/calendarios/{slug}/logo"
    return jsonify(respuesta)


@app.route('/api/calendarios/<calendario_id>', methods=['PUT'])
@login_required
def api_calendarios_editar(calendario_id):
    """API: Edita un calendario creado por admin (solo admin).

    Acepta los mismos campos que POST. Sin imagen nueva se conserva el logo
    guardado. Los calendarios de .env no se pueden editar aquí.
    """
    slug = (calendario_id or '').strip()
    env_ids = {c['calendario_id'] for c in airbnb_service.calendars
               if not c.get('dinamico')}
    if slug in env_ids:
        return jsonify({"success": False,
                        "error": "Ese calendario viene de configuración (.env) y no se puede editar aquí"}), 400
    try:
        existentes = db_service.listar_calendarios() or []
    except Exception:
        existentes = []
    if not any((c.get('calendario_id') or '') == slug for c in existentes):
        return jsonify({"success": False, "error": "Calendario no encontrado"}), 404

    campos, archivo, error = _leer_campos_calendario()
    if error:
        body, status = error
        return jsonify(body), status

    contenido_logo, mime_logo, nombre_logo = b'', '', ''
    if archivo is not None:
        try:
            contenido_logo, mime_logo, nombre_logo = _validar_logo_subido(archivo)
        except ValueError as e:
            return jsonify({"success": False, "error": str(e)}), 400

    resultado = db_service.guardar_calendario({
        **campos,
        "logo_bytes": contenido_logo, "logo_mime": mime_logo,
        "logo_nombre": nombre_logo,
    }, calendario_id=slug)
    if not resultado.get('success'):
        return jsonify(resultado), 400

    _invalidar_cache_metadatos()
    obtener_todos_calendarios()
    respuesta = {"success": True, **resultado}
    respuesta["sync"] = _sincronizar_calendario_dinamico(slug)
    if resultado.get('tiene_logo'):
        respuesta["logo_url"] = f"/api/calendarios/{slug}/logo"
    return jsonify(respuesta)


@app.route('/api/calendarios/<calendario_id>/logo')
def api_calendario_logo(calendario_id):
    """Sirve el logo guardado en MongoDB (público: se muestra en chips y lista)."""
    from flask import Response
    slug = (calendario_id or '').strip()
    try:
        fn = getattr(db_service, 'obtener_logo_calendario', None)
        hallado = fn(slug) if callable(fn) else None
    except Exception:
        hallado = None
    if not hallado:
        return jsonify({"error": "Logo no encontrado"}), 404
    contenido, mime = hallado
    return Response(bytes(contenido), mimetype=mime or 'application/octet-stream',
                    headers={"Cache-Control": "public, max-age=86400"})


@app.route('/api/calendarios/<calendario_id>', methods=['DELETE'])
@login_required
def api_calendarios_eliminar(calendario_id):
    """API: Elimina un calendario creado por admin (los de .env no se tocan)."""
    slug = (calendario_id or '').strip()
    env_ids = {c['calendario_id'] for c in airbnb_service.calendars
               if not c.get('dinamico')}
    if slug in env_ids:
        return jsonify({"success": False,
                        "error": "Ese calendario viene de configuración (.env) y no se puede eliminar aquí"}), 400
    ok = db_service.eliminar_calendario(slug)
    if not ok:
        return jsonify({"success": False, "error": "Calendario no encontrado"}), 404
    _invalidar_cache_metadatos()
    obtener_todos_calendarios()
    return jsonify({"success": True, "calendario_id": slug})


@app.route('/api/alojamientos', methods=['GET'])
def api_alojamientos():
    """API: Alojamientos con sus calendarios/canales agrupados."""
    return jsonify({"alojamientos": obtener_todos_alojamientos()})


def _leer_campos_alojamiento():
    data = request.get_json(silent=True)
    if data is None and request.form:
        data = request.form.to_dict()
    data = data or {}
    nombre = (data.get('nombre') or '').strip()
    color = (data.get('color') or '').strip()
    if not nombre:
        return None, ({"success": False, "error": "Nombre requerido"}, 400)
    if color:
        color = _color_valido(color)
        if not color:
            return None, ({"success": False,
                           "error": "Color inválido (usa formato #rrggbb)"}, 400)
    return {"nombre": nombre, "color": color}, None


@app.route('/api/alojamientos', methods=['POST'])
@login_required
def api_alojamientos_crear():
    """API: Crea un alojamiento (agrupa calendarios)."""
    campos, error = _leer_campos_alojamiento()
    if error:
        body, status = error
        return jsonify(body), status
    resultado = db_service.guardar_alojamiento(campos)
    if not resultado.get('success'):
        return jsonify(resultado), 400
    _invalidar_cache_metadatos()
    return jsonify({"success": True, **resultado,
                    "alojamiento": {
                        "alojamiento_id": resultado.get('alojamiento_id'),
                        "nombre": resultado.get('nombre'),
                        "color": resultado.get('color', ''),
                        "calendarios": [],
                    }})


@app.route('/api/alojamientos/<alojamiento_id>', methods=['PUT'])
@login_required
def api_alojamientos_editar(alojamiento_id):
    """API: Edita nombre/color de un alojamiento."""
    aid = (alojamiento_id or '').strip()
    if not aid:
        return jsonify({"success": False, "error": "Alojamiento inválido"}), 400
    campos, error = _leer_campos_alojamiento()
    if error:
        body, status = error
        return jsonify(body), status
    resultado = db_service.guardar_alojamiento(campos, alojamiento_id=aid)
    if not resultado.get('success'):
        return jsonify(resultado), 400
    _invalidar_cache_metadatos()
    return jsonify({"success": True, **resultado})


@app.route('/api/alojamientos/<alojamiento_id>', methods=['DELETE'])
@login_required
def api_alojamientos_eliminar(alojamiento_id):
    """API: Elimina un alojamiento sin calendarios (con calendarios se rechaza)."""
    aid = (alojamiento_id or '').strip()
    if not aid:
        return jsonify({"success": False, "error": "Alojamiento inválido"}), 400
    try:
        n = db_service.contar_calendarios_alojamiento(aid)
    except Exception:
        n = 0
    # También cuentan los calendarios configurados en .env (no están en la
    # colección `calendarios`), por ejemplo un alojamiento Airbnb + Booking.
    mapa = _mapa_alojamiento_calendarios()
    if aid in mapa:
        n += len(mapa.get(aid) or [])
    if n:
        return jsonify({"success": False,
                        "error": "El alojamiento tiene calendarios asociados"}), 400
    ok = db_service.eliminar_alojamiento(aid)
    if not ok:
        return jsonify({"success": False, "error": "Alojamiento no encontrado"}), 404
    _invalidar_cache_metadatos()
    return jsonify({"success": True, "alojamiento_id": aid})


@app.route('/api/dias')
def api_dias():
    """API: Días desde MongoDB."""
    anio = request.args.get('anio', type=int)
    mes = request.args.get('mes', type=int)
    dias = db_service.obtener_dias(anio, mes)
    return jsonify({"total": len(dias), "dias": dias})


@app.route('/api/eventos-db')
def api_eventos_db():
    """API: Eventos desde MongoDB."""
    eventos = db_service.obtener_eventos()
    if isinstance(eventos, list):
        eventos = _enriquecer_booking_urls(eventos)
    return jsonify({"total": len(eventos), "eventos": eventos})


@app.route('/api/sync', methods=['POST'])
def api_sync():
    """API: Forzar sincronización (bloqueante)."""
    events = airbnb_service.fetch_events()
    if events is None:
        return jsonify({"mensaje": "iCal no disponible, sync abortado", "eventos_airbnb": 0})
    result = db_service.forzar_sync(events, get_audit_info())
    return jsonify({
        "mensaje": "Sincronización completada",
        "eventos_airbnb": len(events),
        **result
    })


@app.route('/api/calendario')
def api_calendario():
    """API: Días del calendario por mes."""
    anio = request.args.get('anio', _now_local().year, type=int)
    mes = request.args.get('mes', _now_local().month, type=int)
    dias = db_service.obtener_dias(anio, mes)
    return jsonify({
        "anio": anio,
        "mes": mes,
        "total": len(dias),
        "dias": dias
    })


@app.route('/api/reserva/<reserva_id>/eliminar', methods=['POST'])
@login_required
def api_eliminar_reserva(reserva_id):
    """API: Eliminar reserva (lógico)."""
    resultado = db_service.eliminar_reserva(reserva_id, get_audit_info())
    return jsonify({"success": resultado})


@app.route('/api/reserva/<reserva_id>/restaurar', methods=['POST'])
@login_required
def api_restaurar_reserva(reserva_id):
    """API: Restaurar reserva eliminada."""
    resultado = db_service.restaurar_reserva(reserva_id, get_audit_info())
    return jsonify({"success": resultado})


@app.route('/api/reserva/<reserva_id>/finalizar', methods=['POST'])
@login_required
def api_finalizar_estadia(reserva_id):
    """API: Finalizar estadía (cliente se retiró)."""
    resultado = db_service.finalizar_estadia(reserva_id, get_audit_info())
    return jsonify(resultado)


@app.route('/api/reserva/<reserva_id>/cancelar', methods=['POST'])
@login_required
def api_cancelar_reserva(reserva_id):
    """API: Cancela reserva y genera gasto de devolución."""
    resultado = db_service.cancelar_reserva(reserva_id, get_audit_info())
    return jsonify(resultado)


def _reserva_to_json(reserva) -> dict:
    """Convierte reserva de BD al formato JSON para API/frontend."""
    return {
        "found": True,
        "id": str(reserva.get('_id', '')),
        "event_start": reserva.get('event_start', ''),
        "event_end": reserva.get('event_end', ''),
        "estado": reserva.get('estado', 'bloqueado'),
        "summary": reserva.get('summary', ''),
        "codigo_reserva": reserva.get('codigo_reserva', ''),
        "reservation_url": reserva.get('reservation_url', ''),
        "readonly": reserva.get('readonly', False),
        "source": reserva.get('source', ''),
        "hora_checkin": reserva.get('hora_checkin', ''),
        "hora_checkout": reserva.get('hora_checkout', ''),
        "nombre_huesped": reserva.get('nombre_huesped', ''),
        "adultos": reserva.get('adultos', 0),
        "ninos": reserva.get('ninos', 0),
        "mascotas": reserva.get('mascotas', 0),
        "notas": reserva.get('notas', ''),
        "precio": reserva.get('precio', 0),
        "precio_bruto": reserva.get('precio_bruto'),
        "comision_porcentaje": reserva.get('comision_porcentaje'),
        "extra_concepto": reserva.get('extra_concepto', ''),
        "extra_valor": reserva.get('extra_valor', 0),
        "extra_pago_confirmado": reserva.get('extra_pago_confirmado', False),
        "comuna": reserva.get('comuna', ''),
        "pais": reserva.get('pais', ''),
        "calendario_id": reserva.get('calendario_id', ''),
        "alojamiento_id": (reserva.get('alojamiento_id')
                           or reserva.get('calendario_id') or ''),
        "ical_uid": reserva.get('ical_uid', ''),
    }


@app.route('/api/reserva/<reserva_id>')
@login_required
def api_reserva_por_id(reserva_id):
    """API: Obtener reserva por ID."""
    reserva = db_service.obtener_reserva_por_id(reserva_id)
    if reserva:
        return jsonify(_reserva_to_json(reserva))
    return jsonify({"found": False, "error": "Reserva no encontrada"}), 404


@app.route('/api/reserva/por-fecha/<fecha>')
@login_required
def api_reserva_por_fecha(fecha):
    """API: Obtener reserva por fecha (singular, compat con frontend existente)."""
    reserva = db_service.buscar_reserva_por_fecha(fecha)
    if reserva:
        return jsonify(_reserva_to_json(reserva))
    return jsonify({"found": False, "fecha": fecha})


@app.route('/api/reservas/por-fecha/<fecha>')
@login_required
def api_reservas_por_fecha(fecha):
    """API: Obtener TODAS las reservas que tocan la fecha (multi-calendario).

    Retorna {"count": N, "reservas": [...]}. Excluye cache_* y eliminadas.
    Usado por el frontend cuando caen múltiples eventos el mismo día.
    """
    reservas = db_service.buscar_reservas_por_fecha(fecha)
    return jsonify({
        "count": len(reservas),
        "reservas": [_reserva_to_json(r) for r in reservas]
    })


def _numero_opcional_reserva(value):
    """Convierte un monto/porcentaje opcional; vacío o inválido => None."""
    if value is None:
        return None
    if isinstance(value, str) and not value.strip():
        return None
    try:
        numero = float(value)
    except (TypeError, ValueError):
        return None
    if not (numero == numero) or numero < 0:
        return None
    return int(numero) if numero.is_integer() else numero


@app.route('/api/reserva/guardar', methods=['POST'])
@login_required
def api_guardar_reserva():
    """API: Guardar/actualizar reserva."""
    data = request.get_json()

    tipo_extra = (data.get('extra_concepto_tipo') or '').strip().lower()
    if tipo_extra == 'ninguno':
        extra_concepto = ''
        extra_valor = 0
        extra_pago_confirmado = False
    else:
        extra_concepto = data.get('extra_concepto', '')
        if tipo_extra == 'tinaja':
            extra_concepto = 'Tinaja'
        elif tipo_extra == 'estacionamiento':
            extra_concepto = 'Estacionamiento'
        elif tipo_extra == 'otro':
            extra_concepto = (data.get('extra_concepto') or '').strip()
            if not extra_concepto:
                return jsonify({"success": False, "error": "Escribe el concepto del extra"})
        extra_valor = data.get('extra_valor', 0)
        extra_pago_confirmado = data.get('extra_pago_confirmado', False)

    calendario_id = _validate_calendario_id(data.get('calendario_id'))
    alojamiento_id = _alojamiento_id_para_calendario(calendario_id)
    # Al completar manualmente una reserva importada de un canal, conservar
    # su source para que siga mostrando el logo del canal (Airbnb/Booking).
    source_manual = 'admin'
    reserva_id = data.get('id', '')
    existente = None
    if reserva_id:
        try:
            existente = db_service.obtener_reserva_por_id(reserva_id)
        except Exception:
            existente = None
        if isinstance(existente, dict):
            # Conservar el canal original al completar una reserva importada.
            source_previo = existente.get('source') or ''
            if isinstance(source_previo, str) and source_previo.strip() and source_previo.strip() != 'admin':
                source_manual = source_previo.strip()
            if not alojamiento_id:
                alojamiento_id = existente.get('alojamiento_id') or (
                    _alojamiento_id_para_calendario(existente.get('calendario_id')))

    datos = {
        'event_start': data.get('event_start'),
        'event_end': data.get('event_end'),
        'estado': data.get('estado', 'bloqueado'),
        'summary': data.get('summary', ''),
        'codigo_reserva': (data.get('codigo_reserva') or '').strip() or None,
        'reservation_url': (data.get('reservation_url') or '').strip() or None,
        'readonly': data.get('readonly', False),
        'source': source_manual,
        'hora_checkin': data.get('hora_checkin', ''),
        'hora_checkout': data.get('hora_checkout', ''),
        'nombre_huesped': data.get('nombre_huesped', ''),
        'adultos': data.get('adultos', 0),
        'ninos': data.get('ninos', 0),
        'mascotas': data.get('mascotas', 0),
        'notas': data.get('notas', ''),
        'precio': data.get('precio', 0),
        'extra_concepto': extra_concepto,
        'extra_valor': extra_valor,
        'extra_pago_confirmado': extra_pago_confirmado,
        'comuna': data.get('comuna', ''),
        'pais': data.get('pais', ''),
        # calendario_id: opcional. Si viene vacío, queda None (legacy).
        # Solo se acepta si está en airbnb_service.calendars (validación server-side).
        'calendario_id': calendario_id,
        'alojamiento_id': alojamiento_id,
    }
    # Atributos opcionales: solo se envían si tienen valor válido.
    if 'precio_bruto' in data:
        precio_bruto = _numero_opcional_reserva(data.get('precio_bruto'))
        if precio_bruto is not None:
            datos['precio_bruto'] = precio_bruto
    if 'comision_porcentaje' in data:
        comision_pct = _numero_opcional_reserva(data.get('comision_porcentaje'))
        if comision_pct is not None and comision_pct < 100:
            datos['comision_porcentaje'] = comision_pct
    
    if datos['event_start'] >= datos['event_end']:
        return jsonify({"success": False, "error": "Check-out debe ser posterior a check-in"})
    
    resultado = db_service.guardar_reserva_manual(reserva_id, datos, get_audit_info())
    return jsonify(resultado)


@app.route('/admin/reserva', methods=['GET', 'POST'])
@login_required
def admin_reserva():
    """Página para crear/editar reservas (solo admin)."""
    from bson import ObjectId
    
    error = None
    success = None
    reserva = None
    
    # Obtener fecha del parámetro o reserva existente
    fecha = request.args.get('fecha', '')
    reserva_id = request.args.get('id', '')
    
    # Si hay ID, cargar la reserva existente
    if reserva_id:
        reserva = db_service.obtener_reserva_por_id(reserva_id)
        if reserva:
            fecha = reserva.get('event_start', fecha)
    
    # Si hay fecha, buscar si existe reserva en ese día
    if fecha and not reserva:
        reserva = db_service.buscar_reserva_por_fecha(fecha)
    
    if request.method == 'POST':
        action = request.form.get('action', '')
        
        if action == 'delete':
            # Eliminar reserva
            rid = request.form.get('reserva_id', '')
            if rid:
                resultado = db_service.eliminar_reserva(rid, get_audit_info())
                if resultado:
                    return redirect(url_for('home'))
                error = 'Error al eliminar la reserva'
        else:
            # Crear/actualizar reserva
            rid = request.form.get('reserva_id', '')
            existente = db_service.obtener_reserva_por_id(rid) if rid else None

            def _get(field, default=''):
                val = request.form.get(field)
                if val is not None and str(val).strip() != '':
                    return val
                return existente.get(field, default) if existente else default

            tipo_extra = (request.form.get('extra_concepto_tipo') or '').strip().lower()
            if tipo_extra == 'ninguno':
                extra_concepto = ''
                extra_valor = 0
                extra_pago_confirmado = False
            else:
                if tipo_extra == 'otro':
                    extra_concepto = (request.form.get('extra_concepto_otro') or '').strip()
                elif tipo_extra in ('tinaja', 'estacionamiento'):
                    extra_concepto = tipo_extra.capitalize()
                else:
                    # Compatibilidad con formularios antiguos que envían el texto
                    # directamente en `extra_concepto`.
                    extra_concepto = _get('extra_concepto', '')
                extra_valor = int(_get('extra_valor', 0) or 0)
                extra_pago_confirmado = request.form.get('extra_pago_confirmado') == 'on'

            datos = {
                'event_start': request.form.get('event_start') or (existente.get('event_start') if existente else ''),
                'event_end': request.form.get('event_end') or (existente.get('event_end') if existente else ''),
                'estado': request.form.get('estado') or (existente.get('estado', 'bloqueado') if existente else 'bloqueado'),
                'summary': _get('summary', ''),
                'codigo_reserva': (request.form.get('codigo_reserva') or '').strip() or (existente.get('codigo_reserva') if existente else None),
                'reservation_url': request.form.get('reservation_url') or (existente.get('reservation_url') if existente else None),
                'readonly': request.form.get('readonly') == 'on',
                'source': existente.get('source', 'admin') if existente else 'admin',
                'hora_checkin': _get('hora_checkin', ''),
                'hora_checkout': _get('hora_checkout', ''),
                'nombre_huesped': _get('nombre_huesped', ''),
                'adultos': int(_get('adultos', 0) or 0),
                'ninos': int(_get('ninos', 0) or 0),
                'mascotas': int(_get('mascotas', 0) or 0),
                'notas': _get('notas', ''),
                'precio': int(_get('precio', 0) or 0),
                'extra_concepto': extra_concepto,
                'extra_valor': extra_valor,
                'extra_pago_confirmado': extra_pago_confirmado,
                'comuna': _get('comuna', ''),
                'pais': _get('pais', ''),
            }
            cal_id = _validate_calendario_id(
                request.form.get('calendario_id')
                or (existente.get('calendario_id') if existente else '')
            )
            datos['calendario_id'] = cal_id
            datos['alojamiento_id'] = (
                _alojamiento_id_para_calendario(cal_id)
                or (existente.get('alojamiento_id') if existente else None)
            )
            # reservation_url: si el form envía vacío, mantener existente al editar
            if existente and (not request.form.get('reservation_url') or request.form.get('reservation_url', '').strip() == ''):
                datos['reservation_url'] = existente.get('reservation_url')
            else:
                datos['reservation_url'] = request.form.get('reservation_url', '') or None

            # Validar fechas y concepto libre
            if tipo_extra == 'otro' and not extra_concepto:
                error = 'Escribe el concepto del extra'
            elif datos['event_start'] >= datos['event_end']:
                error = 'La fecha de check-out debe ser posterior al check-in'
            else:
                resultado = db_service.guardar_reserva_manual(rid, datos, get_audit_info())
                
                if resultado.get('success'):
                    return redirect(url_for('home'))
                else:
                    error = resultado.get('error', 'Error al guardar')
    
    now = _now_local()
    codigo_inicial = ''
    if not reserva:
        codigo_inicial = f"RES-{_now_local().strftime('%Y%m%d%H%M')}"
    extra = extra_meta_formulario(reserva)
    extra_otro = (
        (reserva.get('extra_concepto') or '').strip()
        if reserva and extra['tipo'] == 'otro' else ''
    )
    return render_template('reserva_edit.html',
                         reserva=reserva,
                         fecha=fecha,
                         codigo_inicial=codigo_inicial,
                         today=now.strftime('%Y-%m-%d'),
                         property_name=PROPERTY_NAME,
                         extra=extra,
                         extra_otro=extra_otro,
                         error=error,
                         success=success)


# ============================================================
# API GASTOS (todos en un endpoint)
# ============================================================

GASTOS_TIPO_A_COLECCION = {
    'agua': 'gastos_agua',
    'internet': 'gastos_internet',
    'gasolina': 'gastos_gasolina',
    'transporte': 'gastos_gasolina',  # v3.7.0: alias UI Transporte → misma colección
    'aseo': 'gastos_aseo',
    'otros': 'gastos_otros',
    'electricidad': 'gastos_electricidad',
}


def _calendario_id_gasto(data: dict) -> str:
    """Sanitiza calendario_id de un gasto: válido → id, resto → '' (legacy)."""
    return _validate_calendario_id((data or {}).get('calendario_id')) or ''


def _gasto_update_from_request(data: dict) -> dict:
    """Filtra body de PUT a keys editables + valida calendario_id."""
    allowed = ('razon', 'nombre', 'tipo', 'fecha_pago', 'valor',
               'descripcion', 'whatsapp', 'pagado', 'proveedor_id',
               'calendario_id', 'reserva_id')
    out = {k: data.get(k) for k in allowed if k in (data or {})}
    if 'calendario_id' in out:
        out['calendario_id'] = _validate_calendario_id(out.get('calendario_id')) or ''
    return out


def _api_gasto_id_generico(coleccion: str, gasto_id: str):
    """PUT: edita (incluye calendario_id). PATCH: toggle pagado. DELETE: elimina."""
    if request.method == 'PUT':
        data = request.get_json(silent=True) or {}
        return jsonify(db_service.actualizar_gasto(coleccion, gasto_id, _gasto_update_from_request(data)))
    if request.method == 'PATCH':
        return jsonify(db_service.toggle_pagado_gasto(coleccion, gasto_id))
    return jsonify(db_service.eliminar_gasto(coleccion, gasto_id))


@app.route('/api/gastos', methods=['GET'])
@login_required
def obtener_gastos_mes():
    """Obtiene todos los gastos del mes (agua, internet, gasolina, aseo, otros, electricidad) en un solo llamado."""
    year = request.args.get('year', _now_local().year, type=int)
    month = request.args.get('month', _now_local().month, type=int)
    return jsonify(db_service.obtener_gastos_mes(year, month, calendario_ids=_parse_calendario_ids()))

# ============================================================
# API GASTOS DE AGUA
# ============================================================

@app.route('/api/gastos/agua', methods=['GET'])
@login_required
def obtener_gastos_agua():
    """Obtiene gastos de agua del mes especificado."""
    year = request.args.get('year', _now_local().year, type=int)
    month = request.args.get('month', _now_local().month, type=int)
    
    gastos = db_service.obtener_gastos_agua(year, month, calendario_ids=_parse_calendario_ids())
    return jsonify({"gastos": gastos})

@app.route('/api/gastos/agua', methods=['POST'])
@login_required
def guardar_gasto_agua():
    """Guarda un nuevo gasto de agua."""
    data = request.get_json()
    
    gasto = {
        'razon': data.get('razon', ''),
        'nombre': data.get('nombre', ''),
        'tipo': data.get('tipo', 'consumo'),
        'fecha_pago': data.get('fecha_pago', ''),
        'valor': data.get('valor', 0),
        'descripcion': data.get('descripcion', ''),
        'whatsapp': data.get('whatsapp', ''),
        'pagado': data.get('pagado', True),
        'proveedor_id': data.get('proveedor_id', ''),
        'calendario_id': _calendario_id_gasto(data),
    }
    
    resultado = db_service.guardar_gasto_agua(gasto)
    return jsonify(resultado)

@app.route('/api/gastos/agua/<gasto_id>', methods=['PATCH', 'PUT', 'DELETE'])
@login_required
def api_gasto_agua_id(gasto_id):
    """PUT: edita (incluye calendario_id). PATCH: alterna pagado. DELETE: elimina el gasto."""
    return _api_gasto_id_generico('gastos_agua', gasto_id)

# ============================================================
# API GASTOS DE INTERNET
# ============================================================

@app.route('/api/gastos/internet', methods=['GET'])
@login_required
def obtener_gastos_internet():
    """Obtiene gastos de internet del mes especificado."""
    year = request.args.get('year', _now_local().year, type=int)
    month = request.args.get('month', _now_local().month, type=int)
    
    gastos = db_service.obtener_gastos_internet(year, month, calendario_ids=_parse_calendario_ids())
    return jsonify({"gastos": gastos})

@app.route('/api/gastos/internet', methods=['POST'])
@login_required
def guardar_gasto_internet():
    """Guarda un nuevo gasto de internet."""
    data = request.get_json()
    
    gasto = {
        'razon': data.get('razon', ''),
        'nombre': data.get('nombre', ''),
        'tipo': data.get('tipo', 'mensualidad'),
        'fecha_pago': data.get('fecha_pago', ''),
        'valor': data.get('valor', 0),
        'descripcion': data.get('descripcion', ''),
        'whatsapp': data.get('whatsapp', ''),
        'pagado': data.get('pagado', True),
        'proveedor_id': data.get('proveedor_id', ''),
        'calendario_id': _calendario_id_gasto(data),
    }
    
    resultado = db_service.guardar_gasto_internet(gasto)
    return jsonify(resultado)

@app.route('/api/gastos/internet/<gasto_id>', methods=['PATCH', 'PUT', 'DELETE'])
@login_required
def api_gasto_internet_id(gasto_id):
    return _api_gasto_id_generico('gastos_internet', gasto_id)

# ============================================================
# API GASTOS DE GASOLINA
# ============================================================

@app.route('/api/gastos/gasolina', methods=['GET'])
@login_required
def obtener_gastos_gasolina():
    """Obtiene gastos de transporte (colección histórica gastos_gasolina) del mes."""
    year = request.args.get('year', _now_local().year, type=int)
    month = request.args.get('month', _now_local().month, type=int)
    
    gastos = db_service.obtener_gastos_gasolina(year, month, calendario_ids=_parse_calendario_ids())
    return jsonify({"gastos": gastos})

@app.route('/api/gastos/gasolina', methods=['POST'])
@login_required
def guardar_gasto_gasolina():
    """Guarda un nuevo gasto de transporte."""
    data = request.get_json()
    
    gasto = {
        'razon': data.get('razon', ''),
        'nombre': data.get('nombre', ''),
        'tipo': data.get('tipo', 'combustible'),
        'fecha_pago': data.get('fecha_pago', ''),
        'valor': data.get('valor', 0),
        'descripcion': data.get('descripcion', ''),
        'whatsapp': data.get('whatsapp', ''),
        'pagado': data.get('pagado', True),
        'proveedor_id': data.get('proveedor_id', ''),
        'calendario_id': _calendario_id_gasto(data),
    }
    
    resultado = db_service.guardar_gasto_gasolina(gasto)
    return jsonify(resultado)

@app.route('/api/gastos/gasolina/<gasto_id>', methods=['PATCH', 'PUT', 'DELETE'])
@login_required
def api_gasto_gasolina_id(gasto_id):
    return _api_gasto_id_generico('gastos_gasolina', gasto_id)


# v3.7.0: alias Transporte → misma colección que gasolina (retrocompat UI nueva).
@app.route('/api/gastos/transporte', methods=['GET'])
@login_required
def obtener_gastos_transporte():
    """Alias de /api/gastos/gasolina con nombre UI Transporte."""
    year = request.args.get('year', _now_local().year, type=int)
    month = request.args.get('month', _now_local().month, type=int)
    gastos = db_service.obtener_gastos_gasolina(year, month, calendario_ids=_parse_calendario_ids())
    return jsonify({"gastos": gastos})


@app.route('/api/gastos/transporte', methods=['POST'])
@login_required
def guardar_gasto_transporte():
    """Alias de POST gasolina."""
    data = request.get_json()
    gasto = {
        'razon': data.get('razon', ''),
        'nombre': data.get('nombre', ''),
        'tipo': data.get('tipo', 'combustible'),
        'fecha_pago': data.get('fecha_pago', ''),
        'valor': data.get('valor', 0),
        'descripcion': data.get('descripcion', ''),
        'whatsapp': data.get('whatsapp', ''),
        'pagado': data.get('pagado', True),
        'proveedor_id': data.get('proveedor_id', ''),
        'calendario_id': _calendario_id_gasto(data),
    }
    return jsonify(db_service.guardar_gasto_gasolina(gasto))


@app.route('/api/gastos/transporte/<gasto_id>', methods=['PATCH', 'PUT', 'DELETE'])
@login_required
def api_gasto_transporte_id(gasto_id):
    return _api_gasto_id_generico('gastos_gasolina', gasto_id)

# ============================================================
# API GASTOS DE ASEO
# ============================================================

@app.route('/api/gastos/aseo', methods=['GET'])
@login_required
def obtener_gastos_aseo():
    """Obtiene gastos de aseo del mes especificado."""
    year = request.args.get('year', _now_local().year, type=int)
    month = request.args.get('month', _now_local().month, type=int)
    
    gastos = db_service.obtener_gastos_aseo(year, month, calendario_ids=_parse_calendario_ids())
    return jsonify({"gastos": gastos})

@app.route('/api/gastos/aseo', methods=['POST'])
@login_required
def guardar_gasto_aseo():
    """Guarda un nuevo gasto de aseo."""
    data = request.get_json()
    
    gasto = {
        'razon': data.get('razon', ''),
        'nombre': data.get('nombre', ''),
        'tipo': data.get('tipo', 'limpieza'),
        'fecha_pago': data.get('fecha_pago', ''),
        'valor': data.get('valor', 0),
        'descripcion': data.get('descripcion', ''),
        'whatsapp': data.get('whatsapp', ''),
        'pagado': data.get('pagado', True),
        'proveedor_id': data.get('proveedor_id', ''),
        'calendario_id': _calendario_id_gasto(data),
    }
    
    resultado = db_service.guardar_gasto_aseo(gasto)
    return jsonify(resultado)

@app.route('/api/gastos/aseo/<gasto_id>', methods=['PATCH', 'PUT', 'DELETE'])
@login_required
def api_gasto_aseo_id(gasto_id):
    return _api_gasto_id_generico('gastos_aseo', gasto_id)

# ============================================================
# API GASTOS OTROS (devoluciones, etc.)
# ============================================================

@app.route('/api/gastos/otros', methods=['GET'])
@login_required
def obtener_gastos_otros():
    year = request.args.get('year', _now_local().year, type=int)
    month = request.args.get('month', _now_local().month, type=int)
    gastos = db_service.obtener_gastos_otros(year, month, calendario_ids=_parse_calendario_ids())
    return jsonify({"gastos": gastos})

@app.route('/api/gastos/otros', methods=['POST'])
@login_required
def guardar_gasto_otros():
    data = request.get_json()
    gasto = {
        'razon': data.get('razon', ''),
        'nombre': data.get('nombre', ''),
        'tipo': data.get('tipo', 'devolucion'),
        'fecha_pago': data.get('fecha_pago', ''),
        'valor': data.get('valor', 0),
        'descripcion': data.get('descripcion', ''),
        'whatsapp': data.get('whatsapp', ''),
        'pagado': data.get('pagado', True),
        'proveedor_id': data.get('proveedor_id', ''),
        'calendario_id': _calendario_id_gasto(data),
    }
    resultado = db_service.guardar_gasto_otros(gasto)
    return jsonify(resultado)

@app.route('/api/gastos/otros/<gasto_id>', methods=['PATCH', 'PUT', 'DELETE'])
@login_required
def api_gasto_otros_id(gasto_id):
    return _api_gasto_id_generico('gastos_otros', gasto_id)

# ============================================================
# API GASTOS ELECTRICIDAD
# ============================================================

@app.route('/api/gastos/electricidad', methods=['GET'])
@login_required
def obtener_gastos_electricidad():
    year = request.args.get('year', _now_local().year, type=int)
    month = request.args.get('month', _now_local().month, type=int)
    gastos = db_service.obtener_gastos_electricidad(year, month, calendario_ids=_parse_calendario_ids())
    return jsonify({"gastos": gastos})

@app.route('/api/gastos/electricidad', methods=['POST'])
@login_required
def guardar_gasto_electricidad():
    data = request.get_json()
    gasto = {
        'razon': data.get('razon', ''),
        'nombre': data.get('nombre', ''),
        'tipo': data.get('tipo', 'consumo'),
        'fecha_pago': data.get('fecha_pago', ''),
        'valor': data.get('valor', 0),
        'descripcion': data.get('descripcion', ''),
        'whatsapp': data.get('whatsapp', ''),
        'pagado': data.get('pagado', True),
        'proveedor_id': data.get('proveedor_id', ''),
        'calendario_id': _calendario_id_gasto(data),
    }
    resultado = db_service.guardar_gasto_electricidad(gasto)
    return jsonify(resultado)

@app.route('/api/gastos/electricidad/<gasto_id>', methods=['PATCH', 'PUT', 'DELETE'])
@login_required
def api_gasto_electricidad_id(gasto_id):
    return _api_gasto_id_generico('gastos_electricidad', gasto_id)

# ============================================================
# API PROVEEDORES
# ============================================================

@app.route('/api/proveedores', methods=['GET'])
@login_required
def obtener_proveedores():
    """Obtiene lista de proveedores."""
    tipo = request.args.get('tipo', None)
    proveedores = db_service.obtener_proveedores(tipo)
    return jsonify({"proveedores": proveedores})

@app.route('/api/proveedores', methods=['POST'])
@login_required
def guardar_proveedor():
    """Guarda un nuevo proveedor."""
    data = request.get_json()
    resultado = db_service.guardar_proveedor(data)
    return jsonify(resultado)


db_service.seed_proveedores_otros()
try:
    db_service.seed_proveedores_gastos()
except Exception:
    pass

if __name__ == '__main__':
    app.run(debug=True, port=5000)
