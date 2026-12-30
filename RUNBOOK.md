# Runbook — operações manuais

Procedimentos manuais que não têm UI própria. Config de sistema
(`system_config`) só é editável via SQL Editor do Supabase — ver
`CLAUDE.md`/`PLANO-ATIVO.md` (Etapa 3, iniciativa multi-usuário) para o
contexto de por que essas 3 colunas saíram do formulário de Configurações.

Caminho do SQL Editor: **Supabase → projeto FlyIop → SQL Editor.**

## Fonte de preço (SerpApi ou fli)

Vale depois de `sql/serpapi_fonte.sql`. Uma fonte por vez, trocada só à mão:
```sql
update system_config set price_source = 'none', updated_at = now();
```
- `serpapi`: normal.
- `none`: nenhuma consulta de voo direto; Travelpayouts segue.
- `fli`: reserva. Religa radar, confirmação e lote, que ainda obedecem aos
  próprios kill-switches abaixo. **Não filtra a ida por horário:** pode alertar
  voo de manhã, e o site não mostra o preço dele na ida.

Consultas do mês, última varredura e último sucesso (limite de 248 por mês):
```sql
select value from bot_state where key = 'serpapi_state';
```
A chave fica só no secret `SERPAPI_API_KEY` do GitHub. Se vazar, gere outra no
painel da SerpApi e troque o secret; não muda código. No log do Actions,
procure `[serpapi]`.

## Janela de compra (avisos de 160 e 90 dias)

Vale depois de `sql/site_preco_novo_e_janela.sql`. Dias antes do voo:
```sql
update system_config set buying_window_start_days = 160,
  buying_window_last_notice_days = 90, buying_window_end_days = 60, updated_at = now();
```
Avisos já enviados (apagar uma linha faz o aviso sair de novo):
```sql
select * from weekend_window_notice order by sent_at desc;
```
No log do Actions, procure `[janela]`.

## Kill-switch (lote diário de consulta ao vivo — Google Flights)

**Alerta de bloqueio no Telegram: normalmente não requer ação.** O sistema
já reverte sozinho pro Estágio 0 e zera a contagem de dias limpos. Agir só
se houver bloqueio em 3 dias seguidos, ou se o próprio alerta indicar
escalada.

Ver estado atual:
```sql
select * from system_config;
```

Desligar (pausa completamente o lote fli; rotas flexíveis e o cache
Travelpayouts continuam rodando sozinhos):
```sql
update system_config set fast_flights_enabled = false, updated_at = now();
```
Efeito no próximo ciclo (próxima execução do `daily.yml`).

Religar:
```sql
update system_config set fast_flights_enabled = true, updated_at = now();
```
**Religar não devolve o estágio anterior** — o escalonamento de frequência
volta pro Estágio 0 e sobe de novo pela regra normal (5 dias limpos por
estágio).

Conferir efeito: Dashboard → seção "Saúde do sistema".

## Radar de calendário (grade via SearchDates — descoberta de preço em lote)

**Kill-switch PRÓPRIO, separado do lote fli (`fast_flights_enabled`).** Nasce
`radar_enabled = false` — desligar o lote fli não desliga o radar e
vice-versa. Ligar exige rodar `sql/radar_calendario.sql` primeiro (schema)
e revisar V1-V3.

Ver estado atual:
```sql
select radar_enabled, radar_daily_block_budget, radar_blocks_per_round,
       radar_precision_max_per_run, live_daily_query_budget from system_config;
```

Ligar (depois do SQL rodado e do código em produção):
```sql
update system_config set radar_enabled = true, updated_at = now();
```

Desligar (volta a descoberta de preço 100% pro lote fli, regime 'price' pra
toda perna — nenhuma mudança de comportamento além dessa):
```sql
update system_config set radar_enabled = false, updated_at = now();
```

Tetos por dia de Brasília (vale depois de `sql/radar_pendentes.sql`; mesmo
padrão de `update`; subir é decisão de chat de planejamento):

- `radar_daily_block_budget` (48): consultas do radar por dia.
- `radar_blocks_per_round` (8): blocos por rodada.
- `live_daily_query_budget` (24): confirmação do radar + lote ao vivo, que usa
  no máximo 12. Zero suspende os dois.
- `radar_precision_max_per_run` (10): confirmações por rodada.

`radar_sweeps_per_day` não é mais usado. Para consultar menos a fonte sem
desligar o radar, baixe os tetos. Recusa do Google aparece no log do Actions como
`RECUSADA`, separada de "sem voo". Ver o gasto do dia:
```sql
select key, value from bot_state where key in ('radar_round_state', 'live_query_budget');
```

Alerta de anomalia de volume no Telegram ("Radar de calendário — anomalia de
volume") normalmente não requer ação — chega no máximo 1x por dia, e a próxima
rodada continua dos blocos que faltaram.
Persistindo, considere desligar o radar por aqui até investigar.

## Outros ajustes de sistema

`suspicious_below_avg_pct` (limiar de preço suspeito) e
`fast_flights_daily_batch_size` (pernas checadas por dia) seguem o mesmo
padrão de `update`. Exemplo:
```sql
update system_config set fast_flights_daily_batch_size = 20, updated_at = now();
```
Lote acima de 20 pernas/dia é decisão de chat de planejamento, não operação
de rotina — não subir sozinho sem essa revisão.

## Consultar estágio do escalonamento automático (lote fli)

Ver estágio atual:
```sql
select value from bot_state where key = 'weekend_scrape_stage';
```

Nota: stage NÃO fica em `system_config` (só `suspicious_below_avg_pct`,
`fast_flights_enabled`, `fast_flights_daily_batch_size`) — fica em
`bot_state`, chave `weekend_scrape_stage`.

## Alarme de robô parado (Healthchecks.io)

Contexto e decisão: `PLANO-ATIVO.md`, "Alarme de robô parado —
Healthchecks.io". Se nenhum run do `daily.yml` avisar em 24h, o
@HealthchecksBot manda mensagem no Telegram pessoal (+ e-mail).

- **Onde fica a URL de ping:** só no secret `HEALTHCHECKS_PING_URL`
  (GitHub → Settings → Secrets and variables → Actions). Nunca colar em
  arquivo, issue ou chat — o repositório é público.
- **Log:** último step do run, "Sinal de vida (Healthchecks)"; procure
  `[healthcheck]`.
- **Pausar** (manutenção, kill-switch longo, robô parado de propósito):
  painel do Healthchecks → check → **Pause**. O próximo ping reativa o
  check sozinho.
- **Trocar a URL se vazar:** no painel do Healthchecks, gerar URL nova para
  o check (ou criar check novo, com o mesmo period/grace e as mesmas
  integrações, e apagar o antigo); atualizar o secret no GitHub. Nenhuma
  mudança de código.

## Ambiente local (nota, não produção)

Em 02/08/2026 foi instalado `postgresql@16` via Homebrew na máquina do
usuário (não havia Postgres local) para reproduzir a verificação da Etapa
4.1 num cluster descartável, fora de produção. O cluster ficou em
`scratchpad/pgdata`, parado. Desfazer, se desejado:
```bash
brew uninstall postgresql@16
```
