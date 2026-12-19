/**
 * Cálculos de precio neto, valor bruto y comisión (%) para reservas.
 *
 * Precio = Bruto * (1 - comisión/100)
 * Bruto  = Precio / (1 - comisión/100)
 *
 * Comisiones por defecto: Booking 15%, Airbnb 15,5%.
 */
const COMISION_POR_CANAL = { booking: 15, airbnb: 15.5 };

function comisionPorCanal(source) {
    const key = String(source || '').trim().toLowerCase();
    return Object.prototype.hasOwnProperty.call(COMISION_POR_CANAL, key)
        ? COMISION_POR_CANAL[key]
        : null;
}

function _comisionValida(comision) {
    if (comision === null || comision === undefined || comision === '') return null;
    const c = Number(comision);
    if (!Number.isFinite(c) || c < 0 || c >= 100) return null;
    return c;
}

function calcularBruto(precio, comision) {
    const c = _comisionValida(comision);
    const p = Number(precio);
    if (c === null || !Number.isFinite(p) || p <= 0) return null;
    return Math.round(p / (1 - c / 100));
}

function calcularPrecio(bruto, comision) {
    const c = _comisionValida(comision);
    const b = Number(bruto);
    if (c === null || !Number.isFinite(b) || b <= 0) return null;
    return Math.round(b * (1 - c / 100));
}

function calcularComisionPorcentaje(bruto, precio) {
    const b = Number(bruto);
    const p = Number(precio);
    if (!Number.isFinite(b) || !Number.isFinite(p) || b <= 0 || p < 0) return null;
    return Math.round(((b - p) / b) * 10000) / 100;
}
