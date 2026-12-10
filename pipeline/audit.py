"""
Auditoria persistente das rodadas.

Cada rodada (agendada, manual ou dry-run) fica registrada em duas tabelas no
ai_deployment, ao lado da tabela principal:

  <tabela>_runs   1 linha por rodada: inicio, fim, status, disparo, dry_run,
                  duracao, resumo (JSON), erro e o log completo.
  <tabela>_delta  1 linha por processo afetado na rodada: numerodistribuicao,
                  acao (INSERIDA / ALTERADA / DELETADA) e as colunas que mudaram.

Assim o historico sobrevive a deploys e reinicios, aparece na pagina do app e
pode ser consultado no Metabase. Se a conta do app nao puder criar essas tabelas,
a auditoria fica desligada e a rotina segue normalmente (so com historico em memoria).
"""

import json
import threading

from . import config
from .log import log

_lock = threading.Lock()
_state = {"checked": False, "ok": False, "motivo": ""}


def _names():
    base = f"{config.LAKE_SCHEMA}.{config.LAKE_TABLE}"
    return f"{base}_runs", f"{base}_delta"


def _connect():
    import psycopg2

    conn = psycopg2.connect(config.AID_DB_URL, connect_timeout=15)
    conn.autocommit = True
    return conn


def available() -> bool:
    """Cria as tabelas na primeira chamada. Devolve False se nao for possivel."""
    with _lock:
        if _state["checked"]:
            return _state["ok"]
        _state["checked"] = True
        if not config.AID_DB_URL:
            _state["motivo"] = "ENTER_POSTGRES_AID_URL nao definida"
            return False
        runs, delta = _names()
        try:
            conn = _connect()
            with conn.cursor() as cur:
                cur.execute(f"""CREATE TABLE IF NOT EXISTS {runs} (
                    id BIGSERIAL PRIMARY KEY,
                    inicio TIMESTAMPTZ NOT NULL,
                    fim TIMESTAMPTZ,
                    status VARCHAR(20) NOT NULL,
                    disparo VARCHAR(20),
                    dry_run BOOLEAN NOT NULL DEFAULT FALSE,
                    duracao_s INTEGER,
                    resumo JSONB,
                    erro TEXT,
                    log TEXT)""")
                cur.execute(f"""CREATE TABLE IF NOT EXISTS {delta} (
                    run_id BIGINT NOT NULL,
                    numerodistribuicao VARCHAR(64) NOT NULL,
                    acao VARCHAR(10) NOT NULL,
                    colunas_alteradas TEXT)""")
                idx = config.LAKE_TABLE[:40] + "_delta_run_idx"
                cur.execute(f"CREATE INDEX IF NOT EXISTS {idx} ON {delta} (run_id)")
            conn.close()
            _state["ok"] = True
        except Exception as e:
            _state["motivo"] = f"{type(e).__name__}: {str(e).splitlines()[0][:200]}"
            print(f"[auditoria] desligada: {_state['motivo']}", flush=True)
        return _state["ok"]


def motivo_indisponivel() -> str:
    return _state["motivo"]


def mark_interrupted() -> None:
    """Rodadas que ficaram 'rodando' de um processo anterior (deploy/reinicio no meio)."""
    if not available():
        return
    runs, _ = _names()
    try:
        conn = _connect()
        with conn.cursor() as cur:
            cur.execute(f"""UPDATE {runs} SET status='interrompida', fim=COALESCE(fim, NOW()),
                            erro=COALESCE(erro, 'Servico reiniciado durante a rodada (deploy ou reinicio). Nada foi gravado.')
                            WHERE status='rodando'""")
        conn.close()
    except Exception as e:
        print(f"[auditoria] falha ao marcar rodadas interrompidas: {e}", flush=True)


def start_run(trigger: str, dry_run: bool, inicio_iso: str):
    """Registra o inicio da rodada. Devolve o id ou None."""
    if not available():
        return None
    runs, _ = _names()
    try:
        conn = _connect()
        with conn.cursor() as cur:
            # Rodada antiga presa em 'rodando' (o fim nao pode ser registrado, ex.: banco fora do ar)
            cur.execute(f"""UPDATE {runs} SET status='interrompida', fim=COALESCE(fim, inicio),
                            erro=COALESCE(erro, 'Fim da rodada nao registrado (conexao com o banco caiu). Veja o alerta no Slack ou o log do Railway.')
                            WHERE status='rodando' AND inicio < NOW() - INTERVAL '30 minutes'""")
            cur.execute(f"INSERT INTO {runs} (inicio, status, disparo, dry_run) VALUES (%s::timestamptz, 'rodando', %s, %s) RETURNING id",
                        (inicio_iso, trigger, dry_run))
            rid = cur.fetchone()[0]
        conn.close()
        return rid
    except Exception as e:
        log(f"  [auditoria] falha ao registrar inicio: {e}")
        return None


def finish_run(run: dict) -> None:
    import time

    for tentativa in range(1, 4):
        if _finish_run_once(run, ultima=(tentativa == 3)):
            return
        time.sleep(10 * tentativa)


