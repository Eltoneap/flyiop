// Regras de docs/js/leg-price.js. Rodado por tests/test_leg_price.py, sem rede.
import {
  attachPrices, formatBrl, isBelowCeiling, lastRobotRun, parseSearchState, resolveLegPrice, updatedCounts,
} from '../docs/js/leg-price.js';

const NOW = new Date('2026-12-30T18:00:00Z'); // 15h em Brasília
const TODAY = '2026-12-30';
const WEEKEND = { outbound_date: '2027-07-02', return_sunday: '2027-07-04', return_monday: '2027-07-05' };
const hoursAgo = (h) => new Date(NOW.getTime() - h * 3600000).toISOString();
const row = (origin, destination, flight_date, price, hours, source = 'serpapi') =>
  ({ origin, destination, flight_date, price, swept_at: hoursAgo(hours), source });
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
let p = price(leg('outbound', { current_price: 100, current_price_at: hoursAgo(1), current_airport: 'SDU' }),
  [row('GIG', 'BSB', '2027-07-02', 361, 3), row('SDU', 'BSB', '2027-07-02', 350, 3)]);
eq([p.best.price, p.best.airport, p.status.kind, p.status.title], [350, 'SDU', 'fresh', 'Atualizado hoje, 12:00'], 'serpapi nova');

// O caso real de 04/07: selo e filtro usam o preço novo, não o antigo.
const real = leg('return', { current_price: 750, current_price_at: hoursAgo(5), current_variant: 'sunday', price_ceiling: 400 });
price(real, [row('BSB', 'GIG', '2027-07-04', 361, 3)]);
eq([real.price.best.price, isBelowCeiling(real)], [361, true], 'caso 04/07');

// Com 24h ou mais, vale o mais recente de qualquer fonte.
p = price(leg('outbound', { current_price: 500, current_price_at: hoursAgo(2) }), [row('GIG', 'BSB', '2027-07-02', 200, 24)]);
eq([p.best.price, p.status.kind, p.status.title], [500, 'old', 'Preço de hoje, de outra fonte'], 'outra fonte');
p = price(leg('outbound', { current_price: 500, current_price_at: hoursAgo(80) }), [row('GIG', 'BSB', '2027-07-02', 200, 26)]);
eq([p.best.price, p.status], [200, { kind: 'old', title: 'Preço de ontem', detail: 'Confira no site antes de decidir' }], 'ontem');
p = price(leg('outbound'), [row('GIG', 'BSB', '2027-07-02', 200, 75)]);
eq(p.status.title, 'Preço de 3 dias atrás', 'dias atrás');
p = price(leg('outbound', { current_price: 200, current_price_at: null }), []);
eq(p.status.title, 'Preço antigo, sem data', 'sem data');
// Linha antiga do fli na grade nunca vira "Atualizado".
eq(price(leg('outbound'), [row('GIG', 'BSB', '2027-07-02', 200, 3, 'fli')]).status.kind, 'old', 'fli');
// Menos de 24h, mas de ontem.
p = price(leg('outbound'), [row('GIG', 'BSB', '2027-07-02', 200, 15.5)]);
eq(p.status.title, 'Atualizado ontem, 23:30', 'ontem com menos de 24h');

// Volta: os dois dias, o mais barato vale.
p = price(leg('return'), [row('BSB', 'GIG', '2027-07-04', 361, 3), row('BSB', 'SDU', '2027-07-05', 290, 3)]);
eq([p.best.date, p.best.price, p.days.map((d) => d.option.price)], ['2027-07-05', 290, [361, 290]], 'dom e seg');
// Um dia novo e outro velho: só o novo mostra preço, para não haver duas idades.
p = price(leg('return'), [row('BSB', 'GIG', '2027-07-04', 100, 50), row('BSB', 'GIG', '2027-07-05', 290, 3)]);
eq([p.best.price, p.days[0].option, p.status.kind], [290, null, 'fresh'], 'idades diferentes');

// Além de 305 dias: sem número, mesmo com preço antigo guardado.
const far = { outbound_date: '2027-11-26', return_sunday: '2027-11-28', return_monday: '2027-11-29' };
p = price(leg('outbound', { current_price: 100, current_price_at: hoursAgo(1) }), [row('GIG', 'BSB', '2027-11-26', 90, 1)], far);
eq([p.best, p.status], [null, { kind: 'none', title: 'Ainda sem preço', detail: 'Disponível a partir de 25/01' }], 'fora do alcance');
// Alcance exato: 31/10/2027 é o 305º dia; a segunda ainda não entrou.
const edge = { outbound_date: '2027-10-29', return_sunday: '2027-10-31', return_monday: '2027-11-01' };
p = price(leg('return'), [row('BSB', 'GIG', '2027-10-31', 300, 1)], edge);
eq([p.best.price, p.days.map((d) => d.availableFrom)], [300, [null, '2026-12-31']], 'limite do alcance');
eq(price(leg('outbound'), []).status, { kind: 'none', title: 'Ainda sem preço', detail: '' }, 'ao alcance, sem preço');

// Domingo já passou: sobra a segunda.
p = price(leg('return'), [row('BSB', 'GIG', '2027-07-04', 100, 1), row('BSB', 'GIG', '2027-07-05', 290, 1)], WEEKEND, NOW, '2027-07-05');
eq(p.days.map((d) => d.date), ['2027-07-05'], 'domingo passou');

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
(globalThis.print ?? console.log)('OK');
