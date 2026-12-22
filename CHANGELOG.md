# Changelog

## [3.15.0] - 2026-12-22
### Added
- **Ranking · resumen de totales:** a la derecha del subtítulo **Alojamientos** se muestra `Bruto − Gastos = Neto` con los totales de todos los alojamientos (antes del top 15), en verde/rojo/azul, tanto en la pestaña **Anual** como **Global**.
- **Calendario · widget CLP/HRS:** nuevo cuarto widget a la derecha de **Ocupación** con el valor por hora de las reservas activas de hoy (`precio + extra_valor` / horas totales, con día completo = 24 h y 1 decimal). Respeta el filtro de alojamientos, muestra `$0,0` si hoy no hay reservas y se recalcula al cambiar mes/filtro.

### Fixed
- **Calendario · ocupación:** ahora mide días-alojamiento únicos ocupados sobre `días del mes × alojamientos activos`, deduplicando canales/reservas del mismo alojamiento el mismo día y sin inflar por canal ni quedar pegado en 100%. Se recalcula según el mes y filtro activo.

### Changed
- **Rendimiento `/ranking`:** se eliminó el ping a MongoDB en cada operación; los pagos de arriendo se leen en una sola pasada (por año o todos los años) filtrando por descripciones con alias de arriendo; los gastos se agregan en una pasada por año/global; los metadatos de calendarios/alojamientos se cachean por request; el ranking usa proyección ligera de eventos y el frontend pide `/api/calendarios` y `/api/ranking` en paralelo y cachea respuestas anual/global.
- Resultado local: `/api/ranking` pasó de ~18,6 s a ~1,7 s y `/api/ranking-global` de >60 s (timeout) a ~1,5 s, manteniendo los mismos resultados.

## [3.14.3] - 2026-12-21
### Fixed
- Zona horaria Chile: se agregó el helper central `airbnb_agent/services/time_utils.py` (`America/Santiago` vía `TIMEZONE`) y se reemplazó la hora del servidor/navegador por la fecha local de Chile en sincronización, estadísticas, gastos, checkouts, códigos de reserva, valores por defecto del frontend y countdown de tinaja.
- Sync iCal: una reserva que termina mañana en hora Chile ya no se omite cuando el servidor de Vercel ya está en el día siguiente UTC (caso reserva `paraiso_estacion_2` del 21→22 de diciembre).
- Calendario: los logos de canal y alojamiento aparecen solo al inicio real de la reserva o al entrar a un mes nuevo cuando la reserva cruza de mes; nunca en el checkout ni por cambio de semana. El nombre se sigue repitiendo al empezar la semana (sin logos) para identificar la tira en la nueva fila.
- Calendario: las celdas angostas conservan los logos junto al nombre (caso Rodolfo) y el público sin login recibe el ancho completo de la tira para que los contadores de personas y mascotas no queden tapados por el día siguiente.

## [3.14.2] - 2026-12-21
### Fixed
- Rendimiento: `listar_calendarios()` ya no descarga los logos binarios (`logo_bin`) de MongoDB en cada request. Ahora el listado solo consulta metadatos y calcula `tiene_logo` en la base de datos; antes cada request no estático tardaba ~24s y el sitio quedaba cargando.

## [3.14.1] - 2026-12-20
### Fixed
- Calendario: las franjas de reserva ahora solo tienen puntas redondeadas en el check-in y checkout reales. Si la reserva continúa en otra semana (domingo → lunes) o en otro mes, el tramo termina recto hasta el borde del día y el siguiente comienza recto; antes ambos bordes quedaban redondeados y se veían como reservas separadas.
- Calendario: reservas del mismo color/establecimiento donde una termina y otra inicia el mismo día comparten la misma fila; la que termina ocupa 1/3 del día y la que inicia 2/3.
- Calendario: las reservas cuyo checkout ya pasó respecto al día actual se ven atenuadas en gris, manteniendo su color base.

## [3.14.0] - 2026-12-20
### Added
- **Hotel ID de Booking por calendario:** campo opcional `booking_hotel_id` (solo números) en el editor de calendarios cuando la plataforma es Booking. Se expone en `/api/calendarios` y se guarda en MongoDB; al editar sin enviarlo se conserva el valor previo.
- **Botón “Ver en Booking ↗”** en las tarjetas de reservas Booking: arma automáticamente el link a la lista de reservas del hotel filtrada por fecha de check-in (`date_from`/`date_to` y `date_type=arrival`). No guarda `ses`; Booking lo agrega con la sesión activa.

### Changed
- Las tarjetas Booking mantienen visible el nombre del huésped junto al botón. Si la reserva tiene un `reservation_url` manual, ese link tiene prioridad sobre el generado por fechas.
- Las reservas Airbnb conservan su botón “Ver en Airbnb ↗” y el comportamiento existente.

## [3.13.1] - 2026-12-20
### Fixed
- Sync iCal/Booking: una reserva que termina hoy (checkout) ya no se borra cuando Booking deja de exportarla. Se conservan las reservas finalizadas (`event_end <= hoy`); las futuras no protegidas que realmente desaparecen del iCal se siguen eliminando.
- Cambio de fechas en Booking: si una reserva existente cambia de fechas (mismo `ical_uid` o rango que se solapa/comparte inicio o fin), se actualiza el mismo documento conservando huésped, precio, notas y extras. Si Booking recorta el check-in de una estadía en curso, se mantiene la fecha original de check-in.

