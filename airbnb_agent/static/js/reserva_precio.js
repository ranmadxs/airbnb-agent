/**
 * Cálculo de comisión (%) a partir del precio neto y el valor bruto.
 *
 * Comisión (%) = (Bruto - Precio) / Bruto * 100
 *
 * Precio y Bruto son independientes: ambos se ingresan manualmente.
 * Comisiones por defecto del canal: Booking 15%, Airbnb 15,5%.
 */
const COMISION_POR_CANAL = { booking: 15, airbnb: 15.5 };

function comisionPorCanal(source) {
    const key = String(source || '').trim().toLowerCase();
    return Object.prototype.hasOwnProperty.call(COMISION_POR_CANAL, key)
        ? COMISION_POR_CANAL[key]
        : null;
}

function _numeroValido(value) {
    if (value === null || value === undefined) return null;
    if (typeof value === 'string' && value.trim() === '') return null;
    const numero = Number(value);
    return Number.isFinite(numero) ? numero : null;
}

function calcularComisionPorcentaje(bruto, precio) {
    const b = _numeroValido(bruto);
    const p = _numeroValido(precio);
    if (b === null || p === null || b <= 0 || p < 0 || p > b) return null;
    return Math.round(((b - p) / b) * 10000) / 100;
}

function calcularMontoComision(bruto, comision) {
    const b = _numeroValido(bruto);
    const c = _numeroValido(comision);
    if (b === null || c === null || b <= 0 || c < 0 || c > 100) return null;
    return Math.round((b * c) / 100);
}

function formatearCLP(monto) {
    const numero = Math.round(Number(monto));
    if (!Number.isFinite(numero)) return '';
    const signo = numero < 0 ? '-' : '';
    const entero = Math.abs(numero).toString().replace(/\B(?=(\d{3})+(?!\d))/g, '.');
    return signo + '$' + entero;
}
