-- ============================================================================
-- ROLLBACK de sql/radar_pendentes.sql
--
-- PRÉ-REQUISITO: reverter (git revert) o código da Fase 1 e fazer o push ANTES.
-- O robô novo pede estas colunas e quebraria sem elas.
--
-- ATENÇÃO: o BLOCO 2 APAGA o histórico do radar e não tem volta. Rode o
-- BLOCO 1 antes e use "Download CSV" no resultado, se quiser guardar.
--
-- Perde-se também a marca de quais alertas eram não confirmados: eles passam a
-- contar como alerta comum no intervalo de repetição (até 3 dias).
--
-- EXECUÇÃO: 100% MANUAL, no SQL Editor, bloco a bloco.
-- ============================================================================


-- ----------------------------------------------------------------------------
-- BLOCO 1 — exportação (só leitura).
-- ----------------------------------------------------------------------------
select * from weekend_radar_reading order by swept_at, origin, destination, flight_date;


-- ----------------------------------------------------------------------------
-- BLOCO 2 — remove a tabela e as 4 colunas, e o estado novo do robô.
-- ----------------------------------------------------------------------------
drop table if exists weekend_radar_reading;
alter table alert_log drop column if exists is_unconfirmed;
alter table system_config
  drop column if exists radar_daily_block_budget,
  drop column if exists radar_blocks_per_round,
  drop column if exists live_daily_query_budget;
delete from bot_state where key in ('radar_round_state', 'live_query_budget');


-- ----------------------------------------------------------------------------
-- BLOCO 3 — verificação. ESPERADO: colunas_restantes = 0, tabela_existe = false.
-- ----------------------------------------------------------------------------
select
  (select count(*) from information_schema.columns
    where table_schema = 'public'
      and (table_name, column_name) in (
        ('system_config', 'radar_daily_block_budget'), ('system_config', 'radar_blocks_per_round'),
        ('system_config', 'live_daily_query_budget'), ('alert_log', 'is_unconfirmed')))
                                                          as colunas_restantes,
  to_regclass('public.weekend_radar_reading') is not null as tabela_existe;
