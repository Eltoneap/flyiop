-- ============================================================================
-- Medida de sucesso da Fase 1 (só leitura, não altera nada) — 30/12/2026
-- Rodar ANTES do push e 1x por dia nos 7 dias seguintes.
--
-- De todas as pernas pendentes ao alcance (até 305 dias), quantas têm preço do
-- radar ou da consulta ao vivo com menos de 24h e de 48h? A Travelpayouts não
-- conta. Esperado antes da mudança: perto de 0%.
-- ============================================================================
with hoje as (
  select (now() at time zone 'America/Sao_Paulo')::date as d
),
pend as (
  select distinct e.leg_id,
         case when e.direction = 'outbound' then e.outbound_date
              when e.current_variant = 'monday' then e.return_monday
              else e.return_sunday end as data_voo
  from weekend_leg_effective e
  where e.status = 'monitoring' and e.monitoring_active
    and e.outbound_date >= (select weekend_buying_cutoff_date from system_config limit 1)
),
visto as (
  select p.leg_id,
         greatest(l.radar_price_at,
                  (select max(h.checked_at) from weekend_leg_price_history h
                    where h.leg_id = p.leg_id and h.source = 'live')) as em
  from pend p
  join weekend_legs l on l.id = p.leg_id
  cross join hoje
  where p.data_voo between hoje.d and hoje.d + 305
)
select count(*)                                                as pendentes_no_alcance,
       count(*) filter (where em > now() - interval '24 hours') as com_menos_24h,
       round(100.0 * count(*) filter (where em > now() - interval '24 hours') / nullif(count(*), 0), 1) as pct_24h,
       count(*) filter (where em > now() - interval '48 hours') as com_menos_48h,
       round(100.0 * count(*) filter (where em > now() - interval '48 hours') / nullif(count(*), 0), 1) as pct_48h
from visto;