def _finish_run_once(run: dict, ultima: bool) -> bool:
    if not available() or not run.get("db"):
        return True
    runs, _ = _names()
    try:
        conn = _connect()
        with conn.cursor() as cur:
            cur.execute(f"""UPDATE {runs} SET fim=%s::timestamptz, status=%s, duracao_s=%s, resumo=%s, erro=%s, log=%s
                            WHERE id=%s""",
                        (run["fim"], run["status"], run.get("duracao_s"), json.dumps(run.get("resumo") or {}),
                         run.get("erro"), "\n".join(run.get("log") or []), run["id"]))
        conn.close()
        return True
    except Exception as e:
        if ultima:
            print(f"[auditoria] falha ao registrar fim da rodada {run.get('id')}: {e}", flush=True)
        return False


def save_delta(run_id, rows) -> None:
    """rows: lista de (numerodistribuicao, acao, colunas_alteradas)."""
    if not available() or not run_id or not rows:
        return
    from psycopg2.extras import execute_values

    _, delta = _names()
    try:
        conn = _connect()
        with conn.cursor() as cur:
            execute_values(cur, f"INSERT INTO {delta} (run_id, numerodistribuicao, acao, colunas_alteradas) VALUES %s",
                           [(run_id, k, a, c) for k, a, c in rows], page_size=1000)
        conn.close()
        log(f"  Auditoria: {len(rows)} processos registrados no delta da rodada #{run_id}")
    except Exception as e:
        log(f"  [auditoria] falha ao gravar o delta: {e}")


_SELECT = """SELECT id, disparo, dry_run,
    to_char(inicio AT TIME ZONE 'America/Sao_Paulo', 'YYYY-MM-DD"T"HH24:MI:SS'),
    to_char(fim AT TIME ZONE 'America/Sao_Paulo', 'YYYY-MM-DD"T"HH24:MI:SS'),
    status, resumo, erro, duracao_s"""


def _row(r, with_log=False):
    out = {"id": r[0], "trigger": r[1] or "", "dry_run": bool(r[2]), "inicio": r[3], "fim": r[4],
           "status": r[5], "resumo": r[6] or {}, "erro": r[7], "duracao_s": r[8], "db": True}
    if with_log:
        out["log"] = (r[9] or "").split("\n") if r[9] else []
    return out


def list_runs(limit: int = 50):
    if not available():
        return None
    runs, _ = _names()
    try:
        conn = _connect()
        with conn.cursor() as cur:
            cur.execute(f"{_SELECT} FROM {runs} ORDER BY id DESC LIMIT %s", (limit,))
            data = [_row(r) for r in cur.fetchall()]
        conn.close()
        return data
    except Exception as e:
        print(f"[auditoria] falha ao listar rodadas: {e}", flush=True)
        return None


def prune(keep: int) -> None:
    """Mantem so as `keep` rodadas mais recentes; apaga as anteriores e o delta delas."""
    if not available() or keep <= 0:
        return
    runs, delta = _names()
    try:
        conn = _connect()
        conn.autocommit = False
        with conn.cursor() as cur:
            cur.execute(f"SELECT id FROM {runs} ORDER BY id DESC OFFSET %s LIMIT 1", (keep - 1,))
            row = cur.fetchone()
            if row:
                corte = row[0]
                cur.execute(f"DELETE FROM {delta} WHERE run_id < %s", (corte,))
                cur.execute(f"DELETE FROM {runs} WHERE id < %s AND status <> 'rodando'", (corte,))
        conn.commit()
        conn.close()
    except Exception as e:
        print(f"[auditoria] falha ao apagar rodadas antigas: {e}", flush=True)


def count_runs():
    if not available():
        return None
    runs, _ = _names()
    try:
        conn = _connect()
        with conn.cursor() as cur:
            cur.execute(f"SELECT COUNT(*) FROM {runs}")
            n = cur.fetchone()[0]
        conn.close()
        return n
    except Exception:
        return None


def get_run(run_id: int):
    if not available():
        return None
    runs, _ = _names()
    try:
        conn = _connect()
        with conn.cursor() as cur:
            cur.execute(f"{_SELECT}, log FROM {runs} WHERE id=%s", (run_id,))
            r = cur.fetchone()
        conn.close()
        return _row(r, with_log=True) if r else None
    except Exception as e:
        print(f"[auditoria] falha ao ler rodada {run_id}: {e}", flush=True)
        return None


def get_delta(run_id: int):
    if not available():
        return []
    _, delta = _names()
    try:
        conn = _connect()
        with conn.cursor() as cur:
            cur.execute(f"""SELECT numerodistribuicao, acao, COALESCE(colunas_alteradas, '') FROM {delta}
                            WHERE run_id=%s ORDER BY acao, numerodistribuicao""", (run_id,))
            rows = cur.fetchall()
        conn.close()
        return rows
    except Exception as e:
        print(f"[auditoria] falha ao ler delta {run_id}: {e}", flush=True)
        return []


def table_names():
    return _names()
