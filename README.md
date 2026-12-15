# Airbnb Calendar Agent

Agente visual que muestra el calendario de reservas de tus propiedades Airbnb y Booking.

## 🚀 Inicio Rápido

### 1. Instalación
```bash
poetry install
```

### 2. Configuración
Crea un archivo `.env`:
```env
AIRBNB_CALENDAR_URL="tu_url_ical_de_airbnb"
```

Para agrupar varios canales bajo un mismo alojamiento (por ejemplo Airbnb + Booking):
```env
AIRBNB_CALENDAR_URL='[
  {"nombre": "Santiago Magno", "source": "airbnb",
   "url": "https://www.airbnb.cl/calendar/ical/...ics",
   "alojamiento_id": "santiago_magno"},
  {"nombre": "Santiago Magno Booking", "source": "booking",
   "url": "https://ical.booking.com/v1/export?t=TOKEN_PRIVADO",
   "alojamiento_id": "santiago_magno",
   "booking_closed_es_reserva": true}
]'
```

Booking es solo otro canal más: inclúyelo en el mismo JSON con `"source": "booking"` y `"alojamiento_id"` compartido, o agrégalo desde el modal de administración del alojamiento. **No commitear el token real de Booking**: configurarlo en `.env` o en las variables de entorno de Vercel.

### 3. Ejecutar
```bash
# Desarrollo
poetry run python -m airbnb_agent.app

# Producción
poetry run gunicorn -w 1 --threads 4 -b 0.0.0.0:8000 airbnb_agent.app:app
```

## 📊 Características

- 📅 Visualización de calendario mensual
- 🏠 Muestra días reservados y disponibles
- 📈 Estadísticas de ocupación
- 📋 Lista de próximas reservas
- 🎨 Diseño estilo Airbnb

## 📁 Estructura

```
airbnb-agent/
├── airbnb_agent/
│   ├── app.py              # Aplicación Flask
│   ├── templates/
│   │   └── calendar.html   # Template del calendario
│   └── static/
│       └── css/
│           └── style.css   # Estilos
├── .env                    # Configuración
└── pyproject.toml          # Dependencias
```

## 🔗 API Endpoints

| Endpoint | Descripción |
|----------|-------------|
| `/` | Página principal con calendario |
| `/api/events` | Lista de eventos JSON |
| `/api/stats` | Estadísticas JSON |

## 📜 Licencia

MIT
