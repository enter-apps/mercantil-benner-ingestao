"""
Step 3 - Escrita no ai_deployment (delta)
-----------------------------------------
Mesma estrategia de delta do step3_subida_no_lake.py original:
  1. Le a tabela atual (1 SELECT) e alinha o schema (cria tabela/colunas novas).
  2. Diff normalizado por numerodistribuicao (todas as colunas exceto
     last_update_table) -> novas / alteradas / sumidas.
  3. Valida ANTES de escrever: lake final == CSV == Benner (step1).
  4. DELETE (alteradas + sumidas) e INSERT (alteradas + novas).
     Acima de 50% de mudanca, ou tabela vazia -> carga cheia.

O que muda em relacao ao original:
  - Sem hoop: conecta direto via ENTER_POSTGRES_AID_URL (conector do Railway).
  - Tudo numa UNICA transacao. Ou a rodada inteira entra, ou nada entra:
    quem le a tabela nunca ve um estado pela metade. Por isso os batches de
    250 com reconexao por batch (contorno da instabilidade do tunel) sairam.
  - Advisory lock no Postgres impede duas rodadas simultaneas na mesma tabela
    (substitui o .pipeline.lock).
"""

import math
import re
from pathlib import Path

import numpy as np
import pandas as pd

from . import PipelineError, config
from .log import log, now

FULL_LOAD_THRESHOLD = 0.5
INSERT_PAGE_SIZE = 500


# -- Helpers (identicos ao original) -----------------------------------------------

def infer_pg_type(series):
    if pd.api.types.is_integer_dtype(series):
        return "BIGINT"
    if pd.api.types.is_float_dtype(series):
        return "DOUBLE PRECISION"
    if pd.api.types.is_datetime64_any_dtype(series):
        return "TIMESTAMP"
    max_len = series.astype(str).str.len().max()
    max_len = 0 if pd.isna(max_len) else int(max_len)
    return f"VARCHAR({max(max_len * 2, 255)})"


_num_zero = re.compile(r"^-?\d+\.0+$")


def canon(v):
    """Valor canonico para comparacao: nulos -> '' e '1.0' -> '1'."""
    if v is None:
        return ""
    if isinstance(v, float) and math.isnan(v):
        return ""
    s = str(v).strip()
    if s == "" or s.lower() == "nan":
        return ""
    if _num_zero.match(s):
        return s.split(".")[0]
    return s


def canon_frame(df: pd.DataFrame, cols: list, key_col: str) -> pd.DataFrame:
    out = df[cols].apply(lambda col: col.map(canon))
    out.index = df[key_col].map(canon)
    return out


def truncate_to_limits(df, column_limits):
    df = df.copy()
    for col in df.columns:
        limit = column_limits.get(col.lower())
        if limit and df[col].dtype == object:
            df[col] = df[col].astype(str).str[:limit]
    return df


# -- Diff (funcao pura, testavel sem banco) ---------------------------------------------

def compute_delta(df: pd.DataFrame, df_cur: pd.DataFrame, key_col: str = config.LAKE_KEY_COL) -> dict:
    """df e df_cur com colunas ja em lowercase. Devolve novas/alteradas/sumidas + full."""
    compare_cols = sorted((set(df.columns) & set(df_cur.columns)) - {"last_update_table"})

    if len(df_cur) == 0:
        return {
            "novas": set(df[key_col].map(canon)), "alteradas": set(), "sumidas": set(),
            "full": True, "empty": True, "frac": 1.0,
        }

    cn = canon_frame(df, compare_cols, key_col)
    cc = canon_frame(df_cur, compare_cols, key_col)
    keys_new, keys_cur = set(cn.index), set(cc.index)
    novas = keys_new - keys_cur
    sumidas = keys_cur - keys_new
    comuns = keys_new & keys_cur
    a = cn.loc[sorted(comuns), compare_cols]
    b = cc.loc[sorted(comuns), compare_cols]
    diff = (a != b)
    alteradas = set(a.index[diff.any(axis=1)])
    frac = (len(novas) + len(alteradas) + len(sumidas)) / max(len(keys_new), 1)

    # Diagnostico: quais colunas mais mudaram, com um exemplo antes/depois de cada.
    por_coluna = diff.sum()
    por_coluna = por_coluna[por_coluna > 0].sort_values(ascending=False)
    exemplos = {}
    for col in por_coluna.index[:8]:
        k = diff.index[diff[col]][0]
        exemplos[col] = (k, b.at[k, col], a.at[k, col])  # (chave, lake, novo)
    return {
        "novas": novas, "alteradas": alteradas, "sumidas": sumidas,
        "full": frac > FULL_LOAD_THRESHOLD, "empty": False, "frac": frac,
        "colunas_alteradas": por_coluna.to_dict(), "exemplos": exemplos,
        "colunas_por_caso": _colunas_por_caso(diff),
    }


