"""
SQLs e listas de colunas dos Steps 2 e 2.1.

Copiadas sem alteracao de step2_0_metabase_join.py e step2_1_join_tasks.py
(gerado automaticamente a partir dos originais para evitar erro de transcricao).
Os nomes METABASE_SQL_* foram mantidos por rastreabilidade, mas no Railway
essas SQLs rodam direto na replica do Postgres principal.
"""

# --- de step2_0_metabase_join.py ---
METABASE_SQL_MANAGED = """
SELECT DISTINCT
    dg.unique_identifier_value AS case_number,
    dg.project_id,
    c.slug                     AS customer_slug
FROM black_pearl.document_group dg
JOIN black_pearl.customer c ON c.customer_id = dg.customer_id
WHERE dg.customer_id = 71
  AND dg.deleted_at IS NULL
  AND dg.managed_by_us = TRUE
"""

# --- de step2_0_metabase_join.py ---
METABASE_SQL_CONTESTACAO = """
SELECT DISTINCT
    t.reference_id AS case_number,
	MAX(t.updated_at)::date AS data_contestacao
FROM task_manager.tasks t
JOIN task_manager.task_types tt ON tt.id = t.task_type_id
WHERE t.customer_id = 71
  AND t.reference_type = 'process'
  AND tt.slug = 'review_contestacao'
  AND t.deleted_at IS NULL
  AND t.status IN ('completed', 'completed_externally')
GROUP BY t.reference_id
ORDER BY t.reference_id
"""

# --- de step2_1_join_tasks.py ---
COLUNAS_TAREFAS = [
    "Data de Criacao na Enter",
    "Houve Solicitacao de Alteracao?",
    "Data Solicitacao de Alteracao",
]

# --- de step2_1_join_tasks.py ---
COLUNAS_LIFECYCLE = [
    "enter_task_id_habilitar_no_processo",
    "enter_flg_start_tarefa_habilitar_no_processo",
    "enter_start_date_tarefa_habilitar_no_processo",
    "enter_flg_end_tarefa_habilitar_no_processo",
    "enter_end_date_tarefa_habilitar_no_processo",
    "enter_prazo_operacional_tarefa_habilitar_no_processo",
    "enter_prazo_fatal_tarefa_habilitar_no_processo",
    "enter_task_id_set_prazo_segredo_de_justica",
    "enter_flg_start_tarefa_set_prazo_segredo_de_justica",
    "enter_start_date_tarefa_set_prazo_segredo_de_justica",
    "enter_flg_end_tarefa_set_prazo_segredo_de_justica",
    "enter_end_date_tarefa_set_prazo_segredo_de_justica",
    "enter_prazo_operacional_tarefa_set_prazo_segredo_de_justica",
    "enter_prazo_fatal_tarefa_set_prazo_segredo_de_justica",
    "enter_task_id_upload_autos",
    "enter_flg_start_tarefa_upload_autos",
    "enter_start_date_tarefa_upload_autos",
    "enter_flg_end_tarefa_upload_autos",
    "enter_end_date_tarefa_upload_autos",
    "enter_prazo_operacional_tarefa_upload_autos",
    "enter_prazo_fatal_tarefa_upload_autos",
    "enter_task_id_fazer_contestacao",
    "link_tarefa_contestacao",
    "enter_flg_start_tarefa_fazer_contestacao",
    "enter_start_date_tarefa_fazer_contestacao",
    "enter_flg_end_tarefa_fazer_contestacao",
    "enter_end_date_tarefa_fazer_contestacao",
    "enter_prazo_operacional_tarefa_fazer_contestacao",
    "enter_prazo_fatal_tarefa_fazer_contestacao",
    "enter_task_id_protocolar_contestacao",
    "link_tarefa_protocolo",
    "enter_flg_start_tarefa_protocolar_contestacao",
    "enter_start_date_tarefa_protocolar_contestacao",
    "enter_flg_end_tarefa_protocolar_contestacao",
    "enter_end_date_tarefa_protocolar_contestacao",
    "enter_prazo_operacional_tarefa_protocolar_contestacao",
    "enter_prazo_fatal_tarefa_protocolar_contestacao",
]

