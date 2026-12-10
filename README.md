# Mercantil · ingestão Benner → ai_deployment

Rotina que mantém a tabela `ai_deployment.mercantil_enteros_dados_erp` atualizada com a carteira do Banco Mercantil no Benner, cruzada com o que existe na plataforma da Enter (casos, contestações e tarefas). Roda no Railway (projeto `mercantil-benner-ingestao`, workspace Enter Apps) e substitui a versão que rodava num Mac via launchd + hoop. Linear: BERG-52.

- **App:** https://mercantil-benner-ingestao.enter-apps.ai (login Google da Enter)
- **Repositório:** `enter-apps/mercantil-benner-ingestao`, branch `main`. Cada push publica uma nova versão.

## Para que serve

A tabela junta, processo a processo (~28 mil linhas), a visão do Benner (o que o banco mandou para os escritórios da Enter) com a da plataforma (o que já foi feito). É a base ERP dos painéis de acompanhamento do Mercantil no Metabase, dos escritórios e o interno 455. Cada linha responde, entre outras coisas:

- **O caso chegou à Enter?** `flg_not_managed_by_us`
- **Está no escritório certo?** `project_id`, `project_id_lake`, `flg_escritorios_divergentes`
- **Já foi contestado?** `flg_contestado_lake`, `data_contestacao`
- **Em que pé estão as tarefas?** Habilitação, segredo de justiça, upload de autos, fazer contestação e protocolar: início, fim, prazo operacional e prazo fatal (`enter_*`).
- **Tem pendência agora?** Contestação ou protocolo nos próximos 30 dias e pedido de alteração de prazo fatal.

## Como funciona

| Step | O que faz | Fonte |
|---|---|---|
| 1. Consulta Benner | Puxa o datasource `K_ENTER_PROCESSOS_ENTER_1` em páginas de 1000, trata as colunas e mapeia `PARTICIPANTE` → `project_id` do escritório. Só segue com 0 duplicados por `identificador` (até 5 tentativas). | API do Benner, pelo proxy HTTPS do Control Room |
| 2. Join Enter + flags | Casos managed_by_us, escritório divergente, contestação concluída, `case_url`. | Réplica do Postgres principal (`black_pearl`, `task_manager`) |
| 2.1 Join Tarefas | Tarefas pendentes de contestação e protocolo, pedidos de alteração de prazo e ciclo de vida das 5 tarefas. | Réplica do Postgres principal |
| 3. Escrita no lake | Lê a tabela, calcula novas, alteradas e removidas por `numerodistribuicao`, valida e aplica DELETE + INSERT. Acima de 50% de mudança faz carga cheia. | `ai_deployment` |

**Garantias da escrita:**
- **Tudo ou nada:** a escrita acontece numa única transação, então quem lê a tabela nunca vê uma rodada pela metade.
- **Validação antes de gravar:** se o total final da tabela não bater com a saída e com o Benner, a rodada aborta sem gravar.
- **Uma rodada por vez:** um advisory lock no Postgres impede duas rodadas do Railway ao mesmo tempo.

**Escritórios mapeados** (`pipeline/step1_benner.py`, `PROJECT_ID_MAP`): MASCARENHAS, RENNO E MACHADO, TPC e LACERDA DINIZ. Escritório novo no Benner precisa entrar nesse mapa, senão os casos dele ficam com `project_id` vazio.

## Agenda

A cada **15 minutos** (`:00`, `:15`, `:30`, `:45`), de **segunda a sexta, das 07h às 22h** (última rodada às 21:45), horário de Brasília. Madrugadas e fins de semana não rodam: as mudanças da noite entram na rodada das 07h. A janela é ajustável por `RUN_START_HOUR` e `RUN_END_HOUR`.

Até 10/12/2026 a janela era contínua de segunda 07h a sexta 22h (herdada do `launch_gate.sh` do Mac) e rodava também de madrugada. O agendador fica dentro do próprio serviço (`pipeline/schedule.py`).

## Página de status

Mostra o estado atual, a próxima rodada, a agenda, os números da última carga e o histórico das rodadas. Tem dois botões:
- **Rodar agora:** roda e grava (pede confirmação).
- **Dry-run:** roda tudo, calcula o que mudaria e desfaz no fim. Use antes de qualquer mudança de lógica.

Cada rodada tem uma página com o log completo, os processos que mudaram (e quais colunas) e os botões **Baixar log (.txt)** e **Baixar delta (.csv)**.

## Auditoria

Toda rodada, inclusive Dry-run, fica registrada em duas tabelas ao lado da principal, consultáveis no Metabase:

| Tabela | Conteúdo |
|---|---|
| `ai_deployment.mercantil_enteros_dados_erp_runs` | Uma linha por rodada: início, fim, status, disparo, dry_run, duração, resumo (JSON), erro e log completo. |
| `ai_deployment.mercantil_enteros_dados_erp_delta` | Uma linha por processo afetado: `run_id`, `numerodistribuicao`, ação (INSERIDA, ALTERADA, DELETADA) e colunas alteradas. |

Ficam guardadas só as **últimas 100 rodadas** (`AUDIT_KEEP_RUNS`); a cada rodada nova, as anteriores a essas e o delta delas são apagados. A 15 minutos, isso cobre cerca de 1 dia e meio de operação. Uma rodada cortada no meio por deploy ou reinício aparece como **Interrompida**. Nada é gravado, porque a transação é desfeita.

## Alertas

