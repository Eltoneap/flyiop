# Plano Ativo — FlyIop

> **Incidente 06-18/11/2026:** workflows agendados desativados pelo GitHub por inatividade do repositório (60 dias sem commit); 24 disparos do robô perdidos e buraco em `weekend_radar_precision_log`. Detalhe e evidência em `HISTORICO.md`, item 28.

_Atualizado em 30/12/2026 (antes: 23/11/2026). Contém só o que está em execução ou pendente de aprovação/implementação. Tudo que já foi entregue (com data e decisões tomadas) está em `HISTORICO.md` — referencie por lá em vez de reproduzir aqui._

**Regra de apresentação (24/07/2026):** ao apresentar um plano ou atualização no chat, mostrar só a seção nova/alterada, nunca o arquivo inteiro. Para contexto, referenciar a seção pelo nome (ex.: "ver Parte 8 no HISTORICO.md") em vez de reproduzir. O arquivo completo fica no disco; o chat recebe só o delta. (Ver também `PROTOCOLO-DE-TRABALHO.md`.)

---

## Perna dispensada + usuário fora do monitoramento (20/11/2026) — ✅ verificado em produção (21/11/2026)

✅ Fila menor (sem as 7 compradas), ✅ nenhum alerta "para Gustavo", ✅
nenhum erro de coluna `monitoring_active` — run `44863145046`, 21/11/2026.
Detalhe e evidência em `HISTORICO.md`, item 33.

Rollback, se preciso: reverter o commit ANTES de
`sql/perna_dispensada_usuario_ativo_ROLLBACK.sql`.

---

## Diagnóstico: caminho de alerta de perna de fim de semana (31/07/2026)

`alert_log` tem 0 registros com `leg_id` desde que a coluna existe
(23/07/2026): o caminho de alerta de PERNA de fim de semana nunca disparou em
produção. Sessão de diagnóstico somente-leitura de 31/07/2026 não encontrou
defeito estrutural — `should_alert` é calculado corretamente, `is_good_price`
funciona, cooldown não bloqueia o primeiro disparo, `insert_weekend_alert_log`
roda logo após o envio sem try/except engolindo erro, `weekend_leg_run_log`
não registra nenhum `outcome = 'error'` nos checks investigados. A aparência
inicial de "oportunidades perdidas" (preços históricos abaixo do teto atual)
era artefato de comparar preço histórico contra o teto de HOJE, não contra o
teto vigente na época do check — `weekend_legs.price_ceiling` não tem
histórico/auditoria (ver pendência (d) abaixo).

### (a) e (b) ✅ CONCLUÍDOS (01/08/2026) — movidos para o `HISTORICO.md`

Caminho de alerta de perna confirmado em produção (13 alertas gravados em
`alert_log`) e gatilho `push` removido do `daily.yml`. Detalhe completo no
`HISTORICO.md`, item 16.

### (c) ✅ DECIDIDA (chat de planejamento, 02/08/2026) — reavaliação fora da coleta

`should_alert` só é calculado no momento em que a perna é checada. O robô
nunca reavalia um `current_price` já salvo contra um teto novo. Consequência:
editar o teto no site não tem efeito nenhum no Telegram até a perna voltar
na rotação (hoje ~3 dias, ver item 1 do `STATE.md`). Isso afeta diretamente
a recalibração do teto padrão (`STATE.md`, seção 3): baixar o teto não muda
comportamento de alerta até cada perna dar a volta, sem sinal disso em lugar
nenhum. Nunca foi decisão explícita — é herança do código.

**Decisão: opção (a), e vai para a Etapa 4.2.** A reavaliação roda **ao fim de
cada execução primária**, **sem nenhuma chamada extra de scraping** (reavalia
o `current_price` já salvo, não busca preço novo), com **trava de frescor**
(preço velho demais não vira alerta). Descartadas: (b) empurrar a perna pro
topo da fila e (c) documentar o atraso como esperado.

**Nasce DESLIGADA**, por chave em `system_config` — só é ligada depois que a
observação do cooldown com dado real (`STATE.md`, seção 3, item 1b) confirmar
o comportamento. Motivo: reavaliar todas as pernas a cada execução multiplica
o número de oportunidades de alerta, e o cooldown/dedup ainda nunca operou com
`alert_log` populada.

### (d) ✅ RESOLVIDA na Etapa 4.1 (01/08/2026) — `price_ceiling` agora tem auditoria

`weekend_legs.price_ceiling` era sobrescrito a cada edição, sem registro do
valor anterior nem de quando mudou — o sistema não conseguia responder "perdi
alguma oportunidade?", e foi exatamente o que travou parte do diagnóstico de
31/07.

**Resolvido:** a Etapa 4.1 criou `weekend_leg_ceiling_audit` (perna, usuário,
teto anterior, teto novo, origem, timestamp), append-only e **alimentada por
trigger no banco** — por ser trigger e não código de aplicação, captura
inclusive edição feita direto no SQL Editor. Ver `HISTORICO.md`, item 17.

Limite que permanece: a auditoria nasce com um marco inicial (`origin =
'migracao'`), não com histórico retroativo — continua impossível responder
"que teto valia em 20/07/2026?". Registrado em "Limites conhecidos da 4.1",
abaixo.

### (e) PERGUNTAS ABERTAS do diagnóstico de 31/07 (ainda sem resposta)

- Por que a perna `b4f28800` (return, voo 31/01/2027, `last_live_check_at`
  null, status monitoring) não foi a primeira do lote de 31/07, se a
  ordenação é "nulos/mais antigos primeiro"? (Resposta parcial já obtida
  para o caso específico investigado nessa sessão — a perna citada em outro
  ponto da conversa ficou fora por cair fora da janela de 183 dias, não por
  ordenação — mas vale confirmar se `b4f28800` tem o mesmo padrão.)
- Cache × live: uma perna registrou preço estável por dias via cache e depois
  um valor bem diferente no mesmo dia. Divergência entre fontes ou movimento
  real de preço?
- O alerta de perna pode disparar em cima de preço de CACHE (até 48h de
  atraso)? A mensagem diferencia a fonte, como fazem as rotas flexíveis? Uma
  mesma perna pode ser avaliada duas vezes no mesmo dia (passada de cache +
  lote fli)? `weekend_leg_run_log` sugere que sim.

---

## Iniciativa: suporte a segundo usuário (multi-usuário)

Decidido no chat de planejamento (29/07/2026): um amigo também vai comprar
RIO↔BSB em 2027. Escopo completo (alertas + painel próprio + aba Compras
própria). Telegram: grupo único compartilhado (não bot/chat separado por
pessoa) — mensagem identifica nome + valor do teto de quem disparou.
Detalhe da investigação em `AUDITORIA-MULTIUSUARIO.md` (fora dos três
arquivos oficiais, arquivo de trabalho desta iniciativa).

**Regra de trabalho:** cada etapa exige revisão explícita no chat de
planejamento antes de rodar. Nunca encadear etapas sozinho.

### Nota (08/08/2026) — motivo adicional para visibilidade cruzada de compra

Registrado no chat de planejamento: uma proposta de design (não aprovada,
fora do repositório) sugeriu uma camada de visibilidade cruzada entre
usuários — o outro vê que você comprou uma perna e em qual voo. Além de
sincronia geral, essa funcionalidade serve também para otimizar logística —
saber que o outro já tem voo comprado ajuda a decidir se vale dividir táxi.

**Escopo, se e quando essa funcionalidade for desenhada: visibilidade só
depois que `status` vira `purchased`.** A alternativa de expor a
intenção/voo *antes* da compra (mais útil ainda para coordenar táxi com
antecedência, mas vaza mais informação pessoal do outro) foi levantada e
**descartada por ora** — revisar só se a limitação de "só depois de
comprado" virar dor real na prática.

**Desenhada em 09/08/2026 — ver seção "Fatia C — visibilidade de compra
entre usuários" abaixo.**

### Ordem de execução

1. ✅ **Concluída (29/07/2026).** Consolidar baseline do schema legado +
   investigar uso real das colunas de `settings` (arquivo:linha) + preparar
   (sem aplicar) correção da policy de `alert_log`. Resultado completo em
   `AUDITORIA-MULTIUSUARIO.md` (seção "Etapa 1"): `routes`/`settings` têm
   RLS per-user confirmada; colunas de `settings` se dividem em 3 grupos
   (legado puro / compartilhadas via `cooldown_blocks_alert` / lidas como
   globais mas hoje per-user — `weekend_opportunity_pct`,
   `suspicious_below_avg_pct`, `fast_flights_enabled`,
   `fast_flights_daily_batch_size`); rascunho da correção de `alert_log` em
   `sql/draft_alert_log_leg_policy.sql` (não aplicado). **Aguardando revisão
   no chat de planejamento antes de liberar a Etapa 2.**
2. ✅ **Concluída (29/07/2026).** Policy de `alert_log` corrigida e aplicada
   em produção (cobre `route_id` e `leg_id`).
3. ✅ **Concluída (29/07/2026).** Separada `settings`: sistema (config
   única) × pessoal (per-user). Divisão final:
   - **Sistema** (agora em `system_config`, linha única, sem dono):
     `suspicious_below_avg_pct`, `fast_flights_enabled`,
     `fast_flights_daily_batch_size`.
   - **Pessoal** (continua em `settings`, per-user): `window_3d_pct`,
     `window_7d_pct`, `freshness_hours`, `stale_alert_policy`,
     `notification_mode`, `realert_drop_pct`, `realert_days`,
     `weekend_opportunity_pct`.
   - **Fora de escopo**: `cost_per_thousand_brl` (sem consumidor, fica como
     está).
   Implementado: `sql/system_config.sql` (rodado manualmente pelo usuário
   no SQL Editor do Supabase), `src/supabase_client.py`/`src/main.py` lendo
   de `system_config`, formulário de Configurações sem os 3 campos
   (edição agora é só via SQL Editor — ver `RUNBOOK.md`),
   `docs/js/dashboard.js` lendo o status do kill-switch de `system_config`
   (com degradação pra "desconhecido" se a consulta falhar). As 3 colunas
   antigas continuam em `settings`, intocadas e sem uso — **pendência**:
   Etapa 3b (remoção), só depois de alguns dias de produção estável.
   Detalhe/histórico da decisão em `AUDITORIA-MULTIUSUARIO.md`.
4. Tabela de decisão pessoal (`weekend_leg_user_state`: teto/status/notas/
   valor pago por usuário) + migrar dados atuais em 3 degraus:
   - **4.1** — ✅ **Concluída e verificada (01/08/2026).** Estrutura nova criada
     e dados copiados, sem que nada passe a lê-la. Rodada à mão no SQL Editor e
     verificada com os blocos A–G. Detalhe no `HISTORICO.md`, item 17;
     tabelas da verificação em `AUDITORIA-MULTIUSUARIO.md`.
   - **4.2** — frontend e robô passam a ler/escrever a estrutura nova.
     **Em revisão no chat de planejamento, ainda não aprovada** — pendências
     nomeadas abaixo, na seção "Etapa 4.2".
   - **4.3** — só depois, remover as colunas antigas de `weekend_legs`.
5. ✅ **Concluída por composição (08/08/2026).** Frontend: Compras/Dashboard
   por usuário logado; `weekend_legs` vira somente-leitura no navegador;
   redesenho de RLS de update. Coberta por trabalho feito sob outros nomes:
   "`weekend_legs` somente-leitura no navegador" = Etapa 4.4 (07/08/2026);
   "redesenho de RLS de update" = Etapa 4.1, RLS de
   `weekend_leg_user_state`, provada nos blocos F/F2; "Compras/Dashboard por
   usuário logado" = funcionalmente pela Etapa 4.2 (pendências 3/5, leitura
   via `weekend_leg_effective`), visualmente pela Fatia A/B (UI,
   `HISTORICO.md` itens 21/22).