# --- de step2_1_join_tasks.py ---
COLUNAS_FLAG = [
    "enter_flg_start_tarefa_habilitar_no_processo",
    "enter_flg_end_tarefa_habilitar_no_processo",
    "enter_flg_start_tarefa_set_prazo_segredo_de_justica",
    "enter_flg_end_tarefa_set_prazo_segredo_de_justica",
    "enter_flg_start_tarefa_upload_autos",
    "enter_flg_end_tarefa_upload_autos",
    "enter_flg_start_tarefa_fazer_contestacao",
    "enter_flg_end_tarefa_fazer_contestacao",
    "enter_flg_start_tarefa_protocolar_contestacao",
    "enter_flg_end_tarefa_protocolar_contestacao",
]

# --- de step2_1_join_tasks.py ---
RENAME_TAREFAS = {
    "Data de Criacao na Enter":        "data_de_criacao_na_enter",
    "Houve Solicitacao de Alteracao?": "houve_solicitacao_de_alteracao",
    "Data Solicitacao de Alteracao":   "data_tarefa_contestacao_solicitacao_de_alteracao",
}

# --- de step2_1_join_tasks.py ---
METABASE_SQL_TAREFAS = """
WITH params AS (
    SELECT
        (NOW() AT TIME ZONE 'America/Sao_Paulo')::DATE AS hoje,
        (NOW() AT TIME ZONE 'America/Sao_Paulo')::DATE
            + CASE EXTRACT(DOW FROM (NOW() AT TIME ZONE 'America/Sao_Paulo')::DATE)
                WHEN 5 THEN 3
                WHEN 6 THEN 2
                ELSE 1
              END AS proximo_dia_util
),
enter_os_projects AS (
    SELECT DISTINCT ta.resource_id::uuid AS project_id
    FROM black_pearl.tag_assignments ta
    JOIN black_pearl.tags t ON t.id = ta.tag_id
    WHERE ta.resource_type = 'project'
      AND ta.tag_key = 'subscription-type'
      AND t.value = 'enter-os'
),
review_pendente AS (
    SELECT DISTINCT ON (t.reference_id, t.customer_domain_id)
        t.id                AS task_id,
        t.reference_id      AS case_number,
        t.customer_id,
        t.customer_domain_id,
        t.scheduled_at,
        t.deadline
    FROM task_manager.tasks t
    JOIN task_manager.task_types tt ON tt.id = t.task_type_id
    JOIN black_pearl.customer c
        ON c.customer_id = t.customer_id
       AND c.customer_id = 71
    CROSS JOIN params p
    WHERE t.reference_type = 'process'
      AND tt.slug = 'review_contestacao'
      AND t.deleted_at IS NULL
      AND t.status NOT IN ('completed', 'completed_externally')
      AND t.scheduled_at < (p.hoje + INTERVAL '30 days')::TIMESTAMP AT TIME ZONE 'America/Sao_Paulo'
    ORDER BY t.reference_id, t.customer_domain_id, t.deadline ASC NULLS LAST
),
protocol_pendente AS (
    SELECT DISTINCT ON (t.reference_id, t.customer_domain_id)
        t.id                AS task_id,
        t.reference_id      AS case_number,
        t.customer_id,
        t.customer_domain_id,
        t.scheduled_at,
        t.deadline
    FROM task_manager.tasks t
    JOIN task_manager.task_types tt ON tt.id = t.task_type_id
    JOIN black_pearl.customer c
        ON c.customer_id = t.customer_id
       AND c.customer_id = 71
    CROSS JOIN params p
    WHERE t.reference_type = 'process'
      AND tt.slug = 'submit_protocol'
      AND t.deleted_at IS NULL
      AND t.status NOT IN ('completed', 'completed_externally')
      AND t.scheduled_at < (p.hoje + INTERVAL '30 days')::TIMESTAMP AT TIME ZONE 'America/Sao_Paulo'
    ORDER BY t.reference_id, t.customer_domain_id, t.deadline ASC NULLS LAST
),
casos_pendentes AS (
    SELECT
        COALESCE(rp.case_number, pp.case_number)                AS case_number,
        COALESCE(rp.customer_id, pp.customer_id)                AS customer_id,
        COALESCE(rp.customer_domain_id, pp.customer_domain_id)  AS customer_domain_id,
        rp.case_number IS NOT NULL                              AS has_review_pendente,
        pp.case_number IS NOT NULL                              AS has_protocol_pendente,
        CASE
            WHEN rp.case_number IS NOT NULL THEN rp.scheduled_at
            ELSE pp.scheduled_at
        END                                                     AS scheduled_at,
        CASE
            WHEN rp.case_number IS NOT NULL THEN rp.deadline
            ELSE pp.deadline
        END                                                     AS deadline
    FROM review_pendente rp
    FULL OUTER JOIN protocol_pendente pp
        ON pp.case_number = rp.case_number
       AND pp.customer_domain_id = rp.customer_domain_id
),
caso_projeto AS (
    SELECT
        cp.case_number,
        cp.customer_domain_id,
        dg.project_id,
        dg.created_at AS case_created_at
    FROM (
        SELECT DISTINCT case_number, customer_domain_id
        FROM casos_pendentes
    ) cp
    JOIN LATERAL (
        SELECT dg.project_id, dg.created_at
        FROM black_pearl.document_group dg
        JOIN enter_os_projects eop ON eop.project_id = dg.project_id
        WHERE dg.unique_identifier_value = cp.case_number
          AND dg.customer_domain_id = cp.customer_domain_id
        ORDER BY
            CASE WHEN dg.deleted_at IS NULL THEN 0 ELSE 1 END,
            dg.created_at DESC
        LIMIT 1
    ) dg ON TRUE
),
-- Pedidos de alteracao de prazo fatal em aberto. O pai (task de contestacao)
-- e referenciado de 3 formas diferentes dependendo de como o pedido foi
-- criado: (1) reference_id direto com reference_type='task'; (2) reference_
-- type='process'/'case' com o pai em context_metadata->>'source_task_id';
-- ou (3) mesma coisa mas com a chave context_metadata->>'task_id' (fluxo de
-- alteracao em lote / bulk_change). Sem cobrir as 3, pedidos em aberto somem
-- da query (catalogado: 75 usam source_task_id, 93 usam task_id -- so com as
-- duas chaves juntas nenhum pedido em aberto fica orfao).
pedidos_alteracao_prazo AS (
    SELECT
        t.*,
        CASE
            WHEN t.reference_type = 'task' THEN t.reference_id
            ELSE COALESCE(
                t.context_metadata->>'source_task_id',
                t.context_metadata->>'task_id'
            )
        END AS parent_task_id
    FROM task_manager.tasks t
    JOIN task_manager.task_types tt ON tt.id = t.task_type_id
    WHERE tt.slug = 'solicitacao_de_alteracao_de_prazo_fatal'
      AND t.customer_id = 71
      AND t.deleted_at IS NULL
      AND t.status NOT IN ('completed', 'completed_externally')
),
solicitacao_alteracao AS (
    -- GROUP BY so por (case_number, customer_domain_id): um caso pode ter
    -- varios pedidos e ate varias tarefas-pai review_contestacao distintas
    -- (contestacao recriada); sem agrupar assim duplicaria linhas no join
    -- final e quebraria a unicidade por numerodistribuicao la no lake.
    SELECT
        parent.reference_id      AS case_number,
        parent.customer_domain_id,
        MIN(t.created_at)        AS primeira_solicitacao_at
    FROM pedidos_alteracao_prazo t
    JOIN task_manager.tasks parent
        ON parent.id::text = t.parent_task_id
       AND parent.reference_type = 'process'
    JOIN task_manager.task_types ttp
        ON ttp.id = parent.task_type_id
       AND ttp.slug = 'review_contestacao'
    GROUP BY parent.reference_id, parent.customer_domain_id
)
SELECT
    cp_all.case_number                                                 AS "Numero do Caso",
    TO_CHAR(
        (cpj.case_created_at AT TIME ZONE 'America/Sao_Paulo')::DATE,
        'DD/MM/YYYY'
    )                                                                  AS "Data de Criacao na Enter",
    CASE
        WHEN sa.case_number IS NOT NULL THEN 'Sim'
        ELSE 'Nao'
    END                                                                AS "Houve Solicitacao de Alteracao?",
    COALESCE(
        TO_CHAR((sa.primeira_solicitacao_at AT TIME ZONE 'America/Sao_Paulo'),
                'DD/MM/YYYY HH24:MI'),
        'Sem solicitacao em aberto'
    )                                                                  AS "Data Solicitacao de Alteracao"
FROM casos_pendentes cp_all
CROSS JOIN params p
JOIN caso_projeto cpj
    ON cpj.case_number = cp_all.case_number
   AND cpj.customer_domain_id = cp_all.customer_domain_id
JOIN black_pearl.customer c
    ON c.customer_id = cp_all.customer_id
LEFT JOIN solicitacao_alteracao sa
    ON sa.case_number = cp_all.case_number
   AND sa.customer_domain_id = cp_all.customer_domain_id
ORDER BY
    ((cp_all.scheduled_at AT TIME ZONE 'America/Sao_Paulo')::DATE - p.hoje) ASC
"""

