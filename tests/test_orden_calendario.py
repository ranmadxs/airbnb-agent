"""Layout de tiras del calendario: carriles uniformes y sin cortes raros.

Estas pruebas son estructurales (el proyecto no tiene runner de JS): verifican
que el template conserve las piezas clave del layout acordado.
"""
from pathlib import Path


def _html():
    return (Path(__file__).resolve().parent.parent / "airbnb_agent" / "templates" / "calendar.html").read_text(encoding="utf-8")


def _css():
    return (Path(__file__).resolve().parent.parent / "airbnb_agent" / "static" / "css" / "style.css").read_text(encoding="utf-8")


def test_pildoras_visibles_orden_filtro():
    html = _html()
    idx = html.find("function pildorasVisibles")
    assert idx != -1
    bloque = html[idx:idx + 800]
    # Orden estable por calendario/filtro y corte por carriles visibles.
    assert "compararPorFiltro" in bloque
    assert "layout.visibles" in bloque or "lay.visibles" in bloque
    assert "ocultos" in bloque


def test_carril_en_fila_orden_filtro():
    html = _html()
    idx = html.find("function carrilEnFila")
    assert idx != -1
    bloque = html[idx:idx + 500]
    assert "eventosReservadosEnRango" in bloque
    assert "compararPorFiltro" in html


def test_layout_uniforme_para_todo_el_mes():
    """Una sola altura/pitch/top para que la tira no cambie entre días."""
    html = _html()
    assert "layoutBandasMes" in html
    idx = html.find("function calcularLayoutBandas")
    assert idx != -1
    bloque = html[idx:idx + 2400]
    assert "maxCarriles" in bloque
    assert "visibles" in bloque
    assert "pitch" in bloque
    # La píldora usa el layout, no un top fijo por celda.
    idx_pill = html.find("function construirPildora")
    bloque_pill = html[idx_pill:idx_pill + 1800]
    assert "layout.top0" in bloque_pill
    assert "layout.pitch" in bloque_pill
    assert "pill.style.height" in bloque_pill


def test_grande_eliminado_y_sin_herencia_por_celda():
    """Ya no hay tiras 'grande' ni compensaciones de altura día a día."""
    html = _html()
    assert "grande: solo" not in html
    assert "dataset.heredado" not in html
    assert "marginTop" not in html


def test_checkout_con_gradiente():
    """El día de checkout (fin) lleva gradiente suave para la terminación."""
    html = _html()
    idx = html.find("function construirPildora")
    assert idx != -1
    bloque = html[idx:idx + 2500]
    assert "linear-gradient" in bloque and "color-mix" in bloque


def test_continuacion_no_cruza_la_semana():
    """Lunes y domingo llevan punta redondeada; la tira no se derrama."""
    html = _html()
    idx = html.find("function restaurarPildoras")
    assert idx != -1
    bloque = html[idx:idx + 2000]
    assert "!esLunes" in bloque
    assert "!esDomingo" in bloque


def test_etiqueta_al_inicio_de_cada_semana():
    """Una tira que viene de la semana anterior se vuelve a identificar."""
    html = _html()
    idx = html.find("function restaurarPildoras")
    assert idx != -1
    bloque = html[idx:idx + 2000]
    assert "esLunes" in bloque
    assert "primeraVez" in bloque


def test_overflow_con_chip_mas_n():
    """Con más carriles que los visibles se muestra +N, no una lista apretada."""
    html = _html()
    assert "band-more" in html
    assert "ocultos.length" in html
    assert "abrirDrawerMultiReservas(cell.dataset.date" in html
    assert ".band-more" in _css()


def test_sin_modo_lista_para_reservas():
    """Las reservas ya no cambian a una lista inline con 3+ el mismo día."""
    html = _html()
    assert "eventosEseDia.length >= 3" not in html
    assert "expanded-day" not in html.split("function marcarDias")[1].split("PASO 2b")[0]


def test_nombre_admin_usa_tira_continua_y_celda_angosta():
    """El admin ve el nombre: sobre la tira si sigue, o solo y centrado."""
    html = _html()
    idx = html.find("function construirPildora")
    assert idx != -1
    bloque = html[idx:html.find("function pildorasVisibles", idx)]
    assert "etiquetaLarga" in bloque
    assert "label-largo" in bloque
    assert "soloNombre" in bloque
    assert "pill-solo-nombre" in bloque
    assert "nombreMax" in bloque
    assert "anchoCelda" in bloque

    css = _css()
    assert ".day-cell.multi-band .pill.label-largo .pill-name" in css
    assert ".day-cell.multi-band .pill.pill-solo-nombre" in css


def test_reajuste_bandas_al_cambiar_ancho():
    """Si la grilla cambia de ancho, las etiquetas se recalculan."""
    html = _html()
    assert "new ResizeObserver" in html
    assert "observarAnchoCalendario" in html
    assert "reajustarBandasAlCambiarAncho" in html
    assert "restaurarPildoras(cell)" in html


def test_nombre_sin_tope_fijo_de_caracteres():
    """El nombre se corta por ancho de franja, no por una regla fija."""
    html = _html()
    assert "substring(0, 4) + '...'" not in html
    assert "substring(0, largo)" not in html
    assert "Math.min(360" not in html

    css = _css()
    assert "max-width: 220px" not in css
    assert "max-width: 140px" not in css


def test_conteos_ceden_ante_nombre_completo():
    """Si el nombre cabe sin insignias, se ocultan para no cortarlo."""
    html = _html()
    assert "nombreMaxSinConteos" in html
    assert "countsEls.forEach(el => el.remove())" in html
    assert "nameEl.scrollWidth <= maxSin + 1" in html
