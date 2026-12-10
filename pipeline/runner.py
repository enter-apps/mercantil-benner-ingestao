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
HISTORY: deque = deque(maxlen=100)  # rodadas deste processo (usado se a auditoria estiver desligada)
_counter = 0


def _csv_roundtrip(df: pd.DataFrame) -> pd.DataFrame:
    buf = io.StringIO()
    df.to_csv(buf, index=False)
    buf.seek(0)
    return pd.read_csv(buf, low_memory=False)


_alert_state = {"failing": None, "last_alert": 0.0, "since": None}


def _send_alert(subject: str, body: str) -> None:
    """Manda para o Slack (principal) e/ou e-mail (opcional). Nunca levanta excecao."""
    try:
        webhook = config.get_slack_webhook()
    except Exception as e:
        webhook = ""
        log(f"  [alerta] nao foi possivel ler o webhook do Slack: {e}")
    if webhook:
        try:
            mencoes = " ".join(f"<@{u}>" for u in config.SLACK_MENTION_IDS)
            texto = f"*{subject}*" + (f" {mencoes}" if mencoes else "") + f"\n{body}"
            r = requests.post(webhook, json={"text": texto}, timeout=15)
            r.raise_for_status()
            log("  [alerta] enviado ao Slack")
        except Exception as e:
            log(f"  [alerta] falha ao enviar ao Slack: {type(e).__name__}")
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
    if not webhook and not (config.GMAIL_USER and config.GMAIL_APP_PASSWORD):
        log("  [alerta] nenhum canal configurado (secret slack_webhook ausente) -- alerta nao enviado")


def _maybe_alert(run: dict) -> None:
    """Alerta so nas mudancas de estado, para nao mandar uma mensagem a cada 15 min:
    - primeira falha  -> alerta de falha
    - falha seguida   -> lembrete no maximo a cada ALERT_REPEAT_MINUTES
    - voltou a rodar  -> alerta de recuperacao
    Dry-runs nao geram alerta."""
    if run.get("dry_run") or run["status"] not in ("ok", "erro"):
        return
    st = _alert_state
    if st["failing"] is None:  # 1a rodada deste processo: herda o estado da ultima rodada real registrada
        anteriores = [r for r in (audit.list_runs(10) or []) if r["id"] != run["id"] and not r["dry_run"]
                      and r["status"] in ("ok", "erro")]
        st["failing"] = bool(anteriores and anteriores[0]["status"] == "erro")
    link = f"{config.APP_URL}/runs/{run['id']}"
    agora = time.time()
    if run["status"] == "erro":
        if not st["failing"]:
            st.update(failing=True, last_alert=agora, since=run["inicio"])
            _send_alert(":red_circle: Ingestão Benner Mercantil falhou",
                        f"Rodada #{run['id']} ({run['trigger']}) às {run['inicio'][11:16]}.\n"
                        f"Erro: {run['erro']}\nA tabela {config.LAKE_SCHEMA}.{config.LAKE_TABLE} não foi alterada.\n"
                        f"Log: {link}")
        elif agora - st["last_alert"] >= config.ALERT_REPEAT_MINUTES * 60:
            st["last_alert"] = agora
            desde = (st["since"] or "")[11:16]
            _send_alert(":large_orange_circle: Ingestão Benner Mercantil continua falhando",
                        f"Falhando desde {desde or 'a rodada anterior'}. Última: #{run['id']} às {run['inicio'][11:16]}.\n"
                        f"Erro: {run['erro']}\nLog: {link}")
    elif st["failing"]:
        st.update(failing=False, since=None)
        rs = run.get("resumo", {})
        _send_alert(":large_green_circle: Ingestão Benner Mercantil voltou a funcionar",
                    f"Rodada #{run['id']} às {run['inicio'][11:16]} concluída: "
                    f"{rs.get('novas', 0)} novas, {rs.get('alteradas', 0)} alteradas, {rs.get('deletadas', 0)} removidas.\n"
                    f"Log: {link}")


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
        except (psycopg2.OperationalError, psycopg2.InterfaceError) as e:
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
            try:
                _maybe_alert(run)
            except Exception as e:
                log(f"  [alerta] erro inesperado: {e}")
            run["log"] = list(lines)
    finally:
        run["fim"] = now().isoformat(timespec="seconds")
        run["duracao_s"] = round(time.monotonic() - t0)
        audit.finish_run(run)
        audit.prune(config.AUDIT_KEEP_RUNS)
        _run_lock.release()
    return run


def is_running() -> bool:
    return _run_lock.locked()
