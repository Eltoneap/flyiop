# Projeto: FlyIop — Monitor Automático de Passagens Aéreas

## Objetivo
Sistema pessoal que pesquisa preços de passagens diariamente, compara com metas definidas pelo usuário e avisa via Telegram quando encontrar um bom preço ou uma tendência de alta preocupante. Painel web (GitHub Pages) para acompanhar tudo e marcar compras.

## Status
**Em produção.** Roda diariamente via GitHub Actions desde 13/07/2026. Dois sistemas de monitoramento convivem no mesmo backend/bot:

### 1. Fins de semana RIO↔BSB (foco principal)
- 66 fins de semana fixos, de sexta 04/09/2026 a sexta 03/12/2027 (viagem RIO→BSB na sexta, saindo a partir das 15h; BSB→RIO no domingo). Decisão de 30/12/2026: antes disso a ida valia em qualquer horário e a volta também na segunda; compras antigas de segunda continuam com a data certa.
- Cada fim de semana vira **2 pernas independentes** (ida/volta, 132 pernas ao todo) — decisão de 23/07/2026 depois que o modelo de round-trip único mostrou cobertura de cache insuficiente.
- **Fonte principal de preço: SerpApi** (engine `google_flights_calendar`, desde 30/12/2026) — só voo direto, 4 consultas por varredura, 2 varreduras por dia (nenhuma antes das 6h de Brasília, 10h ou mais entre elas), teto rígido de 248 consultas por mês, sem nova tentativa. Preço abaixo ou igual ao teto vira alerta direto, sem confirmação; entre 22h e 6h de Brasília ele espera a primeira rodada da manhã. Chave só no secret `SERPAPI_API_KEY`: nunca em log, arquivo ou mensagem. A fonte em uso fica em `system_config.price_source` (ver `RUNBOOK.md`). A Travelpayouts roda em paralelo como conferência secundária: pode gravar voo com escala, mas só alerta voo direto (na ida, com partida conhecida e a partir das 15h), e nunca quando a SerpApi tem preço de menos de 24h para a perna. O preço que o site mostra sai de uma regra única, `docs/js/leg-price.js`.
- **Reserva: `fli`** (endpoint interno do Google Flights), ligada só à mão com `price_source = 'fli'`; falha da SerpApi nunca a liga sozinha. Quando ligada: o radar de calendário descobre o preço das pernas pendentes de compra e o lote diário cobre o que ele não viu, com no máximo 72 consultas por dia somando tudo (tetos em `system_config`, ver `RUNBOOK.md`), com rotação por perna menos checada recentemente, detector de bloqueio (para o lote e avisa no Telegram) e kill-switch manual (`system_config.fast_flights_enabled`). Best-effort e sem evasão anti-bot (regras completas em `ROADMAP-AUDITORIA.md`, item A5). Operação manual desses controles (kill-switch, batch size): ver `RUNBOOK.md`.
- **Avisos da janela de compra** (`src/window_notice.py`): um na entrada (160 dias antes do voo) e um último (90 dias), uma vez por perna e usuário, mesmo acima do teto, nunca entre 22h e 6h. Dias em `system_config.buying_window_*`.
- Cada perna tem teto de preço editável, status (monitorando/comprada) e campo de observações livre (localizador, horário) preenchido depois da compra. **Fonte de verdade do teto: `settings.weekend_default_ceiling`** (teto padrão do usuário, editável no painel em Compras), com override opcional por perna em `weekend_leg_user_state.price_ceiling` — a view `weekend_leg_effective` resolve os dois e é de onde painel e robô leem. O valor do padrão muda conforme a calibração avança; não fixar número aqui.
- Quando uma perna dispara alerta, o robô busca a perna irmã do mesmo fim de semana e compara "avulso" (soma das duas pernas) vs. "pacote" (ida+volta junto, 1 consulta round-trip extra à `fli`) — decisão de compra sempre fica com o usuário.
- Painel web: `docs/compras.html` — cards por fim de semana, abas Ativos/Comprados, teto por perna (individual ou aplicar a todos os não comprados), progresso (X de 132 pernas / Y de 66 fins de semana completos).
- **Janela de compra real: só a partir do fim de semana de 29/01/2027** (decisão de 28/07/2026). Fins de semana de set/2026 a jan/2027 são monitorados de propósito mas nunca serão comprados — servem para construir histórico de preço, testar as ferramentas e observar a curva de preço completa (até ~180 dias de antecedência) sem a compra interromper a série; não devem ser desativados, despriorizados ou tirados da rotação por economia de chamadas. **Exceção (decisão de 30/12/2026):** a SerpApi, o radar e o lote ao vivo consultam só pernas a partir de 29/01/2027; as anteriores seguem na Travelpayouts. Métricas de progresso e orçamento do painel devem contar só a partir de 29/01/2027. Antecedência máxima de interesse para compra: 180 dias.

