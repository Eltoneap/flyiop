-- ============================================================================
-- Radar só nas pernas pendentes + alerta NÃO CONFIRMADO (Fase 1) — 30/12/2026
--
-- ADITIVA E COMPATÍVEL COM O CÓDIGO ATUAL: 4 colunas com default e 1 tabela
-- nova. O robô de antes continua funcionando depois deste SQL.
--
-- ORDEM DE IMPLANTAÇÃO: rodar ESTE arquivo ANTES do push do código novo. O
-- robô novo pede as colunas e quebraria (erro 400) sem elas.
--
-- EXECUÇÃO: 100% MANUAL, pelo usuário, no SQL Editor do Supabase. Rodar
-- BLOCO A BLOCO (o SQL Editor só mostra o resultado do último comando).
-- Medida de sucesso (antes e depois): sql/radar_pendentes_medida.sql
-- Desfazer: sql/radar_pendentes_ROLLBACK.sql
-- ============================================================================


-- ----------------------------------------------------------------------------
-- BLOCO 1 — tetos diários. 48 (radar) + 24 (confirmação e lote) = 72/dia.
-- `radar_sweeps_per_day` fica no banco, sem uso pelo código novo.
-- ----------------------------------------------------------------------------
alter table system_config
  add column if not exists radar_daily_block_budget integer not null default 48,
  add column if not exists radar_blocks_per_round   integer not null default 8,
  add column if not exists live_daily_query_budget  integer not null default 24;


-- ----------------------------------------------------------------------------
-- BLOCO 2 — marca o alerta não confirmado. As linhas antigas ficam `false`
-- (todas foram alertas confirmados).
-- ----------------------------------------------------------------------------
alter table alert_log
  add column if not exists is_unconfirmed boolean not null default false;


-- ----------------------------------------------------------------------------
-- BLOCO 3 — histórico do radar, só das datas de pernas pendentes. Só inclusão:
-- o robô pode ler e inserir, nunca alterar nem apagar. Painel sem acesso.
-- ----------------------------------------------------------------------------
create table if not exists weekend_radar_reading (
  id bigint generated always as identity primary key,
  origin text not null,
  destination text not null,
  flight_date date not null,
  price numeric not null,
  currency text not null default 'BRL',
  swept_at timestamptz not null,
  unique (origin, destination, flight_date, swept_at)
);

alter table weekend_radar_reading enable row level security;
revoke all on weekend_radar_reading from anon, authenticated, service_role;
grant select, insert on weekend_radar_reading to service_role;


-- ----------------------------------------------------------------------------
-- BLOCO 4 — verificação (só leitura).
-- ESPERADO: radar = 48, por_rodada = 8, ao_vivo = 24; alertas_nao_confirmados
-- = 0; rls_ligada = true; robo_le = true; robo_insere = true;
-- robo_altera_ou_apaga = false; painel_sem_acesso = true.
-- ----------------------------------------------------------------------------
select
  (select radar_daily_block_budget from system_config limit 1)      as radar,
  (select radar_blocks_per_round from system_config limit 1)        as por_rodada,
  (select live_daily_query_budget from system_config limit 1)       as ao_vivo,
  (select count(*) from alert_log where is_unconfirmed)             as alertas_nao_confirmados,
  (select relrowsecurity from pg_class
    where oid = 'public.weekend_radar_reading'::regclass)           as rls_ligada,
  has_table_privilege('service_role', 'public.weekend_radar_reading', 'SELECT') as robo_le,
  has_table_privilege('service_role', 'public.weekend_radar_reading', 'INSERT') as robo_insere,
  has_table_privilege('service_role', 'public.weekend_radar_reading', 'UPDATE,DELETE,TRUNCATE')
                                                                    as robo_altera_ou_apaga,
  not has_table_privilege('anon', 'public.weekend_radar_reading', 'SELECT,INSERT,UPDATE,DELETE')
  and not has_table_privilege('authenticated', 'public.weekend_radar_reading', 'SELECT,INSERT,UPDATE,DELETE')
                                                                    as painel_sem_acesso;
