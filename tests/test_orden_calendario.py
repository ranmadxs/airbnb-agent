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
    bloque_pill = html[idx_pill:html.find("function pildorasVisibles", idx_pill)]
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


def test_continuacion_corta_recta_en_borde_de_semana_o_mes():
    """Una reserva que sigue en otra semana/mes termina e inicia recta.

    Solo el inicio real (check-in) y el final real (checkout) llevan punta
    redondeada. Domingo/lunes y el último/primer día del mes son bordes de
    corte: la tira llega hasta el borde de la celda sin redondear.
    """
    html = _html()
    idx = html.find("function restaurarPildoras")
    assert idx != -1
    bloque = html[idx:html.find("function marcarDias", idx)]
    assert "const esPrimerDiaMes = dNum === 1;" in bloque
    assert "const esUltimoDiaMes = diaMas1.slice(0, 7) !== dia.slice(0, 7);" in bloque
    assert "const vieneDeAntes = ev.start < dia;" in bloque
    assert "const sigueDespues = diaMas1 <= ev.end;" in bloque
    assert "const cortaIzq = vieneDeAntes && (esLunes || esPrimerDiaMes);" in bloque
    assert "const cortaDer = sigueDespues && (esDomingo || esUltimoDiaMes);" in bloque
    # Las continuaciones normales dentro de la misma fila siguen unidas.
    assert "izq: vieneDeAntes && !cortaIzq," in bloque
    assert "der: sigueDespues && !cortaDer," in bloque
    assert "corteIzq: cortaIzq," in bloque
    assert "corteDer: cortaDer," in bloque
    assert "!esLunes" not in bloque
    assert "!esDomingo" not in bloque

    idx_pill = html.find("function construirPildora")
    bloque_pill = html[idx_pill:html.find("function pildorasVisibles", idx_pill)]
    assert "corte-izq" in bloque_pill
    assert "corte-der" in bloque_pill


def test_bordes_de_corte_son_rectos_y_a_tope_de_celda_en_css():
    css = _css()
    for selector in (
        ".day-cell.multi-band .pill.corte-izq",
        ".day-cell.multi-band .pill.corte-der",
    ):
        assert selector in css
    idx_izq = css.find(".day-cell.multi-band .pill.corte-izq")
    bloque_izq = css[idx_izq:idx_izq + 260]
    assert "left: 0" in bloque_izq
    assert "border-top-left-radius: 0" in bloque_izq
    assert "border-bottom-left-radius: 0" in bloque_izq
    idx_der = css.find(".day-cell.multi-band .pill.corte-der")
    bloque_der = css[idx_der:idx_der + 260]
    assert "right: 0" in bloque_der
    assert "border-top-right-radius: 0" in bloque_der
    assert "border-bottom-right-radius: 0" in bloque_der


def test_traspaso_mismo_dia_y_color_comparte_carril():
    """Check-out + check-in el mismo día del mismo establecimiento comparten fila."""
    html = _html()
    idx = html.find("function traspasanMismoDia")
    assert idx != -1
    bloque = html[idx:html.find("function asignarCarriles", idx)]
    assert "a.end === b.start" in bloque
    assert "b.end === a.start" in bloque
    assert "mismo color" in bloque.lower() or "color" in bloque
    assert "a.start < a.end" in bloque and "b.start < b.end" in bloque
    assert "mismoEstablecimiento(a, b)" in bloque

    idx_mismo = html.find("function mismoEstablecimiento")
    assert idx_mismo != -1
    bloque_mismo = html[idx_mismo:html.find("function traspasanMismoDia", idx_mismo)]
    assert "alojamiento_id" in bloque_mismo
    assert "calendario_id" in bloque_mismo
    assert "colorDeEvento" in bloque_mismo

    idx_asig = html.find("function asignarCarriles")
    bloque_asig = html[idx_asig:html.find("function carrilEnFila", idx_asig)]
    assert "traspasanMismoDia" in bloque_asig
    assert "function solapa" in bloque_asig


def test_pildoras_de_traspaso_reparten_1_3_y_2_3():
    html = _html()
    idx = html.find("function restaurarPildoras")
    bloque = html[idx:html.find("function marcarDias", idx)]
    assert "finTurno" in bloque
    assert "inicioTurno" in bloque
    assert "finEnTraspaso" in bloque

    idx_pill = html.find("function construirPildora")
    bloque_pill = html[idx_pill:html.find("function pildorasVisibles", idx_pill)]
    assert "fin-turno" in bloque_pill
    assert "inicio-turno" in bloque_pill
    assert "fraccionFinal" in bloque_pill
    assert "1 / 3" in bloque_pill
    assert "margenTraspaso" in bloque_pill
    assert "sinConteosTurno" in bloque_pill