6. Telegram: cooldown/dedup de `alert_log` por (perna × usuário); composição
   de mensagem com nome+valor; mantém o mesmo `TELEGRAM_CHAT_ID` (grupo).
   **Depende do teste do caminho de alerta de perna** (ver "Diagnóstico:
   caminho de alerta de perna de fim de semana" abaixo) — sem confirmação de
   que o alerta dispara em produção, não faz sentido construir
   cooldown/dedup por usuário em cima dele.
7. Criar conta do segundo usuário no Supabase Auth — **por último**, só
   depois de tudo testado. Regra dura: nenhuma conta nova antes disso.
   **Segunda regra dura (01/08/2026, Etapa 4.1):** criar a linha de
   `settings` do usuário é parte obrigatória de criar a conta, no mesmo
   ato. A view `weekend_leg_effective` usa `settings` como registro de
   usuários; conta sem linha em `settings` não aparece na view — nenhuma
   perna, nenhum alerta, painel vazio, e **sem erro em lugar nenhum**.
   O teste real de isolamento entre as duas contas (o que os blocos E e F
   da verificação da 4.1 só conseguem simular) é a primeira coisa a fazer
   depois de criar a conta, antes de ela receber qualquer dado.
   **PLANEJADA E TOTALMENTE DECIDIDA em 15/08/2026** — plano fatiado
   (E7-0 a E7-7), as quatro decisões de produto fechadas, lista do que só é
   verificável com duas contas e riscos/pontos sem volta na seção "Etapa 7"
   abaixo. **Gate estreitado (decisão de 15/08/2026, chat de acompanhamento da
   D4): execução liberada a partir do item 5 da verificação da D4** ("próxima
   linha de perna em `alert_log` nasce com `user_id` preenchido") **confirmado
   OK, mesmo com os itens 6-10 ainda em aberto** — itens 9 e 10 passam a
   verificação de cauda longa, em paralelo à execução da Etapa 7. Detalhe
   completo na abertura da seção "Etapa 7" abaixo.
   **✅ GATE CUMPRIDO em 17/08/2026** — item 5 confirmado por prova direta de
   banco (3 linhas de perna em `alert_log`, todas com `user_id` preenchido,
   zero NULL) e item 6 confirmado por print da mensagem do Telegram
   ("👤 Elton"). Fatias E7-0 a E7-4 concluídas. **✅ E7-5 CONCLUÍDA (24/08/2026,
   evidência ampliada em 05/09/2026)** — fan-out com dois `user_id` distintos
   na mesma execução confirmado por consulta sistemática em `alert_log`: 12
   pares confirmados, 6 pernas distintas, janela 20/08–05/09/2026, sempre o
   mesmo par de usuários, sempre <1s de diferença entre os `sent_at`. Restam
   **E7-6** (painel do Gustavo) e **E7-7** (fechamento/higiene) para a Etapa 7
   fechar por completo.

**Correção de sequenciamento (31/07/2026):** as Etapas 4 e 5 são modelo de
dados e interface — valem independente de o alerta de perna funcionar (é o
que o segundo usuário precisa; ele não usa Telegram) — e podem começar em
paralelo ao teste do caminho de alerta. Só a Etapa 6 depende desse teste.
Formulação anterior (que tratava o teste como pré-requisito das Etapas 4/5)
foi revisada e está incorreta.

> **Premissa revista (15/08/2026, DEC-1, seção "Etapa 7"):** "ele não usa
> Telegram" não vale mais. O segundo usuário **entra no grupo do Telegram
> compartilhado** — a Fatia D4 (avaliação por usuário) vale como projetada,
> e as fatias E7-2/E7-5 da Etapa 7 dependem exatamente do envio de mensagem
> a ele. Texto mantido acima como registro histórico de 31/07/2026, não como
> premissa vigente.

**Pedido de antecipar a Etapa 7 (criação da conta do segundo usuário):
avaliado e recusado em 31/07/2026.** Motivo: `price_ceiling`/`status`/
`notes`/`paid_price` ainda são globais e a RLS de `weekend_legs` é genérica
hoje — qualquer autenticado sobrescreve o dado do outro, sem auditoria de
teto pra reconstruir depois (pendência (d) do diagnóstico — **a parte da
auditoria foi resolvida pela Etapa 4.1 em 01/08/2026**; as colunas globais e
a RLS genérica de `weekend_legs` continuam como estavam, e a recusa segue de
pé). A regra dura (conta nova só na Etapa 7, por último) permanece. Alternativa
considerada e descartada: travar `weekend_legs` como somente-leitura via
RLS temporária até a Etapa 4/5 ficarem prontas — descartada por mexer em
política de segurança em produção, risco de falha silenciosa ao salvar no
frontend, e por ser trabalho descartável (a RLS temporária seria jogada
fora assim que a Etapa 5 entregasse a versão definitiva). Enquanto isso, a
necessidade real do segundo usuário ("ver preço e saber quando comprar") é
atendida manualmente pelo usuário principal.

---

## Etapa 6 — Telegram multi-usuário, fatiada em D1-D4 (12/08/2026)

Decidido no chat de planejamento em 12/08/2026 — **primeira vez que este
fatiamento aparece em qualquer arquivo do repositório**; até esta rodada só
existia no chat. O item 6 da "Ordem de execução" acima ("Telegram:
cooldown/dedup de `alert_log` por perna × usuário; composição de mensagem
com nome+valor") vira 4 fatias menores e sequenciais:

- **D1 — filtro de janela de compra.** Alerta de perna (teto e oportunidade)
  e resumo semanal passam a considerar só fins de semana ≥ data de corte.
  **IMPLEMENTADA E PUBLICADA (commit `757ab3e`, 12/08/2026)** — verificação
  de produção em andamento. Detalhe completo na subseção "Fatia D1" abaixo.
- **D2 — `alert_log` ganha coluna de tipo de alerta.** Corrige o bug
  estrutural já registrado (`STATE.md`, seção 2, investigação de 12/08/2026):
  hoje o cooldown não distingue alerta de teto de alerta de oportunidade — um
  pode segurar o outro sem que devesse. **✅ CONCLUÍDA (14/08/2026)** —
  implementada e SQL executado em 13/08/2026, verificação pós-deploy fechada
  com dado real de produção em 14/08/2026. Detalhe completo na subseção
  "Fatia D2" abaixo.
- **D3 — `alert_log` ganha `user_id`.** **IMPLEMENTADA (14/08/2026)** —
  coluna nullable preenchida de forma assimétrica (linha de rota ganha dono,
  linha de perna fica NULL porque não há dono derivável), SQL a rodar
  manualmente e verificação pós-deploy em aberto. Detalhe completo na
  subseção "Fatia D3" abaixo.
- **D4 — avaliação por usuário.** Aposenta o MIN de teto de
  `weekends.resolve_effective_leg_state` (regra provisória desde a Etapa 4.2,
  documentada como tal no próprio código), individualiza os limiares gerais
  hoje escolhidos de forma determinística por menor `user_id`
  (`weekend_opportunity_pct`, cooldown/re-alerta, modo de notificação), e a
  mensagem passa a identificar quem disparou. **IMPLEMENTADA (15/08/2026)** —
  código e testes prontos; `sql/fatia_d4_avaliacao_por_usuario.sql` JÁ
  EXECUTADO em produção (10/10 blocos, zero gate disparado, coluna
  `display_name` criada e populada com `'Elton'`); falta publicar o código e
  fazer a verificação pós-deploy. Fecha a "JANELA ABERTA 2". Detalhe completo
  na subseção "Fatia D4" abaixo.

**D1 e D2 valem por si mesmas mesmo sem a Etapa 7 (segunda conta)
acontecer** — D1 já está em produção com uma conta só; D2 corrige um bug de
schema independente de quantos usuários existem. **D3 e D4 são a Etapa 6
propriamente dita** (fan-out por usuário) e não fazem sentido isoladas de
uma segunda conta real para testar contra.

**Ordem D1→D2→D3→D4, e por quê:**
- D2 antes de D3: as duas mexem no mesmo schema (`alert_log`) — não vale a
  pena tocar a tabela duas vezes em fatias separadas quando dá para
  sequenciar.
- D4 por último: é o bloco maior e mais sensível (aposenta uma regra
  provisória que hoje governa a fila e o teto com mais de um usuário), e tem
  um **problema de verificação conhecido, sem solução decidida ainda**: o
  fan-out por usuário é estruturalmente não verificável com uma conta só —
  mesmo limite já registrado na Fatia C, cuja linha "outro usuário já
  comprou" segue "sem verificação positiva possível" até a Etapa 7
  (`HISTORICO.md`, item 23). Opções levantadas no chat de planejamento, **a
  decidir quando chegarmos lá**:
  - fixture temporária em `settings` (linha de usuário fictício só para
    teste, removida depois);
  - teste fora de produção com dados falsos (ambiente descartável, no
    padrão já usado na investigação dos blocos E/F da Etapa 4.1);
  - aceitar explicitamente como limite estrutural até a Etapa 7 (segunda
    conta real), documentando a lacuna em vez de simular uma prova fraca.

**RESOLVIDO na implementação (15/08/2026), e a lacuna é menor do que o texto
acima supunha.** Nenhuma das três opções foi necessária como estava posta:
`resolve_effective_leg_state`, `cooldown_blocks_alert` e `evaluate_good_price`
são funções **puras**, sem I/O — a lógica de fan-out por usuário é verificável
agora, com usuários fictícios em teste unitário, e está coberta (13 testes
novos com 2 usuários: teto próprio, limiar próprio, cooldown isolado por
usuário e por tipo, fan-out de mensagem e de `alert_log`, modo degradado). O
que **não** é verificável com uma conta é o comportamento contra o banco real:
a view devolvendo 264 linhas, a RLS com dois donos e `alert_log` com dois
`user_id` distintos. Fica registrado nesses termos — nem "verificado", nem
"impossível". Prova ponta a ponta: Etapa 7.

### Fatia D1 — janela de compra no Telegram (implementada 12/08/2026; ✅ verificação em produção fechada pelo resumo semanal de 07/09/2026 — registrado em 19/11/2026)

**Decisão de origem:** `STATE.md`, seção 2, 11/08/2026 — o Telegram passa a
respeitar a janela de compra (fins de semana ≥ 29/01/2027) nos dois caminhos
onde não respeitava (alerta de oportunidade e resumo semanal). **Ajuste de
12/08/2026, no mesmo chat de planejamento:** o filtro passou a cobrir os
DOIS tipos de alerta de perna — teto e oportunidade — não só oportunidade,
porque um alerta de teto para um fim de semana fora da janela mandaria
"compre" algo que por regra de escopo nunca será comprado.

**Decisão de arquitetura:** o corte vive em `system_config`
(`weekend_buying_cutoff_date`), não duplicado em Python — motivo já
registrado em `STATE.md` (hoje só existia em `docs/js/dashboard.js:83`,
inacessível do lado Python; duplicar recriaria a inconsistência que a fatia
existe para corrigir).

**As 4 decisões de desenho do Plan Mode:**
1. **Onde filtrar:** `src/weekends.py`, dentro de
   `evaluate_and_record_leg_price`, aplicado ao `would_alert` inteiro — não
   em `main.py`, porque é o único ponto compartilhado pelos dois caminhos de
   coleta (cache Travelpayouts e lote `fli`).
2. **Select compartilhado, não consulta separada:** `get_effective_leg_state`
   ganhou `outbound_date` no select (a view já expunha a coluna, nenhum
   grant novo necessário) — evita duas definições divergentes de "quais
   pernas existem".
3. **Recorte pela `outbound_date` do fim de semana** (âncora), tanto para
   ida quanto para volta — mesma coluna que o Dashboard já usa
   (`docs/js/dashboard.js`), pra painel e Telegram responderem igual.
4. **Degradação sempre mantém o filtro, nunca remove** — se a leitura do
   corte falhar ou a chave não existir, cai no fallback embutido
   (`2027-01-29`) e avisa 1x por execução no Telegram; nunca volta a
   alertar/contar as 132 pernas inteiras em silêncio.

**Arquivos alterados:** `sql/fatia_d1_janela_compra_telegram.sql` (novo);
`src/main.py`, `src/supabase_client.py`, `src/weekends.py`,
`src/telegram_notifier.py`; `tests/test_main.py`,
`tests/test_etapa3_cooldown.py`, `tests/test_supabase_client.py`,
`tests/test_weekends.py`, `tests/test_telegram.py` (novo). Commit `757ab3e`,
publicado em `origin/main`.

**Achado corrigido durante a implementação:** a degradação precisa ler o
`system_config` CRU (a resposta direta do banco, antes do merge com
`DEFAULT_SYSTEM_CONFIG`) — senão o caso "tabela sem linha" fica
indistinguível de um corte real configurado coincidentemente igual ao
fallback, e o aviso de degradação nunca dispara.

**Achados registrados sem ação nesta fatia:**
- (a) Colisão de nome evitada com `src/buying_window.py` — conceito
  diferente (antecedência recomendada de compra, 30–60 dias nacional, não
  janela de compra).
- (b) "Resumo semanal" na verdade resume só a execução de hoje, não acumula
  a semana inteira — comportamento pré-existente, só ficou mais visível com
  o filtro (listas ficam menores/vazias com mais frequência).
- (c) `get_weekend_leg_counts` vai continuar contando fins de semana já
  vencidos a partir de 2027 (a view não filtra expiração) — igual ao
  Dashboard, mantido de propósito para os dois ficarem coerentes.
- (d) Dashboard tem um terceiro lugar sem o corte (`renderAcaoDoDia`,
  `docs/js/dashboard.js:107-115`) — fora do escopo desta fatia e da D1b
  (migração do `dashboard.js` para ler `system_config`), anotado para
  decisão futura.

**Resultado real do SQL em produção**, rodado manualmente pelo usuário em
12/08/2026, todos os blocos batendo com o esperado:

| bloco | resultado |
|---|---|
| G0 (inventário) | colunas_system_config = 5 colunas sem o corte, coluna_corte_existe = false, linhas = 1, rls_ligada = true, política = `system_config_select_authenticated`, weekends_hoje = 66, pernas_hoje = 132, weekends_na_janela = 45, pernas_na_janela = 90, privilégios anon/authenticated/service_role = 7/7/7 (primeira medição) — bate 100% com o esperado |
| V1 (coluna) | coluna_existe = true, tipo = date, aceita_nulo = NO, default = 2027-01-29, valor_atual = 2027-01-29, linhas = 1 — bate 100% |
| V2 (grants/RLS inalterados) | rls_ligada = true, rls_forcada = false, política = `system_config_select_authenticated`, policy_cmd = SELECT, policies_update = 0, privilégios 7/7/7 idênticos ao G0 — bate 100% |
| V3 (denominador novo) | corte_lido = 2027-01-29, pernas_na_janela = 90, compradas_na_janela = 0, pernas_totais = 132 (coleta intacta) — bate 100% |
| V4 (linha de base, informativo) | 30 alertas de perna em 14 dias, 2 dentro da janela, 28 fora (93%) — consistente com o diagnóstico de silêncio do Telegram de 12/08/2026; valor de comparação para depois do deploy, não asserção |

**Efeito esperado, registrado antes do deploy:** resumo semanal vai encolher
muito (denominador 132→90; "mais próximas" só 2 fins de semana elegíveis
hoje por causa do cruzamento com os 183 dias do lote `fli`, crescendo ~1 por
semana); alertas de perna fora da janela (teto e oportunidade) param de
sair; coleta continua 100% intacta (132 pernas).

**VERIFICAÇÃO EM PRODUÇÃO — PENDENTE, ainda não fechada.** Falta:
1. Confirmar no log do Actions da próxima execução (hoje/amanhã) que as ~20
   pernas do lote continuam sendo checadas, o print de supressão aparece, e
   NENHUM aviso de fallback do corte foi disparado.
2. 1-2 dias: confirmar que alertas de perna fora da janela realmente
   pararam de chegar no Telegram.
3. Rodar o bloco V4 de novo e confirmar que `fora_da_janela` não cresceu
   além de 28.
4. **Só na segunda-feira 17/08/2026:** confirmar o resumo semanal real —
   denominador em 90, "mais próximas" começando em 29/01/2027.

**A Fatia D1 só deve ser marcada como CONCLUÍDA depois que os 4 itens acima
forem confirmados** — não está marcada como concluída nesta rodada de
documentação.

**Achado adicional, registrado durante a verificação da D1 (13/08/2026):**
o log do Actions da execução primária de 13/08/2026 08:37 BRT (primeira
pós-deploy do commit `757ab3e`) confirma 7 prints de supressão por janela de
compra com o corte correto (2027-01-29), zero aviso de fallback do
`system_config`, 20/20 pernas checadas, zero erro, zero alerta enviado —
`alert_log` permaneceu em 74 linhas. O mesmo log confirma que uma mesma
perna É avaliada duas vezes no mesmo dia (passada de cache + lote `fli`):
`return 2026-12-25` aparece suprimida duas vezes na mesma execução (uma via
cache, outra via live) — responde uma pergunta aberta da subseção (e) do
diagnóstico do topo deste arquivo, e é consistente com o desenho de
`dedupe_weekend_reports` (main.py): duas avaliações, um report escolhido, um
único insert em `alert_log`.

---

### Fatia D2 — `alert_log` ganha tipo de alerta (✅ CONCLUÍDA em 14/08/2026; implementada e SQL executado em 13/08/2026, verificação pós-deploy fechada com dado real de produção em 14/08/2026)

**Decisão de origem:** `STATE.md`, seção 2, investigação de 12/08/2026 — o
cooldown de perna (`get_last_weekend_leg_alert`) filtra hoje só por
`leg_id`, não por tipo de alerta (teto vs. oportunidade). Um alerta de
oportunidade pode segurar um de teto da mesma perna, e vice-versa. O bug é
real no código mas **não produziu perda observável nos últimos 14 dias**
(zero hits de teto no período — preço travado em R$334 contra teto R$300
desde 05/08/2026 — logo nenhuma colisão de fato ocorreu). Não é urgente;
precisa ser corrigido antes de D3 (`user_id` em `alert_log`) e D4 (avaliação
por usuário), que mexem no mesmo schema.

**Decisão de arquitetura — duas colunas booleanas, não uma coluna de tipo:**
`is_ceiling_alert boolean not null default false` e
`is_opportunity_alert boolean not null default false`, em vez de uma coluna
única de tipo (enum ou texto). Motivo: existem linhas reais com AMBOS os
motivos na mesma linha (`reason` composto por `;` — 2 de 52 linhas de perna,
5 de 22 linhas de rota). Uma coluna única forçaria um valor especial tipo
`'both'`, frágil para quem esquecer de tratá-lo no filtro de cooldown —
exatamente a classe de bug que esta fatia corrige. `reason` CONVIVE com as
colunas novas (não é substituído nem removido) — segue como texto livre de
forense; as colunas novas são a chave estruturada usada no cooldown.

**As decisões de desenho do Plan Mode:**
1. **Fonte das flags, não derivação por texto:** `src/rules.py` ganhou
   `evaluate_good_price(...)`, que devolve `(good, reason, ceiling_hit,
   opportunity_hit)` — as duas últimas são a fonte estruturada das colunas
   novas. `is_good_price` (assinatura antiga, 2 outros chamadores) virou um
   wrapper fino sobre ela, sem mudar comportamento. Derivar as flags de
   volta por substring do `reason` (a alternativa mais simples) foi
   descartada: acoplar a chave de cooldown a um texto de mensagem é a mesma
   fragilidade que motivou as duas colunas em vez de uma coluna de tipo.
2. **Cooldown por tipo, com `all()` e guarda de lista vazia:**
   `get_last_weekend_leg_alert(leg_id, alert_type)` ganhou o parâmetro
   `alert_type` obrigatório (`'ceiling'` ou `'opportunity'`, sem default).
   Em `weekends.py`, um alerta só é segurado por cooldown se **TODOS** os
   tipos que dispararam nesta avaliação estiverem em cooldown — um alerta de
   teto liberado nunca mais é segurado por uma oportunidade recente em
   cooldown, e vice-versa. `cooldown_blocks_alert` (rules.py) não mudou uma
   linha — continua recebendo `last_alert` já resolvido, compartilhada com o
   cooldown de rota.
3. **Consequência aceita, registrada explicitamente:** um alerta composto
   (teto E oportunidade na mesma avaliação) sai inteiro se **pelo menos um**
   dos tipos estiver liberado, e grava as **duas** flags `true` — inclusive
   renovando o relógio de cooldown do tipo que estava em cooldown. Não é bug
   nem gap de cobertura: é a leitura direta de "a mensagem inteira foi
   enviada, com as duas razões" — a alternativa (podar a razão em cooldown
   do texto da mensagem) foi descartada por reintroduzir manipulação de
   texto no caminho de decisão para ganhar quase nada.
4. **Índice novo, sem a coluna de tipo:**
   `alert_log_leg_sent_at_idx (leg_id, sent_at desc)` — um índice só serve
   os dois tipos de cooldown (o planner varre a perna já ordenada e aplica o
   filtro booleano por cima). Registro explícito, decisão aceita de
   antemão: a D3 (`user_id` em `alert_log`) provavelmente vai querer
   recriar este índice como `(leg_id, user_id, sent_at desc)` — não é
   pendência desta fatia.
   - **⚠️ EXPECTATIVA REVISTA PELA D3 (14/08/2026) — não é pendência de
     ninguém.** A D3 decidiu **não** recriar o índice: como as linhas de
     perna ficam com `user_id` NULL (não há dono derivável até a D4), a
     coluna no meio do índice não serviria nenhuma consulta existente, e a
     forma útil depende do formato final da consulta da D4 (perna + usuário
     + tipo + data). **A forma final do índice é decisão da D4.** O bloco V4
     de `sql/fatia_d3_user_id_alert_log.sql` existe justamente para provar
     que a D3 deixou este índice intacto. Registrado aqui para não virar
     pendência fantasma que uma sessão futura tente "consertar".
5. **Flags gravadas também no caminho de rota** (`insert_alert_log`), não
   só no de perna — decisão aprovada explicitamente no chat de planejamento,
   para o backfill não envelhecer no primeiro dia. O cooldown de rota
   (`get_last_alert`) **não muda** — continua filtrando só por `route_id`,
   fora de escopo desta fatia.

**Débito técnico de nomenclatura, registrado — NÃO é bug:** o report de
ROTA usa as chaves `is_ceiling_alert`/`is_opportunity_alert` (mesmo nome das
colunas do banco, porque `main.py` lê essas chaves direto do report antes
de gravar), enquanto o report de PERNA usa `is_ceiling_hit`/
`is_opportunity_hit` (nome preexistente desde antes da D2 — `is_ceiling_hit`
já era lido por `telegram_notifier.py` para escolher o cabeçalho da
mensagem, 🎯 vs. 📉). São o mesmo conceito ("esta razão bateu nesta
avaliação") com nomes diferentes por domínio — inconsistência de
nomenclatura entre os dois caminhos de report, não uma divergência de
comportamento. Unificar o nome exigiria tocar `telegram_notifier.py` e os
testes que já dependem de `is_ceiling_hit`, fora do escopo mínimo desta
fatia; fica registrado para quando D3/D4 mexerem de novo nesses reports.

**Achado que mudaria o desenho, verificado e DESCARTADO:** o prompt do
Plan Mode pedia checar se a mesma perna pode gerar duas linhas separadas em
`alert_log` na mesma execução (em vez de uma composta) — rastreei o caminho
inteiro (`is_good_price`/`evaluate_good_price` → 1 `reason` composto por
`evaluate_and_record_leg_price` → 1 report por `dedupe_weekend_reports` → 1
`insert_weekend_alert_log`) e confirmei que isso NÃO acontece. O desenho de
duas colunas booleanas por linha (em vez de duas linhas por avaliação) está
correto.

**Arquivos alterados:** `sql/fatia_d2_tipo_de_alerta.sql` (novo — Parte 1);
`src/rules.py`, `src/supabase_client.py`, `src/weekends.py`, `src/main.py`
(Parte 2); `tests/test_etapa3_cooldown.py`, `tests/test_supabase_client.py`,
`tests/test_weekends.py` (Parte 3, +11 testes novos, 220 no total — nenhuma
mudança de comportamento além de 2 asserções de assinatura atualizadas,
avisadas de antemão). `src/telegram_notifier.py` e `src/bot_commands.py`
**não mudaram** — o primeiro continua lendo `is_ceiling_hit` do report (o
valor é idêntico); o segundo continua chamando `is_good_price`, que
sobrevive como wrapper.

**Validação do SQL antes da execução manual:** rodado ponta a ponta contra
um Postgres 16 local descartável (schema stand-in de `alert_log`/
`weekend_legs`/`routes`, mesma distribuição de dados do G0 — 10/40/2 de
perna, 17/0/5 de rota) — todo bloco bateu com o valor declarado como
esperado, incluindo a prova sintética V6 (transação com rollback) e o
rollback restaurando a contagem original de linhas. Instância apagada
depois. Isso validou sintaxe e lógica antes da execução real.

**EXECUÇÃO MANUAL EM PRODUÇÃO — CONCLUÍDA E VERIFICADA (13/08/2026).**
Todos os blocos bateram com o esperado, com uma única divergência esperada
e já prevista no cabeçalho do script (crescimento orgânico entre a medição
do chat de planejamento e a execução real — o robô roda 2x/dia):

| bloco | resultado |
|---|---|
| G0 (inventário) | colunas sem as novas, RLS/policy/grants idênticos ao previsto |
| Backfill, perna | **10/41/2 (53 total, 0 órfã)** — 1 linha de oportunidade a mais que o previsto (10/40/2, 52 total); soma bate, nenhuma órfã, divergência é crescimento orgânico entre 12/08 e 13/08, não erro |
| Backfill, rota | 17/0/5 (22 total) — bate exatamente com o previsto |
| V3 (idempotência) | `UPDATE 0` na re-rodada |
| V4 (índice) | `alert_log_leg_sent_at_idx` criado com a definição certa, 2 índices no total |
| V5 (RLS/grants) | idênticos ao G0 — nenhuma mudança de postura de acesso |
| V6 (prova sintética) | confirmou o bug antigo e a correção nos dois lados (consulta velha confundiria oportunidade com teto; consulta nova resolve certo dos dois lados); `rollback` sem resíduo |

Não houve execução do robô entre o SQL e a publicação do código — commit
único, dentro da mesma janela.

**⚠️ ORDEM E JANELA DE DEPLOY — diferente da D1:** na D1 bastava rodar o SQL
antes do código. Aqui existe uma janela adicional: entre rodar o SQL e
publicar o código da Parte 2, o robô continua gravando pelo caminho antigo
— linhas nascem `false/false` mesmo com `reason` classificável (é
exatamente o que o V2 do script define como defeito). O cabeçalho do script
e o bloco V3 documentam a janela seguindo o exemplo concreto de 13/08/2026
(entre duas execuções consecutivas do robô, ~08:40–20:00 BRT) e o
procedimento de recuperação (re-rodar o Bloco 3, que só toca linha ainda
não classificada) se uma execução cair no meio.

**VERIFICAÇÃO EM PRODUÇÃO — FECHADA (14/08/2026).** Itens 1-5 concluídos; o
item 6 fica registrado como lacuna de longo prazo, não como pendência ativa
(ver abaixo):
1. ✅ Rodar o SQL (`sql/fatia_d2_tipo_de_alerta.sql`) e conferir G0-V6 contra
   os esperados declarados no próprio script, dentro da janela entre
   execuções do robô. **Concluído e verificado em 13/08/2026** — tabela de
   resultado acima.
2. ✅ Publicar o código da Parte 2, na mesma janela. **Commit `1526751`.**
3. ✅ **Evidência primária de curto prazo — CONFIRMADA (14/08/2026),
   execução das 08:37 BRT.** Verificada por SQL direto em `alert_log` no
   chat de planejamento, não só pelo log do Actions:

   | sent_at (UTC) | price | reason | is_ceiling_alert | is_opportunity_alert | tipo |
   |---|---|---|---|---|---|
   | 2026-08-14 11:37:28 | 335.00 | 15.3% abaixo da média histórica (R$ 395.67) | false | **true** | perna |
   | 2026-08-14 11:37:27 | 658.00 | abaixo da meta fixa (R$ 750.0) | **true** | false | rota |
   | 2026-08-14 11:37:27 | 544.00 | abaixo da meta fixa (R$ 750.0) | **true** | false | rota |

   As duas linhas de ROTA nasceram classificadas corretamente **pelo código
   novo, sem depender de backfill** — é exatamente o que este item pedia.
   Zero órfã e zero flag errada nas três linhas.
4. ✅ **Linha nova de PERNA — CONFIRMADA na mesma execução, antes do
   esperado.** A previsão era que pudesse demorar dias (com a D1 no ar, as
   pernas alertáveis vinham ficando fora da janela de compra). A linha de
   perna de 14/08 nasceu com `is_opportunity_alert=true` e `reason`
   coerente — confirma o mesmo caminho de gravação funcionando também para
   perna, não só para rota. Vai além do que o item 3 exigia.
5. ✅ **"Volume de alertas de oportunidade não muda" — encerrado como
   observação**, com o valor probatório baixo que já estava registrado
   (volume praticamente nulo no período). Nunca foi critério de aceite e
   não é tratado como tal aqui.
6. **LACUNA DE LONGO PRAZO — não é pendência ativa, não bloqueia nada e não
   impede a fatia de ser marcada como concluída.** A prova mais forte
   possível seria uma colisão real: um alerta de teto saindo mesmo tendo
   havido oportunidade recente na mesma perna, com dado escrito pelo próprio
   robô. Ela depende de um primeiro hit de teto, que não ocorre desde
   30/07/2026 (preço travado em R$334 contra teto R$300) — condição de
   mercado, não trabalho pendente. A prova sintética (V6, transação com
   rollback, já confirmada em produção) cobre a semântica da consulta, e os
   itens 3/4 cobrem a gravação de ponta a ponta. **Se/quando um hit de teto
   acontecer, este item pode ser fechado só observando o comportamento em
   `alert_log` — nenhuma ação é necessária agora.**

**Fatia D2 CONCLUÍDA em 14/08/2026** — SQL executado e verificado em
13/08/2026, código publicado no mesmo dia (commit `1526751`), e verificação
pós-deploy com o robô rodando o código novo fechada em 14/08/2026 com dado
real de produção (itens 1-5). Resta apenas a lacuna de longo prazo do item
6, registrada acima como tal.

---

### Fatia D3 — `alert_log` ganha `user_id` (implementada 14/08/2026, commit `5352e3f`; SQL executado e verificado em produção em 14/08/2026; itens 4-6 da verificação pós-deploy sem marca de fechamento)

**Objetivo:** `alert_log` ganha `user_id`, preparando a D4 (avaliação por
usuário) e a Etapa 7 (segundo usuário). Hoje cooldown e histórico de alerta
são globais. **Esta fatia não individualiza nada ainda** — não muda o que é
alertado nem o que é coletado.

**O achado que define a fatia — dono de linha de perna não existe hoje.**
`weekend_legs` não tem `user_id` (as 4 colunas de decisão pessoal saíram para
`weekend_leg_user_state` na Etapa 4.1 e foram removidas de `weekend_legs` na
4.3). Quem resolve "quem monitora esta perna" é a view
`weekend_leg_effective`, que faz **cross join com `settings`**
(`sql/etapa4_1_estado_por_usuario.sql:387-414`): a perna não tem UM dono, tem
N — e o robô colapsa esses N num alerta único via MIN de teto
(`src/weekends.py:149-188`, regra provisória da Etapa 4.2).
`weekend_leg_user_state` também não resolve, por ser modelo preguiçoso.
**O número que fechou a discussão (G0, Q8, medido em 14/08/2026): 31 pernas
já alertadas, apenas 4 com linha de estado.** Logo: linha com `route_id` tem
dono trivial (`routes.user_id`); linha com `leg_id` **não tem dono
derivável** — e não se inventa um.

**Resultado do bloco G0 em produção (14/08/2026), tudo batendo com o
esperado:**

| medição | resultado |
|---|---|
| `alert_log` | 75 linhas (53 perna, 22 rota, 0 ambos, 0 nenhum, 0 órfãs) |
| `routes.user_id` | `NOT NULL`, 3 rotas, 0 sem dono, FK para `auth.users` OK |
| índices | 2 (`alert_log_pkey`, `alert_log_leg_sent_at_idx`) |
| RLS | 1 policy SELECT, 0 de escrita, privilégios 7/7/7 |
| `weekend_leg_user_state` | 5 linhas / 5 pernas (1 usuário) |
| Q8 (o que fecha a discussão) | 31 pernas já alertadas, só 4 com linha de estado |

**As 6 decisões de desenho:**

1. **Preenchimento assimétrico — coluna nullable, com FK, sem CHECK.**
   `user_id uuid references auth.users(id) on delete set null`. O backfill
   preenche as 22 linhas de rota via `routes.user_id` (100%, porque Q4
   confirmou `NOT NULL` e zero rota sem dono) e **não toca** as 53 de perna,
   que ficam NULL por desenho. Sem `not null` (metade das linhas não tem
   verdade a preencher); sem CHECK `route_id is null or user_id is not null`
   porque a garantia que ele compraria já vem do Python (keyword-only sem
   default, padrão adotado na D2) e ele custaria reescrita na D4 mais um modo
   de falha no pior lugar possível (decisão 2).
   - **Ressalva registrada sobre o `on delete set null`:** a cláusula é a
     declaração de intenção correta, mas **não é garantia de preservação de
     histórico**. As FKs existentes de `alert_log` são `on delete cascade`;
     apagar a conta apaga `routes` e cascateia as linhas de rota de
     `alert_log` antes de o `set null` ter qualquer efeito. Ele só vale para
     caminhos que não passam por `routes`. Registrado assim para não deixar
     no repositório uma garantia que o schema não dá.
2. **Risco de insert como restrição de desenho, não detalhe.** Os dois
   inserts (`src/main.py`, caminho de rota e caminho de perna) acontecem
   **depois** de a mensagem do Telegram já ter saído, e não tinham
   `try/except`; no caminho de perna o insert está **dentro de um laço**, de
   modo que uma exceção cancelava os alertas das pernas seguintes, o resumo
   semanal de segunda e o exit code correto. Daí a DDL desta fatia ser
   incapaz de rejeitar um insert que hoje passa (sem `not null`, CHECK ou
   UNIQUE). **Além disso a fatia protege os dois inserts** com `try/except`
   que marca `had_error = True` (exit 1 no fim, mesmo padrão de
   `process_route`) e loga com prefixo procurável **`[alert_log] FALHA AO
   GRAVAR`** + traceback, sem abortar o laço. Consequência aceita: sem a
   linha gravada o cooldown não é alimentado e o mesmo alerta pode sair de
   novo no dia seguinte — degradação recuperável, ao contrário de matar a
   execução com o usuário já avisado.
3. **Índice: não recriar.** A D2 previu recriá-lo como `(leg_id, user_id,
   sent_at desc)`; com as linhas de perna 100% NULL isso não serviria
   consulta nenhuma, e a forma útil depende do formato final da consulta da
   D4. A forma final do índice é decisão da D4 (correção registrada também na
   subseção "Fatia D2", decisão 4, para não virar pendência fantasma). O
   bloco V4 prova que a D3 não tocou no índice.
4. **RLS: fronteira na D4, nada em D3.** Medido: `alert_log` não tem
   consumidor além do robô (`grep` em `docs/` → zero; o robô usa
   `service_role`, que ignora RLS). Apertar o ramo de perna para
   `user_id = auth.uid()` com `user_id` NULL esconderia 100% do histórico de
   perna; o predicado só passa a ser expressável quando a D4 escrever dono em
   linha de perna. O ramo de rota já é dono-a-dono via subconsulta em
   `routes`. O bloco V5 prova que a postura de acesso não mudou.
5. **Gravação.** Rota: `insert_alert_log` ganhou `user_id` **keyword-only e
   sem default**, e `main.py` passa `r["route"]["user_id"]` (a chave existe —
   `get_routes` usa `select=*`). Perna: `insert_weekend_alert_log` **não
   ganhou parâmetro e não manda a chave** — a linha nasce NULL, com o motivo
   registrado no docstring. Descartada a alternativa de um parâmetro
   obrigatório que hoje só aceitaria `None`: assinatura que existe só para
   ser trocada na D4, sem impedir erro nenhum agora.
6. **Compatibilidade com a D4.** Deixa pronto: coluna nullable com semântica
   de NULL documentada, caminho de rota já gravando dono, `try/except` nos
   dois inserts (a D4 multiplica inserts, um por usuário por alerta) e a
   marca d'água do deploy. **Não faz, para não travar a D4:** `not null`,
   CHECK, UNIQUE, recriação de índice, mudança de RLS, backfill de linha de
   perna, e **nada** em `resolve_effective_leg_state`/MIN de teto — aposentar
   o MIN é da D4.
   - **Consequência registrada para a D4 decidir (não resolver aqui):** um
     cooldown por usuário que filtre `user_id = U` não enxerga linha
     histórica com NULL — logo após a D4 entrar, pode sair um re-alerta por
     (perna, tipo). A D4 escolhe entre filtrar `user_id = U or user_id is
     null` na transição ou aceitar o re-alerta.

**Marca d'água do deploy (bloco V6 do script) — por que existe:** depois da
D4, `user_id` NULL em linha de perna passa a ter **dois** significados
possíveis (linha anterior à individualização vs. linha nova em que a gravação
do dono falhou), e a D4 não terá como separar os dois olhando só o dado. O V6
congela a fronteira: total de linhas e `max(sent_at)` no momento do deploy.
`alert_log.id` é `uuid` (`gen_random_uuid()`), que não ordena — por isso
`max(id)` não é registrado.

> **RESULTADO REAL (V6, executado e verificado em produção em 14/08/2026),
> também copiado para o cabeçalho de `sql/fatia_d3_user_id_alert_log.sql`:**
> `marca_dagua_em` = `2026-08-15 01:03:24.670155+00` ·
> `linhas_total` = `78` · `linhas_perna` = `54` ·
> `linhas_perna_sem_dono` = `54` · `linhas_rota_com_dono` = `24` ·
> `max_sent_at` = `2026-08-14 11:37:28.822753+00`

**Arquivos alterados:** `sql/fatia_d3_user_id_alert_log.sql` (novo — Parte 1);
`src/supabase_client.py`, `src/main.py` (Parte 2);
`tests/test_supabase_client.py`, `tests/test_etapa3_cooldown.py` (Parte 3,
+7 testes novos, 227 no total, suíte verde). `rules.py`, `weekends.py`,
`live_check.py`, `telegram_notifier.py`, `bot_commands.py` e `docs/`
**não foram tocados**.

**Call sites auditados antes de mudar a assinatura** (correção pedida no chat
de planejamento): as duas funções têm **uma única chamada real cada**, ambas
em `src/main.py`; os 4 usos em `tests/test_etapa3_cooldown.py` são `patch()`,
e `docs/`/`scripts/` não as referenciam. Como o `patch()` é sem `autospec`, o
mock não valida assinatura — por isso a Parte 3 acrescentou testes que batem
na **função real** (payload e `TypeError` de assinatura), em
`tests/test_supabase_client.py`.

**ORDEM DE DEPLOY — janela mais folgada que a da D2:** SQL primeiro, código
depois. Se uma execução do robô cair no meio, **não é defeito**: a coluna é
nullable e o código antigo simplesmente não a envia, então a linha de rota
nasce NULL e é recuperada re-rodando o Bloco 2 (idempotente, guarda
`user_id is null`). Não existe aqui o análogo da "órfã classificável" da D2.

**VERIFICAÇÃO — PARCIAL.** Itens 1-3 concluídos; 4-6 dependem da próxima
execução do robô com o código publicado, ainda não aconteceu:
1. ✅ Rodar `sql/fatia_d3_user_id_alert_log.sql` no SQL Editor e conferir G0 e
   V1-V6 contra os esperados declarados no próprio script. **Concluído e
   verificado em produção em 14/08/2026** — todos os blocos (G0, Bloco 1,
   Bloco 2, V1-V6) bateram com o esperado.
2. ✅ Publicar o código da Parte 2 e re-rodar o Bloco 2 se uma execução do
   robô caiu entre o SQL e o deploy. **Código publicado no commit `5352e3f`**
   — nenhuma execução do robô caiu entre o SQL e o commit, então o Bloco 2
   não precisou ser re-rodado.
3. ✅ Copiar o resultado do V6 (marca d'água) para o cabeçalho do script e
   para a caixa acima. **Feito** — resultado real registrado nos dois
   lugares.
4. Falta: evidência de curto prazo — a próxima linha de **rota** (~1/dia,
   não passa pelo filtro de janela de compra da D1) nasce com `user_id`
   preenchido.
5. Falta: a próxima linha de **perna** nasce com `user_id` NULL —
   comportamento esperado, não defeito.
6. Falta: **`had_error` não disparou** — explicitamente, não basta "sem
   traceback novo": com o `try/except` da decisão 2, um deploy fora de ordem
   passa a degradar quieto (todo insert de rota falharia, o cooldown de rota
   pararia de ser alimentado), e o sinal fica no exit code e na linha
   `[alert_log] FALHA AO GRAVAR` do log do Actions.

**A Fatia D3 só deve ser marcada como CONCLUÍDA depois dos itens 4-6
acima** — mesmo critério de D1 e D2. SQL executado e código publicado, mas a
verificação pós-deploy com o robô rodando o código novo ainda não aconteceu.

---

### Fatia D4 — avaliação por usuário (✅ CONCLUÍDA — implementada 15/08/2026, commit `8a54529`; SQL executado e verificado; verificação pós-deploy fechada em 19/11/2026)

Última fatia da Etapa 6. Fecha a "JANELA ABERTA 2" (acima).

**Achado que barateou a fatia:** o `user_id` **já chegava** em toda linha de
`weekend_leg_effective` (`supabase_client.get_effective_leg_state` sempre
selecionou a coluna) e era **descartado** por `resolve_effective_leg_state`,
que lia só `leg_id`, `status` e `price_ceiling`. Não foi preciso view nova,
grant novo nem mudança de RLS para ter o dono em mãos no ponto de avaliação.

**A garantia central: NENHUMA consulta de preço cresce com o número de
usuários.** A linha de corte é visível na ordem do corpo de
`evaluate_and_record_leg_price`: gravar preço, ler histórico, classificar
suspeita e resolver a janela de compra acontecem **uma vez por perna** (fatos
de mercado e regras de sistema); teto, `weekend_opportunity_pct` e cooldown
acontecem **por usuário**; `update_weekend_leg` e `insert_weekend_leg_run_log`
voltam a acontecer uma vez por perna. O `set` de `fetch_keys` de
`process_all_weekend_legs` é derivado só de (mês, aeroporto, direção) — nunca
de usuário. O leque abre **no laço de envio de `main.py`, e só nele**.

**Dois dicts com papéis distintos substituem o `weekend_settings` extinto:**
`system_config` (configuração do sistema, igual para todos) e `settings_cache`
(configuração por usuário, consultada dentro do laço). `select_batch` e
`run_daily_batch` leem **só** o primeiro; `settings_by_user` é carga opaca que
o lote transporta e nunca inspeciona.

**Regra de chaveamento — a chave é a PRESENÇA do usuário monitorando, não a
existência de teto.** `resolve_effective_leg_state` devolve
`{leg_id: {user_id: teto_ou_None}}`; usuário monitorando **sem** teto entra
como `{user_id: None}`, nunca é omitido. Com isso, **dict vazio significa
exatamente uma coisa: ninguém monitora aquela perna** — é o que torna
inequívoco o marcador do modo degradado. Espelhar ali o filtro do MIN antigo
(que descartava quem não tinha teto) faria uma perna com um único usuário sem
teto virar `{}` e ser lida como "perna sem dono".

**A bifurcação degradada sobrevive, e a ORDEM dos dois testes é a garantia.**
Em `get_active_legs`, `degraded = not state_rows` é fato da **carga inteira**
(erro de dado: o robô degrada e avisa) e **curto-circuita** o teste **por
perna** de "ninguém monitora" (estado normal: a perna terminou). Fundir os dois
num `continue` só esvaziaria a fila em silêncio no modo degradado — um erro de
dado virando "acabou o trabalho". Protegido pelo teste
`test_no_settings_keeps_the_whole_queue_without_inventing_ceiling`, que roda no
nível de `get_active_legs` de propósito: no nível do report a perna nem seria
produzida e o teste ficaria verde sobre conjunto vazio.

**Modo degradado: caminho separado, SEM sentinela em `per_user`.** Com `perna
sem dono`, `per_user` fica `[]` e a decisão vai num campo próprio
(`degraded_alert`); o laço de envio manda a mensagem e **não grava em
`alert_log`**. Uma entrada sentinela com `user_id=None` gravaria NULL e (a)
contradiria a verificação desta fatia, que declara "linha nova com NULL é
defeito", e (b) criaria um **terceiro** significado de NULL do mesmo lado da
marca d'água da D3 (`max_sent_at = 2026-08-14 11:37:28.822753+00`), que existe
justamente para separar "linha anterior à individualização" de "gravação de
dono que falhou". O limiar do ramo degradado sai de `DEFAULT_SETTINGS`, o que
**preserva** o valor que já saía nesse cenário (15%), e os filtros comuns
continuam valendo: `suspicious` e `in_buying_window` são calculados **antes**
da bifurcação, então os dois ramos leem o mesmo valor por construção — a janela
de compra da D1 (produção desde 12/08/2026) não é reaberta.

> **DIFERENÇA REAL EM RELAÇÃO A ANTES, registrada como diferença e não como
> equivalência:** no modo degradado o cooldown **deixa de ser alimentado** (não
> há linha em `alert_log`), então o mesmo alerta de oportunidade pode repetir a
> cada execução até a linha de `settings` voltar a existir. Antes da D4 isso
> não acontecia — o insert degradado gravava sem dono e o cooldown consultava
> só por `leg_id`. Aceito por três razões: o cenário exige zero linha em
> `settings` e nunca ocorreu em produção; o modo já é anunciado no Telegram a
> cada execução; e a alternativa (consultar `user_id is null`) casaria com as
> 54 linhas históricas — que são do usuário real, gravadas antes da coluna
> existir — corrompendo permanentemente a separação de significados que a D3
> construiu. Dano permanente contra incômodo temporário.

**D-4b — `notification_mode` das rotas passa a ler o dono real.** Não é escopo
novo: `main.py:455` lia de `weekend_settings` e **perde a fonte** quando a
variável é apagada; a fatia não compila sem resolver. Passa a ler
`settings_cache[route["user_id"]]`, mesmo padrão que `freshness_hours` e
`stale_alert_policy` já usavam — `notification_mode` era a única das três lendo
do "menor `user_id`", a mesma classe de bug que a D2 corrigiu no cooldown. Os
reports passam a ser agrupados por dono: um resumo por dono em `daily_summary`,
alertas individuais para donos em `alert_only`, cada um com as notas das rotas
dele. Com um usuário só, comportamento idêntico ao de antes. **Fora de escopo,
e explicitamente NÃO corrigido:** a semântica invertida de `notification_mode`
em `rules.py:80-81` (`daily_summary` **desliga** o cooldown de perna e faz o
usuário receber **mais** alertas) — bug pré-existente e independente. A D4
individualiza a **leitura** da coluna, não corrige a semântica.

**SQL executado e verificado em produção, 10/10 blocos, zero gate
disparado.** Resultados medidos:
- **G0-Q1** (antes do Bloco 1): `usuarios_settings=1`,
  `user_id=c72bf50e-16f7-48fd-9c86-7b49dea1551e`, `contas_auth=1`,
  `coluna_display_name_existe=false`.
- **G0-Q2**: `132 / 1 / 132 / 132 / 132 / 0` — granularidade exata, **zero**
  linha sem teto. Os dois gates (`usuarios_distintos > 1`,
  `linhas_sem_teto > 0`) não dispararam.
- **G0-Q3**: `weekend_opportunity_pct=15`, `realert_days=1`,
  `notification_mode=alert_only`, `weekend_default_ceiling=300`,
  `stale_alert_policy=warn`, `freshness_hours=24`.
- **G0-Q4 — PREVISÃO do re-alerta único de transição, a conferir DEPOIS do
  deploy do código: 1 perna exposta a re-alerta de TETO, 0 de OPORTUNIDADE.**
  É o número que o item 9 da verificação, abaixo, confere.
- **G0-Q5/Q6**: baseline de postura de acesso medido; `anon` vê **0** linhas
  de `settings` — o gate `linhas_settings_vistas > 0` não disparou.
- **BLOCO 1**: coluna `display_name` criada; `display_name='Elton'` gravado
  no usuário real.
- **V1 / V2-A / V2-B / V3**: idênticos ao esperado — postura de acesso
  inalterada, campo a campo. `has_column_privilege` devolvendo `true` é o
  resultado correto (privilégio herdado da tabela), não regressão.

Com o nome já gravado no banco, o item 6 da verificação (abaixo) vira
asserção afiada: a mensagem **tem** que trazer `Elton`, e um `uuid[:8]` ali é
defeito inequívoco — não mais "coluna vazia, fallback correto" indistinguível
de "lookup quebrado".

**Sem REVOKE e sem GRANT, e o motivo é de fato, não de estilo:** em Postgres o
privilégio de coluna é herdado da **tabela**, e `revoke ... (display_name) on
settings from anon` executa sem erro **sem restringir nada** — deixaria no
repositório uma garantia falsa, com verificação "passando", enquanto o acesso
continua idêntico. No lugar: **medir antes** (G0-Q5 e G0-Q6, este último
provando por personificação que `anon` vê 0 linha de `settings`) e **provar
igualdade depois** (V2, esperado literal "idêntico ao G0, campo a campo"); o V3
registra por escrito por que `has_column_privilege` devolve `true`, para
ninguém ler esse `true` no futuro como regressão introduzida aqui.

**Ordem de deploy: SQL primeiro, código depois — a janela é a mais folgada das
quatro fatias, nos dois sentidos.** SQL feito com código velho no ar: a coluna
fica inerte. Ordem invertida por acidente: `get_all_settings` usa `select=*`,
então a chave não vem, `.get("display_name")` devolve `None` e o fallback do
uuid entra — é o fallback trabalhando, não degradação. **O que muda
comportamento é o deploy do CÓDIGO**, e na primeira execução seguinte: o
re-alerta único da transição de cooldown por usuário, do tamanho exato medido
em G0-Q4. Não é defeito, é a transição prevista.
**Reversão:** `git revert` do commit de código (a coluna pode ficar);
`alter table settings drop column if exists display_name` é seguro com o código
novo no ar ou fora dele — diferente da D3, aqui não existe caminho de insert
que mande a coluna, `display_name` é só LIDO pelo robô.

**Testes: 267 passando (eram 227).** 40 novos/reescritos, nos níveis certos —
`get_active_legs` (fila), report (avaliação por usuário e ramo degradado),
`main.py` (fan-out de envio e gravação) e apresentação (`user_label`, mensagem).

**RESSALVA HERDADA DA D3, que pesa nesta fatia.** A D3 foi liberada com o item
4 da verificação **não observado**: a gravação de `user_id` em linha de **rota**
nunca foi vista em produção (a evidência de 14/08 08:37 BRT é anterior ao
deploy das 22:03, e nenhuma linha de rota nasceu desde então). Ou seja, o
caminho de rota **não serviu de ensaio** para o de perna. Se existir defeito na
montagem do payload com `user_id`, ele vai se manifestar **aqui**. Isso eleva a
importância do item 5 abaixo.

**SQL EXECUTADO E VERIFICADO (10/10 blocos, zero gate). O QUE FALTA É O
DEPLOY DO CÓDIGO E A VERIFICAÇÃO PÓS-DEPLOY.**

✅ **FECHADO — SQL (executado em produção, 15/08/2026):**
1. Script rodado bloco a bloco. Os três gates **não** dispararam:
   `usuarios_distintos=1`, `linhas_sem_teto=0`, `linhas_settings_vistas=0`.
2. Coluna `display_name` criada e populada (`'Elton'`). V1/V2/V3 conferidos:
   postura de acesso idêntica ao baseline, campo a campo.
3. Previsão do re-alerta único de transição ANOTADA em G0-Q4: **1 perna
   exposta a re-alerta de TETO, 0 de oportunidade**. É o número a conferir
   depois do deploy (item 9 abaixo).

⏳ **EM ABERTO — deploy do código e verificação pós-deploy.** **Itens 5 e 6
✅ CONFIRMADOS em 17/08/2026** (ver o texto de cada um abaixo); os demais
seguem em aberto. **A numeração NÃO foi alterada** — ver a "Nota de
numeração" no fim desta lista.
4. Publicar o código (commit único: código + testes + documentação). Janela
   de deploy: entre execuções do robô (08h–20h BRT) — mesmo cuidado dos
   deploys anteriores, evita a ordem invertida no meio de uma execução.
5. ✅ **CONFIRMADO (17/08/2026) — PROVA DIRETA DE BANCO. A linha de PERNA em
   `alert_log` nasce com `user_id` PREENCHIDO.**
   *Enunciado original:* a próxima linha de PERNA em `alert_log` nasce com
   `user_id` preenchido. Fronteira: a marca d'água da D3 —
   `max_sent_at = 2026-08-14 11:37:28.822753+00`, 78 linhas. Linha nova com
   NULL seria **defeito** — esta é a primeira observação real da gravação de
   dono em `alert_log`, não a confirmação de algo que já funcionou (ver
   "ressalva herdada da D3" acima).
   **Gatilho:** o primeiro alerta de perna real desde o deploy da D4 disparou
   sozinho em produção em **17/08/2026 ~08h16 BRT** — fim de semana de
   **29/01/2027, perna de VOLTA, R$ 334**, dentro do teto registrado na
   própria linha.
   **Evidência:** script [sql/etapa7_item5_verificacao_alerta_2908_2027.sql](sql/etapa7_item5_verificacao_alerta_2908_2027.sql)
   rodado manualmente pelo usuário no SQL Editor em 17/08/2026. Resultado
   real na janela **17/08/2026 08:00–09:00 BRT**: **3 linhas** de
   `alert_log`, **todas** com `leg_id` preenchido e **todas** com `user_id`
   preenchido com o UUID do usuário principal
   (`c72bf50e-16f7-48fd-9c86-7b49dea1551e`) — **zero NULL**. `reason` nas
   três: `abaixo da meta fixa (R$ 500.0)`.
   **Os `id` das 3 linhas não foram transcritos para o registro** — o
   resultado chegou como contagem e conteúdo dos campos, não linha a linha.
   Fica anotado como lacuna de registro, **não** como dúvida sobre o
   resultado: a asserção do item 5 (zero `user_id` NULL em linha nova de
   perna) está confirmada com o que foi observado. Se os `id` forem
   necessários depois, o script é re-rodável e a janela é a mesma.
   **Fato colateral observado, NÃO resolvido aqui:** o `reason` das três
   linhas cita **R$ 500,0** como meta, enquanto o teto padrão registrado
   neste plano e no `STATE.md` é **R$ 300** (recalibração de 04-05/08/2026) —
   e é o R$300 que aparece nas três execuções da E7-5, inclusive na de 17/08
   ~08h BRT ("2 usuários, menor teto R$ 300"). Um teto de R$500 explicaria o
   disparo a R$334, que a R$300 não teria acontecido. **Divergência
   registrada como fato, sem causa investigada** (override por perna em
   `weekend_leg_user_state`? novo save do teto padrão? outra coisa?) — não
   afeta a confirmação do item 5, que é sobre `user_id`, e não sobre qual
   teto foi usado. Fica como pendência nomeada para rodada futura.
   **LIMITE EXPLÍCITO DESTA PROVA — não é fan-out.** As 3 linhas são todas do
   **MESMO** usuário. Este resultado **NÃO** prova `alert_log` recebendo
   linhas com **dois `user_id` distintos na mesma execução** — que é
   exatamente o que continua faltando para fechar a **E7-5** por completo.
   São itens diferentes; confirmar o 5 não fecha a E7-5.
   **EVIDÊNCIA PARCIAL ADICIONAL (17-18/08/2026).** A execução primária de
   18/08 ~08h BRT (run `87096672271`) mostra, no log de execução, decisão
   **INDIVIDUAL por usuário**: os dois `user_id` reais — Elton
   (`c72bf50e...`) e Gustavo (`2446ec67...`) — aparecem processados
   **separadamente** em linhas de supressão por janela de compra. Confirma
   que o laço por usuário decide por conta própria (cada `user_id` avaliado
   e registrado à parte), mas **não fecha** o que falta: continua sem
   observação de `alert_log` recebendo linhas com dois `user_id` distintos
   **na mesma execução** — supressão por janela não é linha de alerta.
   Registrado como evidência parcial; confirmar o 5 não fecha a E7-5.
6. ✅ **CONFIRMADO (17/08/2026) — CAMADA DE MENSAGEM. A mensagem no Telegram
   traz o nome do usuário, não `uuid[:8]`.**
   *Enunciado original:* a mensagem no Telegram traz **`Elton`** — o nome
   **já está gravado** no banco — e o teto de quem disparou. Um `uuid[:8]`
   ali seria defeito inequívoco.
   **Evidência:** print de tela da mensagem real do bot, **17/08/2026 08h16
   BRT** (o mesmo alerta que serviu de gatilho ao item 5), exibindo
   **"👤 Elton"**. É prova da camada de **mensagem** (`user_label` +
   `settings.display_name`, populado na D4) — e **só** dela.
7. `had_error` **não** disparou: exit 0 no Actions e zero ocorrência de
   `[alert_log] FALHA AO GRAVAR`. Não basta "sem traceback novo".
8. Os dois avisos provisórios pararam de sair: nenhuma mensagem desse tipo no
   canal.
9. **Re-alerta de transição**: conferir que o observado bate com a previsão
   de G0-Q4 (**1 perna de teto, 0 de oportunidade**) e que **não se repete**
   na execução seguinte.
10. **Regressão: critério ESTRUTURAL, não comparação com execuções
    passadas.** Comparar com ontem **não é aferível** — o lote `fli` seleciona
    por rotação da perna menos checada, então o conjunto avaliado muda a cada
    execução por desenho; "mesmas pernas alertadas que ontem" mediria a
    rotação, não a fatia. Por perna avaliada com dono: `per_user` tem
    **exatamente 1 entrada**, o teto usado é o `weekend_default_ceiling`
    atual (lido em G0-Q3, R$300), e a decisão bate com o que
    `rules.evaluate_good_price` devolveria para aquele preço e aquele teto,
    conferido no log da própria execução. A regressão é verificada contra a
    **regra**, que é determinística, não contra a **amostra**, que é
    rotativa.

**NOTA DE NUMERAÇÃO — CORREÇÃO REGISTRADA EXPLICITAMENTE (17/08/2026).** A
numeração vigente desta lista, desde o registro original acima, é e continua
sendo:
- **item 5 = `user_id` preenchido na linha de perna em `alert_log`** — camada
  de **BANCO**, só verificável consultando o banco direto;
- **item 6 = nome do usuário na mensagem do Telegram** — camada de
  **MENSAGEM**, verificável por print de tela.

Um prompt de outro chat, **na mesma data (17/08/2026)**, descreveu
incorretamente a verificação da mensagem do Telegram como sendo o "item 5".
**Isso está errado.** Confirmar "👤 Elton" na mensagem prova o item **6**; a
prova do item **5** exigiu o `select` em `alert_log`, feito em separado. Os
dois fecharam na mesma data, por evidências de naturezas diferentes, e **a
numeração não mudou** — registrado aqui para que revisões futuras deste
arquivo não reabram a ambiguidade.

**ESTADO DOS DEMAIS ITENS — conferido no texto deste plano em 17/08/2026, não
presumido.** Os itens **4 e 7-10 seguem sem marca de fechamento** neste
arquivo; nenhuma rodada anterior os fechou aqui. Ressalva sobre o item 4
(publicar o código): as execuções registradas na E7-5 rodaram com o código
novo, o que indica que o deploy aconteceu de fato — mas **o fechamento nunca
foi registrado**, então fica como **pendência de registro**, não como item
confirmado. Itens 7-10 não foram objeto desta rodada e não foram avaliados.

**A Fatia D4 só deve ser marcada como CONCLUÍDA depois dos itens 4-10** —
mesmo critério de D1, D2 e D3. **Não foi marcada nesta rodada:** fecharam só
os itens 5 e 6.

**✅ FECHAMENTO (19/11/2026) — itens 4 e 7-10, com a evidência disponível
(`HISTORICO.md` item 28):**
- **Item 4: ✅** código publicado no commit `8a54529` (15/08/2026).
- **Item 7: ✅** varredura dos 169 logs do `daily.yml` de 15/08 a 06/11/2026 —
  zero `[alert_log] FALHA AO GRAVAR`.
- **Item 8: ✅ por log e código** — zero linha "provisório" nos mesmos 169
  logs; bloco renomeado para "avisos de DEGRADAÇÃO"
  (`telegram_notifier.py:413`). Canal do Telegram não conferido.
- **Itens 9 e 10: não verificados, aceitos.**

**Com isso a Fatia D4 está CONCLUÍDA.**

#### Duas decisões fechadas, com gatilho de revisão nomeado (param de ricochetear)

**D-6 — índice de `alert_log`: DECIDIDO não recriar.** A D2 previu
`(leg_id, user_id, sent_at desc)` para a D3; a D3 reviu e passou a decisão para
cá. **Fica como está**: `alert_log_leg_sent_at_idx (leg_id, sent_at desc)`.
Motivo: 78 linhas na marca d'água da D3, crescendo 1-3/dia; `leg_id` já é a
coluna seletiva, e acrescentar `user_id` a um índice sobre tabela desse tamanho
não muda plano de execução nenhum. **Gatilho de revisão:** quando `alert_log`
chegar à ordem de **dezenas de milhares de linhas** (no ritmo atual, ordem de
anos) — reavaliar aí, com medição. Até lá **não é pendência**. O bloco G0-Q5
prova que a D4 não tocou no índice.

**D-7 — RLS do ramo de perna em `alert_log`: DECIDIDO não apertar aqui; vira
item NOMEADO da Etapa 7.** Depois da D4 o predicado `user_id = auth.uid()`
passa a ser *expressável* pela primeira vez (linha nova nasce com dono), mas
continua **não verificável**: `alert_log` não tem consumidor fora do robô
(`grep` em `docs/` → zero; o robô usa `service_role`, que ignora RLS) e provar
isolamento exige duas contas. Apertar agora seria mudar política de segurança
em produção sem forma de observar o efeito, e ainda esconderia as 54 linhas
históricas com `user_id` NULL. **Endereço:** item nomeado da Etapa 7 (criação
da 2ª conta), junto com a prova de isolamento ponta a ponta. **Não é pendência
solta** e não deve reaparecer como "pendente" em fatia intermediária.

> **Endereço concreto (15/08/2026):** é a fatia **E7-3** da seção "Etapa 7"
> abaixo. A ordem final ficou **depois** da criação da conta, não antes — ver
> FECHADA-3.

---

## Etapa 7 — criação da conta do segundo usuário

Concluída (E7-0 a E7-4 em 15-16/08/2026, E7-5 em 24/08/2026 com evidência ampliada em 05/09/2026, E7-6 e E7-7 em 05/09/2026). Detalhe completo movido para `HISTORICO.md`, item 27.

### Verificação de produção da E7-7 — ✅ CONFIRMADA (07/09/2026)

Mensagem real recebida no Telegram em 07/09/2026 (segunda-feira, run das
~13:10 BRT — atrasado do horário habitual de ~08h, mas primeira execução do
dia, então carregou a flag de `primary_run` normalmente):

```
📅 Resumo semanal — pernas RIO↔BSB
👤 Gustavo: 0 de 90 pernas compradas
👤 Elton: 0 de 90 pernas compradas
Janela de compra a partir de 29/01/2027
```

Confirmado: duas linhas por usuário, nenhum traço do formato antigo (linha
única combinada), denominador `90` consistente com a janela de compra.
Gustavo aparece antes de Elton porque a ordenação é por `user_id` (UUID), não
por nome — comportamento esperado, já registrado no plano original, não é
bug. Fecha a última pendência da E7-7 e da Etapa 7 como um todo.

Mesmo padrão das verificações de segunda-feira anteriores (pendência 13 da
Etapa 4.2 e Fatia D1, ambas registradas na seção 3 do `STATE.md`).

---

## Etapa 4.2 — virada de leitura (pendências 1–11 e 13 concluídas; 12 em aberto)

**Etapa 4.1 concluída e verificada em 01/08/2026.** A estrutura nova
(`weekend_leg_user_state`, `settings.weekend_default_ceiling` como teto padrão
por usuário, `weekend_leg_ceiling_audit`, view `weekend_leg_effective`) existe
no banco de produção e passou pelos blocos A–G. Detalhe no `HISTORICO.md`,
item 17; tabelas da verificação em `AUDITORIA-MULTIUSUARIO.md`. Nada lê a
estrutura nova ainda — é o que esta etapa faz.

> **O teto padrão é um valor vivo.** A fonte de verdade é
> `settings.weekend_default_ceiling`, editável no painel (Compras → "Salvar meu
> teto padrão"). Já mudou uma vez (250 → 300, em 04/08/2026) e deve mudar de
> novo conforme a calibração com preços reais de ida vs. volta avança. Nenhum
> texto de plano, código ou documentação deve fixar o número — sempre apontar
> para a coluna. Números datados em registros históricos abaixo ficam como
> estão: são fotografia do que valia naquele dia, não afirmação sobre hoje.

> ### ⚠️ REGRA DE JANELA ABERTA — vigente agora, entre a 4.1 e a 4.2
>
> Entre a 4.1 e a 4.2 **o estado vive em dois lugares**: o mundo antigo
> (`weekend_legs`) continua sendo o que o painel e o robô leem e escrevem, e o
> mundo novo (`weekend_leg_user_state`) existe mas está parado na fotografia do
> dia da cópia.
>
> Consequência prática: **teto editado no painel nesse intervalo vai para a
> coluna velha** (`weekend_legs.price_ceiling`), **a auditoria nova não
> enxerga** (a trigger está na tabela nova), e o re-sync da 4.2 vai ter que
> transformar aquele valor em **override explícito** em
> `weekend_leg_user_state.price_ceiling`, com registro próprio na auditoria.
> Se passar batido, o ajuste manual some na virada.
>
> **Enquanto a 4.2 não fechar: não editar teto no painel.**
>
> **✅ ENCERRADA (04/08/2026).** Confirmada por execução real do re-sync
> (pendências 1 e 2, `sql/etapa4_2_resync.sql`) — zero teto preso na coluna
> velha, zero campo de estado pendente de cópia. Já estava tecnicamente
> fechada desde as pendências 3/4 (03/08/2026), quando o painel parou de
> escrever em `weekend_legs.price_ceiling`; a execução do re-sync fecha
> formalmente o registro histórico do intervalo. Texto acima mantido para
> contexto de por que a regra existiu. **Não confundir com a "JANELA ABERTA 2"
> abaixo, que segue em aberto até a Etapa 6.**

> ### ⚠️ JANELA ABERTA 2 — painel novo × Telegram velho (decisão 03/08/2026)
>
> A pendência 3/4 vira só o **painel**: passa a ler/escrever
> `weekend_leg_effective` / `weekend_leg_user_state`. O robô e o Telegram
> (`src/weekends.py`, `live_check.py`, `telegram_notifier.py` — pendência 6,
> ainda não implementada) continuam lendo `weekend_legs.price_ceiling`
> diretamente. Consequência: **teto editado no painel deixa de ter qualquer
> efeito nos alertas do Telegram** até a Etapa 6 entrar.
>
> **Decisão: sem shadow-write.** Não gravar o teto nos dois lugares ao mesmo
> tempo para remendar esse intervalo — isso reintroduziria o problema que a
> Etapa 4 existe para resolver (`weekend_legs.price_ceiling` é 1 valor global,
> não comporta dois usuários com tetos diferentes). O painel mostra um aviso
> de UI simples perto do campo de teto (sem lógica nova) enquanto durar.
>
> **Fecha sozinha quando a Etapa 6 entrar** (o robô passar a ler o teto
> efetivo por usuário) — não antes.
>
> **✅ PARTE DO TETO ENCERRADA (05/08/2026, com prova de produção em
> 06/08/2026).** As pendências 6/7(leve)/8/9 fecharam a divergência de
> leitura: o robô e o Telegram passaram a ler `weekend_leg_effective`. **Teto
> editado no painel volta a valer no Telegram**, e perna marcada como comprada
> volta a sair da fila do robô. A previsão acima ("fecha só na Etapa 6") estava
> certa sobre o fan-out e errada sobre o teto — dava para separar as duas
> coisas, e foi o que se fez.
>
> A leitura funcionava desde 05/08, mas o valor lido ainda era R$250 — a
> recalibração para R$300 (04/08) não tinha persistido no banco. Corrigido
> manualmente em 05/08 (novo save, confirmado por `weekend_leg_ceiling_audit`).
> **Prova final em 06/08/2026:** execução real do robô, não pulada por cota
> diária ("20/20 pernas checadas, 20 com preço"), registrou as 22 ocorrências
> de teto no log todas em R$300, nenhuma em R$250. Fecha de vez esta parte —
> não só o caminho de leitura, mas o valor que ele lê em produção.
>
> **SEGUE ABERTO até a Etapa 6** (nada disso mudou nesta rodada):
> - **Fan-out de alerta por usuário.** O Telegram é um canal único. Com dois
>   usuários, quem receber o alerta recebe o do teto mais apertado, sem saber
>   de quem é.
> - **Cooldown/dedup por perna × usuário.** Hoje é por perna, global.
> - **Mensagem com nome e valor de cada usuário.**
> - **Limiares gerais de um usuário só** (% oportunidade, cooldown/re-alerta,
>   modo de notificação) — escolhidos de forma determinística (menor `user_id`)
>   e com aviso no Telegram quando há mais de um usuário, mas ainda não
>   individualizados.
>
> Enquanto isso, duas regras **provisórias** governam o caso multiusuário, as
> duas marcadas como tal no código (`weekends.resolve_effective_leg_state`):
> vale o **menor teto** entre os usuários que ainda monitoram a perna, e a
> perna **fica na fila enquanto pelo menos um** usuário a monitorar. Com uma
> conta só — cenário de hoje — as duas são invisíveis.
>
> **✅ ENCERRADA (15/08/2026, Fatia D4).** Os quatro pontos que seguiam
> abertos fecharam de uma vez, na implementação:
> - **Fan-out de alerta por usuário** — o laço de envio de `main.py` manda uma
>   mensagem por (perna × usuário que disparou). O canal do Telegram continua
>   sendo um só; o que mudou é que cada alerta agora é de alguém.
> - **Cooldown/dedup por perna × usuário** — `get_last_weekend_leg_alert`
>   ganhou `user_id` obrigatório, e `alert_log` de perna passou a nascer com
>   dono (a coluna que a D3 criou, agora preenchida).
> - **Mensagem com nome e valor de cada usuário** — `build_weekend_alert_message`
>   recebe a decisão daquele usuário (teto, razão, tipo) e o rótulo dele
>   (`settings.display_name`, com fallback para os 8 primeiros caracteres do
>   uuid).
> - **Limiares gerais de um usuário só** — a escolha por menor `user_id` foi
>   **extinta**, junto com o aviso de Telegram que a anunciava. Cada usuário é
>   avaliado com as configurações dele.
>
> Das duas regras provisórias, **uma morreu e a outra virou definitiva**: o
> MIN de teto entre usuários acabou (cada um leva o seu teto até o ponto de
> avaliação); a regra de fila — a perna fica enquanto **pelo menos um** usuário
> a monitorar — continua valendo e deixou de ser provisória.
>
> **Encerramento é da REGRA, não da verificação em produção**, que segue em
> aberto (código a publicar) — ver subseção "Fatia D4".

**Medição da janela aberta (03/08/2026, chat de planejamento).** Consulta
somente leitura em produção, comparando `weekend_legs` (mundo antigo) com a
fotografia da 4.1 em `weekend_leg_user_state`:

```
tetos_divergentes_janela_aberta:    0
compras_novas_sem_linha_de_estado:  0
linhas_existentes_ja_divergentes:   0
total_linhas_de_estado_hoje:        5
total_compradas_mundo_antigo:       0
total_com_valor_pago_mundo_antigo:  5
```

Confirma que a regra de janela aberta segurou 100% até agora — zero teto
editado no painel desde a 4.1 — e que zero compras/edições novas aconteceram
no intervalo (as 5 linhas de estado continuam idênticas à fotografia).
**Ressalva: isso não elimina o risco em princípio, só descreve o estado
observado nesta data** — o re-sync continua necessário, porque o intervalo
entre agora e a execução real da 4.2 pode gerar divergência nova.

### Pendências nomeadas (12 no total — 1 a 11 concluídas; resta a 12, que é backlog)

1. ✅ **Concluída e executada em produção (04/08/2026).** Re-sync do estado
   antes de virar a leitura — desenhada (03/08/2026), corrigida para a regra
   de não-sobrescrita por campo depois que as pendências 3/4 entraram antes
   do previsto, e executada via `sql/etapa4_2_resync.sql` (mantido no
   repositório, re-rodável). **Resultado: zero divergência** entre 01/08 e
   04/08/2026 — pré-voo (Bloco 0) com `p1_linhas_a_inserir` e todos os
   `p1_*_a_escrever` em 0; execução (Bloco 1) com `parte_a_linhas = 0`. Não
   havia nada a copiar: confirma e estende a medição de 03/08/2026 registrada
   abaixo. Desenho original mantido nesta seção como registro:

   A cópia da 4.1 é uma fotografia. A partir dela,
   todo `paid_price`/nota/compra novo continua indo para `weekend_legs` (mundo
   antigo) e não para `weekend_leg_user_state`. Quanto maior o intervalo 4.1 →
   4.2, mais desatualizada a cópia. O Bloco 7b é re-rodável, mas
   `on conflict do nothing` **não atualiza** linha já criada — o re-sync da 4.2
   precisa de lógica própria. Desenho decidido:
   - Trocar `on conflict do nothing` por
     `on conflict (leg_id, user_id) do update`, escrevendo
     `status`/`notes`/`paid_price`/`purchased_at` de `weekend_legs`, só quando
     o valor mudou (evitar linha de auditoria falsa em campo que não é teto).
   - Idempotência obrigatória: rodar duas vezes seguidas não pode gerar
     segunda linha de auditoria se nada mudou entre as rodadas (mesmo padrão
     já verificado na 4.1).
   - Decisão de timing: o script é genérico e re-rodável, mas só deve ser
     executado de fato imediatamente antes do deploy que vira a leitura — não
     antes.
2. ✅ **Concluída e executada em produção (04/08/2026).** Teto editado no
   painel entre a 4.1 e a 4.2 vira caso especial do re-sync — desenhada
   (03/08/2026) e executada junto com a pendência 1, via
   `sql/etapa4_2_resync.sql`. **Resultado: `p2_tetos_a_escrever = 0` e
   `parte_b_linhas = 0`** — nenhum teto ficou preso na coluna velha no
   intervalo 01/08 → 04/08/2026; confirma a medição de 03/08/2026 (zero
   divergências) e a estende até a data de execução. Desenho original mantido
   nesta seção como registro:

   O guarda 1c do script exige todas as pernas em 250 no momento de rodar, e a
   4.1 por isso não copia teto. Se um teto for editado no painel depois disso,
   ele vai para a coluna velha (`weekend_legs.price_ceiling`), a auditoria nova
   não enxerga (a trigger é na tabela nova), e o re-sync da 4.2 tem que saber
   transformar aquele valor em **override explícito** em
   `weekend_leg_user_state.price_ceiling` — e registrar isso na auditoria com
   origem própria. Se passar batido, o ajuste manual some na virada. Desenho
   decidido:
   - Toda perna onde `weekend_legs.price_ceiling <> 250` no momento em que o
     re-sync rodar de fato (calculado na hora da execução, não hardcoded a
     partir da medição de 03/08/2026, que deu zero divergências) recebe esse
     valor em `weekend_leg_user_state.price_ceiling`, com origem própria na
     auditoria: `origin = 'resync_override'` (distinta de `'migracao'` e de
     `'app'`).
3. ✅ **Concluída, commitada e enviada (03/08/2026).** **`docs/js/compras.js`**
   — ler de `weekend_leg_effective`, escrever em `weekend_leg_user_state`
   (upsert por `leg_id`, sem mandar `user_id`, que tem `default auth.uid()`),
   remover `DEFAULT_CEILING = 200`. Commits `531f34f` (implementação) e
   `9436bc0` (correção de um `return` ilegal fora de escopo de função,
   achado na verificação manual no site publicado). `origin/main == HEAD`
   confirmado após o push. Verificação manual completa (5 passos) realizada
   no site publicado, com login real.

   **Decisão 1 (chat de planejamento, 03/08/2026) — regra de "Salvar" do teto
   por perna:** ao clicar Salvar, o valor do campo naquele momento sempre vira
   override explícito em `weekend_leg_user_state.price_ceiling` — mesmo que
   numericamente coincida com o teto padrão atual do usuário. Não detectar
   "é igual ao padrão, então não é override de verdade": comportamento
   escondido, difícil de prever/debugar, e quebraria no dia em que o padrão
   mudasse (override deixaria de ser fixo, passaria a seguir o padrão novo
   por coincidência de número). Reverter um override e voltar a seguir o
   padrão é ação separada, fora do escopo desta rodada — ver item 12 abaixo.
   A view já expõe `ceiling_is_explicit` (`st.price_ceiling IS NOT NULL`),
   pronta para alimentar essa ação futura sem consulta extra.
4. ✅ **Concluída, commitada e enviada (03/08/2026).** **Botão "aplicar teto a
   todos" muda de significado** (decisão do chat de planejamento, 01/08/2026):
   virou "Salvar meu teto padrão", editando `settings.weekend_default_ceiling`,
   e **não sobrescreve** teto ajustado à mão perna a perna — o `update` em
   massa antigo em `weekend_legs` (`docs/js/compras.js:517`) foi substituído,
   sem filtro por status, e o texto do `confirm()` mudou junto. Mesmos commits
   da pendência 3 (`531f34f`, `9436bc0`).
5. ✅ **Concluída, commitada e enviada (04/08/2026).** **`docs/js/dashboard.js`**
   — mesma troca de fonte de `compras.js` (pendências 3/4): embed
   `weekends.select('*, weekend_legs(*)')` substituído por duas queries
   (`weekends` + `weekend_leg_effective`), agrupadas por `weekend_id` em JS,
   com `error` checado nas duas (antes só `weekends` era desestruturado sem
   checar) — em caso de erro, `alert()` e interrompe, sem renderizar dado
   parcial. Sem `normalizeLegRow` (`leg_id` → `id`): nenhuma função do arquivo
   referencia `leg.id`. Bootstrap virou `async function initPage(session)`
   pelo mesmo motivo do commit `9436bc0` (`return` de tratamento de erro é
   ilegal solto no escopo do módulo). Nenhuma função de render alterada.
   Commit `05c6f97`. `origin/main == HEAD` confirmado após o push.
   Verificação manual no site publicado, logado: teto individual salvo em
   Compras (perna Ida 04/09, override R$ 555) refletido no Dashboard —
   "Ação do dia" contou a perna como abaixo do teto e "Melhores
   oportunidades → Abaixo do teto" mostrou "R$ 536,00 (3% abaixo do teto)",
   consistente com o teto de R$ 555 salvo em Compras; console sem erros.
6. ✅ **Concluída (05/08/2026).** **Teto efetivo no robô e no Telegram.**
   `src/weekends.py`, `live_check.py` e `telegram_notifier.py` liam
   `weekend_legs.price_ceiling` com fallback `or 200`; passaram a ler
   `effective_ceiling`, resolvido de `weekend_leg_effective`.
   - **Ponto de origem único, confirmado antes de codar:** `select_batch`
     (live_check) e `process_all_weekend_legs` (weekends) chamam ambos
     `get_active_legs()`, que era o único chamador de `get_monitoring_legs`.
     Anexar o teto lá alimenta os três sites — não há caminho paralelo.
   - **`or 200` era inofensivo por acidente**, não a causa do bug em produção:
     `weekend_legs.price_ceiling` é `not null`, então o fallback nunca
     disparava. O bug real era ler a **coluna errada** (250 congelado desde a
     pendência 3/4) em vez do teto efetivo. O `or 200` saiu como dívida.
   - Eram **três** `or 200` no Python, não quatro. O quarto provavelmente era o
     `default 200` da coluna em `sql/pernas_desacopladas.sql:36` (DDL, não
     código de aplicação) — ou a contagem original errou.
   - **Sem fallback numérico.** Teto ausente (nenhum usuário em `settings`) é
     erro de dado: a regra de teto sai de cena (`target_price=None`), o preço
     continua sendo gravado, a regra de oportunidade continua valendo, e sai um
     aviso único no Telegram. Nunca um número inventado.
   - MIN entre usuários **restrito a quem ainda monitora** a perna: o teto de
     quem já comprou não deve governar o alerta de quem não comprou. Com um
     usuário só as duas leituras coincidem.
   - **Verificada em produção em 06/08/2026** (execução real, não pulada por
     cota diária): 22 ocorrências de teto no log da execução, todas em R$300 —
     ver "Janela Aberta 2" acima para o incidente de gravação que atrasou essa
     prova (04→05/08) e o detalhe completo.
7. ✅ **Concluída na versão leve (05/08/2026).** **`src/main.py`** — a escolha
   de quem dita os limiares gerais deixou de ser `next(iter(...))` (ordem de
   dicionário) e virou determinística (menor `user_id`) e barulhenta (aviso no
   Telegram quando há mais de um usuário, nomeando o escolhido). Vale para os
   dois sites do mesmo padrão — o de `weekend_settings` e o de
   `notification_mode`, que a pendência original não nomeava.
   - **Correção de desenho feita antes de codar:** `settings_cache` era montado
     a partir de `routes`, então a guarda "mais de um usuário" **nunca
     dispararia** no caso real (segundo usuário não terá rota flexível). Passou
     a ser montado de `get_all_settings()` — a mesma tabela que a view usa no
     cross join. `routes` só complementa usuário sem linha em `settings`.
   - **Não é o loop por usuário** — isso é a Etapa 6. Aqui só se trocou escolha
     implícita por escolha explícita e visível.
8. ✅ **Concluída (05/08/2026).** **Documentação do teto.** `CLAUDE.md` dizia
   "default R$ 200" e o cabeçalho desta seção dizia "= 250"; ambos passaram a
   apontar para `settings.weekend_default_ceiling` como fonte de verdade, **sem
   fixar número** — o valor é vivo (250 → 300 em 04/08/2026, e deve mudar de
   novo). Registros históricos datados ficaram como estão.
9. ✅ **Concluída no caso atual (05/08/2026).** **Fila de scraping por status
   efetivo.** `get_monitoring_legs` filtrava `weekend_legs.status = 'monitoring'`
   na consulta — coluna que o painel parou de escrever nas pendências 3/4.
   Consequência ativa em produção: **marcar perna como comprada no painel não a
   tirava da fila do robô**, e ela seguia gerando alerta de teto. Virou
   `get_all_weekend_legs()` (sem filtro de status) + filtro por status efetivo
   em `get_active_legs`.
   - Regra implementada (decisão do chat — **não reabrir**): a perna fica na
     fila enquanto **pelo menos um** usuário tiver status efetivo
     `'monitoring'`; sai só quando **todos** decidirem outra coisa. Ausência de
     linha em `weekend_leg_user_state` conta como `'monitoring'` — a view já faz
     `coalesce(st.status, 'monitoring')`, então nenhum coalesce foi preciso na
     aplicação.
   - **Modo degradado:** view vazia (nenhum usuário em `settings`) faz a fila
     cair no `weekend_legs.status` antigo, com aviso. Nunca esvazia a fila em
     silêncio.
10. ✅ **Concluída junto com a 6 (05/08/2026).** **Ordenação da fila:
    `price_ceiling` também ordena** (`price_gap` em `src/live_check.py`). Com
    dois tetos para a mesma perna, a ordenação usa o **MENOR teto entre os
    usuários** — quem tem o teto mais apertado puxa a perna pra cima na fila.
    (Decisão do chat de planejamento — **não reabrir**.) Implementada no mesmo
    ponto da pendência 6: `resolve_effective_leg_state` já entrega o MIN, e o
    `sort_key` só consome. Perna sem teto efetivo desempata por último
    (`inf`), como perna sem preço.
11. ✅ **Concluída (05/08/2026).** **Corrigir `sql/etapa4_1_verificacao.sql`** —
    a pendência tinha crescido além de só consolidar E e F numa linha cada,
    depois da investigação de 02/08/2026 (`AUDITORIA-MULTIUSUARIO.md`,
    "Verificação das estruturas novas" e "Lacuna de evidência no artefato de
    verificação"). Entregue: **blocos E e F substituídos e um bloco F2 novo
    inserido entre o F e o G** (desenho aprovado no chat de planejamento).
    Blocos A, B, C, D, G e H não foram tocados. **O arquivo não foi executado
    nesta rodada** — a execução no SQL Editor é manual, como sempre.
    - **Bloco E** — uma única linha de resultado, com `auth.uid()` e
      `current_user` como **colunas-guarda** ao lado das três contagens
      (`view_esp_0`, `estado_esp_0`, `auditoria_esp_0`). Resolve o defeito
      original: o SQL Editor só exibe o último `select` de cada bloco, então
      guarda em `select` separado era descartada em silêncio.
    - **Bloco F** — mesma consolidação, mais o **discriminador que faltava**:
      semeia dentro da própria transação uma linha de
      `weekend_leg_ceiling_audit` com `user_id` sintético alheio
      (`…-0002`, `new_value = 999`), antes de trocar de papel, e depois conta
      quantas o usuário legítimo enxerga (`alienigena_esp_0`, esperado 0). Isso
      só é possível porque `weekend_leg_ceiling_audit.user_id` **não tem FK**
      (decisão do Bloco 4 da 4.1). As outras colunas do bloco continuam sendo
      regressão do caminho legítimo, não prova de isolamento.
    - **Bloco F2 (novo)** — prova em produção a RLS de **escrita** de
      `weekend_leg_user_state`, que até aqui só tinha sido testada num Postgres
      descartável. Par de tentativas: insert com `user_id` alheio (deve ser
      rejeitado) e insert com `user_id` próprio (deve ser aceito), cada uma com
      o `sqlstate` capturado. O par junto é o que separa "o `with check` compara
      o uuid" de "está bloqueando tudo por outro motivo" — o que faria o teste
      passar por engano. Esperado: `bloqueado 42501` (RLS) e `aceito`; um
      `23503` no primeiro significaria que quem barrou foi a FK de
      `weekend_leg_user_state.user_id`, não a RLS.
    - Sub-item "limpar do `.sql` os resultados colados como tabelas markdown":
      **já estava resolvido ANTES desta sessão** — o arquivo já estava limpo em
      disco (restaurado ao último commit no housekeeping de 05/08, ver
      `STATE.md`). Não é entrega desta rodada; registrado só para fechar a
      lista.
    - **Limite que permanece, agora com motivo técnico documentado:** o
      isolamento de `weekend_leg_effective` e de `weekend_leg_user_state` entre
      **duas contas reais** continua **não demonstrável até a Etapa 7**. Não é
      lacuna vaga: a view depende de duas linhas em `settings`, e `settings.user_id`
      tem FK para `auth.users` (`settings_user_id_fkey`, confirmado em produção
      em 05/08/2026 — ver `AUDITORIA-MULTIUSUARIO.md`, seção 2), então não há
      como semear um segundo dono ali sem criar conta de verdade. O bloco F2
      cobre o que dava para cobrir com uma conta só (a RLS de escrita); o resto
      é o primeiro ato depois de criar a segunda conta.
    - **✅ Prova de produção (05/08/2026):** os três blocos (E, F, F2) rodaram
      no SQL Editor em produção e bateram exatamente com o esperado — ver
      `STATE.md`, entrada de sessão de 05/08/2026, para os números completos.
12. ✅ **Concluída (20/11/2026).** Botão discreto "usar teto padrão" em
    Compras, só em perna NÃO comprada (monitorando ou dispensada) com
    `ceiling_is_explicit = true`. Grava `price_ceiling = NULL` na linha do
    usuário em `weekend_leg_user_state` (upsert parcial — não apaga a linha;
    status, notas e valor pago intactos); o trigger de auditoria registra a
    mudança. Detalhe em `HISTORICO.md` item 34. Texto original abaixo.
    **Backlog — "limpar override" por perna** (registrado 03/08/2026, fora do
    escopo da pendência 3/4). Ação para remover a linha específica de
    `weekend_leg_user_state` (ou zerar `price_ceiling` para NULL) e a perna
    voltar a seguir o teto padrão do usuário automaticamente. A coluna
    `ceiling_is_explicit` da view já existe e está pronta para indicar quando
    esse controle deve aparecer — só falta desenhar a UI (ex.: botão
    "voltar ao padrão" ao lado do teto quando `ceiling_is_explicit = true`).
13. ✅ **Concluída (06/08/2026).** **`get_weekend_leg_counts` lendo coluna
    congelada.** `src/supabase_client.py` contava pernas compradas do resumo
    de segunda-feira lendo `weekend_legs.status` — a mesma coluna que as
    pendências 3/4 (03/08) tiraram de uso quando o painel passou a escrever
    status em `weekend_leg_user_state`. Consequência: o resumo semanal sempre
    relatava **0 compradas**, em silêncio, desde 03/08.
    - **Achada no diagnóstico da Etapa 4.3** (chat de planejamento paralelo,
      que audita o que ainda lê colunas antigas de `weekend_legs` antes do
      `DROP`), mas tratada como **bug vivo da 4.2**, não item da 4.3 — e com
      prioridade sobre a 4.3: essa mesma query quebraria de vez (erro, não
      silêncio) assim que as colunas antigas fossem derrubadas, então corrigir
      antes do `DROP` era condição para a 4.3 poder prosseguir.
    - **Correção:** passou a ler `weekend_leg_effective`. Perna conta como
      comprada só quando **todos** os usuários que a monitoram têm
      `status = 'purchased'` (`bool_and` por `leg_id`) — mesma regra de "sai da
      fila" da pendência 9, aplicada aqui ao complemento. Só existem dois
      estados possíveis hoje (`check` no schema,
      `sql/etapa4_1_estado_por_usuario.sql:91`), então comparar `==
      'purchased'` direto é seguro, sem inferir por ausência de monitoramento.
    - **Verificação:** consulta equivalente rodada no SQL Editor —
      132 pernas, 0 compradas, idêntico ao valor de hoje, sem regressão. O
      caminho de código só roda às segundas-feiras (`primary_run and
      date.today().weekday() == 0`), então não havia cron real disponível
      para observar a mensagem de verdade nesta rodada — **conferir a
      mensagem real do Telegram na próxima segunda-feira** para fechar o
      ciclo com prova de produção (mesmo padrão da pendência 6, que também
      levou dois dias entre "leitura corrigida" e "prova de produção do
      valor").
    - Commit `b22a569`, `origin/main == HEAD` confirmado. 189 testes
      passando (5 novos: contagem single-user e a regra de "todos precisam
      concordar" com múltiplos usuários).

### Limites conhecidos da 4.1 (registrados, não são pendência)

- A auditoria nasce com um marco inicial (`origin = 'migracao'`), não com
  histórico: continua impossível responder "que teto valia em 20/07/2026?".
- Append-only vale para a API (RLS sem policy de escrita), não para quem entra
  no SQL Editor como `postgres`, que é dono da tabela. Fechar isso exigiria
  `force row level security`, que bloquearia a própria trigger.
- A segurança da view é emprestada da RLS das tabelas de baixo — ela não tem
  filtro próprio, de propósito (com `user_id = auth.uid()` embutido, o robô, que
  roda como `service_role` com `auth.uid()` nulo, veria zero linhas). Qualquer
  policy nova em `settings` ou `weekend_leg_user_state` exige re-rodar os blocos
  E e F da verificação.
- As 5 pernas com `paid_price` preenchido e `status = 'monitoring'` são anomalia
  conhecida: copiadas como estão, sem normalizar (decisão do chat de
  planejamento).

---

## Etapa 4.3 — remoção das colunas antigas de `weekend_legs` (aberta 06/08/2026)

Remover de `weekend_legs` as 5 colunas do mundo pré-multi-usuário:
`price_ceiling`, `status`, `notes`, `paid_price`, `purchased_at`. A decisão
por perna × usuário vive em `weekend_leg_user_state` desde a 4.1, e desde a
4.2 painel e robô leem tudo por `weekend_leg_effective` — as colunas antigas
só continuam de pé como fotografia congelada.

**O que o diagnóstico (chat de planejamento, 06/08/2026) já estabeleceu:**

- Mapa de leitura/escrita de código levantado: depois da pendência 13, o
  último ponto vivo lendo essas colunas era o ramo degradado de
  `get_active_legs()` (passo 1 abaixo).
- **Nenhuma view** depende das 5 colunas.
- **Nenhuma policy de RLS** as referencia.
- **Zero divergência** entre `weekend_legs` e `weekend_leg_user_state` nas 132
  pernas.
- A pendência 13 da 4.2 (`get_weekend_leg_counts`) nasceu deste diagnóstico e
  foi tratada lá, por ser bug vivo e bloqueadora do `DROP`.

**Desenho aprovado, em 5 passos.** Regra: cada passo volta ao chat de
planejamento antes de rodar — nenhum passo encadeia sozinho. O detalhe fino de
cada passo futuro é discutido quando chegar a vez dele.

1. ✅ **Concluído (06/08/2026).** **Código do ramo degradado.** O filtro
   `if leg.get("status") != "monitoring": continue` saiu do ramo degradado de
   `get_active_legs()` (`src/weekends.py`). Precisava sair **antes** do `DROP`:
   sem colunas, `leg.get("status")` vira `None`, `None != "monitoring"` é
   sempre verdadeiro e toda perna cairia da fila em silêncio. Agora o modo
   degradado devolve todas as pernas não expiradas com
   `effective_ceiling = None` — não inventa teto, e `main.py` segue avisando no
   Telegram. Testes: `test_no_settings_still_respects_the_old_purchased_status`
   virou `test_no_settings_ignores_the_old_purchased_status` (asserção
   espelhada, guarda de regressão contra reintroduzir o filtro); a fixture
   `LEG_ROW` perdeu a chave `status`, que só existia por causa desse filtro.
   189 testes passando.
2. ⏸️ **DESACOPLADO do `DROP` (06/08/2026, chat de planejamento).** Era descrito
   aqui como pré-requisito técnico: esperar a segunda-feira para ver o
   `get_weekend_leg_counts` corrigido (pendência 13 da 4.2, commit `b22a569`)
   rodar de verdade, mantendo as 5 colunas antigas como rede de segurança até
   lá. **Não é mais pré-requisito.** Motivo: o código corrigido lê
   `weekend_leg_effective` e não toca mais nas colunas antigas — mantê-las de
   pé não sustenta rollback nenhum do caminho corrigido. A rota de volta real
   é o backup da Parte A do Passo 3. Segue como **pendência de fechamento de
   registro, não bloqueante**, e a Etapa 4.3 corre em paralelo a ela.
   **Ação combinada: a partir de segunda-feira 10/08/2026 o usuário traz o
   resultado real da mensagem de resumo semanal do Telegram** (contagem de
   pernas compradas — esperado: 0, sem erro) **e o resultado é registrado
   neste item.**
   - **Resultado de 10/08/2026: ✅ confirmado.** O resumo semanal do Telegram
     de segunda-feira 10/08/2026, 08:42 BRT, foi recebido pelo usuário e
     exibiu `0 de 132 pernas compradas`, sem erro na montagem da mensagem —
     resultado idêntico ao esperado. Fecha de vez a pendência 13 da Etapa 4.2
     (`get_weekend_leg_counts`, commit `b22a569`), aberta desde 06/08/2026,
     com prova de produção real, não só verificação por SQL.
   - **Achado lateral registrado na mesma checagem (09/08/2026 à noite):** o
     detector de bloqueio de scraping disparou e se recuperou corretamente
     — parou o lote após 5 consultas consecutivas sem dado, avisou no
     Telegram, e o lote voltou ao normal sozinho na execução seguinte (dia
     seguinte), sem intervenção manual. Registrado como prova de que o
     mecanismo de proteção (kill automático + aviso, sem tentativa de
     contornar) funciona como desenhado — não é incidente, é o
     comportamento correto sob bloqueio real.
3. ✅ **CONCLUÍDO (06/08/2026).** Backup + `DROP` das 5 colunas legadas
   executados em produção pelo usuário, no SQL Editor. Script:
   `sql/etapa4_3_drop_colunas_legadas.sql` — Bloco 0 (inventário de definição,
   só leitura) / Parte A (backup) / Parte B (guardas G0–G4 + `DROP`) / receita
   de restauração em comentário.
   - **Resultado real da PARTE B**, rodada no SQL Editor de produção:

     | colunas_legadas_restantes | linhas_no_backup |
     |---|---|
     | 0 | 132 |

     Nenhum erro nas guardas G0–G4 — todas passaram. **As 5 colunas
     `price_ceiling`, `status`, `notes`, `paid_price` e `purchased_at` NÃO
     EXISTEM MAIS em `weekend_legs`.** O backup
     `weekend_legs_legacy_columns_backup` é **PERMANENTE** e contém as 132
     linhas originais. A receita de restauração (mesmo arquivo SQL) já está
     com os tipos e defaults reais (`price_ceiling numeric not null default
     200`, `status text not null default 'monitoring'::text`), não mais com
     marcadores `<TIPO_DO_BLOCO_0>`.
   - **Achado no desenho:** `weekend_legs.price_ceiling` (teto legado) e
     `settings.weekend_default_ceiling` (teto padrão vivo do usuário) são dois
     números diferentes por desenho, não por defeito — o legado está congelado
     em R$250 desde que o painel parou de escrever nele (pendências 3/4,
     03/08/2026), e o padrão vivo já foi recalibrado para R$300 (04/08/2026).
     A guarda G3 exige **uniformidade** do teto legado (`min = max`, sem NULL),
     mas **não exige igualdade** com o teto padrão de hoje — que aparece na
     mensagem só como contexto.
   - **Backup de dados não preserva definição de coluna.** `DROP COLUMN` leva
     junto tipo, default, not-null, checks e índices — por isso o script
     começa com um Bloco 0 de inventário (`information_schema.columns` +
     `pg_constraint` + `pg_indexes`), cujo resultado deve ser colado abaixo
     quando o usuário rodar.
     - **Inventário de definição das 5 colunas (BLOCO 0), rodado no SQL
       Editor de produção em 06/08/2026:**

       ```
       | tipo_de_linha | nome          | detalhe_1                | detalhe_2   | detalhe_3 | detalhe_4 | detalhe_5          |
       | coluna        | notes         | text                     | text        | /         | YES       |                    |
       | coluna        | paid_price    | numeric                  | numeric     | /         | YES       |                    |
       | coluna        | price_ceiling | numeric                  | numeric     | /         | NO        | 200                |
       | coluna        | purchased_at  | timestamp with time zone | timestamptz | /         | YES       |                    |
       | coluna        | status        | text                     | text        | /         | NO        | 'monitoring'::text |
       ```

       Nenhuma linha de tipo `constraint` e nenhuma de tipo `indice` — zero
       check/FK/unique/exclusion e zero índices citando as 5 colunas.
       Os 5 tipos conferidos batem exatamente com o `create table` da Parte A
       (nenhuma divergência; a instrução de parada do cabeçalho da Parte A não
       se aplicou). Os únicos elementos de definição a reaplicar numa eventual
       restauração são o `not null` + `default` de `price_ceiling` (`200`) e
       de `status` (`'monitoring'::text`) — o resto (`notes`, `paid_price`,
       `purchased_at`) é coluna simples, nullable, sem default.
   - **`weekend_legs_legacy_columns_backup` é PERMANENTE** — não deve ser
     apagada ao fim da Etapa 4.3 nem em limpeza de rotina; só sai por decisão
     explícita no chat de planejamento.
4. ✅ **CONCLUÍDO (07/08/2026).** Notas de cabeçalho nos scripts `sql/`
   afetados + **aposentadoria do Bloco A de `sql/etapa4_1_verificacao.sql`**.
   **Fechamento da lista fina:** o `grep` de 06/08/2026 tinha apontado 7
   arquivos; a lista final é **outra**:
   - `alvo_fins_de_semana.sql` **SAIU** da lista das 5 colunas — falso
     positivo do grep: as ocorrências de `status`/`price_ceiling`/
     `purchased_at` nele são de `weekend_targets`, tabela já dropada por
     `pernas_desacopladas.sql` (23/07/2026), não de `weekend_legs`. Recebeu
     nota própria por risco separado, fora do escopo da 4.3 — o arquivo, se
     rodado hoje, não dá erro e ressuscita em silêncio a tabela zumbi
     `weekend_targets` (66 linhas de seed) e a coluna `alert_log.target_id`.
   - `sql/etapa4_3_drop_colunas_legadas.sql` **ENTROU** — não constava na
     lista original; é o único script que já rodou contra produção (Passo 3,
     06/08/2026) sem carimbar isso, e agora tem nota de execução própria.
   - **Fecha em 7 arquivos em escopo**: 6 que tocam as colunas removidas de
     `weekend_legs` (`etapa4_1_estado_por_usuario.sql`,
     `etapa4_1_verificacao.sql`, `etapa4_2_resync.sql`, `notas_pernas.sql`,
     `parte8_preco_pago.sql`, `pernas_desacopladas.sql`) + o próprio script
     do `DROP` (`etapa4_3_drop_colunas_legadas.sql`).
   - **Armadilha ativa identificada:** `notas_pernas.sql` e
     `parte8_preco_pago.sql` fazem `alter table weekend_legs add column`
     sem `if not exists` e sem guarda — rodar hoje **não dá erro**, recria a
     coluna vazia e ressuscita em silêncio parte do mundo removido.
   - `pernas_desacopladas.sql` só falha se re-rodado por **acidente de
     ordem** (para no `create table weekends`, que já existe) — não por
     proteção desenhada; não conte com essa falha como guarda.
   - Em `etapa4_1_verificacao.sql`, só o **Bloco A** foi aposentado
     (comentado em bloco `/* */`, preservado como registro histórico).
     Blocos B, C, D, E, F, F2, G e H continuam válidos e rodáveis — E, F e
     F2 seguem sendo a prova de produção de isolamento entre usuários e de
     RLS de escrita (05/08/2026, commit `f50e55a`).
5. ✅ **CONCLUÍDO (07/08/2026).** Bloco de verificação pós-`DROP`. Script
   [sql/etapa4_3_verificacao_pos_drop.sql](sql/etapa4_3_verificacao_pos_drop.sql)
   — 6 blocos (A, B, C, D1, D2, E), todos `select`, desenhados como **colheita
   independente do Passo 3**: não reaproveitam nenhuma das guardas G0–G4 de
   `sql/etapa4_3_drop_colunas_legadas.sql`, é uma consulta escrita do zero.
   Rodado manualmente no SQL Editor de produção em 07/08/2026, um bloco por
   vez. **Zero divergência — todos os 6 blocos bateram exatamente com os
   valores esperados no rodapé do script:**
   - **Bloco A** (colunas ausentes, consulta independente): `controle_tabela
     = 1`, `controle_sobreviventes = 5`, `legadas_presentes = 0`,
     `legadas_quais = (nenhuma)`, `total_colunas_hoje = 13` — `id,
     weekend_id, direction, current_price, current_airport, current_variant,
     current_source, lowest_seen, lowest_seen_at, last_live_check_at,
     created_at, current_airline, current_departure_time`.
   - **Bloco B** (policies de `weekend_legs` vs. baseline de 01/08/2026): as
     2 policies esperadas, texto idêntico ao baseline, os 2 vereditos = `OK`.
   - **Bloco C** (triggers de `weekend_legs`): zero linhas (`Success. No rows
     returned`).
   - **Bloco D1** (estrutura nova, cardinalidade): `estado_linhas = 5`,
     `auditoria_linhas = 12`, `view_linhas = 132`, `view_esperado = 132`,
     `pernas = 132`, `usuarios = 1`.
   - **Bloco D2** (prova via `pg_depend` de que `weekend_leg_effective` não
     depende de nenhuma das 5 colunas removidas): 10 linhas
     (`current_airport`, `current_price`, `current_source`,
     `current_variant`, `direction`, `id`, `last_live_check_at`,
     `lowest_seen`, `lowest_seen_at`, `weekend_id`), `e_coluna_legada = false`
     em todas.
   - **Bloco E** (backup permanente íntegro): `linhas_backup = 132`,
     `linhas_weekend_legs = 132`, `colunas_backup = 7` (`id, price_ceiling,
     status, notes, paid_price, purchased_at, captured_at`),
     `capturas_distintas = 1`, `capturado_em = 2026-08-07 01:56:43.499924+00`
     (06/08/2026 22:56 BRT — ainda dentro do dia do Passo 3), `ids_orfaos =
     0`, `pernas_sem_backup = 0`, `rls_ligada = true`, `policies_no_backup =
     0`.

---

## Etapa 4.3 — CONCLUÍDA (07/08/2026)

Todos os 5 passos verificados: Passo 1 (código do ramo degradado, commit
`d5f97eb`), Passo 3 (backup + `DROP` em produção, commit `ce0d8b3`), Passo 4
(notas de cabeçalho + aposentadoria do Bloco A, commit `4b02093`) e Passo 5
(verificação pós-`DROP` independente, acima) concluídos. **Pendência
PARALELA e NÃO BLOQUEANTE segue em aberto**: o Passo 2 (resultado real do
resumo semanal do Telegram, a partir de segunda-feira 10/08/2026) ainda não
foi trazido — isso não impede marcar a etapa como concluída; é registro
separado, de fechamento de observação, não de correção estrutural.

---

## Etapa 4.4 — RLS de weekend_legs (CONCLUÍDA, 07/08/2026)

**Achado do diagnóstico:** `weekend_legs` tinha policy de `UPDATE` para
`authenticated` — vestígio do mundo pré-4.1/4.2, quando o painel escrevia
teto/status/notas direto nessa tabela. Desde as pendências 3/4/5 da Etapa 4.2
(verificadas em produção, 03-04/08/2026), o painel escreve em
`weekend_leg_user_state` e em `settings.weekend_default_ceiling` — nunca mais
em `weekend_legs`. Quem ainda escreve em `weekend_legs` é só o robô
(`service_role`, que sempre ignora RLS). A policy ficou sem uso real, mas
continuava sendo superfície de escrita: qualquer sessão autenticada no
navegador podia, tecnicamente, dar `update` direto em `weekend_legs` via API.
**`SELECT` continua aberto para qualquer autenticado — isso não mudou.**

**Achado do Passo 1** (checagem de segurança, `grep -rn "weekend_legs"
docs/js/`, antes de tocar no banco): 11 ocorrências, todas em `compras.js` e
`dashboard.js`, todas leitura — acesso à chave `weekend_legs` de um objeto JS
vindo de um select que embute `weekend_legs(*)` dentro de `weekends`, ou
leitura de `weekend_leg_effective`. Confirmação adicional (busca de todas as
chamadas `.from(...)` + `.update(`/`.upsert(`/`.insert(` nos dois arquivos):
as únicas escritas do frontend são `.from('weekend_leg_user_state').upsert(...)`
(`compras.js:51`) e `.from('settings').upsert(...)` (`compras.js:549`). **Zero
update/upsert/insert contra `weekend_legs` em `docs/js/`** — confirma que o
frontend não dependia da policy removida; nada divergia do que o `STATE.md`
já documentava sobre as pendências 3/4/5 da Etapa 4.2.

**Script:** [sql/etapa4_4_weekend_legs_readonly.sql](sql/etapa4_4_weekend_legs_readonly.sql)
— Guarda G0 (inventário do estado atual, para não em cima de suposição),
Parte A (`revoke update on weekend_legs from anon, authenticated`), Parte B
(`drop policy weekend_legs_update_authenticated`), verificação final.

**Resultado real, rodado manualmente no SQL Editor de produção em
07/08/2026:**

| bloco | resultado |
|---|---|
| Guarda G0 | `policies_update_hoje = 1`, `view_effective_e_updatable = NO` |
| Parte A (`revoke update`) | sucesso, sem erro |
| Parte B (`drop policy`) | sucesso, sem erro |
| Verificação final | `policies_update_depois = 0`, `authenticated_ainda_pode_update = false`, `anon_ainda_pode_update = false` |

**Achado lateral:** `view_effective_e_updatable` já vinha `NO` antes deste
script rodar. `weekend_leg_effective` é uma view com join de múltiplas
tabelas (`weekend_legs` + `weekends` + `settings` + `weekend_leg_user_state`),
sem trigger `INSTEAD OF` — o Postgres nunca a considerou automaticamente
atualizável, independente de qualquer RLS ou grant em `weekend_legs`. Ou seja:
o caminho de escrita pela view nunca foi real — este script fechou o único
caminho de escrita que de fato existia (direto na tabela).

**Correção (09/08/2026):** o parágrafo acima afirmava que o grant sobre
`weekend_leg_effective` "sempre foi só de `SELECT`"
(`sql/etapa4_1_estado_por_usuario.sql`, Bloco 6). É **falso** — verificado em
produção em 08/08/2026, no diagnóstico da Fatia C: a view tem os 7
privilégios (`select`/`insert`/`update`/`delete`/`truncate`/`references`/
`trigger`) para `anon` e `authenticated`, porque o Supabase aplica
`alter default privileges grant all` no schema `public` — todo objeto novo
nasce assim, independente do `grant select` explícito escrito no script (que
só *adiciona* select, nunca restringe o que o default já concedeu). A
**conclusão do achado lateral segue válida por outro motivo**, preservado
acima: a view não é atualizável por não ter trigger `INSTEAD OF`, qualquer
que seja o grant. Ver `sql/fatia_c_visibilidade_compra.sql` para o mesmo
achado aplicado à tabela de projeção nova (revoke explícito antes de
qualquer grant).

**Escopo confirmado como respeitado:** nenhuma outra tabela foi tocada —
`weekend_leg_user_state`, `weekend_leg_effective`, `weekends` e todas as
demais ficaram intocadas. Esta etapa foi só RLS/grants de `weekend_legs`.

**Relação com a pendência de RLS "genérica" registrada em `STATE.md` (seção
4, "Bloqueios/perguntas em aberto", 31/07/2026):** essa pendência tem dois
lados — `authenticated` conseguia **ler e escrever** qualquer linha de
`weekend_legs`, sem filtro por usuário. A Etapa 4.4 fecha só o lado de
**escrita**. O lado de **leitura** (qualquer autenticado ainda enxerga todas
as linhas de `weekend_legs`/`weekends`) segue sem alteração — continua
pendência separada, a resolver antes da Etapa 7. Nota também: a alternativa
descartada em 31/07/2026 ("travar `weekend_legs` como somente-leitura via RLS
**temporária**") era outra coisa — uma trava provisória para blindar a
migração 4.1→4.2 em andamento, descartada por risco de falha silenciosa no
frontend durante a própria migração. A Etapa 4.4 é diferente: **permanente**,
rodada só depois de a migração já estar concluída e verificada (Etapas
4.1-4.3), com checagem de segurança prévia no código real antes de tocar no
banco — não é a mesma decisão sendo revertida, é um passo posterior sobre uma
base já estável.

**Lado de leitura fechado (08/08/2026).** Pergunta de produto respondida no
chat de planejamento: dado objetivo de voo é compartilhado entre usuários —
decisão consciente, não um problema de RLS a corrigir. Confirmado por
diagnóstico só-leitura, duas partes, rodado manualmente no SQL Editor de
produção:

| bloco | resultado |
|---|---|
| Parte A (catálogo de RLS, 15 tabelas + 1 view) | todas as tabelas de decisão pessoal com policy `= auth.uid()`; todas as tabelas de mercado com policy `auth.uid() is not null`; `weekend_leg_effective` sem policy própria, `security_invoker=true` |
| Parte B (personificação de usuário fictício, `00000000-…-0001`, transação com rollback) | `weekend_leg_user_state=0`, `weekend_leg_ceiling_audit=0`, `weekend_legs_legacy_columns_backup=0`, `weekend_leg_effective=0` — zero leitura de dado pessoal alheio; `weekends=66`, `weekend_legs=132`, histórico/run log de perna > 0 — dado de mercado visível, como decidido; `price_history`/`run_log` (rotas legado) = 0, protegidas por `routes.user_id` |

Achado de higiene sem ação necessária: `grant_select_anon = true` em todas as
tabelas é grant de role padrão do Supabase, não RLS — a policy de linha é quem
efetivamente barra, confirmado pela Parte B. Fecha a pendência de RLS
"genérica" registrada em `STATE.md`, seção 4, nos dois lados (escrita pela
4.4, leitura por esta decisão). Não é mais bloqueio da Etapa 7.

---

## Fatia C — visibilidade de compra entre usuários

Concluída (Parte 1/banco 10/08/2026, Parte 2/frontend 11/08/2026). Detalhe completo movido para `HISTORICO.md`, item 23.

---

## Pendência fora do escopo desta iniciativa (registrada 30/07/2026)

`CLAUDE.md` linha 14 descreve a comparação de preço "avulso vs. pacote"
(ida+volta casado) como funcionalidade ativa, mas `STATE.md` (seção
"Decisões vivas") registra que essa comparação está **suspensa** — não
existe hoje fonte que faça round-trip de forma sequencial (`fli` só faz via
paralelismo, o que fere a regra de scraping). Achado durante a revisão de
consistência de 30/07/2026, ao corrigir a troca `fast-flights`→`fli` nessa
mesma linha (só a nomenclatura foi corrigida, não o conteúdo). Não
corrigido agora — decisão de escopo, não desta iniciativa. Retomar em
ciclo de planejamento próprio.

`CLAUDE.md` referencia `ROADMAP-AUDITORIA.md` duas vezes como fonte das
regras de scraping (item A5) e do histórico de escopo. Verificado em
01/08/2026: o arquivo **existe** no repositório (`ROADMAP-AUDITORIA.md`,
raiz do repo). Sem risco — a regra dura de scraping não perdeu seu arquivo
de origem. Não corrigido agora — decisão de escopo, não desta iniciativa.

~~`CLAUDE.md` descreve o teto default por perna como R$ 200~~ — **corrigido em
05/08/2026** (pendência 8). Registro do que era: `CLAUDE.md` dizia "default
R$ 200, pendente de calibração" enquanto o valor real em produção era R$ 250
(confirmação de 01/08/2026 em `select count(*) from weekend_legs where
price_ceiling <> 250` retornando 0, registrada acima em "(a)"), e depois R$ 300
(04/08/2026). Fixar o número no texto foi a causa de ele desatualizar duas
vezes; agora aponta para `settings.weekend_default_ceiling`.

**Nota datada de 06/08/2026:** o inventário do Bloco 0 do script da Etapa 4.3,
Passo 3 (`sql/etapa4_3_drop_colunas_legadas.sql`) mostrou que o `default` da
coluna `weekend_legs.price_ceiling` no banco **sempre foi `200`**. O
`CLAUDE.md` não estava desatualizado no sentido de "valor antigo esquecido" —
ele descrevia corretamente o default do DDL da coluna, enquanto o resto da
documentação (`STATE.md`, `PLANO-ATIVO.md`) descrevia o valor efetivo das 132
linhas (`250`, depois `300`), que já divergia do default desde a criação da
tabela. Não eram duas versões conflitantes do mesmo fato — eram dois fatos
diferentes (default do DDL × valor efetivo dos dados). Registro histórico; a
coluna e o default somem com o `DROP` do Passo 3.

`README.md` tem duas descrições desatualizadas, verificadas em 01/08/2026
(linhas 3, 11 e 52 do arquivo):
- Descreve a busca de preço como "via Travelpayouts" (linhas 3 e 11). A
  fonte primária é a `fli` desde 24/07/2026; Travelpayouts é cache
  secundário — ver `CLAUDE.md` e `STATE.md`, "Decisões vivas".
- Descreve o gatilho `push` do `daily.yml` como funcionalidade proposital
  ("roda também a cada push em `src/` (teste real automático)", linha 52).
  **O gatilho não existe mais** — foi removido em 01/08/2026 (item (b) do
  diagnóstico, hoje no `HISTORICO.md`, item 16), justamente por rodar o
  caminho primário completo contra produção (consumia scraping do dia,
  gravava no Supabase, disparava Telegram) a cada commit em `src/**`. O
  `README.md` ficou descrevendo funcionalidade inexistente. Não corrigido
  agora — decisão de escopo, não desta iniciativa.

---

## Etapa 0 — validação da grade de calendário (fli): ✅ CONCLUÍDA (24/08/2026)

Aberta em 23/08/2026, executada em produção real (`workflow_dispatch`) em
24/08/2026 21:08 BRT. Os 7 achados (paridade de preço confirmada, custo
medido, teto real de 305 dias, paralelismo evitável, round-trip funcionando,
bug de alias `Airport.RIA`→`Airport.AJU` na `fli` pinada, `price_insights`
inexistente) e a decisão de arquitetura resultante (dois níveis — radar via
`SearchDates` + precisão via `SearchFlights`) estão arquivados em
`HISTORICO.md`, item 24. **Validação concluída, não implementação** —
`scripts/etapa0_validacao/` fica no repositório como registro histórico,
fora do pipeline de produção; `src/live_check.py` não foi tocado. Próxima
fatia (ainda não iniciada, sem prompt escrito): desenhar e implementar o
radar de calendário, substituindo ou complementando o lote rotativo atual —
decisão de qual dos dois fica para a próxima conversa de planejamento.

---

## Radar de calendário — implementação (fatia 1): ✅ EM PRODUÇÃO (`radar_enabled=true` desde ~29/08/2026)

> Correção de 19/11/2026: o título dizia "NÃO ATIVADA EM PRODUÇÃO (`radar_enabled=false`)" — desatualizado. O radar roda em produção desde ~29/08/2026 (`HISTORICO.md` item 25) e a lista "Pendente" abaixo está toda cumprida; mantida como registro.

Sessão de Plan Mode dedicada, a partir dos 7 achados da Etapa 0 acima. As 7
decisões de arquitetura chegaram fechadas no prompt (regime C+D, gatilho
radar→precisão, agendamento em 4 direções dentro do `daily.yml` existente,
transição de regime implícita sem coluna nova, RIA fora de escopo, schema
com kill-switch próprio, sem mudança em `weekend_legs`/`alert_log`) — a
sessão resolveu só o "como" (nomes de função, assinaturas, formato de log) e
3 pontos que a leitura do código levantou antes da implementação:

1. **Ordem de operações do `known_count`** (linha de base do detector de
   anomalia por bloco): precisa ser medida **ANTES** do upsert da varredura
   de hoje. Medida depois, compararia a varredura de hoje contra ela mesma
   e o detector nunca dispararia. `radar_check.py:run_sweep` segue essa
   ordem por bloco (`get_weekend_radar_grid_known_count` → `search_dates_block`
   → `detect_block_anomaly` → upsert condicional), com teste dedicado
   (`test_known_count_is_measured_before_upsert_for_the_same_block`) que
   mocka as duas chamadas e verifica a ordem observável.
2. **Domingo/segunda na grade não é "limitação herdada" — é achado não
   previsto, fora de escopo desta fatia.** A grade do radar varre o
   intervalo inteiro, então `weekend_radar_grid` já grava os preços das
   DUAS datas candidatas de uma perna de volta. Só
   `select_precision_candidates` usa uma (a de `leg_travel_date`, variante
   corrente ou domingo) — decisão de escopo desta fatia 1, alinhada ao que
   `check_and_evaluate_leg` já faz hoje. O dado da outra variante já fica
   disponível na grade pra uso futuro, sem trabalho extra de coleta quando
   essa fatia seguinte vier.
3. **Varredura parcial é estado normal, sem trava adicional.** O upsert é
   por bloco, não transação única: blocos gravados antes de uma
   interrupção (anomalia total, ou falha) permanecem na grade. `main.py`
   no step de precisão pode legitimamente ler uma grade parcial do dia — o
   único filtro que governa isso é o frescor (`swept_at` nas últimas 24h,
   `RADAR_GRID_MAX_AGE_HOURS`); datas ausentes da varredura simplesmente
   não geram candidata nesta execução.

### Arquitetura entregue

```
daily.yml  step 1: python src/radar_check.py   → varre SearchDates, grava weekend_radar_grid
           step 2: python src/main.py          → lê a grade, escolhe candidatas,
                                                 roda SearchFlights nelas,
                                                 alerta pelo laço de sempre
```

`radar_check.py` não importa `main.py` — sem ciclo. A seleção de candidatas
(`select_precision_candidates`/`load_radar_candidates`, em `radar_check.py`)
é lógica pura de leitura; quem processa e alerta é `main.py`, chamando o
MESMO `check_and_evaluate_leg` do lote fli — fan-out por usuário, cooldown,
`degraded_alert` e `insert_weekend_alert_log` continuam com fonte única, sem
duplicação (o risco real identificado na revisão do "como", antes do
código).

**Duas constantes decididas durante a implementação, sem terem passado por
revisão explícita no prompt original — registradas aqui, não só como
comentário inline no código:**

- **`RADAR_METADATA_REFRESH_DAYS = 7`** (`src/live_check.py`). Controla de
  quanto em quanto tempo uma perna já coberta pelo radar (regime 'metadata'
  em `batch_regime`) volta ao lote fli só pra atualizar
  companhia/horário — nunca preço novo, nunca avaliação de teto
  (`suppress_alert=True`). Valor escolhido por analogia direta: é a mesma
  ordem de grandeza da cadência de varredura do próprio radar
  (`radar_sweeps_per_day`, default 2/dia) multiplicada por uma folga
  generosa — não vale a pena reconsultar companhia/horário todo dia pra
  uma perna cujo preço quem descobre é o radar; 7 dias equilibra dado
  razoavelmente fresco contra gasto de cota do lote fli em algo que não é
  preço. Não veio explícito no prompt original.
- **`ANOMALY_MIN_BLOCKS_WITH_HISTORY = 3`** (`src/radar_check.py`). Amostra
  mínima de blocos com histórico suficiente (`known_count >= ANOMALY_MIN_KNOWN`)
  antes do detector de bloqueio da VARREDURA INTEIRA poder interromper por
  "100% dos blocos com histórico vieram anômalos até agora". Sem esse piso,
  o primeiríssimo bloco anômalo do run (podendo ser 1 em ~20) já derrubaria
  a varredura inteira e avisaria no Telegram por uma amostra de tamanho 1 —
  ruído demais pro sinal que o detector existe pra pegar (bloqueio real da
  fonte, não uma anomalia isolada de 1 rota/data). Mesma cautela já aplicada
  em `live_check.py` (`MIN_SAMPLE_FOR_RATE_CHECK = 8`, pro detector de
  bloqueio do lote fli), reaplicada aqui por analogia direta, com um número
  menor porque cada "amostra" do radar (um bloco de até 61 dias) já
  representa muito mais volume de dado que uma consulta individual do lote.
  Não veio explícito no prompt original — revisar se 3 continua adequado
  depois de alguma varredura real em produção.

### Arquivos

- **`sql/radar_calendario.sql` (novo, NÃO RODADO — 100% manual, SQL Editor):**
  3 colunas em `system_config` (`radar_enabled` bool default false,
  `radar_sweeps_per_day` int default 2, `radar_precision_max_per_run` int
  default 10) + tabela nova `weekend_radar_grid` (chave natural
  origin/destination/flight_date, upsert por essa chave). Com RLS ligada e
  `revoke all from anon, authenticated` — mesmo par que toda tabela nova do
  projeto recebeu (Fatia C, Etapa 4.4); não estava no prompt original,
  acrescentado nesta revisão e marcado como tal no cabeçalho do script.
  Blocos de verificação V1 (colunas de system_config), V2 (RLS/privilégios
  da tabela nova), V3 (chave primária composta bate com o `on_conflict` do
  upsert em Python).
- **`src/radar_check.py` (novo):** nível RADAR — `date_blocks` (fatia
  <=61 dias, invariante que impede o particionamento paralelo interno da
  lib), `search_dates_block` (1 chamada `SearchDates`, best-effort),
  `detect_block_anomaly` (amostra mínima de 5 datas conhecidas por bloco),
  `run_sweep` (kill-switch → cota diária em `bot_state` → 4 direções × ~5
  blocos sequenciais espaçados 2,5s → anomalia de bloco isolado vs.
  anomalia da varredura inteira — 3+ blocos com histórico 100% anômalos
  interrompe e avisa no Telegram). Nível PRECISÃO, só leitura:
  `select_precision_candidates` (pura — MAIOR teto entre usuários, nunca
  `queue_ceiling`; gatilho por teto OU `lowest_seen`, sem margem %; ordem
  por MAIOR folga abaixo do teto, `(radar_price - max_ceiling)` crescente;
  corte em `radar_precision_max_per_run`), `load_radar_candidates` (lê
  `weekend_radar_grid` só dentro de 24h de frescor), `log_precision_divergence`
  (compara preço da precisão contra o do radar, tolerância 5%).
- **`src/live_check.py`:** `batch_regime(leg, today, radar_on)` (pura —
  'price'/'metadata'/None); `select_batch` ganha o filtro de regime na
  ordenação (`price` antes de `metadata`) sem mudar assinatura —
  `radar_enabled` chega dentro do dict `system_settings` que já era
  parâmetro único. Passou a usar `current_brt_date()` no lugar de
  `date.today()` (2 ocorrências), conforme decisão fechada no prompt.
  `check_and_evaluate_leg` ganha `suppress_alert: bool = False`.
- **`src/weekends.py`:** `evaluate_and_record_leg_price` ganha
  `suppress_alert: bool = False` — com `True`, grava preço/companhia/horário
  e atualiza a perna normalmente, mas retorna ANTES de qualquer avaliação de
  teto (nem histórico de 90d, nem suspeita, nem janela de compra, nem laço
  por usuário). Report ganha `alert_suppressed` (bool) em todo caminho.
- **`src/main.py`:** `_weekend_report_priority` corrigido — achado da
  revisão do "como", não estava no prompt original. Uma perna pode cair no
  mesmo run como refresh de metadado do lote (`alert_suppressed=True`) E
  como candidata de precisão do radar (avalia teto de verdade) — as duas
  batem `source == 'live'`. Sem separar as duas, a prioridade antiga (as
  duas valendo o mesmo peso, a primeira processada vencendo) podia deixar o
  report suprimido esconder um alerta real do mesmo run. Nova escala: `live
  alertável (4) > cache ok (3) > live suprimido (2) > no_data (1) > error
  (0)`. Bloco novo entre o lote fli e a avaliação de bloqueio: com
  `radar_enabled` ligado, lê `get_active_legs()`, chama
  `load_radar_candidates`, processa cada candidata pelo `check_and_evaluate_leg`
  de sempre (sequencial, espaçado 2,5s), loga divergência, acumula em
  `radar_reports` — protegido por try/except (falha do radar não derruba
  rotas flexíveis/cache/lote fli, que já rodaram antes). `radar_reports`
  entra no `dedupe_weekend_reports` junto com `cache_reports`/`live_reports`.
- **`.github/workflows/daily.yml`:** step novo `python src/radar_check.py`
  antes do `python src/main.py`, mesmos secrets (exceto `TRAVELPAYOUTS_TOKEN`,
  que o radar não usa). Sem `if:` — o próprio script lê `radar_enabled` e
  sai cedo (exit 0) quando falso, pra não duplicar a decisão em dois
  lugares. Cron inalterado (2x/dia).
- **Testes:** `tests/test_radar_check.py` (novo, 45 casos entre os três
  arquivos de teste tocados) + extensões em `tests/test_live_check.py`
  (`batch_regime` pura, `select_batch` com radar ligado/desligado,
  `_weekend_report_priority` com report suprimido) e `tests/test_weekends.py`
  (`suppress_alert` — grava preço e atualiza a perna, nunca avalia teto).

### Verificação local (antes de qualquer commit)

`python -m unittest discover tests -v` — **315 testes, incluindo os 267 já
existentes sem NENHUMA alteração de asserção** (só 2 ajustes de mock para
destravar chamada de rede não mockada, sem mudar o que é testado) — prova de
que com `radar_enabled=false`/coluna ausente, o comportamento é idêntico ao
de antes desta fatia em toda chamada existente.

> **Correção de 01/09/2026:** esta linha dizia "312 testes". O número estava
> errado desde que foi escrita — a própria mensagem do commit que a
> introduziu (`f08ed68`) já dizia 315, e 315 é o que a suíte roda de fato
> naquele commit. O **comando** está certo: `python -m unittest discover
> tests -v` funciona. (`discover -s tests -t .` é que NÃO funciona, porque
> com top-level `.` o diretório `tests/` precisaria ser um pacote
> importável, e não tem `__init__.py`.) Contagem atual, depois da correção
> do falso bloqueio: **319**.

### Pendente (fora do escopo desta sessão de código)

1. Diff completo revisado no chat — feito nesta sessão, antes do commit.
2. Usuário roda `sql/radar_calendario.sql` no SQL Editor, confere V1-V3.
3. Push (não incluso automaticamente — só quando pedido).
4. Ligar `radar_enabled=true` é decisão separada do usuário, depois de ler
   a primeira varredura real no log do Actions.
5. Observar em produção: log `[radar] regime: ...` (1 linha/execução,
   contagem de pernas por regime), log `[radar] precisão: ...` (candidatas
   selecionadas) e o formato de divergência radar×precisão por candidata —
   nenhum desses foi visto em execução real ainda, só em teste local com mock.

---

## Falso bloqueio diário do lote `fli` — corrigido (01/09/2026)

Diagnóstico completo, prova e aritmética: `HISTORICO.md`, item 25. Resumo do
que ficou decidido, para não se perder:

**O que era.** `batch_regime` mandava pro lote `fli` (regime `'price'`)
justamente as pernas com data **além** do teto real da fonte (~305 dias).
Elas ordenavam primeiro (`regime_rank = 0`), enchiam o `batch_size` inteiro,
voltavam **vazias** (não com erro), e 5 vazios seguidos disparavam
`BLOCK_STREAK_THRESHOLD` — alerta "🚫 Consulta ao vivo bloqueada" todo dia,
com a fonte sadia. Em 01/09/2026: 45 das 132 pernas nessa situação, contra um
`batch_size` de 20.

**Opção A, implementada.** Perna além de `RADAR_COVERAGE_WINDOW_DAYS` não
entra em consulta ao vivo nenhuma — nem lote, nem radar — até a data entrar
no alcance. `batch_regime` devolve `None` nesse ramo. Fica sem preço até lá,
o que já era a realidade (o dado não existe em fonte nenhuma).

### Decisões deixadas em aberto — as duas com motivo registrado

**1. Semântica do detector de bloqueio: NÃO mexer. Decisão consciente, não
pendência.** Foi avaliado separar "vazio válido" de "erro/exceção" dentro de
`check_live_price` (hoje os dois viram `None`, e `None` vira `ok=False`).
**Recusado**, e o motivo é o ponto todo: **um bloqueio real do Google chega
como resposta vazia, não como exceção.** Parar de contar vazio como falha
cegaria o detector exatamente para o caso que ele existe para pegar — trocaria
um falso positivo diário por um falso negativo silencioso, que é
estritamente pior num sistema cujo contrato é "se bloquear, para e avisa,
nunca contorna". A causa dos vazios era de roteamento e foi eliminada na
origem; depois disso todo vazio volta a ser sinal legítimo. Só reabrir se
aparecer um vazio estrutural por um caminho que a Opção A não cobre.

**2. Renomear `RADAR_COVERAGE_WINDOW_DAYS`: adiada, não descartada.** O nome
**foi a causa raiz do erro de design**, e vale registrar isso explicitamente:
"RADAR_COVERAGE" sugere "alcance do radar", e daí a inferência que parecia
óbvia e estava errada — *"fora do alcance do radar ⇒ o lote `fli` cobre"*.
O valor nunca foi o alcance do radar: é o teto **da fonte** (`SearchDates` e
`SearchFlights` batem no mesmo endpoint, mesmo limite — `HISTORICO.md` item
24, resultado 3). Fora dele **nada** cobre. Um nome tipo
`SOURCE_MAX_HORIZON_DAYS` teria tornado o ramo `return 'price'` obviamente
absurdo na leitura. Adiado por ser cosmético e por obrigar a mexer no par
sincronizado `RADAR_WINDOW_DAYS` de `radar_check.py` — os dois DEVEM mudar
juntos. Enquanto não mudar, o comentário no corpo de `batch_regime` carrega o
aviso.

### Pendência nomeada — reset do streak de bloqueio em dia de lote vazio

**Verificado por leitura em 01/09/2026, NÃO corrigido.** `run_daily_batch`
(`src/live_check.py`) tem dois `return [], False` antecipados — kill-switch
desligado (linha ~328) e lote vazio (linha ~336) — e os dois acontecem
**antes** do bloco `else` que zera `weekend_block_streak` e manda
`build_block_recovered_message` (linhas ~391-395); esse `else` só é
alcançado depois do laço `for` do lote rodar até o fim, o que exige um
`batch` não-vazio. Conferido também `main.py`: não existe nenhum outro ponto
que resete o streak fora desse `else`.

**Consequência:** esta mesma correção (Opção A) tornou o lote vazio um
estado **normal e frequente** com radar ligado (toda perna dentro do
horizonte já checada há menos de `RADAR_METADATA_REFRESH_DAYS`, e as de fora
nunca entram). Se um dia de lote vazio acontecer logo depois de um dia
bloqueado, o `weekend_block_streak` fica inflado e a mensagem de recuperação
não sai — só quando, mais adiante, um lote não-vazio rodar com sucesso.
Antes desta correção o lote vazio era raro (só quando não havia NENHUMA
perna dentro de 183 dias), então a lacuna existia mas quase nunca era
alcançada; agora fica bem mais provável de aparecer.

**Não corrigido nesta sessão** — fica registrado para decisão em sessão
própria: opções possíveis incluem zerar o streak também no ramo de lote
vazio (trata "nada pra checar" como equivalente a "tudo saudável"), ou não
mexer e aceitar que o streak só reflete o último lote que de fato rodou.

### Observação para sessão própria — NÃO corrigir agora

Depois desta mudança, com o radar ligado, o lote `fli` passa a ser **quase
inteiramente refresh de metadado** (regime `'metadata'`: companhia e horário),
e o **preço fresco em `weekend_legs` passa a depender inteiramente da camada
de precisão do radar** — 7 a 10 pernas por run (`radar_precision_max_per_run`,
default 10). Nada disso foi causado pela correção: o lote já não era fonte
de preço confiável para essas pernas, só estava fazendo barulho. O que a
correção fez foi tornar visível que a lacuna **"o radar descobre preço em
lote mas não escreve em `weekend_legs`"** virou o gargalo principal do
sistema — hoje a grade rica do radar só serve para escolher candidatas, e
todo preço que chega ao painel ainda passa pelo funil estreito da precisão.
Dimensionar isso (e decidir se o radar deve escrever preço direto, com que
salvaguardas de avaliação de teto) é assunto de uma sessão de planejamento
própria, não desta correção.

### Ponto cego novo, menor — regime `'price'` com radar ligado ficou invisível no log

Registrado, não corrigido. Com radar ligado, o único jeito de `batch_regime`
ainda devolver `'price'` é o fallback de `except ValueError` (linha ~136,
`travel_date` malformada em `leg_travel_date`) — o ramo por distância que
antes devolvia `'price'` agora devolve `None`. A nova linha de log
`[radar] regime: ...` não imprime mais `regime_counts['price']`: uma perna
com data inválida entraria no lote normalmente (não é filtrada em lugar
nenhum) e seria consultada, mas ficaria invisível nessa linha específica —
só apareceria indiretamente pelo total processado em
`[live-check] N/M pernas checadas`. Probabilidade baixa (exigiria dado
corrompido no banco), mas é uma perda de observabilidade real introduzida
por esta mudança.

---

## Radar de calendário — Fatia 2: preço na tela + persistência (implementada, 04/09/2026)

Fecha a lacuna registrada na seção "Observação para sessão própria" acima (correção de 01/09/2026): `radar_price`/`radar_price_at`/`radar_airport` gravados em `weekend_legs` pra toda perna dentro do alcance (~88), `current_price_at` corrige o rótulo de idade do preço confirmado, e `weekend_radar_precision_log` persiste a comparação radar×precisão. Detalhe completo, decisões e verificação: `HISTORICO.md`, item 26. ✅ SQL (`sql/radar_fatia2_preco_de_tela.sql`) executado e código publicado no commit `e0c45a6` (04/09/2026 22:05 BRT); em produção desde o run de 05/09/2026 13:35 UTC (`HISTORICO.md` item 28). Correção de 19/11/2026: esta frase dizia "SQL pendente de execução manual".

### Checkpoint — radar como gatilho de alerta (reabrir em 01/12/2026)

**O que é:** hoje o disparo de alerta de compra exige confirmação por `SearchFlights`/Travelpayouts — o radar (`SearchDates`) nunca decide alertar sozinho, só descobre preço e alimenta a seleção de candidatas de precisão. Decisão explícita da sessão de 04/09/2026: **não reabrir isso agora.** A amostra de comparação radar×precisão acumulada até aqui (Etapa 0, 24/08/2026, e a produção real desde então) é pequena e concentrada — só rota GIG/BSB, sempre voo direto, baixa temporada, sempre pernas perto do teto (é assim que `select_precision_candidates` escolhe quem vira candidata). 0,0% de divergência nessa amostra não é prova de que o radar nunca diverge em condição diferente.

**Quando reabrir:** **01/12/2026**, no chat de planejamento — nunca decisão automática, nunca implementação direta a partir desta data. Motivo da data: até lá as pernas de fim de ano (29/12/2026, 06/01/2027) terão atravessado a janela de 30-60 dias antes do voo, a primeira condição real de alta temporada/volatilidade de preço que o sistema vai enfrentar — a amostra atual nunca cobriu isso.

**⚠️ Nota de 19/11/2026 — buraco na série:** de 06/11 a 17/11/2026 o robô não rodou (workflows desativados por inatividade, `HISTORICO.md` item 28) e `weekend_radar_precision_log` não recebeu linhas — exatamente na faixa de 30-60 dias antes das pernas de fim de ano (25/12/2026 e 01/01/2027), que é o motivo desta data. Em 19/11 o `fli` ainda veio bloqueado no primeiro run agendado (comparações `no_data`). Medir a série real (consulta no item 28) antes de tirar qualquer conclusão no checkpoint.

**Nota de 21/11/2026 — primeira divergência real:** GIG→BSB 2027-02-12, radar R$ 328 → precisão R$ 373 (+13,7%, via SDU, run `44932055309`) — radar abaixo da precisão, ou seja, radar otimista. É o maior diff_pct da série, mas não aciona o gatilho de antecipação abaixo (não é uma ordem de grandeza acima dos 5%). Pergunta para o checkpoint: radar e precisão compararam o mesmo aeroporto ("via SDU")? Em observação também a anomalia da grade só nos runs da madrugada (`HISTORICO.md`, item 35).

**Critérios objetivos que a reavaliação deve checar** (consulta em `weekend_radar_precision_log`, que esta fatia criou pra sustentar exatamente esta reavaliação):
- número total de comparações acumuladas desde 04/09/2026;
- número de pernas DISTINTAS (`leg_id`) cobertas pelas comparações — não só volume, cobertura;
- presença de pelo menos 1 comparação em perna com escala (`precision_transfers >= 1` em `weekend_radar_precision_log` — coluna adicionada na revisão de 04/09/2026 porque `precision_airport` sozinho só diz GIG/SDU, nunca conexões; hoje a amostra inteira tem `precision_transfers = 0`);
- presença de pelo menos 1 comparação em janela de alta temporada (dez/2026-jan/2027, carnaval, ver `docs/js/holidays.js` pros períodos já classificados);
- maior `diff_pct` observado (positivo ou negativo) em toda a série, não só a média.

**Gatilho de antecipação — não esperar a data:** se qualquer divergência relevante aparecer em `weekend_radar_precision_log` ANTES de 01/12/2026 (ordem de grandeza acima da tolerância de log de `PRECISION_DIVERGENCE_PCT` = 5%, `radar_check.py`), reabrir a discussão na hora, no chat de planejamento — não esperar o checkpoint fixo.

### O que ficou fora desta fatia (fora de escopo, não esquecido)

- **`weekend_leg_effective` (a view) não foi recriada** — Dashboard continua lendo só preço confirmado, sem visibilidade de `radar_price`. Decisão explícita (item 3 da investigação prévia), não pendência técnica.
- **Selo "abaixo do teto" e filtro `isBelowCeiling` (aba Compras) continuam só sobre `current_price`** — preço do radar nunca aparece como sinal de ação, só como número + rótulo "não confirmado". Decisão explícita (item 4).
- **`weekend_radar_precision_log` não é exposta no painel** — consulta é manual, via SQL Editor, só pro checkpoint acima. Se o checkpoint decidir dar mais peso ao radar, uma tela de acompanhamento da divergência pode fazer sentido — não implementado aqui.
- **Sem batching do PATCH de `radar_price`** — 88 requisições sequenciais ao Supabase por run, não 1 requisição em lote. Medido como desprezível (~10-25s a mais de execução); revisitar só se o tempo de execução no Actions incomodar de verdade.

---

## Próximo item de roadmap declarado — inserção manual de rotas/datas-alvo (05/09/2026) — SUBSTITUÍDO (19/11/2026)

> **Substituído em 19/11/2026** pelo item 7 da fila de próximos passos do `STATE.md` (seção 3): consulta de passagens sob demanda entre quaisquer cidades. Texto original mantido abaixo como registro.

**Próximo passo declarado pelo usuário (sessão de planejamento, 05/09/2026):**
permitir inserção manual de rotas/datas-alvo na aba Compras, respeitando a
ordenação por data dos cards já existente. **Ainda não iniciado** — sem
investigação de schema ou UI feita.

**Ordem:** isto vem **depois** de E7-6 e E7-7 fecharem a Etapa 7 — a Etapa 7
continua sendo o item de execução ativa mais próximo (ver seção "Etapa 7"
acima).

---

## Keepalive dos workflows + Actions em Node 24 (implementado 19/11/2026, ✅ verificado (20/11/2026))

Item 1 da fila do `STATE.md`. Desenho, permissões antes/depois e versões
conferidas: `HISTORICO.md`, item 29 (verificação incluída).

**Verificação pós-push — só runs AGENDADOS contam (não `workflow_dispatch`):**
1. Próximo run agendado do `daily.yml`: sem `Node.js 20 is deprecated` no
   log; `[keepalive] ok: daily.yml` e `[keepalive] ok: bot_commands.yml`;
   passo "Keepalive dos workflows agendados" em success.
2. Próximo run agendado do `bot_commands.yml`: sem `Node.js 20 is
   deprecated` no log (não tem passo de keepalive).
3. Se aparecer `[keepalive] FALHA`: o run não fica vermelho (continue-on-error)
   — investigar permissão `actions: write` e o nome do arquivo antes de
   qualquer outra coisa.

**Limite:** o push zera o contador de 60 dias; o efeito do keepalive em
evitar a desativação não é observável antes de 60 dias sem commit. A
garantia real é o alarme de robô parado (item 6 da fila) — implementado
23/11/2026, ver "Alarme de robô parado — Healthchecks.io".

---

## Aba Compras só com o que vem pela frente (implementado 19/11/2026, ✅ conferido no site publicado (23/11/2026))

Detalhe e verificação: `HISTORICO.md`, item 30. Regra única de "já passou"
em `docs/js/weekend-dates.js` — o resumo de compras do Dashboard (item 4 da
fila do `STATE.md`) deve importar dali. ✅ Publicado e conferido pelo Elton
no site publicado (23/11/2026).

## Pendência nomeada — D+1: lote `fli` consultando perna já passada — ✅ CORRIGIDA (19/11/2026), ✅ verificada em produção (21/11/2026)

Caso positivo (ida de 20/11 cortada no lote e no cache) no run
`44863145046`: `HISTORICO.md`, item 31.

Plano aprovado e implementado em 19/11/2026: corte de data passada (BRT) no
lote `fli` e na varredura de cache Travelpayouts; base `current_brt_date()`
nos cortes de `get_active_legs`/`get_monitoring_weekends`; margem D+1 da
lista ativa mantida. Detalhe, testes e o que conferir no próximo run:
`HISTORICO.md`, item 31.

## Resumo "Minhas compras" no Dashboard (implementado 20/11/2026, ✅ conferido no site publicado (23/11/2026))

Só `docs/`. Próximos voos comprados + "Voos anteriores" fechado com total
gasto (já viajado / a viajar, parcial quando falta valor); localizador =
texto de `notes` (não existe coluna própria, decisão do usuário). Datas por
`weekend-dates.js`. Consultas a `weekend_leg_user_state` (Dashboard e
Compras) com `.eq('user_id', …)` além da RLS. Detalhe e verificação:
`HISTORICO.md`, item 32. ✅ Conferido pelo Elton no site publicado
(23/11/2026).

---

## Alarme de robô parado — Healthchecks.io (23/11/2026)

Item 6 da fila do `STATE.md`. **Implementado, verificação pendente.**

**Decisão (chat de planejamento, 21/11/2026):** dead man's switch no
Healthchecks.io, check com period 12h + grace 12h. Se nenhum ping chegar em
24h, o @HealthchecksBot avisa no chat pessoal do Elton no Telegram (+
e-mail). Telegram do Healthchecks testado com sucesso pelo Elton; secret
`HEALTHCHECKS_PING_URL` criado no GitHub em 23/11/2026. Nenhuma credencial
do FlyIop (token do bot, chaves do Supabase) vai para o serviço externo —
só a URL de ping sai do GitHub.

**Desenho:** último step do `daily.yml`, "Sinal de vida (Healthchecks)",
`if: always()` + `continue-on-error: true`. `job.status == success` → ping;
qualquer outro status (falha real de step anterior, cancelado) → `/fail`;
secret vazio → `[healthcheck] secret ausente — pulado`. Falha do `curl` só
imprime `[healthcheck] FALHA ao enviar (não afeta o run)`. A URL nunca é
impressa (repositório público). Step com `continue-on-error` que falha (ex.:
keepalive) NÃO vira `/fail`: a *conclusion* dele é `success`, e é isso que
`job.status` reflete.

**Por que 24h:** o maior intervalo observado entre runs foi ~15h (19/11
01h00 → 16h12, `HISTORICO.md` item 35); no pior caso, 12h de cron + ~8h de
atraso do GitHub ≈ 20h. Com 18h haveria alarme falso.

**Alternativas descartadas:** segundo workflow no GitHub (para junto com o
GitHub, que foi justamente o que parou em 06-18/11); Supabase pg_cron ou
Cloudflare Worker (levariam o token do bot para outro lugar).

**Riscos aceitos:** URL vazada permitiria um "estou vivo" falso (trocar a
URL — `RUNBOOK.md`); Healthchecks fora do ar junto com o GitHub = sem
alarme.

**Verificação pendente:** no primeiro run AGENDADO (não
`workflow_dispatch`) depois do push, o log mostra `[healthcheck] ok:
success` e o painel do Healthchecks mostra o check "up".

---

## Teste da página pública do Google Flights (30/12/2026) — EXECUTADO em 30/12/2026: a página pública NÃO trouxe preço

**Autorização do Elton (30/12/2026):** testar a página pública do Google
Flights como fonte, com **no máximo 10 consultas no total, contando as novas
tentativas automáticas**. Sem a v0.11.1 do `fli`: ela apaga cookies para
passar pela página "Verifying...", e isso contorna bloqueio. Se aparecer
"Verifying...", CAPTCHA ou bloqueio, para tudo e avisa.

**Pergunta:** as respostas vazias são o "erro 13" (o `fli` relata que os
endpoints que usamos passaram a exigir assinatura, commit `5c092f1`, e nossa
versão lê a recusa como "sem voos")? E a página pública, lida pela v0.11.0,
traz preço real a partir do GitHub Actions? Ponto que não fecha: o `fli` fala
em "desde agosto", mas o radar trouxe grade completa em 10/12 e 15/12.

**Desenho:** `.github/workflows/teste-pagina-publica.yml`, só manual, sem
secrets (não grava no banco nem manda Telegram), uma única execução
(`run_number` e `run_attempt` iguais a 1). `daily.yml` e `requirements.txt`
não mudam.

| Parte | Versão do `fli` | Consultas |
|---|---|---|
| A, `versao_atual.py` | `121d34f` (a do robô) | 2: `GetShoppingResults` GIG→BSB 30/07/2027; `GetCalendarGraph` GIG→BSB 02/07 a 31/08/2027 |
| B, `versao_nova.py` | v0.11.0, `99693fa` | 6: ida 30/07, 10/09, 15/10/2027; volta 25/07, 12/09, 03/10/2027; GIG+SDU juntos |

- **Limite:** `ClienteContado` (`comum.py`) substitui o cliente do `fli` nas
  duas partes: 1 acesso por chamada, conta antes de acessar, não tenta de
  novo, não segue redirecionamento. Total: 8 de 10.
- **Para na hora:** HTTP diferente de 200, redirecionamento, erro de rede,
  página sem resultados, duas páginas vazias seguidas. Parada na A impede a B.
  O erro 13 não para: é o que se quer confirmar.
- **Diagnóstico no log:** endereço final sem parâmetros, título, tamanho e a
  regra que disparou. Nunca cookies nem HTML (repositório público).

**Como ler:**

| Resultado | Conclusão |
|---|---|
| A com erro 13, B com preço em 5 ou 6 datas | Causa confirmada, a página serve |
| A com erro 13, B bloqueada | Causa confirmada, a página não serve a partir do GitHub |
| A com dados | Falha intermitente; 2 consultas não bastam para descartar a causa |
| A vazia com outro código | Outra causa; investigar antes de trocar |

Preço também precisa bater: conferir 2 links no mesmo dia. Uma rodada não
prova que aguenta uso diário.

**Se um dia trocar de versão:** na v0.11.0 o `SearchDates` abre 1 página por
data, até 10 em paralelo (uma volta do radar: de 24 para ~1.200 consultas).
**Nunca trocar com o radar ligado.** Cada busca pode fazer até 9 acessos, e o
`except Exception` de `check_live_price` esconderia bloqueio como "sem preço".

**Resultado (run `52759141986`, 30/12/2026, 10h24 de Brasília; 3 consultas
usadas de 10):**

- **A, busca por data** (`GetShoppingResults`): HTTP 200, erro 13, sem dados.
  Causa confirmada para esta consulta: é recusa do Google, não falta de voo.
- **A, calendário** (`GetCalendarGraph`, o do radar): HTTP 200, sem erro, com
  dados. A recusa do calendário é intermitente. O teste não registrou quantos
  preços vieram.
- **B, página pública:** parou na 1ª das 6 datas (`leitura_falhou`). HTTP 200,
  1,8 MB, título genérico do Google Voos, sem lista de voos no lugar esperado.
  Não houve "Verifying...", CAPTCHA nem redirecionamento (a marca `captcha` do
  log é só a palavra citada no código da página). O log guardou o tipo do erro,
  não a mensagem completa.
- **Não é só conosco:** o teste diário do próprio `fli`, também no GitHub
  Actions e já com a v0.11.1, falha todo dia desde 16/12/2026 com o mesmo tipo
  de erro ("no flights array", punitarani/fli#291, aberto). Em 30/12, 13 casos
  falharam (os mesmos 13 na repetição) e 11 passaram: a falha é parcial, sem
  padrão identificado. Não dá para saber se atinge todos ou só o GitHub.

**Conclusão:** não trocar de versão agora: a página pública não está confiável
a partir do GitHub Actions. Uma página nossa não prova que falharia sempre.
Este desfecho não estava na tabela "Como ler".

**Decisão do Elton (30/12/2026):** continuar na versão atual do `fli`
(`121d34f`) e seguir com o radar só nas pendentes (seção abaixo).

---

## Radar só nas pernas pendentes + alerta não confirmado (30/12/2026) — FASE 1 em produção, em observação por 7 dias (até 06/01/2027); FASE 2 não iniciada

**SQL rodado e conferido pelo Elton em 30/12/2026** (`sql/radar_pendentes.sql`),
antes do push. Voltar atrás: reverter o código, depois
`sql/radar_pendentes_ROLLBACK.sql`.

**Medida "antes" (30/12/2026):** 36 pernas pendentes no alcance, **0** com preço
de menos de 24h e **0** com menos de 48h.

**Achados que valem de qualquer forma** (80 runs, 20/11 a 30/12/2026):

- Até o run de 30/12 00h19, nenhuma das 36 pernas pendentes de julho a
  outubro/2027 tinha preço com menos de 48h.
- Desde 17/12, só 14 de 126 blocos do radar (11%) trouxeram dados.
- O radar vê preço num aeroporto e a confirmação pode usar o outro: 26 de 136
  confirmações respondidas de preço do GIG vieram do SDU. Em 7 casos o radar viu
  SDU e a confirmação foi no GIG.
- O bloco que começa "hoje" falha entre 21h e 0h de Brasília: o `fli` compara
  com a data UTC. Conta como resposta vazia.

**Decisões do Elton (30/12/2026):**

- Pendente = fim de semana a partir de `weekend_buying_cutoff_date`
  (29/01/2027). As pernas de janeiro saem do radar e do lote ao vivo; seguem só
  na Travelpayouts.
- Confirmação no mesmo aeroporto em que o radar viu o preço.
- No máximo 72 consultas ao Google por dia de Brasília: 48 do radar e 24 de
  confirmação + lote (o lote usa até 12 dessas 24).
- Recusa (erro 13, HTTP 403/429) é registrada como recusa, nunca como "sem voo".
- Confirmações interrompidas por recusa ou por 3 vazias: as candidatas não
  tentadas também saem como NÃO CONFIRMADO, numa mensagem só.
- Confirmação recusada: o lote ao vivo não roda naquela rodada.
- Bloco com menos de 7 dias dentro do alcance de 305 fica fora até completar 7.

### Fase 1 — como ficou

- **Radar** (`radar_check.py`): blocos de até 61 dias começando na primeira
  data pendente. São 8 em 30/12, 10 a partir de 10/01 e 12 a partir de 12/01.
  Até 8 por rodada, o tentado há mais tempo primeiro; quem foi tentado há menos
  de 2h espera. 3 vazios seguidos param a rodada, e a próxima continua dos
  outros. Bloco com qualquer data é gravado; vazio nunca apaga preço. Aviso de
  anomalia no máximo 1x por dia, com o mesmo texto.
- **6 disparos por dia**, sem execuções simultâneas. O `main.py` roda mesmo se
  o radar falhar.
- **Confirmação antes do lote.** Não reconfirma o que já teve preço há menos de
  24h, salvo se o radar cair; quem falhou vai para o fim da fila. Para na 1ª
  recusa ou em 3 vazias seguidas.
- **Lote ao vivo:** perna sem preço do radar ou ao vivo há mais de 24h volta a
  avaliar o teto.
- **Alerta NÃO CONFIRMADO:** regras abaixo; gravado em `alert_log` com
  `is_unconfirmed = true`, fora do intervalo de repetição do confirmado.
- **Histórico:** `weekend_radar_reading`, só datas pendentes, só inclusão.
- **1 consulta = 1 acesso** (`google_query.py`): o `fli` tentava sozinho até 3
  vezes em erro de rede ou HTTP, e isso furaria o teto. Agora não repete.
- **Datas:** o bloco de "hoje" não falha mais das 21h à 0h; resumo semanal e
  início da sequência de bloqueio usam a data de Brasília.

**Escolhas minhas, para o Elton saber:**

- Candidata que sobra pelo **limite** (10 por rodada ou teto do dia) não gera
  alerta: espera a próxima rodada. Só recusa e 3 vazias geram.
- Candidata só por "menor preço já visto", acima do teto, nunca gera o não
  confirmado.
- Com o radar desligado, o lote também fica limitado a 12 consultas por dia.
- A primeira rodada do dia passa a ser de madrugada (por volta de 3h23): alertas
  de rotas flexíveis e o resumo de segunda podem chegar nesse horário.

**Alerta não confirmado, regras:** preço do radar com menos de 24h, dentro da
janela de compra, não suspeito e abaixo do teto do usuário. Texto "NÃO
CONFIRMADO: confira no site antes de comprar", com preço, teto, horário de
Brasília em que o radar viu, aeroporto e link. Se a confirmação trouxer preço,
vale ele. Só repete se ficar abaixo do menor já avisado como não confirmado nos
**últimos 7 dias** (ajuste da revisão, 30/12/2026: sem o prazo, um preço baixo
antigo silenciaria a perna para sempre). Não sai se houver
alerta de teto confirmado ainda no intervalo de repetição.

**Testes (30/12/2026):** suíte inteira com 439 aprovados e 9 pulados (precisam
do `fli` v0.11.0), também com a rede bloqueada: nenhuma consulta ao Google. SQL,
rollback e medida testados num Postgres 16 local descartável.

**Medida de sucesso:** `sql/radar_pendentes_medida.sql`, 1x por dia até
06/01/2027, comparada com o "antes" acima. **Verificação pendente em produção:** ler os logs das 6 primeiras
rodadas agendadas.

**Registrado, fora desta fase:** outras contas de data em UTC em
`dashboard.js:99/661`, `main.py` (`_target_months`, `_days_ahead`) e
`bot_commands.py:27`.

### Nova fonte principal: SerpApi — ✅ confirmada em produção (30/12/2026)

**Confirmado pelo Elton em 30/12/2026:** 36 de 36 pernas com preço e alerta
recebido no Telegram.

**Autorizada pelo Elton em 30/12/2026.** Engine `google_flights_calendar`.
Substitui o radar, a confirmação e o lote do `fli` (Fase 1 acima), que ficam de
reserva. Teste do Elton no mesmo dia: trouxe todos os dias de 02/07 a
31/10/2027; 02/07 e 03/09 bateram com o site; em 10/09 deu R$ 336 e o site
citava "a partir de R$ 308" (diferença não explicada).

- **Consulta:** 4 por varredura (GIG→BSB, SDU→BSB, BSB→GIG, BSB→SDU), só ida, 1
  adulto, econômica, em reais, **só voo direto** (`stops=1`, conferido na
  documentação da engine). Da primeira à última data pendente, até 200 dias,
  dentro do alcance de 305.
- **Limites (revisão do Elton, 30/12/2026):** 2 varreduras por dia, nenhuma
  antes das 6h de Brasília e com 10h ou mais entre elas (alvo: 7h23 e 19h23);
  248 consultas por mês de Brasília (31 dias x 8), contadas em `bot_state`
  (`serpapi_state`) antes de cada uma. Sem nova tentativa. Atraso do GitHub
  desloca o horário; primeira varredura depois das 14h deixa o dia com uma só.
- **Gravação:** `weekend_radar_grid` (todos os dias) e `weekend_radar_reading`
  (só datas pendentes), com `source = 'serpapi'`. Cada fonte só lê as próprias
  linhas: preço antigo do `fli`, que pode ter escala, não se mistura.
- **Alerta direto,** sem confirmação: preço abaixo ou igual ao teto. Na volta,
  vale o dia mais barato entre domingo e segunda. Uma mensagem por rodada.
  Repetição: mesma regra de sempre, contada só entre alertas da SerpApi (o da
  Travelpayouts pode ser de voo com escala e não segura o direto). Preço muito
  abaixo da média sai com aviso.
- **Falha** (erro, chave ausente, cota): 1 aviso por dia, com o último
  mapeamento que deu certo. O robô nunca passa para o `fli` sozinho.
- **Chave:** só no secret `SERPAPI_API_KEY`, entregue a um único passo do
  `daily.yml`. Os erros da `requests` trazem a URL com a chave; nenhum sai de
  `serpapi_client.py`. Coberto por teste.
**SQL:** `sql/serpapi_fonte.sql` rodado e conferido pelo Elton em 30/12/2026
("serpapi, 0, 0, 0, true, true"). **Testes:** suíte com
484 aprovados e 9 pulados, também com a rede bloqueada; SQL e rollback num
Postgres 16 local descartável. Nenhuma consulta real foi feita pelo código.

### Site com o preço novo — implementado em 30/12/2026, SQL rodado, aguardando conferência no site

- **Um preço atual por perna** (`docs/js/leg-price.js`), usado em número, cor,
  selo, filtros e Dashboard: SerpApi com menos de 24h, senão o mais recente de
  qualquer fonte.
- **Um só aviso por perna,** abaixo do título: "Atualizado hoje, HH:MM"
  (SerpApi com menos de 24h), "Preço de X dias atrás" com "Confira no site antes
  de decidir", ou "Ainda sem preço". Preço de hoje que não é da SerpApi (caso das
  pernas antes de 29/01/2027) aparece como "Preço de hoje, de outra fonte".
- **Volta:** domingo e segunda, cada um com preço e link; o mais barato vale para
  teto, cor e filtros. Dia com preço de outra idade fica "sem preço recente", para
  nunca haver duas idades na mesma perna.
- **Além de 305 dias:** "Disponível a partir de DD/MM", sem número.
- **Comprada:** só o valor pago.
- **Saúde do sistema:** última busca da SerpApi e consultas do mês; saiu o que
  era só do `fli`.
- **Travelpayouts:** prefere voo direto; com escala, grava preço mas não alerta. E
  não alerta perna com preço da SerpApi de menos de 24h.
- **SQL:** `sql/site_preco_novo_e_janela.sql` rodado e conferido pelo Elton em
  30/12/2026 (160/90/60, 0 e cinco true). Rollback comentado no fim do arquivo.

### Fase 2 — avisos da janela de compra — implementada em 30/12/2026, SQL rodado, aguardando o primeiro run

Janela de **160 a 60 dias** antes do voo e **último aviso a 90**, em
`system_config` (`buying_window_*`). Código em `src/window_notice.py`.

- **Quando:** ENTRADA a 160 dias, ÚLTIMO AVISO a 90, uma vez de cada por perna e
  usuário (`weekend_window_notice`). Já a 90 dias ou menos, só o último.
- **Mesmo acima do teto.** Várias pernas numa mensagem (dividida a cada 8, pelo
  limite do Telegram). Nada entre 22h e 6h de Brasília.
- **O silêncio das 22h às 6h vale também para o alerta de teto da SerpApi**
  (decisão do Elton, 30/12/2026): à noite nada é enviado nem gravado em
  `alert_log`, e a primeira rodada depois das 6h avisa. O alerta passou a ler
  preços de até 24h (antes, 10h), só da busca mais recente de cada trecho, para o
  atraso do GitHub não perder a busca das 23h23. Se a rodada atrasada já fizer
  busca nova, vale o preço novo. Travelpayouts não muda.
- **Sem consulta nova:** usa o preço da SerpApi de menos de 24h. Sem ele, o aviso
  espera a próxima rodada.
- **Comprada ou dispensada** não recebe.
- **Todo alerta de voo direto** (SerpApi e Travelpayouts) diz quantos dias faltam
  e se está antes, dentro ou depois da janela.
- **Primeiro aviso esperado:** 23/01/2027, ida de 02/07/2027 (160 dias).

### Só voos que o Elton consegue pegar — implementado em 30/12/2026, SQL rodado, aguardando o primeiro run

**Decisão do Elton (30/12/2026):** ida só com partida **a partir das 15h**; volta
**só no domingo**, sem filtro de horário. Substitui o que as seções acima dizem
sobre domingo e segunda.

- **SerpApi:** na ida, `outbound_times=15,23` (pela documentação, 23 vai até a
  meia-noite). Resposta com o parâmetro diferente é recusada, como `stops`.
  Continuam 4 consultas por busca.
- **Volta:** a segunda saiu do site, dos alertas, do teto, dos filtros, dos avisos
  da janela e da Travelpayouts. Perna já comprada mantém a data do voo registrado;
  sem voo registrado, o título segue "Volta (dom ou seg)".
- **Travelpayouts na ida:** só alerta com partida conhecida (hora com o fuso de
  Brasília) e a partir das 15h. Fora disso grava o preço, mas não alerta, e o site
  não o mostra.
- **Preços antigos da ida:** `sql/ida_a_partir_das_15h.sql` troca o `source` para
  `serpapi_sem_horario`; robô, site e "menor já visto" não usam essas linhas. O
  mesmo em `alert_log`, para alerta antigo não segurar o da regra nova. Rodado e
  conferido pelo Elton em 30/12/2026, antes do push. **Não rodar de novo.**
- **Compra lançada num trecho só:** "valor lançado na ida/volta" em Compras; no
  Dashboard, o outro trecho conta como coberto. O total não muda.
- **Limite conhecido:** o `fli` (reserva, desligado) não filtra horário na ida. Ver
  isso antes de religá-lo.
- **Resumo de segunda no Telegram:** usa o mesmo preço do site (SerpApi de menos
  de 24h, só pernas pendentes), com a data do voo, sem consulta nova. Perna sem
  preço assim fica fora. Implementado em 30/12/2026, primeiro envio ainda não
  verificado (segunda, 04/01/2027).
- **Horário do resumo (30/12/2026, implementado; primeiro envio ainda não
  verificado):** sai na primeira rodada de
  segunda entre 6h e 22h de Brasília, uma vez só. O registro fica em `bot_state`,
  chave `weekly_summary_state`, e é gravado antes do envio; se o Telegram falhar,
  é desfeito e a próxima rodada de segunda tenta de novo. Substitui "o resumo de
  segunda pode chegar de madrugada". Sem SQL.

### Link filtrado do Google Flights (01/01/2027, implementado; ainda não conferido em produção)

- Alertas de voo direto, aviso da janela e botão "Ver/comprar" abrem a busca já
  filtrada: só ida, 1 adulto, econômica, só voo direto; na ida, das 15h à
  meia-noite. Formato não documentado pelo Google: se ele mudar, o link quebra.
- Código em `src/links.py` (`google_flights_direct_link`) e
  `docs/js/flights-link.js`, com os mesmos três exemplos nos testes dos dois lados.
- Alerta da Travelpayouts usa o link filtrado só se o voo é direto e, na ida, a
  partir das 15h. Rotas flexíveis e alerta não confirmado seguem com o link antigo.

### Valor pago junto com a compra (01/01/2027, implementado; ainda não conferido em produção)

- "Marcar como comprada" tem o campo opcional "pago R$", gravado na mesma operação.
  Vazio, não mexe num valor já gravado. Sem SQL.