## [3.13.0] - 2026-12-19
### Added
- **Precio bruto y comisión (%) en reservas:** el modal de crear/editar reserva mantiene **Precio (CLP)** (neto) y agrega **Valor Bruto (CLP)** y **Comisión (%)**. Precio y Valor Bruto se tipean manualmente y **no se recalculan entre sí** (hay otros cobros intermedios).
- La **Comisión (%)** se calcula automáticamente cuando hay Precio y Valor Bruto: `(Bruto − Precio) / Bruto × 100`, igual para Booking y Airbnb. Al lado del porcentaje se muestra entre paréntesis el monto de la comisión en CLP, por ejemplo `($23.456)`, calculado como `Bruto × comisión(%) / 100`. Si faltan valores, se muestra la comisión por defecto editable del canal: **Booking 15%** y **Airbnb 15,5%**; en canales desconocidos parte vacía.
- `precio_bruto` y `comision_porcentaje` se guardan como atributos **opcionales** en MongoDB. Las reservas existentes sin ellos siguen funcionando y las demás pantallas continúan mostrando solo `precio`.

## [3.12.0] - 2026-12-14
### Added
- **Alojamientos**: una propiedad puede agrupar varios calendarios/canales (por ejemplo **Santiago Magno** = Airbnb + Booking). Se agregan la colección `alojamientos`, `alojamiento_id` en calendarios/reservas/días y endpoints CRUD (`/api/alojamientos`).
- **Booking iCal**: Booking es otro canal más; se configura en `AIRBNB_CALENDAR_URL` con `"source": "booking"` (o desde la app en MongoDB). Las reservas se guardan con `source="booking"`, `alojamiento_id` y `ical_uid`.
- Los eventos `CLOSED - Not available` de Booking se interpretan como reserva con el flag por calendario `booking_closed_es_reserva`; viene desactivado por defecto y activado para Santiago Magno.
- Filtros del calendario: un solo chip por alojamiento con sus logos oficiales de canal anidados (Airbnb/Booking). El chip activa/desactiva todos los canales de la propiedad.
- Logos oficiales locales de Airbnb (Bélo) y Booking.com en `resources/` y `airbnb_agent/static/images/channels/`, usados en filtros, franjas y detalle de reservas.

### Changed
- **Edición en una sola ventana:** el alojamiento y sus calendarios/canales se editan en la misma ventana (sin ventana separada de calendario ni campo “Alojamiento” dependiente). El editor de calendario se limpia completo al abrir y no hereda logo/color del alojamiento.
- **Filtro solo por alojamiento:** un chip por alojamiento que activa/desactiva todos sus calendarios. Cada evento/franja pertenece a un calendario (logo de canal propio), pero **todos los calendarios asumen el color del alojamiento** y el nombre del chip sale del alojamiento (documento propio o nombre estable desde su `alojamiento_id`), nunca del nombre del calendario: renombrar un calendario no cambia el filtro.
- Ingresos, desglose mensual, desempeño y ranking agrupan por alojamiento; el detalle por calendario se conserva en la API.
- Las reservas Airbnb y Booking que se solapan se muestran en carriles separados; no se fusionan ni bloquean entre sí.
- Al completar manualmente una reserva importada de Booking se conserva `source="booking"` y su `alojamiento_id`.

### Fixed
- Logo de canal en franjas, lista y modal: para eventos manuales (`source="admin"`) el canal sale de **su calendario**, así un evento sobre un calendario Airbnb muestra el logo de Airbnb igual que Booking muestra el suyo.
- Calendarios nuevos: un calendario agregado después de guardar filtros (por ejemplo Booking) queda activo aunque el usuario ya tuviera filtros persistidos; los calendarios desactivados a propósito siguen desactivados.
- Migración `scripts/migrate_v312_alojamientos.py`: completa `alojamiento_id` en reservas/días históricos y crea documentos mínimos de alojamiento sin pisar nombres/colores existentes.

## [3.11.5] - 2026-12-13
### Fixed
- Sync de calendarios: una reserva nueva de Airbnb con **código distinto** ya no se omite cuando se superpone con una reserva manual eliminada o cancelada. Antes una reserva eliminada con `readonly` bloqueaba las fechas y la nueva reserva nunca llegaba a MongoDB ni a la página (caso enero 2027: `HMJSQZXJMS` oculta por `HMZWYRMTSS`).
- Calendario: se eliminó el sombreado gris oscuro y la leyenda **Bloqueado** de la grilla. Los bloqueos siguen disponibles en el panel de ocupación y sus filtros, pero la grilla vuelve a mostrar solo las reservas.

## [3.11.4] - 2026-12-12
### Fixed
- Calendarios nuevos: se recargan desde MongoDB antes de cada request, evitando que una instancia con memoria vieja (por ejemplo, Vercel) no los incluya al descargar iCal.
- Al crear o editar un calendario con URL iCal, se sincroniza inmediatamente **solo ese calendario** y se guardan sus reservas en MongoDB. Antes había que esperar una recarga posterior y el calendario nuevo podía quedar sin sincronizar.
- Al crear un calendario queda activo en el filtro persistido (localStorage/URL), así sus reservas siguen visibles después de recargar. Antes un filtro guardado podía dejarlo oculto.
- Calendario de Ocupación: cada tarjeta muestra el nombre de su calendario (por ejemplo **Paraíso Estación 2**) y el botón **Ver en Airbnb** usa el color configurado del calendario en vez del rojo fijo. Solo esa franja cambia de color.
- Ranking anual: las reservas que vienen del año anterior ahora muestran en la ficha del cliente el tramo que corresponde al año consultado (por ejemplo, del 31/12 al 03/01 se muestra **Enero 1 → 3**), igual que el prorrateo de ingresos.

## [3.11.3] - 2026-12-12
### Fixed
- Calendario: un extra con concepto (por ejemplo **Estacionamiento**) ahora se muestra también cuando su valor es **$0**, tanto en la vista admin como en la pública. Antes se ocultaba como si no existiera.

## [3.11.2] - 2026-12-11
### Fixed
- Total del Mes: ahora muestra una estrella por cada **$200.000** de beneficio neto (antes una por cada $100.000).
- Sello de ranking neto: incluye los pagos de arriendo, igual que la tarjeta Total del Mes y el ranking anual, para que la posición coincida con el neto real.
- Ranking: los widgets de fecha de los clientes usan el color configurado de cada calendario (por ejemplo, Santiago Magno) en vez de azul fijo.