def test_css_traspaso_1_3_fin_y_2_3_inicio():
    css = _css()
    idx_fin = css.find(".day-cell.multi-band .pill.fin-turno")
    assert idx_fin != -1
    bloque_fin = css[idx_fin:idx_fin + 180]
    assert "right: 66.666%" in bloque_fin
    idx_ini = css.find(".day-cell.multi-band .pill.inicio-turno")
    assert idx_ini != -1
    bloque_ini = css[idx_ini:idx_ini + 180]
    assert "left: 33.333%" in bloque_ini
    # Debe ganarle al checkout normal (75%).
    assert css.find(".day-cell.multi-band .pill.fin {") < idx_fin


def test_eventos_finalizados_se_ven_grises_y_opacos():
    """Reservas con checkout anterior a hoy mantienen su color base atenuado."""
    html = _html()
    idx = html.find("function restaurarPildoras")
    assert idx != -1
    bloque = html[idx:html.find("function marcarDias", idx)]
    assert "const hoy = todayStr;" in bloque
    assert "const esFinalizada = (ev.end || '') < hoy;" in bloque
    assert "finalizada: esFinalizada," in bloque

    idx_pill = html.find("function construirPildora")
    bloque_pill = html[idx_pill:html.find("function pildorasVisibles", idx_pill)]
    assert "(f.finalizada ? ' finalizada' : '')" in bloque_pill

    css = _css()
    idx_css = css.find(".day-cell.multi-band .pill.finalizada")
    assert idx_css != -1
    bloque_css = css[idx_css:idx_css + 220]
    assert "opacity:" in bloque_css
    assert "grayscale(" in bloque_css


def test_logos_solo_al_inicio_y_en_cambio_de_mes_y_nombre_al_iniciar_semana():
    """Los logos van solo al inicio real o al cambiar de mes si la reserva cruza mes.

    El nombre sí se repite al empezar la semana (lunes), como antes, para
    identificar la tira en la nueva fila; los logos no se repiten ahí ni en el
    checkout de una reserva que empieza y termina el mismo mes.
    """
    html = _html()
    idx = html.find("function restaurarPildoras")
    assert idx != -1
    bloque = html[idx:html.find("function marcarDias", idx)]
    assert "const esLunes = dow === 1;" in bloque
    assert "const mesInicio = (ev.start || '').slice(0, 7);" in bloque
    assert "const mesFin = (ev.end || '').slice(0, 7);" in bloque
    assert "const cruzaMes = mesInicio !== mesFin;" in bloque
    assert "const mostrarLogos = esInicio || (esPrimerDiaMes && cruzaMes);" in bloque
    assert "const primeraVez = mostrarLogos || esLunes;" in bloque
    assert "conLogos: mostrarLogos," in bloque
    assert "primeraVez = esInicio || esPrimerDiaMes || esLunes" not in bloque
    # esLunes se conserva para el corte visual y para repetir el nombre.
    assert "cortaIzq = vieneDeAntes && (esLunes || esPrimerDiaMes)" in bloque


def test_logos_condicionados_por_con_logos_en_construir_pildora():
    """Al repetir el nombre por cambio de semana se omiten logos y se gana ancho."""
    html = _html()
    idx = html.find("function construirPildora")
    assert idx != -1
    bloque = html[idx:html.find("function pildorasVisibles", idx)]
    assert "const conLogos = f.conLogos !== false;" in bloque
    assert "const canalLogo = conLogos ? channelLogoUrl(canalSource) : '';" in bloque
    assert "const logo = conLogos ? calLogoUrl(cal) : '';" in bloque
    assert "const logosHtml =" in bloque


def test_etiqueta_larga_tambien_para_publico_sin_login():
    """El público deslogueado también necesita ancho para los contadores."""
    html = _html()
    idx = html.find("function construirPildora")
    assert idx != -1
    bloque = html[idx:html.find("function pildorasVisibles", idx)]
    assert "const etiquetaLarga = f.etiqueta === 'full' && f.der;" in bloque
    assert "(isAdmin || f.solo)" not in bloque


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


def test_pildora_angosta_conserva_logos_de_canal_y_alojamiento():
    """La tira en celda angosta puede priorizar el nombre, pero no pierde logos."""
    html = _html()
    idx = html.find("if (soloNombre) {")
    assert idx != -1
    fin = html.find("} else {", idx)
    assert fin != -1
    bloque = html[idx:fin]
    assert "pill-solo-nombre" in bloque
    assert "logosHtml" in bloque
    assert "pill-name" in bloque

    idx_logos = html.find("const logosHtml =")
    assert idx_logos != -1
    bloque_logos = html[idx_logos:html.find("let etiqueta", idx_logos)]
    assert "canalLogo" in bloque_logos
    assert "pill-canal-logo" in bloque_logos
    assert "logo" in bloque_logos
    assert "pill-logo" in bloque_logos