### 2. Rotas flexíveis (legado)
- 2-4 rotas configuráveis (hoje: BSB→GIG, GIG→BSB, RIA→BSB), sem data fixa — menor preço nos próximos ~6 meses.
- Fonte: **Travelpayouts Data API** (`prices_for_dates`), 1 chamada por rota/mês/dia varrido.
- Regra de "bom preço" por rota: valor fixo e/ou percentual abaixo da média histórica própria.
- Alerta de tendência: sobe mais de X% em 3 dias ou Y% em 7 dias (limiares em Configurações).
- Painel web: `docs/config.html` (cadastro/arquivamento de rotas, tetos, preferências separadas por sistema legado vs. fins de semana).

### Regras e proteções comuns aos dois sistemas
- Cooldown de re-alerta (não repete o mesmo bom preço todo dia) e autocheck de preço suspeito (>50% abaixo da média 30d vira alerta com aviso, não silencioso).
- Portão de frescor: alerta com dado velho sai com aviso destacado, nunca suprimido silenciosamente.
- Notificação via Telegram (bot **FlyIopBot**), modo configurável (resumo diário ou só alerta), sempre com link direto pré-filtrado (rota/perna, data) para o usuário confirmar e comprar manualmente.
- Comparador milhas vs. dinheiro: usuário informa quanto paga pelo próprio milheiro; robô calcula se compensa mais pagar em dinheiro ou usar milhas (não usa média de mercado).

## Stack técnico
- **Backend**: Python (`src/`), agendado via **GitHub Actions** (`daily.yml`, 6 disparos por dia).
- **Banco**: **Supabase** (Postgres + RLS + Auth) — substituiu o plano original de CSV/SQLite no repositório.
- **Frontend**: `docs/` — HTML/JS vanilla (sem build step), Supabase JS client, publicado via **GitHub Pages**. Páginas: `index.html` (Dashboard), `compras.html` (fins de semana), `config.html` (rotas + preferências), `login.html`.
- **Dados de preço**: Travelpayouts Data API v3 (`prices_for_dates`) + SerpApi (`google_flights_calendar`), com `fli` (Google Flights, endpoint interno) de reserva — ver detalhamento por sistema acima.
  - ~~Amadeus Self-Service~~ — descartado: portal descomissionado em 17/07/2026.
  - Kiwi Tequila / Skyscanner API oficial — descartados: exigem volume/parceria comercial incompatível com uso pessoal.
- **Notificação**: Bot do Telegram (**FlyIopBot**).

### Compra
- **Não automatizada.** Risco de segurança (dados de cartão) e barreira estrutural (sem alternativa self-service de emissão pra pessoa física). Autofill de navegador/gerenciador de senhas cobre a maior parte do preenchimento com segurança.

### Nota sobre scraping
- `fli` é a única fonte de scraping direto do projeto, hoje em reserva, e só nos moldes definidos no `ROADMAP-AUDITORIA.md` (item A5): sequencial, com espaçamento, best-effort, sem rotação de proxy/user-agent nem qualquer tática de evasão anti-bot. Se bloquear, o sistema para e avisa — nunca contorna.

## Prontas para uso imediato (referência externa, enquanto alguma cobertura faltar)
- Google Voos — monitoramento gratuito, "qualquer data", alerta por e-mail
- Skyscanner — segunda fonte de comparação
- HeyMiles — comparação dinheiro vs. milhas (Smiles/Latam Pass/Azul Fidelidade)

## Backlog (avaliar conforme o sistema atual for rodando e gerando dados reais)
- [ ] Calendário de preços (heatmap) no Dashboard
- [ ] Selo de nível de preço por percentil (baixo/típico/alto)
- [ ] Análise de "melhor antecedência de compra" com base no histórico real
- [ ] Aeroportos alternativos na mesma cidade
- [ ] Painel de sazonalidade histórica (dados ANAC, multi-ano)
- [ ] Alerta de câmbio combinado com preço (rotas internacionais)
- [ ] Regras da tarifa (bagagem, remarcação) junto no alerta
- [ ] Reavaliação pós-compra (monitorar se caiu após já ter comprado)
- [ ] Recalibrar o teto padrão (`settings.weekend_default_ceiling`) assim que houver preços reais de ida e volta separados

Detalhamento completo de decisões técnicas e histórico de revisão de escopo: `ROADMAP-AUDITORIA.md`.
