"""
Step 2 e Step 2.1 - cruzamento do Benner com os dados da Enter
---------------------------------------------------------------
Step 2  (antigo step2_0_metabase_join.py):
  - flg_not_managed_by_us: caso do Benner que nao existe como managed_by_us na Enter
  - project_id_lake + flg_escritorios_divergentes: escritorio da Enter != escritorio do Benner
  - flg_contestado_lake + data_contestacao: review_contestacao concluida na Enter
  - case_url: link do caso na plataforma

Step 2.1 (antigo step2_1_join_tasks.py):
  - tarefas pendentes de contestacao/protocolo (data de criacao, pedido de alteracao de prazo)
  - ciclo de vida das 5 tarefas (habilitar, segredo de justica, upload autos,
    fazer contestacao, protocolar contestacao): ids, flags, datas e prazos

Logica identica a dos scripts originais; as SQLs estao em queries.py.
"""

import pandas as pd

from . import queries
from .log import log
from .sources import query_df


def normalize_cnj(val) -> str:
    """Remove pontos, tracos e espacos do numero CNJ para comparacao."""
    if pd.isna(val):
        return ""
    return str(val).replace(".", "").replace("-", "").replace(" ", "").strip()


def count_cases(df: pd.DataFrame, label: str, case_col: str):
    if case_col not in df.columns:
        log(f"  [{label}] coluna '{case_col}' nao encontrada.")
        return (len(df), None)
    total = len(df)
    distintos = df[case_col].nunique(dropna=False)
    log(f"  [{label}] casos totais: {total} | distintos ({case_col}): {distintos} | duplicados: {total - distintos}")
    return (total, distintos)


# -- Step 2 ---------------------------------------------------------------------

def step2(df_benner: pd.DataFrame) -> pd.DataFrame:
    df_managed = query_df(queries.METABASE_SQL_MANAGED, "managed_by_us")
    df_contestacao = query_df(queries.METABASE_SQL_CONTESTACAO, "review_contestacao")
    return step2_join(df_benner, df_managed, df_contestacao)


def step2_join(df_benner: pd.DataFrame, df_managed: pd.DataFrame, df_contestacao: pd.DataFrame) -> pd.DataFrame:
    col_benner = next((c for c in df_benner.columns if c.upper() == "NUMERODISTRIBUICAO"), None)
    if col_benner is None:
        raise KeyError(f"Coluna NUMERODISTRIBUICAO nao encontrada no Benner. Colunas: {list(df_benner.columns)}")

    df_benner = df_benner.copy()
    df_managed = df_managed.copy()
    df_contestacao = df_contestacao.copy()

    df_benner["_cnj_key"] = df_benner[col_benner].apply(normalize_cnj)
    df_managed["_cnj_key"] = df_managed["case_number"].apply(normalize_cnj)
    df_contestacao["_cnj_key"] = df_contestacao["case_number"].apply(normalize_cnj)

    # Join 1: flg_not_managed_by_us + project_id_lake + flg_escritorios_divergentes
    cnj_no_lake = ~df_benner["_cnj_key"].isin(df_managed["_cnj_key"])
    df_joined = df_benner.drop(columns=["_cnj_key"]).copy().reset_index(drop=True)
    df_joined["flg_not_managed_by_us"] = cnj_no_lake.astype(int).values

    col_project_benner = next((c for c in df_joined.columns if c.lower() == "project_id"), None)
    if col_project_benner is None:
        raise KeyError(f"Coluna project_id nao encontrada no Benner (step1). Colunas: {list(df_joined.columns)}")

    df_managed_dedup = (
        df_managed[["_cnj_key", "project_id"]]
        .drop_duplicates("_cnj_key")
        .rename(columns={"project_id": "project_id_lake"})
    )
    df_joined["_cnj_key"] = df_benner[col_benner].apply(normalize_cnj).values
    df_joined = df_joined.merge(df_managed_dedup, on="_cnj_key", how="left")
    df_joined = df_joined.drop(columns=["_cnj_key"])

    divergente = (
        df_joined["project_id_lake"].notna()
        & (df_joined["project_id_lake"].astype(str) != df_joined[col_project_benner].astype(str))
    )
    df_joined["flg_escritorios_divergentes"] = divergente.astype(int)

    log(f"  Join managed: total={len(df_benner)} | no lake(0)={(~cnj_no_lake).sum()} "
        f"| fora(1)={cnj_no_lake.sum()} | divergentes={divergente.sum()}")

    # Join 2: flg_contestado_lake + data_contestacao
    df_joined["_cnj_key"] = df_benner[col_benner].apply(normalize_cnj).values
    cnj_contestado = df_joined["_cnj_key"].isin(df_contestacao["_cnj_key"])
    df_joined["flg_contestado_lake"] = cnj_contestado.astype(int)
    df_joined = df_joined.merge(
        df_contestacao[["_cnj_key", "data_contestacao"]].drop_duplicates("_cnj_key"),
        on="_cnj_key",
        how="left",
    )
    df_joined = df_joined.drop(columns=["_cnj_key"])
    log(f"  Join contestacao: com(1)={cnj_contestado.sum()} | sem(0)={(~cnj_contestado).sum()}")

    # case_url para todas as linhas
    if "customer_slug" not in df_managed.columns or df_managed["customer_slug"].dropna().empty:
        raise RuntimeError("customer_slug nao retornado pela query MANAGED.")
    customer_slug = df_managed["customer_slug"].dropna().iloc[0]
    df_joined["case_url"] = (
        "https://www.app.getenter.ai/cases/"
        + df_joined[col_benner].astype(str)
        + "?customer="
        + str(customer_slug)
    )
    return df_joined