## [3.11.1] - 2026-12-11
### Fixed
- Calendario: el admin ve el nombre completo del huésped también en móvil. El ancho de la etiqueta se calcula desde la franja (sin reglas fijas de recorte); si el nombre no cabe junto a los conteos pero sí solo, los conteos ceden. Las reservas de un día en celdas angostas muestran el nombre centrado. El layout se recalcula cuando cambia el ancho de la grilla.

## [3.11.0] - 2026-12-08
### Added
- Extra concepto dinámico en reservas: selector **Tinaja / Estacionamiento / Otro** (con texto libre al elegir Otro) en el modal del calendario y en la página de edición. El Calendario de Ocupación muestra concepto, emoji y valor para admin (`➕ Estacionamiento: $5.000 🚗`); el público ve `🚗 Estacionamiento reservado` sin montos.
- El link público de pago Tinaja solo aparece cuando el extra seleccionado es Tinaja.

### Fixed
- Una reserva sin extra ahora muestra **Ninguno** en el modal del calendario y en la edición; al guardar se limpian concepto, valor y pago. Los registros legacy con `extra_concepto` vacío pero valor o pago confirmado siguen mostrándose como Tinaja.
- Calendario: las tiras usan un alto, pitch y carril uniformes para todo el mes (sin herencia entre celdas ni cambio a lista con 3+ eventos); las que no caben se resumen en un chip **+N** que abre el drawer del día. Montos fijos arriba-derecha y checkout acortado a 3/4 para separar reservas consecutivas.
- `/tinaja` y `/api/month/tinaja` solo incluyen extras Tinaja; Estacionamiento u Otro ya no se mezclan con el flujo público de Tinaja.
- `/reservatinaja` no considera reservada una tinaja cuando el extra es Estacionamiento/Otro, corta el flujo temprano con un error claro y la confirmación de pago fuerza Tinaja en el servidor (no confía en el concepto enviado por el cliente).
- Desempeño rotula **Extras** en lugar de Tinaja en desgloses, gráficos y leyendas.

## [3.10.0] - 2026-12-08
### Added
- Selector rápido de mes/año en el calendario principal y en Tinaja: al tocar el título del mes se abre un panel con año editable (o flechas) y grilla de 12 meses abreviados. Las flechas ← → siguen funcionando y ya no tienen tope de años. Cierre con clic fuera o Escape; adaptado a móvil (4 columnas, botones de 44 px y panel compacto en horizontal).
- Ranking: cada mes del top (Anual y Global) es clicable y abre el calendario directamente en ese mes (`/?year=YYYY&month=M`), con flecha de affordance y foco visible.

## [3.9.0] - 2026-10-13
### Added
- Ranking top 15 (antes 10) en todos los paneles.
- Panel Clientes anual con año en el título y widgets de fecha por reserva (página de calendario con mes y días inicio → fin) con logo redondo de su propiedad.
- Logos redondos de cada propiedad en filas del panel Calendarios (anual y global).

## [3.8.1] - 2026-10-13
### Fixed
- Franja continua en móvil ya no se corre entre días: las tiras van en su carril global (0 arriba, 1 abajo) y la que continúa del día anterior ancla su borde superior a la línea del carril, así el checkout solitario comparte la línea superior con los días previos. Las que parten ese día no se tocan. Checkout con gradiente y brillo curvo.

## [3.8.0] - 2026-10-11
### Added
- Ranking solo admin desde Total del Mes (`/ranking`): tabs Anual (año actual + flechas, top 10 meses / calendarios / clientes por ingresos brutos con tinaja sumada, filas Ingresos-Gastos=Neto) y Global todos los años (top 10 meses + establecimientos). Copas oro/plata/bronce 1-3 con número al medio.

## [3.7.1] - 2026-10-11
### Fixed
- Orden de tiras sigue el orden del filtro (rojo Paraíso primero, luego azul Santiago): `carrilEnFila` y `pildorasVisibles` ordenan por índice de `calendariosDisponibles` antes que por `(start, id)`. Corrige días 13-14 en móvil donde el azul quedaba arriba del rojo.

## [3.7.0] - 2026-10-11
### Added
- Gastos por calendario (propiedad): los 6 tipos (agua, internet, gasolina/transporte, aseo, otros, electricidad) aceptan `calendario_id` al crear y al editar (nuevo `PUT /api/gastos/<tipo>/<id>` + botón ✏️ en cada historial + selector en los 6 modales). GETs y `/api/desempeno*` aceptan `?calendario_ids=`. Devoluciones por cancelación heredan el calendario de la reserva.
- Transporte (antes Gasolina, solo etiqueta UI; colección y endpoints `gasolina` intactos + alias `/api/gastos/transporte`): nuevos tipos `pasaje` y `traslado`, proveedor `Tur Bus` (seed idempotente tipo `gasolinera`).
- Otros: nuevos tipos `Gasto Común` (`gasto_comun`) y `Contribuciones`, proveedor `Comunidad Edificio Santiago Magno` (seed idempotente tipo `otros`).
- Migración `scripts/migrate_gastos_calendario_id.py`: asigna `paraiso_los_quinquelles_1` a todos los gastos legacy sin `calendario_id` (idempotente, con `--dry-run`). Ejecutar antes del deploy con filtro.
- Tira del día de checkout ocupa 3/4 del día (antes completa) en multi y en única (`pill.fin` + `checkout-day::after` a 25%).
- Checkout multi conserva el grosor de la tira (se eliminó `mini` 11px): el segmento final se lee como terminación continua, no como franja rota.