# --- de step2_1_join_tasks.py ---
METABASE_SQL_LIFECYCLE = """
WITH habilitar_task AS (
    SELECT DISTINCT ON (t.reference_id, t.customer_domain_id)
        t.reference_id      AS case_number,
        t.customer_domain_id,
        t.id                AS task_id,
        t.created_at,
        t.completed_at,
        t.scheduled_at,
        t.deadline
    FROM task_manager.tasks t
    JOIN task_manager.task_types tt ON tt.id = t.task_type_id
    JOIN black_pearl.customer c
        ON c.customer_id = t.customer_id
       AND c.customer_id = 71
    WHERE t.reference_type = 'process'
      AND tt.slug = 'habilitar_no_processo'
      AND t.deleted_at IS NULL
    ORDER BY t.reference_id, t.customer_domain_id, t.created_at DESC
),
set_prazo_task AS (
    SELECT DISTINCT ON (t.reference_id, t.customer_domain_id)
        t.reference_id      AS case_number,
        t.customer_domain_id,
        t.id                AS task_id,
        t.created_at,
        t.completed_at,
        t.scheduled_at,
        t.deadline
    FROM task_manager.tasks t
    JOIN task_manager.task_types tt ON tt.id = t.task_type_id
    JOIN black_pearl.customer c
        ON c.customer_id = t.customer_id
       AND c.customer_id = 71
    WHERE t.reference_type = 'process'
      AND tt.slug = 'set_deadline_contestacao_segredo_de_justica'
      AND t.deleted_at IS NULL
    ORDER BY t.reference_id, t.customer_domain_id, t.created_at DESC
),
upload_autos_task AS (
    SELECT DISTINCT ON (t.reference_id, t.customer_domain_id)
        t.reference_id      AS case_number,
        t.customer_domain_id,
        t.id                AS task_id,
        t.created_at,
        t.completed_at,
        t.scheduled_at,
        t.deadline
    FROM task_manager.tasks t
    JOIN task_manager.task_types tt ON tt.id = t.task_type_id
    JOIN black_pearl.customer c
        ON c.customer_id = t.customer_id
       AND c.customer_id = 71
    WHERE t.reference_type = 'process'
      AND tt.slug = 'upload_autos'
      AND t.deleted_at IS NULL
    ORDER BY t.reference_id, t.customer_domain_id, t.created_at DESC
),
fazer_contestacao_task AS (
    SELECT DISTINCT ON (t.reference_id, t.customer_domain_id)
        t.reference_id      AS case_number,
        t.customer_domain_id,
        t.id                AS task_id,
        t.created_at,
        t.completed_at,
        t.scheduled_at,
        t.deadline
    FROM task_manager.tasks t
    JOIN task_manager.task_types tt ON tt.id = t.task_type_id
    JOIN black_pearl.customer c
        ON c.customer_id = t.customer_id
       AND c.customer_id = 71
    WHERE t.reference_type = 'process'
      AND tt.slug = 'review_contestacao'
      AND t.deleted_at IS NULL
    ORDER BY t.reference_id, t.customer_domain_id, t.created_at DESC
),
protocolar_contestacao_task AS (
    SELECT DISTINCT ON (t.reference_id, t.customer_domain_id)
        t.reference_id      AS case_number,
        t.customer_domain_id,
        t.id                AS task_id,
        t.created_at,
        t.completed_at,
        t.scheduled_at,
        t.deadline
    FROM task_manager.tasks t
    JOIN task_manager.task_types tt ON tt.id = t.task_type_id
    JOIN black_pearl.customer c
        ON c.customer_id = t.customer_id
       AND c.customer_id = 71
    WHERE t.reference_type = 'process'
      AND tt.slug = 'submit_protocol'
      AND t.deleted_at IS NULL
    ORDER BY t.reference_id, t.customer_domain_id, t.created_at DESC
),
-- Universo: qualquer caso+dominio que tenha ao menos uma das 5 tarefas
base AS (
    SELECT case_number, customer_domain_id FROM habilitar_task
    UNION
    SELECT case_number, customer_domain_id FROM set_prazo_task
    UNION
    SELECT case_number, customer_domain_id FROM upload_autos_task
    UNION
    SELECT case_number, customer_domain_id FROM fazer_contestacao_task
    UNION
    SELECT case_number, customer_domain_id FROM protocolar_contestacao_task
)
SELECT
    b.case_number                                                      AS "Numero do Caso",

    -- Bloco: habilitar_no_processo
    hab.task_id                                                        AS "enter_task_id_habilitar_no_processo",
    CASE WHEN hab.created_at IS NOT NULL THEN 1 ELSE 0 END             AS "enter_flg_start_tarefa_habilitar_no_processo",
    TO_CHAR((hab.created_at   AT TIME ZONE 'America/Sao_Paulo'), 'DD/MM/YYYY HH24:MI')  AS "enter_start_date_tarefa_habilitar_no_processo",
    CASE WHEN hab.completed_at IS NOT NULL THEN 1 ELSE 0 END           AS "enter_flg_end_tarefa_habilitar_no_processo",
    TO_CHAR((hab.completed_at AT TIME ZONE 'America/Sao_Paulo'), 'DD/MM/YYYY HH24:MI')  AS "enter_end_date_tarefa_habilitar_no_processo",
    TO_CHAR((hab.scheduled_at AT TIME ZONE 'America/Sao_Paulo')::DATE, 'DD/MM/YYYY')    AS "enter_prazo_operacional_tarefa_habilitar_no_processo",
    TO_CHAR((hab.deadline     AT TIME ZONE 'America/Sao_Paulo')::DATE, 'DD/MM/YYYY')    AS "enter_prazo_fatal_tarefa_habilitar_no_processo",

    -- Bloco: set_deadline_contestacao_segredo_de_justica
    sdj.task_id                                                        AS "enter_task_id_set_prazo_segredo_de_justica",
    CASE WHEN sdj.created_at IS NOT NULL THEN 1 ELSE 0 END             AS "enter_flg_start_tarefa_set_prazo_segredo_de_justica",
    TO_CHAR((sdj.created_at   AT TIME ZONE 'America/Sao_Paulo'), 'DD/MM/YYYY HH24:MI')  AS "enter_start_date_tarefa_set_prazo_segredo_de_justica",
    CASE WHEN sdj.completed_at IS NOT NULL THEN 1 ELSE 0 END           AS "enter_flg_end_tarefa_set_prazo_segredo_de_justica",
    TO_CHAR((sdj.completed_at AT TIME ZONE 'America/Sao_Paulo'), 'DD/MM/YYYY HH24:MI')  AS "enter_end_date_tarefa_set_prazo_segredo_de_justica",
    TO_CHAR((sdj.scheduled_at AT TIME ZONE 'America/Sao_Paulo')::DATE, 'DD/MM/YYYY')    AS "enter_prazo_operacional_tarefa_set_prazo_segredo_de_justica",
    TO_CHAR((sdj.deadline     AT TIME ZONE 'America/Sao_Paulo')::DATE, 'DD/MM/YYYY')    AS "enter_prazo_fatal_tarefa_set_prazo_segredo_de_justica",

    -- Bloco: upload_autos
    ua.task_id                                                         AS "enter_task_id_upload_autos",
    CASE WHEN ua.created_at IS NOT NULL THEN 1 ELSE 0 END              AS "enter_flg_start_tarefa_upload_autos",
    TO_CHAR((ua.created_at   AT TIME ZONE 'America/Sao_Paulo'), 'DD/MM/YYYY HH24:MI')   AS "enter_start_date_tarefa_upload_autos",
    CASE WHEN ua.completed_at IS NOT NULL THEN 1 ELSE 0 END            AS "enter_flg_end_tarefa_upload_autos",
    TO_CHAR((ua.completed_at AT TIME ZONE 'America/Sao_Paulo'), 'DD/MM/YYYY HH24:MI')   AS "enter_end_date_tarefa_upload_autos",
    TO_CHAR((ua.scheduled_at AT TIME ZONE 'America/Sao_Paulo')::DATE, 'DD/MM/YYYY')     AS "enter_prazo_operacional_tarefa_upload_autos",
    TO_CHAR((ua.deadline     AT TIME ZONE 'America/Sao_Paulo')::DATE, 'DD/MM/YYYY')     AS "enter_prazo_fatal_tarefa_upload_autos",

    -- Bloco: fazer contestacao (review_contestacao)
    fc.task_id                                                         AS "enter_task_id_fazer_contestacao",
    CASE
        WHEN fc.task_id IS NOT NULL
        THEN 'https://www.app.getenter.ai/cases/'
             || b.case_number || '/tasks/' || fc.task_id
    END                                                                AS "link_tarefa_contestacao",
    CASE WHEN fc.created_at IS NOT NULL THEN 1 ELSE 0 END              AS "enter_flg_start_tarefa_fazer_contestacao",
    TO_CHAR((fc.created_at   AT TIME ZONE 'America/Sao_Paulo'), 'DD/MM/YYYY HH24:MI')   AS "enter_start_date_tarefa_fazer_contestacao",
    CASE WHEN fc.completed_at IS NOT NULL THEN 1 ELSE 0 END            AS "enter_flg_end_tarefa_fazer_contestacao",
    TO_CHAR((fc.completed_at AT TIME ZONE 'America/Sao_Paulo'), 'DD/MM/YYYY HH24:MI')   AS "enter_end_date_tarefa_fazer_contestacao",
    TO_CHAR((fc.scheduled_at AT TIME ZONE 'America/Sao_Paulo')::DATE, 'DD/MM/YYYY')     AS "enter_prazo_operacional_tarefa_fazer_contestacao",
    TO_CHAR((fc.deadline     AT TIME ZONE 'America/Sao_Paulo')::DATE, 'DD/MM/YYYY')     AS "enter_prazo_fatal_tarefa_fazer_contestacao",

    -- Bloco: protocolar contestacao (submit_protocol)
    pc.task_id                                                         AS "enter_task_id_protocolar_contestacao",
    CASE
        WHEN pc.task_id IS NOT NULL
        THEN 'https://www.app.getenter.ai/cases/'
             || b.case_number || '/tasks/' || pc.task_id
    END                                                                AS "link_tarefa_protocolo",
    CASE WHEN pc.created_at IS NOT NULL THEN 1 ELSE 0 END              AS "enter_flg_start_tarefa_protocolar_contestacao",
    TO_CHAR((pc.created_at   AT TIME ZONE 'America/Sao_Paulo'), 'DD/MM/YYYY HH24:MI')   AS "enter_start_date_tarefa_protocolar_contestacao",
    CASE WHEN pc.completed_at IS NOT NULL THEN 1 ELSE 0 END            AS "enter_flg_end_tarefa_protocolar_contestacao",
    TO_CHAR((pc.completed_at AT TIME ZONE 'America/Sao_Paulo'), 'DD/MM/YYYY HH24:MI')   AS "enter_end_date_tarefa_protocolar_contestacao",
    TO_CHAR((pc.scheduled_at AT TIME ZONE 'America/Sao_Paulo')::DATE, 'DD/MM/YYYY')     AS "enter_prazo_operacional_tarefa_protocolar_contestacao",
    TO_CHAR((pc.deadline     AT TIME ZONE 'America/Sao_Paulo')::DATE, 'DD/MM/YYYY')     AS "enter_prazo_fatal_tarefa_protocolar_contestacao"
FROM base b
LEFT JOIN habilitar_task hab
    ON hab.case_number = b.case_number AND hab.customer_domain_id = b.customer_domain_id
LEFT JOIN set_prazo_task sdj
    ON sdj.case_number = b.case_number AND sdj.customer_domain_id = b.customer_domain_id
LEFT JOIN upload_autos_task ua
    ON ua.case_number = b.case_number AND ua.customer_domain_id = b.customer_domain_id
LEFT JOIN fazer_contestacao_task fc
    ON fc.case_number = b.case_number AND fc.customer_domain_id = b.customer_domain_id
LEFT JOIN protocolar_contestacao_task pc
    ON pc.case_number = b.case_number AND pc.customer_domain_id = b.customer_domain_id
"""
