"""
Gravacao no ai_deployment e auditoria das rodadas.

  mercantil_distribuicoes_diarias  1 linha por dia de cadastro e grupo
                                   (escritorio da Enter ou 'NAO ENTER'), com a qtd de pastas.
  mercantil_distribuicoes_runs     1 linha por rodada (inclusive Dry-run): status, resumo, log.

A cada rodada, a janela que o datasource cobre e apagada e regravada numa unica
transacao: rodar duas vezes no mesmo dia sobrescreve, nunca duplica, e quem le a
tabela nunca ve uma rodada pela metade. Dry-run faz tudo e desfaz no fim.
"""

import json
import time
from datetime import date

from . import DistribError, config
from .log import log

MAX_TRIES = 3


def _connect(autocommit: bool = True):
    import psycopg2

    if not config.AID_DB_URL:
        raise DistribError("ENTER_POSTGRES_AID_URL nao definida.")
    conn = psycopg2.connect(config.AID_DB_URL, connect_timeout=15)
    conn.autocommit = autocommit
    with conn.cursor() as cur:
        cur.execute("SET TIME ZONE 'America/Sao_Paulo'")
    return conn


def _retry(fn, what: str):
    """Repete em queda de conexao (o conector do Railway as vezes derruba por segundos)."""
    import psycopg2

    for attempt in range(1, MAX_TRIES + 1):
        try:
            return fn()
        except (psycopg2.OperationalError, psycopg2.InterfaceError) as e:
            if attempt == MAX_TRIES:
                raise
            log(f"  Queda de conexao com o banco em {what} (tentativa {attempt}/{MAX_TRIES}): "
                f"{str(e).splitlines()[0][:150]}. Nova tentativa em 15s...")
            time.sleep(15)


_ready = {"ok": False}