## [3.6.2] - 2026-10-05
### Fixed
- Sync no duplica por código: si el iCal trae un código que ya existe como reserva manual (con huésped y precio), se omite aunque no tenga candado (bug Julián 7-oct: gemelo airbnb de HMPYPZTKA3 eliminado + candado puesto).

## [3.6.1] - 2026-10-04
### Fixed
- Botón +N solo el primer día del tramo multi (antes se repetía todos los días).
- Mobile: tira sola siempre centrada verticalmente; con dos, ambas centradas en grupo.
- Mobile: celdas con eventos crecen en altura (ya no derraman contenido a otras filas).
- Rectángulos uniformes en todos los días (nunca unos más chicos); conteos +N en tiras; verde a la izquierda del azul.
- Grilla con minmax(0,1fr) y transiciones solo visuales: sin cortes ni parpadeos de ancho.
- Fila ★ desborda a la celda vecina si el monto no cabe (siempre visible).
- Montos sobre la primera tira; personas sumadas +N👤 y mascotas +N🐾 en tiras.
- Apilado vertical si la fila no cabe o al evento le queda 1 día visible en el mes.

## [3.6.0] - 2026-10-04
### Fixed
- Sync multi-calendario ya no pierde reservas paralelas el mismo día (ej. `santiago_magno 10→14 HMK33ZWYJ9` se omitía por solapar con protegida `paraiso 10→12`): `guardar_eventos` scopea protegidas, overlap, `event_key`, `find_one`/`UpdateOne` y borrado stale por `(source, calendario_id, start, end)`; índice único Mongo ahora incluye `calendario_id`. Paraiso `readonly` intacto; santiago se inserta en el próximo sync.
- Logo de la propiedad centrado en la mitad de la franja azul/roja (antes colgaba por debajo).
- Día con 2+ reservas: píldoras apiladas con el color y logo de cada calendario (reemplaza bandas con rayas/puntos); globitos y badge flotante se omiten esos días para no descuadrar. Botón +N y modo expandido intactos.
- Drawer multi-reserva: thumbnail cuadrado con bordes redondeados y borde del color del calendario sobre cada card.
- PRÓXIMA ESTADÍA ahora es una por calendario: dos check-in el mismo día en distintas propiedades se marcan ambas (antes solo la primera global).
- Tiras unificadas: solas o apiladas usan logo + nombre + color de la propiedad (fin de franjas azul/negra/roja); tiras continuas entre días, logo de nuevo al bajar de semana, chiquita la que termina; leyenda actualizada.
- Día de checkout con tira (final redondeado + logo); un solo calendario al día con tira grande original.
- Toda píldora con logo (nunca barra vacía); azul de tinaja suma aunque arriendo sea 0; Michelle Tapia 19→20 asignada a paraíso (estaba sin calendario).
- Fila de pago de arriendo (★) anclada abajo para no solapar burbujas ni tiras.
- Celdas siempre cuadradas (meses llenos como febrero ya no colapsan) y tiras reequilibradas.
- Cierre redondeado en checkout aunque caiga en cambio de hora (helper sumarDias DST-safe).
- Reserva sin calendario: se puede asignar por primera vez al editar (modal editable + backend lo acepta si estaba vacío).

## [3.5.0] - 2026-10-03
### Added
- Crear calendarios desde el home (solo admin): modal con nombre, plataforma, URL iCal opcional, color a elección y subida de logo (PNG/JPG/WEBP/SVG ≤ 2 MB; imagen por defecto si no se sube). El logo se guarda en MongoDB y se sirve por endpoint, así funciona en serverless sin disco escribible. Los calendarios de `.env` no se pueden eliminar; los creados sí (✕ en el chip). Lápiz ✏️ para editar nombre, plataforma, URL, color y reemplazar el logo (sin subir nada se conserva).

## [3.4.0] - 2026-10-03
### Added
- Pagos de arriendo con alias en el calendario (solo admin): transacciones BCI con alias categoria `arriendo` mapeadas a una propiedad aparecen como fila estilo mini-lista (logo redondo + ⭐ + monto) en el día de pago y como fila genérica en la lista; suman a ingresos del mes de pago. Otras categorías quedan excluidas. Derivado en vivo, sin migración.
- Logo de la propiedad anclado a la franja (inicio abajo-izquierda sobre el azul, checkout abajo-derecha sobre el rojo, solape ~25% sin tapar el número), botón +/− para expandir días multievento inline (filas con logo de cada propiedad, click en el logo también expande) y globito verde con la suma si varios arriendos inician el mismo día (azules de tinaja intactos).
- Resumen Anual: el Arriendo se desglosa por calendario (cada uno suma al total).
- Gráfico anual: popup en cada punto con Neto + ingreso (azul) + gasto (rojo) según checkboxes (hover en PC, tap en mobile); "Mostrar egresos" desmarcado por defecto en Transacciones.

## [3.3.0] - 2026-10-03
### Added
- Alias por descripción en vista lista de Transacciones BCI (`/desempeno`): botón ALIAS por fila, chip editable, propagación global por descripción exacta entre meses (`GET/POST /api/transacciones-alias`, colección `bci.alias_descripcion`)
- Categoría opcional del alias (Arriendo 🏠, Sueldo 💰, Transferencia 🤝, Airbnb 🏨) con color de fondo propio; sin categoría mantiene el estilo por defecto

## [3.2.6] - 2026-09-20
### Fixed
- El calendario no aparecía seleccionado al editar una reserva desde el calendario
- `_reserva_to_json()` ahora incluye `calendario_id` para que el frontend pueda pre-seleccionarlo
- `guardarReserva()` envía el valor actual del hidden en vez de `null` cuando el select está en modo edición

# Changelog

Todos los cambios notables de este proyecto serán documentados en este archivo.

## [2.46.0] - 2026-09-01
### Added
- Tooltip al pasar el cursor sobre los puntos del gráfico en la pestaña Meta
- Muestra el total acumulado hasta ese mes y el % del mes vs la meta 8M

