"""
Leitura dos dados da Enter (black_pearl / task_manager).

- No Railway: conexao direta na replica de leitura do Postgres principal
  (ENTER_POSTGRES_MAIN_URL, criada pelo conector do Control Room).
- Localmente: fallback para a API do Metabase (METABASE_API_KEY), igual ao
  pipeline antigo.

Nos dois caminhos o resultado passa por um round-trip em CSV antes de virar
DataFrame. Assim os tipos ficam identicos aos do pipeline antigo (que lia o
CSV exportado pelo Metabase) e o diff com o lake nao acusa mudancas falsas.
"""

import csv
import io
import json

import pandas as pd
import requests

from . import PipelineError, config
from .log import log

METABASE_TIMEOUT = 300


def _from_postgres(sql: str) -> str:
    """Le com ate 3 tentativas: o conector do Railway as vezes derruba as conexoes
    por alguns segundos (visto a meia-noite de 10/12/2026)."""
    import time
    import psycopg2

    for tentativa in range(1, 4):
        try:
            return _from_postgres_once(sql)
        except (psycopg2.OperationalError, psycopg2.InterfaceError) as e:
            if tentativa == 3:
                raise
            log(f"  Conexao com o banco caiu ({str(e).splitlines()[0][:80]}). Nova tentativa em {15 * tentativa}s...")
            time.sleep(15 * tentativa)


def _from_postgres_once(sql: str) -> str:
    import psycopg2

    with psycopg2.connect(config.MAIN_DB_URL, connect_timeout=15) as conn:
        conn.set_session(readonly=True)
        with conn.cursor() as cur:
            # Mesmo fuso do Metabase (Brazil/East). Sem isso a sessao fica em UTC e
            # conversoes timestamptz -> date (ex.: data_contestacao) saem 1 dia adiante
            # para eventos depois das 21h de Brasilia.
            cur.execute("SET TIME ZONE %s", (config.TZ,))
            cur.execute(sql)
            cols = [d[0] for d in cur.description]
            rows = cur.fetchall()
    conn.close()

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(cols)
    for row in rows:
        writer.writerow(["" if v is None else v for v in row])
    return buf.getvalue()


def _from_metabase(sql: str) -> str:
    headers = {
        "x-api-key": config.METABASE_API_KEY,
        "Content-Type": "application/x-www-form-urlencoded",
    }
    query_json = json.dumps({
        "database": config.METABASE_DATABASE_ID,
        "type": "native",
        "native": {"query": sql},
    })
    r = requests.post(
        f"{config.METABASE_URL}/api/dataset/csv",
        headers=headers,
        data={"query": query_json},
        timeout=METABASE_TIMEOUT,
    )
    if r.status_code == 401:
        raise PipelineError("Metabase: API key invalida (401)")
    if r.status_code == 403:
        raise PipelineError("Metabase: sem permissao para esse database (403)")
    r.raise_for_status()
    return r.text


def backend_name() -> str:
    if config.MAIN_DB_URL:
        return "postgres (ENTER_POSTGRES_MAIN_URL)"
    if config.METABASE_API_KEY:
        return "metabase (fallback local)"
    return "nenhum"


def query_df(sql: str, label: str) -> pd.DataFrame:
    if config.MAIN_DB_URL:
        text = _from_postgres(sql)
    elif config.METABASE_API_KEY:
        text = _from_metabase(sql)
    else:
        raise PipelineError(
            "Sem fonte de dados da Enter: defina ENTER_POSTGRES_MAIN_URL (Railway) "
            "ou METABASE_API_KEY (local)."
        )
    df = pd.read_csv(io.StringIO(text), low_memory=False)
    log(f"  Enter ({label}): {len(df)} registros")
    return df
