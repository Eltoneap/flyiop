// Regras de docs/js/leg-price.js. Rodado por tests/test_leg_price.py, sem rede.
import {
  attachPrices, countWithoutPaid, formatBrl, isBelowCeiling, lastRobotRun, parseSearchState, resolveLegPrice, updatedCounts,
} from '../docs/js/leg-price.js';
import { googleFlightsDirectLink } from '../docs/js/flights-link.js';
import { legTravelDate } from '../docs/js/weekend-dates.js';

const NOW = new Date('2026-12-30T18:00:00Z'); // 15h em Brasília
const TODAY = '2026-12-30';
const WEEKEND = { outbound_date: '2027-07-02', return_sunday: '2027-07-04', return_monday: '2027-07-05' };
const hoursAgo = (h) => new Date(NOW.getTime() - h * 3600000).toISOString();
const row = (origin, destination, flight_date, price, hours, source = 'serpapi') =>
  ({ origin, destination, flight_date, price, swept_at: hoursAgo(hours), source });
const evening = { current_departure_time: '2027-07-02T19:00:00+00:00' }; // hora local do voo
const leg = (direction, extra = {}) => ({ direction, status: 'monitoring', price_ceiling: 300, ...extra });

function price(oneLeg, rows, weekend = WEEKEND, now = NOW, today = TODAY) {
  attachPrices([{ ...weekend, weekend_legs: [oneLeg] }], rows, today, now);
  return oneLeg.price;
}
function eq(actual, expected, label) {
  const [a, b] = [JSON.stringify(actual), JSON.stringify(expected)];
  if (a !== b) throw new Error(`${label}: veio ${a}, esperado ${b}`);
}

// SerpApi com menos de 24h ganha, mesmo de preço mais novo e mais barato.
let p = price(leg('outbound', { ...evening, current_price: 100, current_price_at: hoursAgo(1), current_airport: 'SDU' }),
  [row('GIG', 'BSB', '2027-07-02', 361, 3), row('SDU', 'BSB', '2027-07-02', 350, 3)]);
eq([p.best.price, p.best.airport, p.status.kind, p.status.title], [350, 'SDU', 'fresh', 'Atualizado hoje, 12:00'], 'serpapi nova');

// O caso real de 04/07: selo e filtro usam o preço novo, não o antigo.
const real = leg('return', { current_price: 750, current_price_at: hoursAgo(5), current_variant: 'sunday', price_ceiling: 400 });
price(real, [row('BSB', 'GIG', '2027-07-04', 361, 3)]);
eq([real.price.best.price, isBelowCeiling(real)], [361, true], 'caso 04/07');

// Com 24h ou mais, vale o mais recente de qualquer fonte.
p = price(leg('outbound', { ...evening, current_price: 500, current_price_at: hoursAgo(2) }), [row('GIG', 'BSB', '2027-07-02', 200, 24)]);
eq([p.best.price, p.status.kind, p.status.title], [500, 'old', 'Preço de hoje, de outra fonte'], 'outra fonte');
p = price(leg('outbound', { ...evening, current_price: 500, current_price_at: hoursAgo(80) }), [row('GIG', 'BSB', '2027-07-02', 200, 26)]);
eq([p.best.price, p.status], [200, { kind: 'old', title: 'Preço de ontem', detail: 'Confira no site antes de decidir' }], 'ontem');
p = price(leg('outbound'), [row('GIG', 'BSB', '2027-07-02', 200, 75)]);
eq(p.status.title, 'Preço de 3 dias atrás', 'dias atrás');
p = price(leg('outbound', { ...evening, current_price: 200, current_price_at: null }), []);
eq(p.status.title, 'Preço antigo, sem data', 'sem data');
// Linha antiga do fli nunca vira "Atualizado", e na ida nem conta: pode ser voo de manhã.
eq(price(leg('return'), [row('BSB', 'GIG', '2027-07-04', 200, 3, 'fli')]).status.kind, 'old', 'fli na volta');
// Ida: preço sem o filtro de 15h não aparece, seja qual for a idade.
for (const source of ['serpapi_sem_horario', 'fli']) {
  eq(price(leg('outbound'), [row('GIG', 'BSB', '2027-07-02', 200, 3, source)]).best, null, `ida ${source}`);
}
for (const [time, expected] of [['15:00', 500], ['23:30', 500], ['14:59', null], ['08:30', null], [null, null]]) {
  const one = leg('outbound', {
    current_price: 500, current_price_at: hoursAgo(2),
    current_departure_time: time && `2027-07-02T${time}:00+00:00`,
  });
  eq(price(one, []).best?.price ?? null, expected, `ida das ${time}`);
}
// Menos de 24h, mas de ontem.
p = price(leg('outbound'), [row('GIG', 'BSB', '2027-07-02', 200, 15.5)]);
eq(p.status.title, 'Atualizado ontem, 23:30', 'ontem com menos de 24h');