## [2.27.0] - 2026-03-10
### Added
- Nueva API `/api/promedio-anual` que calcula el promedio en el servidor
- Simplificado JavaScript: ahora solo llama a la API

### Fixed
- Promedio del año ahora es FIJO basado en la fecha de HOY
- Incluye: diciembre año anterior + meses cerrados hasta HOY
- No cambia al navegar entre meses
- Var. YTD compara el mes VISIBLE vs el promedio fijo

## [2.26.0] - 2026-03-10
### Fixed
- Promedio del año ahora es FIJO basado en la fecha de HOY, no el mes visible
- No importa qué mes navegues, el promedio siempre es el mismo
- Incluye: diciembre año anterior + meses cerrados hasta HOY
- Var. YTD compara el mes VISIBLE vs el promedio fijo

## [2.25.9] - 2026-03-10
### Fixed
- Corregido API `/api/month` para incluir eventos del mes
- Ahora devuelve las reservas que tocan cada mes (para calcular promedio anual)
- El promedio del año ahora se calcula correctamente con los eventos de cada mes

## [2.25.7] - 2026-03-10
### Fixed
- Corregido cálculo de ingresos para meses anteriores
- Ahora usa cálculo proporcional igual que el mes actual
- Corregido nombre de campo: `extra_valor` en lugar de `precio_extra`
- Agregado logging para debug de rentabilidad

## [2.25.6] - 2026-03-10
### Fixed
- Corregido error "rentabilidadMes is not defined" en consola
- Actualizado log de debug con variables correctas (roi, margen, promedioROI)

## [2.25.5] - 2026-03-10
### Changed
- Renombrado "% del año" a "Var. YTD" (Variación Year-To-Date)
- Nueva fórmula: (Ingreso mes - Promedio año) / Promedio año × 100
- Muestra si el mes está por encima (+%) o debajo (-%) del promedio histórico
- Tooltip detallado con valores comparados

## [2.25.4] - 2026-03-10
### Fixed
- Corregido cálculo del promedio del año: ahora excluye el mes actual
- El promedio se calcula solo con los meses anteriores cerrados
- Tooltip muestra cantidad de meses usados para el cálculo

## [2.25.3] - 2026-03-10
### Changed
- Estrellas ahora se calculan con 50% en lugar de 75%
- 1⭐ por cada 50% que los ingresos superan a los gastos
- Ejemplos: 50% sobre = 1⭐, 100% sobre = 2⭐, 150% sobre = 3⭐

## [2.25.2] - 2026-03-10
### Changed
- Widget de Rentabilidad ahora muestra DOS métricas:
  - **ROI**: (Ingresos - Gastos) / Gastos × 100
  - **Margen**: (Ingresos - Gastos) / Ingresos × 100
- "Prom. Año" ahora muestra el promedio de ingresos acumulado del año
- Flecha de tendencia basada en comparación de ROI vs promedio histórico

## [2.25.1] - 2026-03-10
### Fixed
- Corregido cálculo de rentabilidad anual con mejor manejo de errores
- Las llamadas a la API ahora se hacen en paralelo para mayor velocidad
- Agregada validación de respuestas antes de procesar datos
- Log de debug para verificar cálculos de rentabilidad

## [2.25.0] - 2026-03-10
### Added
- Nuevo widget de Rentabilidad debajo del Total del Mes
- Muestra rentabilidad porcentual del mes actual
- Flecha de tendencia: ↑ si supera el promedio del año, ↓ si está por debajo
- Comparación "vs Promedio año" con diferencia porcentual
- Porcentaje que representa el mes respecto al balance anual total
- Carga automática de datos históricos del año para calcular promedios

## [2.24.3] - 2026-03-10
### Changed
- Nueva fórmula de estrellas: 1 estrella por cada 75% sobre los gastos
- Ejemplos: 75% sobre = 1⭐, 150% sobre = 2⭐, 225% sobre = 3⭐
- Tooltip actualizado para mostrar el porcentaje sobre gastos

## [2.24.2] - 2026-03-10
### Added
- Icono "+" en cada widget de gasto para indicar que es clickeable
- El icono se agranda al pasar el mouse por encima
- Mejor UX para abrir los modales de gastos

## [2.24.1] - 2026-03-10
### Fixed
- Vista móvil: widgets de Ingresos, Gastos y Total ahora se apilan verticalmente
- Estilos responsivos para los grupos de widgets en pantallas pequeñas
- Ajustado tamaño de fuentes e iconos para móvil

## [2.24.0] - 2026-03-10
### Added
- Nuevo widget "Gastos" en rojo que agrupa Agua, Internet, Gasolina y Aseo
- Layout 2x2 para gastos (2 filas x 2 columnas)
- Layout 1x2 para ingresos (1 fila x 2 columnas)
- Los widgets de gastos son clickeables para abrir sus modales
- Total de gastos sumado en el header del widget
- Colores pastel: azul claro para ingresos, rojo claro para gastos

## [2.23.0] - 2026-03-10
### Added
- Nuevo contenedor "Ingresos" en azul que agrupa Arriendo y Tinaja
- El contenedor muestra el total sumado de ambos ingresos
- Diseño compacto con widgets mini dentro del contenedor

## [2.22.7] - 2026-03-10
### Fixed
- Restaurado soporte para checkout + checkin en el mismo día (franja negra + azul)
- El día de checkout ya no recibe clase 'reserved' para evitar conflictos CSS
- Agregado !important al CSS de checkin.checkout-day para mantener prioridad

## [2.22.6] - 2026-03-10
### Fixed
- Corregido borde redondeado del checkout: ahora se ve la colita negra con borde redondeado al final
- El CSS de checkout-day ahora tiene prioridad sobre reserved (usando !important)
- Funciona correctamente para días 9 y 13 de marzo

