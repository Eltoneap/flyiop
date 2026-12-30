-- ============================================================================
-- ROLLBACK de sql/serpapi_fonte.sql
--
-- PARA SÓ TROCAR DE FONTE, NÃO RODE ISTO. Basta:
--   update system_config set price_source = 'none', updated_at = now();  -- para tudo
--   update system_config set price_source = 'fli',  updated_at = now();  -- volta ao fli
--
-- PRÉ-REQUISITO: reverter (git revert) o código da SerpApi e fazer o push ANTES.
-- O robô novo pede estas colunas e quebraria sem elas.
--
-- ATENÇÃO: o BLOCO 2 APAGA os preços da SerpApi e não tem volta. Sem a coluna
-- `source`, eles se misturariam aos do `fli`, que incluem voo com escala. Rode o
-- BLOCO 1 antes e use "Download CSV" no resultado, se quiser guardar.
--
-- O contador de consultas do mês (bot_state, chave serpapi_state) FICA: apagá-lo
-- zeraria a conta do mês se a SerpApi voltasse.
--
-- EXECUÇÃO: 100% MANUAL, no SQL Editor, bloco a bloco.
-- ============================================================================


-- ----------------------------------------------------------------------------
-- BLOCO 1 — exportação (só leitura).
-- ----------------------------------------------------------------------------
select * from weekend_radar_reading where source = 'serpapi'
order by swept_at, origin, destination, flight_date;


-- ----------------------------------------------------------------------------
-- BLOCO 2 — apaga os preços da SerpApi e remove as 4 colunas.
-- ----------------------------------------------------------------------------
delete from weekend_radar_reading where source = 'serpapi';
delete from weekend_radar_grid    where source = 'serpapi';
alter table weekend_radar_reading drop column if exists source;
alter table weekend_radar_grid    drop column if exists source;
alter table alert_log             drop column if exists source;
alter table system_config         drop column if exists price_source;


-- ----------------------------------------------------------------------------
-- BLOCO 3 — verificação. ESPERADO: colunas_restantes = 0.
-- ----------------------------------------------------------------------------
select count(*) as colunas_restantes
from information_schema.columns
where table_schema = 'public'
  and (table_name, column_name) in (
    ('system_config', 'price_source'), ('weekend_radar_grid', 'source'),
    ('weekend_radar_reading', 'source'), ('alert_log', 'source'));