# -- Step 2.1 -------------------------------------------------------------------

def step21(df_step2: pd.DataFrame) -> pd.DataFrame:
    df_tarefas = query_df(queries.METABASE_SQL_TAREFAS, "tarefas_pendentes")
    df_lifecycle = query_df(queries.METABASE_SQL_LIFECYCLE, "ciclo_de_vida")
    return step21_join(df_step2, df_tarefas, df_lifecycle)


def step21_join(df_step2: pd.DataFrame, df_tarefas: pd.DataFrame, df_lifecycle: pd.DataFrame) -> pd.DataFrame:
    df_step2 = df_step2.copy()
    df_tarefas = df_tarefas.copy()
    df_lifecycle = df_lifecycle.copy()

    in_total, in_distintos = count_cases(df_step2, "ENTRADA", "numerodistribuicao")
    count_cases(df_tarefas, "TAREFAS", "Numero do Caso")
    count_cases(df_lifecycle, "LIFECYCLE", "Numero do Caso")

    col_step2 = next((c for c in df_step2.columns if c.lower() == "numerodistribuicao"), None)
    if col_step2 is None:
        raise KeyError(f"Coluna numerodistribuicao nao encontrada no Step 2. Colunas: {list(df_step2.columns)}")

    df_step2["_cnj_key"] = df_step2[col_step2].apply(normalize_cnj)
    df_tarefas["_cnj_key"] = df_tarefas["Numero do Caso"].apply(normalize_cnj)
    df_lifecycle["_cnj_key"] = df_lifecycle["Numero do Caso"].apply(normalize_cnj)

    df_tarefas_dedup = df_tarefas.drop_duplicates("_cnj_key")
    df_lifecycle_dedup = df_lifecycle.drop_duplicates("_cnj_key")

    for df, colunas, origem in (
        (df_tarefas_dedup, queries.COLUNAS_TAREFAS, "tarefas_pendentes"),
        (df_lifecycle_dedup, queries.COLUNAS_LIFECYCLE, "ciclo_de_vida"),
    ):
        faltantes = [c for c in colunas if c not in df.columns]
        if faltantes:
            raise KeyError(f"Colunas esperadas nao retornadas pela query ({origem}): {faltantes}")

    df_joined = df_step2.merge(
        df_tarefas_dedup[["_cnj_key"] + queries.COLUNAS_TAREFAS], on="_cnj_key", how="left"
    )
    df_joined = df_joined.merge(
        df_lifecycle_dedup[["_cnj_key"] + queries.COLUNAS_LIFECYCLE], on="_cnj_key", how="left"
    )
    df_joined = df_joined.drop(columns=["_cnj_key"])

    com_tarefa = df_joined["Data de Criacao na Enter"].notna().sum()
    sem_tarefa = df_joined["Data de Criacao na Enter"].isna().sum()

    todas_tarefas = queries.COLUNAS_TAREFAS + queries.COLUNAS_LIFECYCLE
    outras_colunas = [c for c in todas_tarefas if c not in queries.COLUNAS_FLAG]
    df_joined[outras_colunas] = df_joined[outras_colunas].fillna("Sem tarefas em aberto")
    df_joined[queries.COLUNAS_FLAG] = df_joined[queries.COLUNAS_FLAG].fillna(0).astype(int)

    log(f"  Join tarefas: com pendente={com_tarefa} | sem pendente={sem_tarefa}")

    out_total, out_distintos = count_cases(df_joined, "SAIDA", "numerodistribuicao")
    if in_total != out_total or in_distintos != out_distintos:
        log(f"  DIVERGENCIA ENTRADA vs SAIDA: ENTRADA(total={in_total}, dist={in_distintos}) "
            f"!= SAIDA(total={out_total}, dist={out_distintos}).")

    return df_joined.rename(columns=queries.RENAME_TAREFAS)