// Volta: só o domingo, nem que a segunda seja mais barata ou o preço salvo seja dela.
const monday = row('BSB', 'SDU', '2027-07-05', 90, 3);
p = price(leg('return'), [row('BSB', 'GIG', '2027-07-04', 361, 3), monday]);
eq([p.best.date, p.best.price], ['2027-07-04', 361], 'só domingo');
eq(price(leg('return', { current_price: 90, current_price_at: hoursAgo(1), current_variant: 'monday' }), [monday]).best, null, 'segunda não conta');

// Além de 305 dias: sem número, mesmo com preço antigo guardado.
const far = { outbound_date: '2027-11-26', return_sunday: '2027-11-28', return_monday: '2027-11-29' };
p = price(leg('outbound', { current_price: 100, current_price_at: hoursAgo(1) }), [row('GIG', 'BSB', '2027-11-26', 90, 1)], far);
eq([p.best, p.status], [null, { kind: 'none', title: 'Ainda sem preço', detail: 'Disponível a partir de 25/01' }], 'fora do alcance');
// Alcance exato: 31/10/2027 é o 305º dia.
const edge = { outbound_date: '2027-10-29', return_sunday: '2027-10-31', return_monday: '2027-11-01' };
eq(price(leg('return'), [row('BSB', 'GIG', '2027-10-31', 300, 1)], edge).best.price, 300, 'limite do alcance');
eq(price(leg('outbound'), []).status, { kind: 'none', title: 'Ainda sem preço', detail: '' }, 'ao alcance, sem preço');

// Data da volta: domingo; comprada, a do voo de verdade.
const flight = (iso) => ({ status: 'purchased', purchased_snapshot: { purchased_departure_time: iso } });
eq(legTravelDate(leg('return', { current_variant: 'monday' }), WEEKEND), '2027-07-04', 'a comprar');
eq(legTravelDate(leg('return', flight('2027-07-05T22:30:00+00:00')), WEEKEND), '2027-07-05', 'comprada na segunda');
eq(legTravelDate(leg('return', { status: 'purchased' }), WEEKEND), '2027-07-05', 'comprada sem voo registrado');

// Valor lançado num trecho só cobre o outro, se os dois foram comprados.
const bought = (direction, paid_price) => leg(direction, { status: 'purchased', paid_price });
const covered = (...legs) => {
  attachPrices([{ ...WEEKEND, weekend_legs: legs }], [], TODAY, NOW);
  return [legs.map((l) => l.paid_in), countWithoutPaid(legs)];
};
eq(covered(bought('outbound', 800), bought('return', null)), [[null, 'ida'], 0], 'lançado na ida');
eq(covered(bought('outbound', null), bought('return', 800)), [['volta', null], 0], 'lançado na volta');
eq(covered(bought('outbound', null), bought('return', null)), [[null, null], 2], 'sem valor');
eq(covered(bought('outbound', null), leg('return', { paid_price: 800 })), [[null, null], 1], 'outra não comprada');