## [2.22.5] - 2026-03-10
### Fixed
- Quitado globito duplicado en día de checkout (el nombre solo aparece en el día de inicio)
- Las franjas azul/negro siguen mostrándose correctamente cuando checkout + checkin coinciden

## [2.22.4] - 2026-03-10
### Fixed
- Corregido bug de franjas: cuando una reserva termina y otra empieza el mismo día ahora se ven AMBAS franjas
- Franja negra (checkout) a la izquierda + franja azul (checkin) a la derecha en el mismo día
- Usado ::before para checkout y ::after para checkin cuando coinciden
- Agregado soporte responsive para el mismo caso

## [2.22.3] - 2026-03-10
### Fixed
- Ahora se muestran AMBOS globitos cuando una reserva termina y otra empieza el mismo día
- El día de checkout muestra el globito de la reserva que termina (apilado con el que empieza)
- Soporta visualización de checkin + checkout simultáneo en el mismo día

## [2.22.2] - 2026-03-10
### Fixed
- Corregido bug visual: el día de checkout ya no muestra globitos de nombre/precio duplicados
- Ahora el checkout cuenta como día ocupado pero sin mostrar globitos (excepto reservas de 1 día)
- Arreglado solapamiento de "Franco ign +1" cuando una reserva termina y otra empieza el mismo día

## [2.22.1] - 2026-03-10
### Fixed
- Corregido cálculo de estrellas: ahora ratio 2.77x = 2 estrellas (antes daba 1)
- Fórmula: estrellas = floor(ingresos/gastos), no floor(ratio)-1

## [2.22.0] - 2026-03-10
### Added
- Widget de gastos de Aseo (🧹) color violeta
- Modal para registrar gastos de aseo (limpieza, limpieza profunda)
- Historial de gastos de aseo por mes
- Selector de proveedor tipo "aseo" en modal
- API /api/gastos/aseo (GET, POST)
- Colección gastos_aseo en MongoDB
- Proveedores Severina y Hortencia Oyanedel (tipo aseo)
- Gastos de aseo incluidos en cálculo de Total del Mes
- Icono 🧹 en calendario para días con gastos de aseo

## [2.20.5] - 2026-03-10
### Changed
- Estrellas sin límite máximo (antes máximo 5)

## [2.20.4] - 2026-03-10
### Added
- Estrellas ⭐ en widget Total del Mes por cada 100% que ingresos superan gastos
- 1 estrella = 2x gastos, 2 estrellas = 3x gastos, etc.

## [2.20.2] - 2026-03-10
### Fixed
- Globitos de precio y nombres ahora se apilan verticalmente cuando hay múltiples reservas el mismo día
- Corregido solapamiento visual cuando una reserva termina y otra empieza el mismo día

## [2.20.1] - 2026-03-10
### Added
- Iconos de gastos en las casillas del calendario
- 💧 Agua (izquierda), 📡 Internet (centro), ⛽ Gasolina (derecha)
- Tooltip muestra tipo de gasto y valor al pasar el mouse
- Solo visible para admin

## [2.20.0] - 2026-03-10
### Added
- Widget "Total del Mes" que suma ingresos (arriendo + tinaja) menos gastos (agua + internet + gasolina)
- Widget más grande y visible que los demás
- Colores dinámicos según ratio ingresos/gastos:
  - 🔵 Azul: ingresos >= 2x gastos (excelente)
  - 🟢 Verde: ingresos >= 1.5x gastos (bueno)
  - 🟡 Amarillo: ingresos >= gastos (equilibrado)
  - 🔴 Rojo: ingresos < gastos (déficit)

## [2.19.2] - 2026-03-10
### Changed
- El día de checkout ahora cuenta como día ocupado (no se puede reservar ese día)
- Cálculo de días incluye checkout: reserva 30/12 al 01/01 = 3 días (30, 31 dic y 01 ene)
- Proporciones corregidas: el globito en enero muestra 1/3 del precio

## [2.19.1] - 2026-03-10
### Fixed
- Corregido cálculo de globitos proporcionales: ahora siempre muestra valor proporcional cuando reserva cruza meses
- Antes mostraba precio completo en el primer día incluso si cruzaba meses

## [2.19.0] - 2026-03-10
### Added
- Widget de gastos de Gasolina (negro petróleo) con icono ⛽
- Modal para registrar gastos de gasolina (combustible, aceite, mantención)
- Historial de gastos de gasolina por mes en el modal
- Selector de proveedor tipo "gasolinera" en modal
- API /api/gastos/gasolina (GET, POST)
- Colección gastos_gasolina en MongoDB
- Proveedor Shell (Gasolina 93 octanos)
- 11 gastos de gasolina para viajes checkin-checkout

## [2.18.0] - 2026-03-10
### Changed
- Ingresos de reservas que cruzan meses ahora se prorratean según días ocupados en cada mes
- Globitos de precio/extra muestran valor proporcional cuando la reserva viene de mes anterior
- Globitos proporcionales tienen estilo distintivo (borde punteado, itálica)
- Tooltip en globitos muestra proporción de días (ej: "Proporcional: 3/7 días")

## [2.17.0] - 2026-03-10
### Added
- Widget de gastos de Internet (gris) debajo del de Agua
- Modal para registrar gastos de internet (razón, nombre, tipo, fecha pago, valor, whatsapp, estado)
- Historial de gastos de internet por mes en el modal
- Selector de proveedor tipo "internet" en modal
- API /api/gastos/internet (GET, POST)
- Colección gastos_internet en MongoDB
- Proveedor Starlink (Internet Satelital)

## [2.16.0] - 2026-03-10
### Added
- Colección de proveedores en MongoDB
- Selector de proveedor en modal de gastos de agua
- API para obtener y guardar proveedores
- Proveedor Wilson Fuenzalida (H2O terreno costa) con datos bancarios
- Gasto de agua $50.000 del 15/12/2025

