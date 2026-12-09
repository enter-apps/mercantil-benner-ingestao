"""
Orquestracao das rodadas (substitui main_pipeline.py + run_pipeline.command).

Entre um step e outro os dados passam por um round-trip em CSV em memoria,
reproduzindo exatamente o que o pipeline antigo fazia ao salvar e reler os
arquivos de cada pasta "Step N". Isso mantem os tipos identicos e evita que
o diff do Step 3 enxergue mudancas que nao existem.

Cada rodada e registrada para auditoria (pipeline/audit.py): log completo,
resumo e a lista de processos que mudaram, em tabelas do ai_deployment.
"""

import io
import json
import smtplib
import threading
import time
import traceback
from collections import deque
from email.mime.text import MIMEText
from pathlib import Path

import pandas as pd
import requests

from . import PipelineError, audit, config, sources, step1_benner, step2_joins, step3_lake
from .log import capture, log, now

MAX_TRIES_STEP3 = 3  # so para erro de conexao com o banco

_run_lock = threading.Lock()
HISTORY: deque = deque(maxlen=50)  # rodadas deste processo (usado se a auditoria estiver desligada)
_counter = 0


def _csv_roundtrip(df: pd.DataFrame) -> pd.DataFrame:
    buf = io.StringIO()
    df.to_csv(buf, index=False)
    buf.seek(0)
    return pd.read_csv(buf, low_memory=False)


def _alert(subject: str, body: str) -> None:
    subject = f"[Pipeline Mercantil] {subject}"
    if config.SLACK_WEBHOOK_URL:
        try:
            requests.post(config.SLACK_WEBHOOK_URL, json={"text": f"*{subject}*\n```{body[:2500]}```"}, timeout=15)
            log("  [alerta] enviado ao Slack")
        except Exception as e:
            log(f"  [alerta] falha ao enviar ao Slack: {e}")
    if config.GMAIL_USER and config.GMAIL_APP_PASSWORD:
        try:
            msg = MIMEText(body, "plain", "utf-8")
            msg["Subject"], msg["From"], msg["To"] = subject, config.GMAIL_USER, config.ALERT_EMAIL_TO
            with smtplib.SMTP_SSL("smtp.gmail.com", 465) as server:
                server.login(config.GMAIL_USER, config.GMAIL_APP_PASSWORD)
                server.sendmail(config.GMAIL_USER, config.ALERT_EMAIL_TO, msg.as_string())
            log(f"  [alerta] e-mail enviado para {config.ALERT_EMAIL_TO}")
        except Exception as e:
            log(f"  [alerta] falha ao enviar e-mail: {e}")


def _step(num, label, fn):
    t0 = time.monotonic()
    log(f"-------- STEP {num} - {label} --------")
    out = fn()
    log(f"  {label} OK ({time.monotonic() - t0:.0f}s)")
    return out


def _step3_with_retry(df, step1_count, dry_run):
    import psycopg2

    for attempt in range(1, MAX_TRIES_STEP3 + 1):
        try:
            return step3_lake.sync(df, step1_count, dry_run=dry_run)
        except psycopg2.OperationalError as e:
            if attempt == MAX_TRIES_STEP3:
                raise
            log(f"  Erro de conexao com o banco (tentativa {attempt}/{MAX_TRIES_STEP3}): {e}. Nova tentativa em 15s...")
            time.sleep(15)


def run_pipeline(trigger: str = "manual", dry_run: bool = False, skip_lake: bool = False,
                 out_dir: str | None = None) -> dict:
    """Roda os steps em sequencia. Nunca levanta excecao: devolve o registro da rodada."""
    global _counter
    if not _run_lock.acquire(blocking=False):
        log("Ja existe uma rodada em andamento -- ignorando este disparo.")
        return {"status": "ignorada", "motivo": "rodada em andamento"}

    inicio = now().isoformat(timespec="seconds")
    db_id = audit.start_run(trigger, dry_run, inicio)
    if db_id is None:
        _counter += 1
    run = {
        "id": db_id if db_id is not None else _counter, "db": db_id is not None,
        "trigger": trigger, "dry_run": dry_run,
        "inicio": inicio, "fim": None,
        "status": "rodando", "resumo": {}, "erro": None, "log": [],
    }
    HISTORY.appendleft(run)
    t0 = time.monotonic()
    delta_rows = []
    try:
        with capture() as lines:
            run["log"] = lines
            log(f"Iniciando pipeline #{run['id']} ({trigger}{', dry-run' if dry_run else ''}) | fonte Enter: {sources.backend_name()}")
            try:
                records = _step(1, "Consulta Benner", step1_benner.run)
                step1_count = len(records)
                df_benner = pd.DataFrame(json.loads(json.dumps(records)))

                df2 = _step(2, "Join Enter + flags", lambda: step2_joins.step2(df_benner))
                df2 = _csv_roundtrip(df2)

                df21 = _step(2.1, "Join Tarefas", lambda: step2_joins.step21(df2))
                df21 = _csv_roundtrip(df21)

                if out_dir:
                    p = Path(out_dir)
                    p.mkdir(parents=True, exist_ok=True)
                    df21.to_csv(p / f"casos_com_tarefas_{now():%Y%m%d_%H%M%S}.csv",
                                index=False, encoding="utf-8-sig")
                    log(f"  Saida do Step 2.1 salva em {p}")

                run["resumo"] = {"casos_benner": step1_count, "linhas_saida": len(df21)}
                if skip_lake:
                    log("Step 3 pulado (skip_lake).")
                else:
                    res = _step(3, "Escrita no ai_deployment",
                                lambda: _step3_with_retry(df21, step1_count, dry_run))
                    delta_rows = res.pop("delta_rows", [])
                    run["resumo"].update(res)

                audit.save_delta(run["id"] if run["db"] else None, delta_rows)
                run["status"] = "ok"
                log("Pipeline concluido com sucesso.")
            except Exception as e:
                run["status"] = "erro"
                run["erro"] = str(e) if isinstance(e, PipelineError) else f"{type(e).__name__}: {e}"
                log(f"ERRO: {run['erro']}")
                if not isinstance(e, PipelineError):
                    log(traceback.format_exc())
                _alert(
                    f"Erro na rodada #{run['id']}",
                    f"Rodada #{run['id']} ({trigger}) falhou em {now():%d/%m/%Y %H:%M:%S}.\n\n"
                    f"Erro: {run['erro']}\n\nTabela: {config.LAKE_SCHEMA}.{config.LAKE_TABLE}\n\n"
                    + "\n".join(lines[-40:]),
                )
            run["log"] = list(lines)
    finally:
        run["fim"] = now().isoformat(timespec="seconds")
        run["duracao_s"] = round(time.monotonic() - t0)
        audit.finish_run(run)
        _run_lock.release()
    return run


def is_running() -> bool:
    return _run_lock.locked()
