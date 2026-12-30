-- ============================================================================
-- Site com o preço novo + avisos da janela de compra — 30/12/2026
--
-- ADITIVA E COMPATÍVEL COM O CÓDIGO ATUAL: 1 permissão de leitura, 3 colunas
-- com padrão e 1 tabela nova. Nenhuma linha é apagada ou alterada.
--
-- ORDEM: rodar ESTE arquivo ANTES do push. Sem ele, o site mostraria só o preço
-- da Travelpayouts, e o robô novo pararia (erro 400) por falta das colunas.
--
-- EXECUÇÃO: 100% MANUAL, pelo usuário, no SQL Editor do Supabase. Pode ser
-- rodado inteiro: o resultado que aparece é o do BLOCO 4. O ROLLBACK está no
-- fim, comentado de propósito, e só roda se você tirar os comentários.
-- ============================================================================


-- ----------------------------------------------------------------------------
-- BLOCO 1 — o site passa a LER os preços de voo por data (domingo e segunda).
-- Só leitura, só para quem está logado. São preços de mercado, sem dado de
-- usuário. Sem login, nada.
-- ----------------------------------------------------------------------------
alter table weekend_radar_grid enable row level security;
revoke all on weekend_radar_grid from anon, authenticated;
grant select on weekend_radar_grid to authenticated;
drop policy if exists "weekend_radar_grid_select_authenticated" on weekend_radar_grid;
create policy "weekend_radar_grid_select_authenticated"
  on weekend_radar_grid for select to authenticated
  using (auth.uid() is not null);


-- ----------------------------------------------------------------------------
-- BLOCO 2 — janela de compra, em dias antes do voo.
-- ----------------------------------------------------------------------------
alter table system_config
  add column if not exists buying_window_start_days       integer not null default 160,
  add column if not exists buying_window_last_notice_days integer not null default 90,
  add column if not exists buying_window_end_days         integer not null default 60;
alter table system_config drop constraint if exists system_config_buying_window_check;
alter table system_config add constraint system_config_buying_window_check
  check (buying_window_start_days > buying_window_last_notice_days
     and buying_window_last_notice_days >= buying_window_end_days
     and buying_window_end_days >= 0);


-- ----------------------------------------------------------------------------
-- BLOCO 3 — avisos já enviados. A chave garante um de cada tipo por perna e
-- usuário. O robô lê, inclui e, se o Telegram falhar, apaga para tentar de
-- novo. O painel não tem acesso.
-- ----------------------------------------------------------------------------
create table if not exists weekend_window_notice (
  leg_id  uuid not null references weekend_legs(id) on delete cascade,
  user_id uuid not null,
  kind    text not null check (kind in ('entry', 'last')),
  price   numeric not null,
  sent_at timestamptz not null default now(),
  primary key (leg_id, user_id, kind)
);
alter table weekend_window_notice enable row level security;
revoke all on weekend_window_notice from anon, authenticated, service_role;
grant select, insert, delete on weekend_window_notice to service_role;


-- ----------------------------------------------------------------------------
-- BLOCO 4 — verificação (só leitura).
-- ESPERADO: janela = 160/90/60; avisos = 0; e os outros cinco = true.
-- ----------------------------------------------------------------------------
select
  (select concat_ws('/', buying_window_start_days, buying_window_last_notice_days, buying_window_end_days)
     from system_config limit 1)                                                as janela,
  (select count(*) from weekend_window_notice)                                  as avisos,
  has_table_privilege('authenticated', 'public.weekend_radar_grid', 'SELECT')   as site_le_precos,
  not has_table_privilege('authenticated', 'public.weekend_radar_grid', 'INSERT,UPDATE,DELETE')
                                                                                as site_nao_altera,
  not has_table_privilege('anon', 'public.weekend_radar_grid', 'SELECT')        as sem_login_nao_le,
  (select bool_and(relrowsecurity) from pg_class
    where oid in ('public.weekend_radar_grid'::regclass, 'public.weekend_window_notice'::regclass))
                                                                                as rls_ligada,
  has_table_privilege('service_role', 'public.weekend_window_notice', 'INSERT')
  and not has_table_privilege('anon', 'public.weekend_window_notice', 'SELECT,INSERT,UPDATE,DELETE')
  and not has_table_privilege('authenticated', 'public.weekend_window_notice', 'SELECT,INSERT,UPDATE,DELETE')
                                                                                as avisos_so_do_robo;


-- ============================================================================
-- ROLLBACK (comentado). Reverta o código (git revert) e faça o push ANTES: o
-- robô novo pede as colunas. Apaga o registro dos avisos enviados: se a função
-- voltar depois, eles podem sair de novo.
-- ============================================================================
-- drop policy if exists "weekend_radar_grid_select_authenticated" on weekend_radar_grid;
-- revoke all on weekend_radar_grid from anon, authenticated;
-- drop table if exists weekend_window_notice;
-- alter table system_config drop constraint if exists system_config_buying_window_check;
-- alter table system_config
--   drop column if exists buying_window_start_days,
--   drop column if exists buying_window_last_notice_days,
--   drop column if exists buying_window_end_days;