def ensure_tables(retry: bool = True) -> None:
    if _ready["ok"]:
        return

    def _do():
        conn = _connect()
        try:
            with conn.cursor() as cur:
                cur.execute(f"""CREATE TABLE IF NOT EXISTS {config.table_fq()} (
                    data_cadastro DATE NOT NULL,
                    grupo VARCHAR(120) NOT NULL,
                    flg_enter BOOLEAN NOT NULL,
                    qtd INTEGER NOT NULL,
                    run_id BIGINT,
                    atualizado_em TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                    PRIMARY KEY (data_cadastro, grupo))""")
                cur.execute(f"""CREATE TABLE IF NOT EXISTS {config.runs_table_fq()} (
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
        finally:
            conn.close()

    _retry(_do, "criar as tabelas") if retry else _do()
    _ready["ok"] = True


# -- Escrita ------------------------------------------------------------------------------

def _monthly(cur, desde: date) -> dict:
    cur.execute(f"""SELECT to_char(data_cadastro, 'YYYY-MM'), SUM(qtd) FROM {config.table_fq()}
                    WHERE data_cadastro >= %s GROUP BY 1""", (desde,))
    return {m: int(q) for m, q in cur.fetchall()}


def write(rows: list[dict], run_id, hoje: date, dry_run: bool) -> dict:
    """Substitui a janela coberta pelo datasource. Devolve o resumo da escrita."""
    from psycopg2.extras import execute_values

    desde = min(r["data"] for r in rows)
    mes_atual = hoje.strftime("%Y-%m")
    novo = {}
    for r in rows:
        m = r["data"].strftime("%Y-%m")
        novo[m] = novo.get(m, 0) + r["qtd"]

    def _do():
        conn = _connect(autocommit=False)
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT pg_try_advisory_xact_lock(hashtext(%s))", (config.table_fq(),))
                if not cur.fetchone()[0]:
                    raise DistribError("Outra rodada de distribuicoes esta gravando agora.")
                antes = _monthly(cur, desde)

                # Trava contra resposta parcial: mes fechado nao pode encolher muito.
                quedas = []
                for m, q_antes in sorted(antes.items()):
                    if m >= mes_atual:
                        continue
                    q_novo = novo.get(m, 0)
                    queda = q_antes - q_novo
                    if queda > config.QUEDA_MAX_PASTAS and queda > q_antes * config.QUEDA_MAX_PCT / 100:
                        quedas.append(f"{m}: {q_antes} -> {q_novo}")
                if quedas:
                    raise DistribError("Totais de meses fechados caíram demais em relação à tabela "
                                       f"({'; '.join(quedas)}). Nada foi gravado. Confira o datasource.")
                mudancas = {m: (antes.get(m, 0), novo.get(m, 0)) for m in sorted(set(antes) | set(novo))
                            if antes.get(m, 0) != novo.get(m, 0)}

                cur.execute(f"DELETE FROM {config.table_fq()} WHERE data_cadastro >= %s", (desde,))
                apagadas = cur.rowcount
                execute_values(
                    cur,
                    f"INSERT INTO {config.table_fq()} (data_cadastro, grupo, flg_enter, qtd, run_id) VALUES %s",
                    [(r["data"], r["grupo"], r["grupo"] != config.GRUPO_FORA, r["qtd"], run_id) for r in rows],
                    page_size=1000)
                cur.execute(f"SELECT COUNT(*), COALESCE(SUM(qtd), 0) FROM {config.table_fq()} WHERE data_cadastro >= %s",
                            (desde,))
                n, soma = cur.fetchone()
                if n != len(rows) or int(soma) != sum(r["qtd"] for r in rows):
                    raise DistribError(f"Conferencia falhou: {n} linhas / {soma} pastas gravadas, "
                                       f"esperado {len(rows)} / {sum(r['qtd'] for r in rows)}. Nada foi gravado.")
            if dry_run:
                conn.rollback()
            else:
                conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
        return {"janela_desde": desde.isoformat(), "linhas_apagadas": apagadas, "linhas_gravadas": len(rows),
                "meses_alterados": {m: {"antes": a, "depois": d} for m, (a, d) in mudancas.items()}}

    res = _retry(_do, "gravar a tabela")
    acao = "simuladas (desfeito no fim, Dry-run)" if dry_run else "gravadas"
    log(f"  {res['linhas_gravadas']} linhas {acao} desde {desde:%d/%m/%Y} "
        f"(substituindo {res['linhas_apagadas']}).")
    for m, v in res["meses_alterados"].items():
        log(f"    {m}: {v['antes']} -> {v['depois']} pastas")
    return res


# -- Auditoria ----------------------------------------------------------------------------

def _safe(fn, default=None, what="", retry=True):
    """Leituras da pagina usam retry=False: com o banco fora, a pagina abre na hora em vez de esperar."""
    try:
        return _retry(fn, what) if retry else fn()
    except Exception as e:
        print(f"[distribuicoes] auditoria: falha ao {what}: {e}", flush=True)
        return default


def mark_interrupted() -> None:
    def _do():
        conn = _connect()
        with conn.cursor() as cur:
            cur.execute(f"""UPDATE {config.runs_table_fq()} SET status='interrompida', fim=COALESCE(fim, NOW()),
                            erro=COALESCE(erro, 'Servico reiniciado durante a rodada (deploy ou reinicio). Nada foi gravado.')
                            WHERE status='rodando'""")
        conn.close()
    try:
        ensure_tables()
    except Exception as e:
        print(f"[distribuicoes] tabelas indisponiveis: {e}", flush=True)
        return
    _safe(_do, what="marcar rodadas interrompidas")


def start_run(trigger: str, dry_run: bool, inicio_iso: str):
    try:
        ensure_tables()
    except Exception as e:
        print(f"[distribuicoes] tabelas indisponiveis: {e}", flush=True)
        return None

    def _do():
        conn = _connect()
        with conn.cursor() as cur:
            cur.execute(f"""INSERT INTO {config.runs_table_fq()} (inicio, status, disparo, dry_run)
                            VALUES (%s::timestamptz, 'rodando', %s, %s) RETURNING id""", (inicio_iso, trigger, dry_run))
            rid = cur.fetchone()[0]
        conn.close()
        return rid
    return _safe(_do, what="registrar o inicio")


def finish_run(run: dict) -> None:
    if not run.get("db"):
        return

    def _do():
        conn = _connect()
        with conn.cursor() as cur:
            cur.execute(f"""UPDATE {config.runs_table_fq()} SET fim=%s::timestamptz, status=%s, duracao_s=%s,
                            resumo=%s, erro=%s, log=%s WHERE id=%s""",
                        (run["fim"], run["status"], run.get("duracao_s"), json.dumps(run.get("resumo") or {}, default=str),
                         run.get("erro"), "\n".join(run.get("log") or []), run["id"]))
        conn.close()
    _safe(_do, what="registrar o fim")


def prune(keep: int) -> None:
    def _do():
        conn = _connect()
        with conn.cursor() as cur:
            cur.execute(f"""DELETE FROM {config.runs_table_fq()} WHERE status <> 'rodando' AND id <
                            (SELECT MIN(id) FROM (SELECT id FROM {config.runs_table_fq()} ORDER BY id DESC LIMIT %s) t)""",
                        (keep,))
        conn.close()
    _safe(_do, what="apagar rodadas antigas")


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
    def _do():
        conn = _connect()
        with conn.cursor() as cur:
            cur.execute(f"{_SELECT} FROM {config.runs_table_fq()} ORDER BY id DESC LIMIT %s", (limit,))
            data = [_row(r) for r in cur.fetchall()]
        conn.close()
        return data
    try:
        ensure_tables(retry=False)
    except Exception:
        return None
    return _safe(_do, what="listar rodadas", retry=False)


def get_run(run_id: int):
    def _do():
        conn = _connect()
        with conn.cursor() as cur:
            cur.execute(f"{_SELECT}, log FROM {config.runs_table_fq()} WHERE id=%s", (run_id,))
            r = cur.fetchone()
        conn.close()
        return _row(r, with_log=True) if r else None
    return _safe(_do, what=f"ler a rodada {run_id}", retry=False)


def ok_run_today(hoje: date) -> bool:
    """Ja houve rodada real concluida hoje? (decide se a repescagem roda)."""
    def _do():
        conn = _connect()
        with conn.cursor() as cur:
            cur.execute(f"""SELECT 1 FROM {config.runs_table_fq()} WHERE status='ok' AND NOT dry_run
                            AND (inicio AT TIME ZONE 'America/Sao_Paulo')::date = %s LIMIT 1""", (hoje,))
            r = cur.fetchone()
        conn.close()
        return bool(r)
    return bool(_safe(_do, default=False, what="consultar rodadas de hoje"))


def serie(desde: date):
    """{data: (pastas Enter, pastas no total)} a partir de `desde`, da tabela gravada. None se indisponivel."""
    def _do():
        conn = _connect()
        with conn.cursor() as cur:
            cur.execute(f"""SELECT data_cadastro, COALESCE(SUM(qtd) FILTER (WHERE flg_enter), 0), SUM(qtd)
                            FROM {config.table_fq()} WHERE data_cadastro >= %s GROUP BY 1""", (desde,))
            out = {d: (int(e), int(t)) for d, e, t in cur.fetchall()}
        conn.close()
        return out
    try:
        ensure_tables(retry=False)
    except Exception:
        return None
    return _safe(_do, what="ler a serie diaria", retry=False)
