-- ============================================================================
-- SerpApi como fonte principal de preço — 30/12/2026
--
-- ADITIVA E COMPATÍVEL COM O CÓDIGO ATUAL: 4 colunas novas. Nenhuma linha é
-- apagada. O robô de antes continua funcionando depois deste SQL.
--
-- ORDEM DE IMPLANTAÇÃO: rodar ESTE arquivo ANTES do push do código novo. O
-- robô novo pede as colunas e quebraria (erro 400) sem elas.
--
-- EXECUÇÃO: 100% MANUAL, pelo usuário, no SQL Editor do Supabase. Pode ser
-- rodado inteiro: o resultado que aparece é o do BLOCO 4.
-- Desfazer: sql/serpapi_fonte_ROLLBACK.sql
-- ============================================================================


-- ----------------------------------------------------------------------------
-- BLOCO 1 — qual fonte consulta preço. Uma por vez: 'serpapi', 'fli' (reserva,
-- só trocando à mão) ou 'none' (nenhuma).
-- ----------------------------------------------------------------------------
alter table system_config
  add column if not exists price_source text not null default 'serpapi'
    check (price_source in ('serpapi', 'fli', 'none'));


-- ----------------------------------------------------------------------------
-- BLOCO 2 — marca a fonte de cada preço. Tudo o que já existe veio do `fli`,
-- que inclui voo com escala; o robô novo só lê as linhas da fonte em uso.
-- ----------------------------------------------------------------------------
alter table weekend_radar_grid    add column if not exists source text not null default 'fli';
alter table weekend_radar_reading add column if not exists source text not null default 'fli';


-- ----------------------------------------------------------------------------
-- BLOCO 3 — marca o alerta de voo direto. Nulo nos demais, e nos antigos.
-- ----------------------------------------------------------------------------
alter table alert_log add column if not exists source text;


-- ----------------------------------------------------------------------------
-- BLOCO 4 — verificação (só leitura).
-- ESPERADO: fonte = serpapi; grade_serpapi = 0; historico_serpapi = 0;
-- alertas_serpapi = 0; robo_insere = true; painel_sem_acesso = true.
-- ----------------------------------------------------------------------------
select
  (select price_source from system_config limit 1)                         as fonte,
  (select count(*) from weekend_radar_grid where source <> 'fli')          as grade_serpapi,
  (select count(*) from weekend_radar_reading where source <> 'fli')       as historico_serpapi,
  (select count(*) from alert_log where source is not null)                as alertas_serpapi,
  has_column_privilege('service_role', 'public.weekend_radar_reading', 'source', 'INSERT') as robo_insere,
  not has_table_privilege('anon', 'public.weekend_radar_reading', 'SELECT')
  and not has_table_privilege('authenticated', 'public.weekend_radar_reading', 'SELECT')   as painel_sem_acesso;