Os alertas vão para um canal do Slack, só quando o estado muda (para não mandar uma mensagem a cada 15 minutos):
- 🔴 **primeira falha**, com o erro e o link do log;
- 🟠 **lembrete a cada 2 horas** enquanto continuar falhando (`ALERT_REPEAT_MINUTES`);
- 🟢 **quando volta a funcionar**.

Dry-run não gera alerta. Cada alerta marca Matheus Mendes e Arthur Ew (variável `SLACK_MENTION_IDS`, com os IDs do Slack separados por vírgula). O webhook do canal privado de alertas fica no secret `slack_webhook` do Control Room. Sem ele, a rotina roda normalmente e só registra no log que não havia canal para avisar.

## Configuração no Control Room

| Item | Tipo | Uso |
|---|---|---|
| Read the main PostgreSQL database | Capability | `ENTER_POSTGRES_MAIN_URL`: leitura dos Steps 2 e 2.1 |
| Read and write the AID database | Capability | `ENTER_POSTGRES_AID_URL`: escrita na tabela e na auditoria |
| HTTPS Proxy | Capability | `HTTPS_PROXY_URL` e `HTTP_PROXY_CREDENTIALS`: chamadas ao Benner |
| `benner_token` | Secret (raw) | Token da API do Benner |
| `slack_webhook` | Secret (raw) | Webhook do canal de alertas |

Os secrets não viram variável de ambiente: o app os busca na hora em que precisa, usando `BRAVEHEART_SECRETS_URL` e `BRAVEHEART_WORKLOAD_TOKEN`, que o Control Room cria. O valor nunca vai para o código nem para o log.

**Por que o proxy:** o Benner do Mercantil recusa chamadas vindas do Railway (EUA) e aceita as que saem pelo proxy, mesmo com o token idêntico.

**Variáveis do serviço web no Railway:**

| Variável | Valor atual | Efeito |
|---|---|---|
| `SCHEDULE_ENABLED` | `true` | `false` desliga a agenda (só rodadas manuais) |
| `RUN_INTERVAL_MINUTES` | `15` | Intervalo entre rodadas |
| `PORT` | `8080` | Porta do servidor |
| `LAKE_TABLE` | padrão `mercantil_enteros_dados_erp` | Permite testar numa tabela sombra |
| `ALERT_REPEAT_MINUTES` | padrão `120` | Intervalo do lembrete de falha |
| `RUN_START_HOUR` / `RUN_END_HOUR` | padrão `7` / `22` | Janela diária da agenda |
| `AUDIT_KEEP_RUNS` | padrão `100` | Quantas rodadas a auditoria guarda |

## Estrutura

```
server.py              entrada no Railway: agendador + página de status
run_once.py            roda uma rodada pelo terminal (--dry-run, --skip-lake --out)
railway.json           start command e healthcheck
pipeline/
  config.py            variáveis, leitura dos secrets do Control Room
  step1_benner.py      Step 1 (Benner via proxy)
  sources.py           leitura da Enter: Postgres (Railway) ou Metabase (local)
  queries.py           SQLs dos Steps 2 e 2.1
  step2_joins.py       Steps 2 e 2.1
  step3_lake.py        Step 3 (delta numa transação)
  audit.py             tabelas _runs e _delta
  runner.py            orquestra as rodadas e os alertas
  schedule.py          janela de horário e intervalo
```

## Rodar local

Da rede da Enter: o Benner só aceita IPs liberados.

```bash
python3 -m pip install -r requirements.txt
cp .env.example .env    # preencher BENNER_TOKEN e METABASE_API_KEY
python3 run_once.py --skip-lake --out saida/   # steps 1 a 2.1, sem tocar no lake
```

Localmente a leitura da Enter usa a API do Metabase, que dá o mesmo resultado da réplica (incluindo o fuso de Brasília).

## Cuidados

- **Uma rotina gravando por vez.** A versão antiga (scripts `step*.py` + launchd ou Agendador do Windows) não pode rodar junto, porque as duas gravariam na mesma tabela sem se enxergar.
- **Mudou a lógica?** Faça um Dry-run e confira as colunas alteradas no log antes de deixar a agenda gravar. Uma coluna com milhares de alterações costuma ser formato (data, fuso, número), não mudança real.
- **Deploy durante uma rodada** a interrompe sem gravar. A próxima rodada agendada corrige.
- **Quedas curtas do banco** (o conector do Railway às vezes derruba as conexões por alguns segundos) são tentadas de novo até 3 vezes. Se a rodada falhar mesmo assim, nada é gravado, o alerta vai para o Slack e a próxima rodada corrige. Uma rodada cujo fim não pôde ser registrado aparece como Interrompida.

## Histórico da migração (dez/2026)

- **Validação:** os Steps 1, 2 e 2.1 foram comparados com a versão do Mac célula a célula (0 diferenças), e o cálculo do delta reproduz a rodada real de 07/12.
- **Fuso:** a réplica do Postgres roda em UTC, e o Metabase em Brasília. A sessão agora usa `America/Sao_Paulo`. Sem isso, `data_contestacao` saía um dia adiante em ~8 mil casos.
- **Proxy:** o Benner respondia 401 vindo do Railway, e o proxy HTTPS do Control Room resolveu.
- **Primeira gravação pelo Railway:** 09/12/2026 às 13:08.
- **Diferença em relação ao Mac:** o Mac guardava, a cada rodada, o retrato do Benner em CSV e uma cópia da tabela antes de gravar. O Railway não guarda nenhum dos dois. Se for preciso voltar a um estado anterior, hoje o delta registra quais processos e colunas mudaram, mas não os valores antigos.
