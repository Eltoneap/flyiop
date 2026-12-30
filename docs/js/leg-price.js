// O preço atual de cada perna (30/12/2026). Regra única de Compras e Dashboard:
// número, cor, selo, filtros e listas leem daqui, nunca de current_price.
//
// - SerpApi (só voo direto) se tiver menos de 24h; senão, o preço mais recente
//   de qualquer fonte.
// - Volta: vale o mais barato entre domingo e segunda.
// - Data além do alcance da busca (305 dias): nenhum preço, nem antigo.

import { todaySaoPaulo } from './weekend-dates.js';

// Primeiro fim de semana de compra real (decisão de 28/07/2026).
export const BUYING_CUTOFF_DATE = '2027-01-29';
const REACH_DAYS = 305; // RADAR_WINDOW_DAYS em src/radar_check.py
const FRESH_MS = 24 * 3600000;
const SERPAPI_MONTHLY_LIMIT = 248; // mesmo valor de src/serpapi_check.py

const BRL = new Intl.NumberFormat('pt-BR', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const SP_TIME = new Intl.DateTimeFormat('pt-BR', {
  timeZone: 'America/Sao_Paulo', hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
});

export function formatBrl(value) {
  return `R$ ${BRL.format(Number(value))}`;
}

function formatDayMonth(iso) {
  return `${iso.slice(8, 10)}/${iso.slice(5, 7)}`;
}

function addDays(iso, days) {
  return new Date(Date.parse(`${iso}T00:00:00Z`) + days * 86400000).toISOString().slice(0, 10);
}

function calendarDaysAgo(at, now) {
  return Math.round((Date.parse(todaySaoPaulo(now)) - Date.parse(todaySaoPaulo(new Date(at)))) / 86400000);
}

// 'hoje, 12:40', 'ontem, 23:23' ou '28/12, 07:23', no horário de Brasília.
export function formatWhen(at, now = new Date()) {
  const ago = calendarDaysAgo(at, now);
  const day = ago === 0 ? 'hoje' : ago === 1 ? 'ontem' : formatDayMonth(todaySaoPaulo(new Date(at)));
  return `${day}, ${SP_TIME.format(new Date(at))}`;
}

function cheapest(options) {
  return options.reduce((min, o) => (min === null || o.price < min.price ? o : min), null);
}

function timeOf(option) {
  return option.at ? Date.parse(option.at) : 0;
}

// O único aviso da perna. `kind`: 'fresh' (verde), 'old' (amarelo), 'none' (cinza).
function priceStatus(shown, isFresh, now, availableFrom) {
  if (!shown.length) {
    return {
      kind: 'none', title: 'Ainda sem preço',
      detail: availableFrom ? `Disponível a partir de ${formatDayMonth(availableFrom)}` : '',
    };
  }
  // A idade do mais antigo entre os preços à mostra: nunca promete demais.
  const oldest = shown.reduce((a, b) => (timeOf(b) < timeOf(a) ? b : a));
  if (isFresh) return { kind: 'fresh', title: `Atualizado ${formatWhen(oldest.at, now)}`, detail: '' };

  const ago = oldest.at ? calendarDaysAgo(oldest.at, now) : null;
  const title = ago === null ? 'Preço antigo, sem data'
    : ago <= 0 ? 'Preço de hoje, de outra fonte'
    : ago === 1 ? 'Preço de ontem' : `Preço de ${ago} dias atrás`;
  return { kind: 'old', title, detail: 'Confira no site antes de decidir' };
}

// { best, days, status }
// - best: { date, airport, price, at } ou null;
// - days: uma entrada por data de viagem possível, com `option` (o preço dessa
//   data) ou null, e `availableFrom` quando está além do alcance.
export function resolveLegPrice(leg, weekend, gridByKey, today, now = new Date()) {
  const outbound = leg.direction === 'outbound';
  const dates = outbound ? [weekend.outbound_date] : [weekend.return_sunday, weekend.return_monday];
  const upcoming = dates.filter((d) => d >= today);
  const days = upcoming.length ? upcoming : dates;
  const reachable = days.filter((d) => addDays(d, -REACH_DAYS) <= today);

  const options = [];
  for (const date of reachable) {
    for (const airport of ['GIG', 'SDU']) {
      const row = gridByKey.get(outbound ? `${airport}|BSB|${date}` : `BSB|${airport}|${date}`);
      if (row) {
        options.push({ date, airport, price: Number(row.price), at: row.swept_at, serpapi: row.source === 'serpapi' });
      }
    }
  }
  if (leg.current_price != null) {
    const date = outbound ? weekend.outbound_date
      : leg.current_variant === 'monday' ? weekend.return_monday : weekend.return_sunday;
    if (reachable.includes(date)) {
      options.push({
        date, airport: leg.current_airport || 'GIG', price: Number(leg.current_price),
        at: leg.current_price_at ?? null, serpapi: false,
      });
    }
  }

  const fresh = options.filter((o) => o.serpapi && now.getTime() - timeOf(o) < FRESH_MS);
  const latest = Math.max(...options.map(timeOf));
  const pool = fresh.length ? fresh : options.filter((o) => timeOf(o) === latest);

  const dayEntries = days.map((date) => ({
    date,
    option: cheapest(pool.filter((o) => o.date === date)),
    availableFrom: reachable.includes(date) ? null : addDays(date, -REACH_DAYS),
  }));
  const shown = dayEntries.map((d) => d.option).filter(Boolean);
  return {
    best: cheapest(shown),
    days: dayEntries,
    status: priceStatus(shown, fresh.length > 0, now, reachable.length ? null : dayEntries[0].availableFrom),
  };
}

export function attachPrices(weekends, gridRows, today, now = new Date()) {
  const gridByKey = new Map(gridRows.map((r) => [`${r.origin}|${r.destination}|${r.flight_date}`, r]));
  for (const weekend of weekends) {
    for (const leg of weekend.weekend_legs || []) {
      leg.price = resolveLegPrice(leg, weekend, gridByKey, today, now);
    }
  }
}

export function isBelowCeiling(leg) {
  return leg.status === 'monitoring' && leg.price.best != null && leg.price.best.price <= Number(leg.price_ceiling);
}

// Pernas que a busca cobre hoje (a comprar, a partir do corte, dentro do
// alcance) e quantas têm preço com menos de 24h.
export function updatedCounts(weekends, today) {
  const legs = weekends
    .filter((w) => w.outbound_date >= BUYING_CUTOFF_DATE)
    .flatMap((w) => w.weekend_legs || [])
    .filter((leg) => leg.status === 'monitoring'
      && leg.price.days.some((d) => d.date >= today && !d.availableFrom));
  return { total: legs.length, updated: legs.filter((leg) => leg.price.status.kind === 'fresh').length };
}

// Estado gravado por src/serpapi_check.py em bot_state. null = sem leitura.
export function parseSearchState(value, now = new Date()) {
  let state;
  try {
    state = JSON.parse(value);
  } catch {
    return null;
  }
  if (!state || typeof state !== 'object') return null;
  return {
    lastSweepAt: state.last_sweep_at ?? null,
    lastSearch: state.last_sweep_at ? formatWhen(state.last_sweep_at, now) : null,
    // Falhou, ou há mais de 24h sem busca que desse certo.
    ok: !!state.last_success_at && state.last_success_at === state.last_sweep_at
      && now.getTime() - Date.parse(state.last_success_at) < FRESH_MS,
    queries: state.month === todaySaoPaulo(now).slice(0, 7) ? Number(state.queries) || 0 : 0,
    limit: SERPAPI_MONTHLY_LIMIT,
  };
}

// ---------- leitura do banco ----------

// Falha suave: sem a grade, sobra o preço da Travelpayouts, com o aviso certo.
export async function loadPriceGrid(supabase, weekends, today) {
  const dates = [...new Set(weekends.flatMap((w) => [w.outbound_date, w.return_sunday, w.return_monday]))]
    .filter((d) => d >= today);
  if (!dates.length) return [];
  const { data, error } = await supabase
    .from('weekend_radar_grid')
    .select('origin, destination, flight_date, price, swept_at, source')
    .in('flight_date', dates);
  if (error) console.error('Erro ao carregar os preços da SerpApi:', error);
  return data || [];
}

// Rodadas extras do dia não passam pela Travelpayouts: vale a mais recente entre
// ela e a busca da SerpApi.
export function lastRobotRun(travelpayoutsAt, sweepAt, now = new Date()) {
  const times = [travelpayoutsAt, sweepAt].filter(Boolean).sort((a, b) => Date.parse(b) - Date.parse(a));
  return times.length ? formatWhen(times[0], now) : null;
}

export async function loadSearchState(supabase) {
  const { data, error } = await supabase.from('bot_state').select('value').eq('key', 'serpapi_state').limit(1);
  if (error) console.error('Erro ao carregar o estado da busca:', error);
  return data && data[0] ? parseSearchState(data[0].value) : null;
}