## [2.15.0] - 2026-03-10
### Added
- Widget de gastos de Agua con botón + para agregar
- Modal para registrar gastos de agua (razón, nombre, tipo, fecha pago, valor, whatsapp, estado)
- Historial de gastos de agua por mes en el modal
- Colección gastos_agua en MongoDB

## [2.13.0] - 2026-03-10
### Changed
- Widgets de ingresos movidos al lado izquierdo del calendario (desktop)
- Vista mobile: widgets debajo del calendario en fila
- Corregido cálculo de ocupación (solo reservas, no bloqueos)

## [2.12.0] - 2026-03-10
### Added
- Widgets de ingresos mensuales (Arriendo y Tinaja) solo para admin
- Campos comuna y país en modal de edición

## [2.11.0] - 2026-03-10
### Added
- Globito azul debajo del verde para reservas de 1 día

## [2.10.0] - 2026-03-10
### Added
- Campo extra con concepto y valor en modal de edición
- Globito verde para precio, globito azul para extra en calendario (admin)
- Precio y extra mostrados separados en cards de ocupación
- Valentina con precio $150.431 + Tinaja $20.000

## [2.9.1] - 2026-03-10
### Added
- Globito de precio en calendario (solo admin visible)

## [2.8.25] - 2026-03-10
### Added
- Mostrar precio en cards con formato $XXX.XXX [CLP]

## [2.8.24] - 2026-03-10
### Added
- Campo precio (CLP) en modal de edición de reservas

## [2.8.23] - 2026-03-10
### Changed
- Globito muestra 10 letras (Primera mayúscula, resto minúscula)
- Huella de mascotas 🐾 más grande en cards
- Stats calculados dinámicamente por mes visible

## [2.8.20] - 2026-03-10
### Fixed
- Sello "Próxima Estadía" solo en la primera reserva futura (no todas)

## [2.8.19] - 2026-03-10
### Added
- Mostrar hora de check-in y check-out con 🕐 en tarjetas de reserva

## [2.8.18] - 2026-03-10
### Fixed
- Stats solo cuentan reservas (no bloqueos ni eliminados)
- Total y Próximas ahora muestran solo reservas reales

## [2.8.17] - 2026-03-10
### Fixed
- Bloqueos no deben mostrar "en curso" (verde) - solo reservas

## [2.8.16] - 2026-03-10
### Fixed
- Sello finalizada: forzar posición con !important en top/right/left

## [2.8.15] - 2026-03-10
### Changed
- Sello finalizada: forzar posición derecha con left:auto
- Nuevo sello "Próxima Estadía" con ⚠ para reservas upcoming

## [2.8.14] - 2026-03-10
### Changed
- Sello: posición arriba-derecha, sobresale de la tarjeta

## [2.8.13] - 2026-03-10
### Changed
- Sello: fondo transparente, borde negro, texto negro, más grande

## [2.8.12] - 2026-03-10
### Changed
- Sello: círculo verde con ✓ y banner rojo diagonal "FINALIZADA"

## [2.8.11] - 2026-03-10
### Fixed
- Sello ✓ aparece si: fecha pasó O admin finalizó anticipadamente

## [2.8.10] - 2026-03-10
### Fixed
- Quitar overflow:hidden de todos los estados de reserva
- Sello checkout más grande y visible (z-index: 100)

## [2.8.9] - 2026-03-10
### Fixed
- Sello checkout como elemento HTML (no ::before) para compatibilidad

## [2.8.8] - 2026-03-10
### Fixed
- Sello checkout visible (quitar overflow:hidden de is-past)

## [2.8.7] - 2026-03-10
### Fixed
- Sello checkout con line-height (fix display:flex en ::before)

## [2.8.6] - 2026-03-10
### Fixed
- Restaurar sello de checkout ✓ visible en reservas finalizadas

## [2.8.5] - 2026-03-10
### Added
- Globito negro en día check-in con inicial del huésped + conteo personas + mascotas

## [2.8.4] - 2026-03-10
### Fixed
- Guardar campos huéspedes, mascotas, notas y horas en base de datos

## [2.8.3] - 2026-03-10
### Fixed
- Mostrar siempre iconos 👤👶🐾 con cantidades en ticket de reserva

## [2.8.0] - 2026-03-10
### Added
- Campos de huéspedes: adultos, niños y mascotas en reservas
- Campo nombre del huésped
- Campos hora de llegada y hora de salida (separados de las fechas)
- Campo de notas visibles para todos en el calendario
- Iconos en Calendario de Ocupación: 👤 adultos, 👶 niños, 🐾 mascotas
- Notas con icono 📝 y estilo destacado amarillo
- Formulario modal actualizado con nuevos campos
- APIs actualizadas para guardar/obtener nuevos datos

## [2.4.49] - 2026-03-09
### Fixed
- Botón Admin con fondo rojo en móvil (!important)
- Agregar emoji 🚗 al icono de próxima estadía
- Colores directos sin variables CSS para móvil

## [2.4.48] - 2026-03-09
### Fixed
- Mostrar gradiente naranja en próxima estadía móvil
- Mostrar overlays (PRÓXIMA ESTADÍA, auto) en móvil
- Fondo amarillo/naranja para reservas próximas

## [2.4.47] - 2026-03-09
### Fixed
- Estilos inline en SVG de usuario para forzar tamaño 16px
- Solución definitiva al avatar gigante en móvil

## [2.4.46] - 2026-03-09
### Fixed
- Agregar query string de versión al CSS para evitar caché
- CSS ahora carga como style.css?v=2.4.46

## [2.4.45] - 2026-03-09
### Fixed
- Ocultar completamente icono SVG de usuario en móvil (display: none)
- Solución definitiva al avatar gigante