def _colunas_por_caso(diff: pd.DataFrame) -> dict:
    """{numerodistribuicao: 'col_a,col_b'} so para as linhas alteradas (auditoria)."""
    sub = diff[diff.any(axis=1)]
    cols = list(sub.columns)
    return {k: ",".join(c for c, f in zip(cols, flags) if f) for k, flags in zip(sub.index, sub.to_numpy())}


# -- Banco ----------------------------------------------------------------------------

def _try_ddl(cur, sql: str) -> bool:
    """Executa DDL dentro de um savepoint. False se faltar permissao."""
    import psycopg2

    cur.execute("SAVEPOINT ddl")
    try:
        cur.execute(sql)
        cur.execute("RELEASE SAVEPOINT ddl")
        return True
    except psycopg2.errors.InsufficientPrivilege:
        cur.execute("ROLLBACK TO SAVEPOINT ddl")
        return False


def _ensure_schema(cur, df: pd.DataFrame) -> list:
    """Cria a tabela/colunas novas se a conta tiver permissao. Devolve colunas puladas."""
    schema, table = config.LAKE_SCHEMA, config.LAKE_TABLE
    fq = f"{schema}.{table}"

    col_defs = [f'"{c.lower()}" {infer_pg_type(df[c])}' for c in df.columns]
    if not _try_ddl(cur, f"CREATE TABLE IF NOT EXISTS {fq} ({', '.join(col_defs)})"):
        log("  [AVISO] sem permissao de CREATE TABLE -- assumindo que a tabela ja existe.")

    cur.execute("""SELECT column_name FROM information_schema.columns
                   WHERE table_schema=%s AND table_name=%s""", (schema, table))
    existing = {r[0] for r in cur.fetchall()}
    if not existing:
        raise PipelineError(f"Tabela {fq} nao existe e a conta do app nao pode cria-la.")

    skipped = []
    for c in [c for c in df.columns if c.lower() not in existing]:
        if _try_ddl(cur, f'ALTER TABLE {fq} ADD COLUMN "{c.lower()}" {infer_pg_type(df[c])}'):
            log(f"  Coluna nova criada no lake: {c.lower()}")
        else:
            skipped.append(c)
    if skipped:
        log(f"  [AVISO] sem permissao de ALTER TABLE -- {len(skipped)} coluna(s) ficam de fora: {skipped}")
    return skipped


def _ensure_column_order(cur, desired_cols: list) -> None:
    """Reordena as colunas do lake para refletir o CSV, so quando diverge."""
    schema, table = config.LAKE_SCHEMA, config.LAKE_TABLE
    cur.execute("""SELECT column_name FROM information_schema.columns
                   WHERE table_schema=%s AND table_name=%s ORDER BY ordinal_position""", (schema, table))
    atual = [r[0] for r in cur.fetchall()]
    desired = [c.lower() for c in desired_cols]
    target = desired + [c for c in atual if c not in desired]
    if atual == target:
        return
    sel = ", ".join(f'"{c}"' for c in target)
    tmp = f"{table}_reordered"
    ok = (
        _try_ddl(cur, f"DROP TABLE IF EXISTS {schema}.{tmp}")
        and _try_ddl(cur, f"CREATE TABLE {schema}.{tmp} AS SELECT {sel} FROM {schema}.{table}")
        and _try_ddl(cur, f"DROP TABLE {schema}.{table}")
        and _try_ddl(cur, f"ALTER TABLE {schema}.{tmp} RENAME TO {table}")
    )
    log("  Ordem das colunas reordenada." if ok else
        "  [AVISO] sem permissao para reordenar colunas -- mantendo ordem atual.")


def _save_audit(name: str, df: pd.DataFrame) -> None:
    if not config.DATA_DIR:
        return
    d = Path(config.DATA_DIR)
    d.mkdir(parents=True, exist_ok=True)
    df.to_csv(d / name, index=False, encoding="utf-8-sig")