// Contagem do topo de Compras.
const weekends = [
  { outbound_date: '2026-12-31', return_sunday: '2027-01-02', return_monday: '2027-01-03', weekend_legs: [leg('outbound')] },
  { ...WEEKEND, weekend_legs: [leg('outbound'), leg('return')] },
  { ...edge, weekend_legs: [leg('outbound', { status: 'purchased' }), leg('return', { status: 'dismissed' })] },
  { ...far, weekend_legs: [leg('outbound')] },
];
attachPrices(weekends, [row('GIG', 'BSB', '2027-07-02', 361, 3)], TODAY, NOW);
eq(updatedCounts(weekends, TODAY), { total: 2, updated: 1 }, 'contagem');
eq(isBelowCeiling(weekends[1].weekend_legs[0]), false, 'acima do teto');

// Estado da busca.
const state = (extra) => JSON.stringify({ month: '2026-12', queries: 8, last_sweep_at: hoursAgo(3), last_success_at: hoursAgo(3), ...extra });
eq(parseSearchState(state(), NOW), { lastSweepAt: hoursAgo(3), lastSearch: 'hoje, 12:00', ok: true, queries: 8, limit: 248 }, 'estado');
eq(parseSearchState(state({ last_success_at: hoursAgo(15) }), NOW).ok, false, 'última busca falhou');
eq(parseSearchState(state({ last_success_at: hoursAgo(25), last_sweep_at: hoursAgo(25) }), NOW).ok, false, 'busca parada');
eq(parseSearchState(state({ month: '2026-11' }), NOW).queries, 0, 'mês virou');
eq([parseSearchState('lixo'), parseSearchState('null')], [null, null], 'ilegível');

// Última execução: a mais recente das duas, ou a que houver.
eq([lastRobotRun(hoursAgo(14), hoursAgo(3), NOW), lastRobotRun(hoursAgo(1), hoursAgo(3), NOW)], ['hoje, 12:00', 'hoje, 14:00'], 'última execução');
eq([lastRobotRun(hoursAgo(3), null, NOW), lastRobotRun(null, null, NOW)], ['hoje, 12:00', null], 'só uma fonte');

eq([formatBrl(361), formatBrl('1234.5')], ['R$ 361,00', 'R$ 1.234,50'], 'reais');
// Link filtrado: os mesmos três exemplos de tests/test_links.py. O motor do
// macOS não tem o btoa que todo navegador tem.
globalThis.btoa ??= (text) => {
  const abc = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/';
  const bits = [...text].map((c) => c.charCodeAt(0).toString(2).padStart(8, '0')).join('');
  const out = bits.match(/.{1,6}/g).map((b) => abc[parseInt(b.padEnd(6, '0'), 2)]).join('');
  return out.padEnd(Math.ceil(out.length / 4) * 4, '=');
};
for (const [route, tfs] of [
  [['GIG', 'BSB', '2027-07-02'],
    'CBwQAhooEgoyMDI3LTA3LTAyKABAD0gXUABYF2oHCAESA0dJR3IHCAESA0JTQkABSAFwAYIBCwj___________8BmAEC'],
  [['SDU', 'BSB', '2027-07-02'],
    'CBwQAhooEgoyMDI3LTA3LTAyKABAD0gXUABYF2oHCAESA1NEVXIHCAESA0JTQkABSAFwAYIBCwj___________8BmAEC'],
  [['BSB', 'GIG', '2027-07-04'],
    'CBwQAhogEgoyMDI3LTA3LTA0KABqBwgBEgNCU0JyBwgBEgNHSUdAAUgBcAGCAQsI____________AZgBAg'],
]) {
  eq(googleFlightsDirectLink(...route), `https://www.google.com/travel/flights/search?tfs=${tfs}&hl=pt-BR&gl=BR&curr=BRL`, route.join(' '));
}

(globalThis.print ?? console.log)('OK');
