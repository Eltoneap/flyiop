-- ============================================================================
-- Ida só a partir das 15h: separa os preços antigos — 30/12/2026
--
-- Até aqui a SerpApi trazia o menor preço da ida em qualquer horário, inclusive
-- de manhã. Este arquivo só troca o RÓTULO (source) dessas linhas para
-- 'serpapi_sem_horario', que nem o robô nem o site usam. Nada é apagado, nenhum
-- preço muda, e os preços da volta ficam como estão.
--
-- Os alertas já enviados pela SerpApi (ida e volta) recebem o mesmo rótulo: um
-- alerta de voo de manhã ou de segunda não segura o primeiro da regra nova.
--
-- ORDEM: rodar ESTE arquivo e, logo em seguida, fazer o push, sem busca da
-- SerpApi entre os dois. Se o robô buscar no meio, rode de novo ANTES do push.
-- NÃO rode depois do push: ele marcaria também os preços novos, já certos.
--
-- EXECUÇÃO: 100% MANUAL, pelo usuário, no SQL Editor do Supabase. O resultado
-- que aparece é o da verificação. O ROLLBACK está no fim, comentado.
-- ============================================================================

begin;

update weekend_radar_grid
   set source = 'serpapi_sem_horario'
 where destination = 'BSB' and source = 'serpapi';

update weekend_radar_reading
   set source = 'serpapi_sem_horario'
 where destination = 'BSB' and source = 'serpapi';

update alert_log
   set source = 'serpapi_sem_horario'
 where source = 'serpapi';

commit;

-- VERIFICAÇÃO (só leitura). ESPERADO: as três primeiras = 0; as outras, maiores
-- que 0 (a volta continua como 'serpapi').
select
  (select count(*) from weekend_radar_grid    where destination = 'BSB' and source = 'serpapi')             as ida_grade_antiga,
  (select count(*) from weekend_radar_reading where destination = 'BSB' and source = 'serpapi')             as ida_historico_antigo,
  (select count(*) from alert_log             where source = 'serpapi')                                     as alertas_antigos,
  (select count(*) from weekend_radar_grid    where source = 'serpapi_sem_horario')                         as grade_marcada,
  (select count(*) from weekend_radar_reading where source = 'serpapi_sem_horario')                         as historico_marcado,
  (select count(*) from alert_log             where source = 'serpapi_sem_horario')                         as alertas_marcados,
  (select count(*) from weekend_radar_grid    where origin = 'BSB' and source = 'serpapi')                  as volta_grade,
  (select count(*) from weekend_radar_reading where origin = 'BSB' and source = 'serpapi')                  as volta_historico;


-- ============================================================================
-- ROLLBACK (comentado). Reverta o código (git revert) e faça o push ANTES. Os
-- preços antigos voltam a contar para o alerta, o site e o "menor já visto", e os
-- alertas antigos voltam a segurar a repetição.
-- ============================================================================
-- begin;
-- update weekend_radar_grid    set source = 'serpapi' where source = 'serpapi_sem_horario';
-- update weekend_radar_reading set source = 'serpapi' where source = 'serpapi_sem_horario';
-- update alert_log             set source = 'serpapi' where source = 'serpapi_sem_horario';
-- commit;