def sync(df: pd.DataFrame, step1_count: int, dry_run: bool = False) -> dict:
    """Aplica o delta de df na tabela do lake. dry_run=True calcula tudo e faz rollback."""
    import psycopg2
    from psycopg2.extras import execute_values

    if not config.AID_DB_URL:
        raise PipelineError("ENTER_POSTGRES_AID_URL nao definida (conector do ai_deployment).")

    key = config.LAKE_KEY_COL
    fq = f"{config.LAKE_SCHEMA}.{config.LAKE_TABLE}"
    ts = now()

    df = df.copy()
    df["last_update_table"] = ts.strftime("%Y-%m-%d %H:%M:%S")
    if key not in {c.lower() for c in df.columns}:
        raise PipelineError(f"Coluna chave '{key}' nao encontrada.")
    log(f"  Destino: {fq} | {len(df)} linhas | {len(df.columns)} colunas"
        + (" | DRY-RUN (nada sera gravado)" if dry_run else ""))

    conn = psycopg2.connect(config.AID_DB_URL, connect_timeout=15)
    conn.autocommit = False
    try:
        cur = conn.cursor()
        cur.execute("SET LOCAL statement_timeout = '10min'")
        cur.execute("SELECT pg_try_advisory_xact_lock(hashtext(%s))", (fq,))
        if not cur.fetchone()[0]:
            raise PipelineError(f"Outra rodada esta escrevendo em {fq} agora. Abortando esta.")

        skipped = _ensure_schema(cur, df)
        if skipped:
            df = df.drop(columns=skipped)
        _ensure_column_order(cur, list(df.columns))

        cur.execute("""SELECT column_name, character_maximum_length FROM information_schema.columns
                       WHERE table_schema=%s AND table_name=%s""", (config.LAKE_SCHEMA, config.LAKE_TABLE))
        column_limits = {r[0]: r[1] for r in cur.fetchall()}

        cur.execute(f"SELECT * FROM {fq}")
        df_cur = pd.DataFrame(cur.fetchall(), columns=[d[0] for d in cur.description])
        log(f"  Lake atual: {len(df_cur)} linhas")
        _save_audit(f"lake_snapshot_{ts:%Y%m%d_%H%M%S}.csv", df_cur)

        df = truncate_to_limits(df, column_limits)
        df.columns = [c.lower() for c in df.columns]
        df_cur.columns = [c.lower() for c in df_cur.columns]
        all_columns = list(df.columns)

        d = compute_delta(df, df_cur, key)
        novas, alteradas, sumidas, full = d["novas"], d["alteradas"], d["sumidas"], d["full"]
        if d["empty"]:
            log("  Tabela vazia -> CARGA CHEIA")
        else:
            log(f"  Diff: novas={len(novas)} | alteradas={len(alteradas)} | sumidas={len(sumidas)} "
                f"| frac_mudanca={d['frac']:.1%}" + (" -> CARGA CHEIA" if full else ""))
            for col, n in list(d.get("colunas_alteradas", {}).items())[:8]:
                k, antes, depois = d["exemplos"][col]
                log(f"    coluna {col}: {n} linhas | ex. {k}: lake={antes!r} -> novo={depois!r}")

        # Validacao antes de escrever
        expected_final = len(df_cur) - len(sumidas) + len(novas)
        erros = []
        if expected_final != len(df):
            erros.append(f"aritmetica do diff nao fecha: previsto({expected_final}) != CSV({len(df)}) "
                         f"-- possivel chave duplicada no lake ou no CSV")
        if step1_count is not None and len(df) != step1_count:
            erros.append(f"saida({len(df)}) != Benner step1({step1_count})")
        if erros:
            raise PipelineError("Validacao pre-escrita falhou: " + " | ".join(erros))

        key_series = df[key].map(canon)
        if full:
            if not d["empty"]:
                cur.execute(f"DELETE FROM {fq}")
            to_insert = df
        else:
            del_keys = sorted(alteradas | sumidas)
            if del_keys:
                cur.execute(f"DELETE FROM {fq} WHERE {key} = ANY(%s)", (del_keys,))
            to_insert = df[key_series.isin(alteradas | novas)]

        if len(to_insert):
            ins = to_insert.replace({np.nan: None})
            cols_str = ", ".join(f'"{c}"' for c in all_columns)
            values = [tuple(r) for r in ins[all_columns].to_numpy()]
            execute_values(cur, f"INSERT INTO {fq} ({cols_str}) VALUES %s", values, page_size=INSERT_PAGE_SIZE)

        # Conferencia final dentro da mesma transacao
        cur.execute(f"SELECT COUNT(*) FROM {fq}")
        final_count = cur.fetchone()[0]
        if final_count != len(df):
            raise PipelineError(f"Conferencia final falhou: lake({final_count}) != saida({len(df)}). Rollback.")

        if dry_run:
            conn.rollback()
            log(f"  DRY-RUN: rollback feito (lake terminaria com {final_count} linhas).")
        else:
            conn.commit()
            log(f"  Commit OK: lake com {final_count} linhas.")
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    delta_log = pd.DataFrame(
        [(k, "INSERIDA") for k in sorted(novas)]
        + [(k, "ALTERADA") for k in sorted(alteradas)]
        + [(k, "DELETADA") for k in sorted(sumidas)],
        columns=["numerodistribuicao", "acao"],
    )
    _save_audit(f"delta_{ts:%Y%m%d_%H%M%S}.csv", delta_log)

    por_caso = d.get("colunas_por_caso", {})
    delta_rows = (
        [(k, "INSERIDA", "") for k in sorted(novas)]
        + [(k, "ALTERADA", por_caso.get(k, "")) for k in sorted(alteradas)]
        + [(k, "DELETADA", "") for k in sorted(sumidas)]
    )
    return {
        "delta_rows": delta_rows,
        "tabela": fq,
        "linhas_finais": final_count,
        "novas": len(novas),
        "alteradas": len(alteradas),
        "deletadas": len(sumidas),
        "carga_cheia": full,
        "dry_run": dry_run,
    }
