# Mercantil · ingestão Benner → ai_deployment

Este serviço roda duas rotinas independentes: a **ingestão da carteira** (BERG-52, abaixo) e **Distribuições e SoW** (BERG-88, seção própria).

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

## Distribuições e SoW (BERG-88)

Segunda rotina do mesmo serviço, **separada da ingestão**: pacote `distribuicoes/`, com cliente do Benner, gravação, auditoria, alertas e agenda próprios. Ela não importa nada de `pipeline/`. As duas só dividem o serviço `web` (e com ele as capabilities e os secrets do Control Room) e a página, que ganhou a aba **Distribuições e SoW** (`/distribuicoes`).

**O que entrega** (os números do drill, que continua sendo preenchido à mão):

| Número | Definição |
|---|---|
| Distribuição do dia | Pastas cadastradas hoje em escritórios da Enter |
| Distribuição MTD | Pastas cadastradas no mês em escritórios da Enter |
| SoW MTD | Distribuição MTD ÷ pastas cadastradas no mês em todos os escritórios |

"Hoje" é o dia em Brasília. A data de cadastro é `PR_PROCESSOS.DATA`, e o escritório é o credenciado atual da pasta (`PR_PROCESSOS.CREDENCIADO`). Se uma pasta mudar de escritório, o histórico dela muda junto.

**Só volumetria.** O que está fora da Enter serve apenas de denominador do SoW. O datasource já devolve tudo agregado: os escritórios da Enter pelo nome e um único total `NAO ENTER` para todos os outros. Nenhum nome ou dado de outro escritório sai do Benner.

**Datasource no Benner** (`DISTRIB_DATASOURCE`, padrão `K_ENTER_DISTRIBUICOES_DRILL`). A API do Benner só roda datasources cadastrados, então esta consulta precisa estar cadastrada com esse nome:

```sql
SELECT TRUNC(pas.DATA) AS DATA_CADASTRO,
       CASE WHEN esc.NOME LIKE 'ENTER - %' THEN esc.NOME ELSE 'NAO ENTER' END AS GRUPO,
       COUNT(*) AS QTD
FROM PR_PROCESSOS pas
JOIN GN_PESSOAS esc ON esc.HANDLE = pas.CREDENCIADO
WHERE pas.DATA >= ADD_MONTHS(TRUNC(SYSDATE,'YYYY'), -12)
GROUP BY TRUNC(pas.DATA), CASE WHEN esc.NOME LIKE 'ENTER - %' THEN esc.NOME ELSE 'NAO ENTER' END
```

- **Regra ENTER:** `NOME LIKE 'ENTER - %'`, e não `'%ENTER%'`, que pegaria qualquer nome contendo "ENTER". Se aparecer um escritório "ENTER - …" fora de `DISTRIB_ESCRITORIOS_ENTER`, ele já conta como Enter e a rodada avisa no Slack.
- **Pastas sem escritório credenciado** ficam fora, como na query original.
- **Período:** ano atual e ano anterior. O `SYSDATE` só define essa janela, então o fuso do Oracle não muda os números.

**Tabelas** (no ai_deployment, consultáveis no Metabase):

| Tabela | Conteúdo |
|---|---|
| `ai_deployment.mercantil_distribuicoes_diarias` | Uma linha por dia de cadastro e grupo: `data_cadastro`, `grupo` (escritório da Enter ou `NAO ENTER`), `flg_enter`, `qtd`, `run_id`, `atualizado_em`. |
| `ai_deployment.mercantil_distribuicoes_runs` | Uma linha por rodada, inclusive Dry-run: status, números do dia (`resumo`), erro e log. Guarda as últimas 200. |

**Como grava:** a cada rodada, a janela que o datasource cobre é apagada e regravada numa única transação. Rodar de novo no mesmo dia sobrescreve, nunca duplica, e os dias anteriores se corrigem sozinhos (cadastro tardio, mudança de escritório). Antes de gravar, a rodada aborta se o total de algum mês fechado cair mais de 10% e mais de 50 pastas em relação à tabela, porque isso indica uma resposta parcial do Benner. Quedas curtas do banco são tentadas de novo até 3 vezes.

**Agenda:** segunda a sexta às **18h30**. Se essa rodada falhar, há repescagem às 19h00 e às 19h30, que só rodam se ainda não houve rodada concluída no dia. Os cadastros de sábado entram na rodada de segunda. A agenda está **ligada** desde 11/12/2026 (`DISTRIB_SCHEDULE_ENABLED=true` no serviço web; o padrão no código é desligada).

**Alertas:** no mesmo canal da ingestão (secret `slack_webhook`), marcando Matheus Mendes e Arthur Ew, só quando o estado muda: primeira falha, lembrete a cada 2 horas enquanto continuar falhando, volta ao normal e escritório da Enter novo no Benner. Dry-run não alerta.

**Variáveis** (todas opcionais):

| Variável | Padrão | Efeito |
|---|---|---|
| `DISTRIB_SCHEDULE_ENABLED` | `false` | Liga a agenda |
| `DISTRIB_HORARIOS` | `18:30,19:00,19:30` | Rodada do dia e repescagens |
| `DISTRIB_DIAS_SEMANA` | `1,2,3,4,5` | Dias da semana (1 = segunda) |
| `DISTRIB_DATASOURCE` | `K_ENTER_DISTRIBUICOES_DRILL` | Nome do datasource no Benner |
| `DISTRIB_ESCRITORIOS_ENTER` | os 4 escritórios atuais | Lista usada só para avisar de escritório novo |
| `DISTRIB_TABLE` | `mercantil_distribuicoes_diarias` | Permite testar numa tabela sombra |

Pelo terminal: `python3 -m distribuicoes --dry-run`.

**Página** (`/distribuicoes`): os 4 cards de estado, os números do dia (distribuição do dia, MTD, SoW MTD e totais, com a quebra por escritório da Enter), os gráficos do mês por dia útil e do ano mês a mês (com o SoW abaixo de cada um) e o histórico das rodadas. O botão **Diagnóstico** faz chamadas de teste ao Benner sem gravar nada.

**Metabase:** aba **Distribuições e SoW** no painel interno 455 (`Mercantil | [Enter - Interno] Painel de acompanhamento`), com os cards 36004 a 36010 na coleção EnterOS. Não vai para os painéis dos escritórios.

**Liberar um datasource novo no Benner** (o que destravou este): criar a consulta em *Configurações > Artefatos > Consultas*; incluir `<IDENTIFICADOR>.DATASOURCE` com **Ver** numa tarefa de um papel do usuário do token (aqui, junto da tarefa `K_ENTER_PROCESSOS_ENTER_1`); *Configurações > Limpar Cache*. Sem isso, a API responde 500 genérico, igual a um nome inexistente.

**Validação (11/12/2026):** os números diários da Enter batem com a `datacadastro` de `mercantil_enteros_dados_erp` em todos os dias desde 01/11 (2 dias com 1 pasta de diferença), e o SoW MTD (39,97%) bate com o do drill (40%).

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
distribuicoes/         rotina de distribuições e SoW (BERG-88), independente de pipeline/
  config.py            variáveis DISTRIB_*
  benner.py            datasource de distribuições (via proxy), token e webhook
  store.py             tabela diária e auditoria (_runs), numa transação
  runner.py            rodada, números do dia e alertas
  schedule.py          18h30 em dias úteis + repescagem
  web.py               página /distribuicoes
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
