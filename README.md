# Mercantil · ingestão Benner → ai_deployment

Rotina que mantém a tabela `ai_deployment.mercantil_enteros_dados_erp` atualizada com a carteira do Banco Mercantil no Benner, cruzada com o que existe na plataforma da Enter (casos, contestações e tarefas). É a versão para o Railway da rotina que rodava no Mac via launchd + hoop (Linear: BERG-52).

## O que a rotina faz

| Step | O que faz | Fonte |
|---|---|---|
| 1. Consulta Benner | Puxa o datasource `K_ENTER_PROCESSOS_ENTER_1` (páginas de 1000), renomeia/limpa colunas, mapeia `PARTICIPANTE` → `project_id` do escritório na Enter. Só segue com 0 duplicados por `identificador` (até 5 tentativas). | API Benner |
| 2. Join Enter + flags | `flg_not_managed_by_us` (caso não existe como managed_by_us), `project_id_lake` + `flg_escritorios_divergentes`, `flg_contestado_lake` + `data_contestacao`, `case_url`. | `black_pearl`, `task_manager` |
| 2.1 Join Tarefas | Tarefas pendentes de contestação/protocolo (data de criação, pedido de alteração de prazo fatal) e ciclo de vida das 5 tarefas (habilitar, segredo de justiça, upload autos, fazer contestação, protocolar): ids, flags, datas, prazos operacional e fatal. | `task_manager`, `black_pearl` |
| 3. Escrita no lake | Delta por `numerodistribuicao`: lê a tabela, calcula novas/alteradas/sumidas, valida que lake final = saída = Benner, e aplica DELETE + INSERT. Mais de 50% de mudança → carga cheia. | `ai_deployment` |

Roda a cada 30 min de segunda 07h a sexta 22h (horário de Brasília), mesma janela do `launch_gate.sh`.

## O que mudou em relação à versão do Mac

| Antes (Mac) | Agora (Railway) |
|---|---|
| launchd + `launch_gate.sh` abrindo o Terminal | Agendador dentro do próprio serviço (`pipeline/schedule.py`) |
| Steps 2/2.1 leem via API do Metabase (`METABASE_API_KEY`) | Leem direto da réplica do Postgres principal (`ENTER_POSTGRES_MAIN_URL`). O Metabase fica só como fallback para rodar local. |
| Step 3 escreve via túnel hoop (`hoop login` interativo), em batches de 250 com reconexão | Conexão direta via `ENTER_POSTGRES_AID_URL`, **numa única transação**: ou a rodada inteira entra, ou nada entra |
| `.pipeline.lock` em arquivo | Lock em memória + advisory lock no Postgres |
| CSVs de cada step salvos em pastas | Tudo em memória. Snapshot e delta log só se houver Volume (`DATA_DIR`) |
| Alerta por Gmail (senha de app pessoal) | Slack webhook (recomendado) e/ou Gmail, ambos opcionais |
| — | Página de status com histórico, log de cada rodada e botões "Rodar agora" / "Dry-run" |

A lógica de negócio (transformações, SQLs, joins, diff) é a mesma. As SQLs em `pipeline/queries.py` foram copiadas automaticamente dos scripts originais.

**Validação feita em 07/12/2026**, rodando antigo e novo lado a lado com dados reais: Steps 1, 2 e 2.1 com 0 células diferentes (27.968 casos × 74 colunas, mesma ordem de colunas); cálculo do delta reproduz exatamente a rodada real das 10:33 (168 novas, 1.069 alteradas, 4 deletadas, mesmas chaves). Ainda não testado (depende do Railway): leitura direta no Postgres e escrita via conector. Use o botão **Dry-run** para isso (ver Rollout).

## Estrutura

```
server.py              entrada no Railway: agendador + página de status
run_once.py            roda uma rodada pelo terminal (--dry-run, --skip-lake --out)
railway.json           start command e healthcheck
pipeline/
  step1_benner.py      ← step1_benner_casos.py
  step2_joins.py       ← step2_0_metabase_join.py + step2_1_join_tasks.py
  queries.py           SQLs e listas de colunas (cópia dos originais)
  sources.py           leitura Enter: Postgres (Railway) ou Metabase (local)
  step3_lake.py        ← step3_subida_no_lake.py
  runner.py            ← main_pipeline.py
  schedule.py          ← launch_gate.sh
```

## Publicar (seguindo o "Manual para deploy apps na Enter")

1. **GitHub**: pedir acesso à org `enter-apps` no `/asks` (com seu usuário do GitHub), criar o repositório `mercantil-benner-ingestao` e subir esta pasta. O `.env` está no `.gitignore` e não pode subir.
2. **Railway**: no workspace Enter Apps, criar Empty Project e renomear para `mercantil-benner-ingestao`.
3. **Control Room** (pedir ao Rafael Bourguignon):
   - Acesso: **Interno** (Google da Enter). A página só mostra status e logs.
   - Conexões: **talisman-prod (todos os schemas), somente leitura** e **talisman-prod (schema ai_deployment), leitura e escrita**.
   - Confirmar que o usuário do app no ai_deployment tem `SELECT`, `INSERT` e `DELETE` em `ai_deployment.mercantil_enteros_dados_erp`. Criar colunas novas exige ser dono da tabela; sem isso a rodada segue e avisa no log quais colunas ficaram de fora (mesmo comportamento de hoje).
4. **Serviço web**: Settings → Source → Disconnect → Connect Repo → este repo, branch `main`. O `railway.json` já define o start (`python server.py`) e o healthcheck (`/health`).
5. **Variáveis** no serviço web: `BENNER_TOKEN` (ver pendência abaixo), `SCHEDULE_ENABLED=false` no primeiro deploy, e `SLACK_WEBHOOK_URL` se quiser alerta. As `ENTER_POSTGRES_*_URL` o Control Room cria sozinho.

## Rollout sem risco

1. Primeiro deploy com `SCHEDULE_ENABLED=false`. Abrir a URL do app e clicar em **Dry-run**: roda tudo, calcula o delta contra a tabela oficial e faz rollback. Conferir no log que "Fonte dados Enter" é o Postgres e que a ordem de grandeza do diff bate com a última rodada do Mac.
2. Desligar o launchd no Mac (`launchctl unload ~/Library/LaunchAgents/<plist do pipeline>`). **Não deixe os dois escrevendo ao mesmo tempo**: o lock do Railway não enxerga o Mac.
3. Clicar em **Rodar agora** uma vez e conferir a tabela.
4. Trocar para `SCHEDULE_ENABLED=true`.

## Pendências

- **Onde guardar o `BENNER_TOKEN`.** O manual diz para não cadastrar credenciais de cliente (ex.: login/acesso do ERP) como variáveis de ambiente dos projetos, e o token do Benner é exatamente isso. Precisa de um caminho definido com o Rafael antes do deploy (cofre de segredos / outro mecanismo do Control Room). O código só espera a variável `BENNER_TOKEN`; se a solução for outra, a troca fica em `pipeline/config.py`.
- **Alertas**: o Gmail usa uma senha de app pessoal. Sugestão: trocar por um webhook do Slack (`SLACK_WEBHOOK_URL`).
- **Auditoria**: snapshot e delta log de cada rodada só são salvos se houver um Volume no Railway montado em `DATA_DIR`. O histórico da página de status zera a cada deploy; os logs completos ficam nos logs do Railway.

## Rodar local

```bash
python3 -m pip install -r requirements.txt
cp .env.example .env    # preencher BENNER_TOKEN e METABASE_API_KEY
python3 run_once.py --skip-lake --out saida/   # steps 1-2.1, sem tocar no lake
```