## [2.4.44] - 2026-03-09
### Fixed
- Icono de usuario (avatar) gigante en móvil - ahora tamaño fijo 16px
- Forzar min/max width/height en .user-icon para evitar crecimiento

## [2.4.43] - 2026-03-09
### Fixed
- Forzar colores y efectos en móvil con !important
- Media query 900px para tablets
- Bordes izquierdos con colores correctos (verde, naranja, gris)
- Backgrounds de gradientes visibles en móvil
- Badges con colores forzados

## [2.4.42] - 2026-03-09
### Fixed
- Lista de reservas móvil más parecida a PC
- Mantener efectos de gradientes y luz en móvil
- Iconos de estadía proporcionales (no sobredimensionados)
- Colores grises y naranjos visibles en móvil
- Layout de fechas horizontal como en PC

## [2.4.40] - 2026-03-09
### Changed
- Simplificación lógica de finalizar: solo agrega campo `checkout` sin cambiar estado
- Botón "Finalizar" renombrado a "Checkout"
- Badge verde con fecha de checkout en lugar de cambio de estado

### Fixed
- Fix franjas negras/azules: problema de CSS width con from-cache resuelto
- Mejorar estilos responsive para móviles Android
- Franjas del calendario más pequeñas y mejor extendidas en móvil
- Sello de checkout reducido en móvil
- Badges y botones más compactos para pantallas pequeñas

## [2.1.0] - 2026-03-09
### Changed
- Rediseño completo de la lista de reservas
- Check-in y Check-out con labels claros arriba de las fechas
- Flecha más grande entre fechas
- Diferenciación visual entre reservas y bloqueos
- Scroll automático a la reserva más cercana al día actual
- Motivo claro para bloqueos del sistema

## [2.0.1] - 2026-03-09
### Fixed
- Bump de versión

## [2.0.0] - 2026-03-09
### Added
- Sistema de autenticación con login/logout
- Variables de entorno AUTH_USERNAME y AUTH_PASSWORD
- Estadísticas (Total, Próximas, % Ocupación) solo visibles para admin
- Botón Admin/Salir en header
- Calendario público para todos los usuarios

## [1.9.3] - 2026-03-09
### Fixed
- Versión visible en móvil junto al título
- Reorganización del header con flexbox
- Badges de status siempre visibles

## [1.9.1] - 2026-03-09
### Fixed
- Campo source agregado a colección dias
- Días futuros marcados como cache_airbnb antes de sync

## [1.9.0] - 2026-03-09
### Added
- MongoDB como fuente principal de datos
- iCal sincroniza en background sin bloquear
- Eventos no presentes en iCal se marcan como source: cache_airbnb
- Badge "Cache" amarillo cuando MongoDB está conectado
- Puntito amarillo en días que vienen del caché
- Datos históricos (< hoy) no se modifican

## [1.8.0] - 2026-03-09
### Added
- Fallback a MongoDB cuando iCal falla
- Badge "Cache" en la UI cuando usa datos de respaldo
- Mejorar lógica de estado MongoDB (ping para verificar conexión)
- Conectar a MongoDB al inicializar el servicio

## [1.7.4] - 2026-03-09
### Fixed
- No marcar días libres como bloqueados
- Código anterior marcaba incorrectamente días después del checkout

## [1.7.1] - 2026-03-09
### Fixed
- Serialización de ObjectId a string para JSON
- Captura del resultado de bulk_write de eventos

## [1.7.0] - 2026-03-09
### Changed
- Refactorización: separar responsabilidades
- Servicios: airbnb_calendar.py y database.py
- Sincronización en background con threading

## [1.6.2] - 2026-03-09
### Fixed
- Llave única event_start + event_end en airbnb-dias

## [1.6.1] - 2026-03-09
### Performance
- Optimizar poblado de días con bulk operations

## [1.6.0] - 2026-03-09
### Added
- Colección 'dias' para calendario individual
- Cada día con llave única (año, mes, día)

## [1.5.2] - 2026-03-09
### Fixed
- Usar airbnb-db en lugar de tomi-db

## [1.5.1] - 2026-03-09
### Added
- Auditoría user_origin y user_agent en MongoDB

## [1.5.0] - 2026-03-09
### Added
- Caché MongoDB para reservaciones
- Colección airbnb-dias

## [1.4.1] - 2026-03-09
### Changed
- Eliminar variable ENABLE_MONGO_DB
- MongoDB se activa automáticamente si MONGODB_URI está configurado

## [1.4.0] - 2026-03-09
### Added
- Badges de estado para iCal y MongoDB
- Indicadores visuales de conexión en tiempo real

## [1.3.9] - 2026-03-08
### Fixed
- Archivos estáticos para Vercel

## [1.3.8] - 2026-03-08
### Fixed
- Compatibilidad uv/Vercel en pyproject.toml

## [1.3.7] - 2026-03-08
### Added
- Configuración para deploy en Vercel

## [1.3.3] - 2026-03-08
### Added
- UI móvil mejorada
- Franja continua para reservas

## [1.3.1] - 2026-03-08
### Fixed
- Entrada con franja azul, sin pelotita

## [1.3.0] - 2026-03-08
### Changed
- Rediseño completo de UI móvil

## [1.2.0] - 2026-03-08
### Added
- Calendario navegable con flechas
- Navegación entre meses

## [1.0.7] - 2026-03-08
### Added
- Links clickeables en días del calendario

## [1.0.6] - 2026-03-08
### Changed
- Estilo Airbnb para el calendario

## [1.0.5] - 2026-03-08
### Added
- Links a reservaciones de Airbnb

## [1.0.4] - 2026-03-08
### Added
- Versión dinámica desde pyproject.toml
- Nombre de propiedad desde configuración

## [1.0.3] - 2026-03-08
### Added
- Días del calendario con colores según estado

## [1.0.2] - 2026-03-08
### Changed
- Versión inicial publicada
