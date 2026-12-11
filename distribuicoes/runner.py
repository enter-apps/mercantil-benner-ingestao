"""
Orquestra uma rodada de distribuicoes: Benner -> numeros do dia -> ai_deployment.

Numeros do resumo (os mesmos do drill):
  distribuicao_dia  pastas cadastradas hoje em escritorios da Enter
  distribuicao_mtd  pastas cadastradas no mes em escritorios da Enter
  sow_mtd           Enter no mes / total no mes, em %
"Hoje" e o dia em Brasilia, independente do fuso do Oracle do Benner.
"""

import threading
import time
import traceback
from collections import deque
from datetime import date

import requests

from . import DistribError, benner, config, store
from .log import capture, log, now

_run_lock = threading.Lock()
HISTORY: deque = deque(maxlen=50)
_counter = 0
_alert_state = {"failing": None, "last_alert": 0.0, "since": None, "nao_mapeados": None}
ALERT_REPEAT_S = 2 * 3600


def resumo_do_dia(rows: list[dict], hoje: date) -> dict:
    ini_mes = hoje.replace(day=1)
    dia_enter = dia_total = mtd_enter = mtd_total = 0
    por_escritorio: dict[str, int] = {}
    nao_mapeados = set()
    for r in rows:
        enter = r["grupo"] != config.GRUPO_FORA
        if enter and r["grupo"] not in config.ESCRITORIOS_ENTER:
            nao_mapeados.add(r["grupo"])
        if ini_mes <= r["data"] <= hoje:
            mtd_total += r["qtd"]
            if enter:
                mtd_enter += r["qtd"]
                por_escritorio[r["grupo"]] = por_escritorio.get(r["grupo"], 0) + r["qtd"]
        if r["data"] == hoje:
            dia_total += r["qtd"]
            if enter:
                dia_enter += r["qtd"]
    return {
        "data_referencia": hoje.isoformat(),
        "distribuicao_dia": dia_enter,
        "total_dia": dia_total,
        "distribuicao_mtd": mtd_enter,
        "total_mtd": mtd_total,
        "sow_mtd": round(mtd_enter * 100 / mtd_total, 2) if mtd_total else None,
        "mtd_por_escritorio": dict(sorted(por_escritorio.items())),
        "enter_nao_mapeados": sorted(nao_mapeados),
    }


# -- Alertas ---------------------------------------------------------------------------

def send_alert(subject: str, body: str) -> bool:
    try:
        webhook = benner.slack_webhook()
    except Exception as e:
        log(f"  [alerta] nao foi possivel ler o webhook do Slack: {e}")
        return False
    if not webhook:
        log("  [alerta] secret slack_webhook ausente -- alerta nao enviado")
        return False
    try:
        mencoes = " ".join(f"<@{u}>" for u in config.SLACK_MENTION_IDS)
        r = requests.post(webhook, json={"text": f"*{subject}* {mencoes}\n{body}"}, timeout=15)
        r.raise_for_status()
        log("  [alerta] enviado ao Slack")
        return True
    except Exception as e:
        log(f"  [alerta] falha ao enviar ao Slack: {type(e).__name__}")
        return False


def _maybe_alert(run: dict) -> None:
    """Slack so quando o estado muda. Dry-run nao alerta."""
    if run.get("dry_run") or run["status"] not in ("ok", "erro"):
        return
    st = _alert_state
    if st["failing"] is None:  # 1a rodada do processo: herda o estado da ultima rodada real
        anteriores = [r for r in (store.list_runs(10) or []) if r["id"] != run["id"]
                      and not r["dry_run"] and r["status"] in ("ok", "erro")]
        st["failing"] = bool(anteriores and anteriores[0]["status"] == "erro")
        ok_ant = next((r for r in anteriores if r["status"] == "ok"), None)
        st["nao_mapeados"] = (ok_ant or {}).get("resumo", {}).get("enter_nao_mapeados", [])
    link = f"{config.APP_URL}/distribuicoes/runs/{run['id']}"
    agora = time.time()
    hora = run["inicio"][11:16]
    if run["status"] == "erro":
        if not st["failing"]:
            st.update(failing=True, last_alert=agora, since=run["inicio"])
            send_alert(":red_circle: Distribuições e SoW Mercantil falhou",
                       f"Rodada #{run['id']} ({run['trigger']}) às {hora}.\nErro: {run['erro']}\n"
                       f"A tabela {config.table_fq()} não foi alterada.\nLog: {link}")
        elif agora - st["last_alert"] >= ALERT_REPEAT_S:
            st["last_alert"] = agora
            send_alert(":large_orange_circle: Distribuições e SoW Mercantil continua falhando",
                       f"Falhando desde {(st['since'] or '')[11:16]}. Última: #{run['id']} às {hora}.\n"
                       f"Erro: {run['erro']}\nLog: {link}")
        return
    rs = run.get("resumo", {})
    if st["failing"]:
        st.update(failing=False, since=None)
        send_alert(":large_green_circle: Distribuições e SoW Mercantil voltou a funcionar",
                   f"Rodada #{run['id']} às {hora}: distribuição do dia {rs.get('distribuicao_dia')}, "
                   f"MTD {rs.get('distribuicao_mtd')}, SoW {rs.get('sow_mtd')}%.\nLog: {link}")
    novos = sorted(set(rs.get("enter_nao_mapeados", [])) - set(st["nao_mapeados"] or []))
    st["nao_mapeados"] = rs.get("enter_nao_mapeados", [])
    if novos:
        send_alert(":warning: Escritório da Enter novo no Benner",
                   f"{', '.join(novos)} apareceu com cadastros e já entra na distribuição da Enter. "
                   "Se for mesmo da Enter, inclua em DISTRIB_ESCRITORIOS_ENTER (e no PROJECT_ID_MAP da ingestão).\n"
                   f"Log: {link}")


# -- Rodada -----------------------------------------------------------------------------

def run(trigger: str = "manual", dry_run: bool = False) -> dict:
    """Nunca levanta excecao: devolve o registro da rodada."""
    global _counter
    if not _run_lock.acquire(blocking=False):
        log("Ja existe uma rodada de distribuicoes em andamento -- ignorando este disparo.")
        return {"status": "ignorada"}
    inicio = now()
    db_id = store.start_run(trigger, dry_run, inicio.isoformat(timespec="seconds"))
    if db_id is None:
        _counter += 1
    rec = {"id": db_id if db_id is not None else _counter, "db": db_id is not None, "trigger": trigger,
           "dry_run": dry_run, "inicio": inicio.isoformat(timespec="seconds"), "fim": None,
           "status": "rodando", "resumo": {}, "erro": None, "log": []}
    HISTORY.appendleft(rec)
    t0 = time.monotonic()
    try:
        with capture() as lines:
            rec["log"] = lines
            log(f"Iniciando rodada de distribuicoes #{rec['id']} ({trigger}{', dry-run' if dry_run else ''})")
            try:
                hoje = inicio.date()
                log("-------- 1. Consulta Benner --------")
                rows = benner.fetch()
                log("-------- 2. Números do dia --------")
                rs = resumo_do_dia(rows, hoje)
                log(f"  Distribuição do dia ({hoje:%d/%m}): {rs['distribuicao_dia']} Enter de {rs['total_dia']} no total")
                log(f"  Distribuição MTD: {rs['distribuicao_mtd']} Enter de {rs['total_mtd']} no total")
                log(f"  SoW MTD: {rs['sow_mtd']}%")
                for g, q in rs["mtd_por_escritorio"].items():
                    log(f"    {g}: {q}")
                if rs["enter_nao_mapeados"]:
                    log(f"  ATENCAO: escritorio(s) da Enter fora da lista conhecida: {', '.join(rs['enter_nao_mapeados'])}")
                if rs["total_mtd"] == 0 and hoje.day > 3:
                    raise DistribError(f"Nenhuma pasta cadastrada no mes ate {hoje:%d/%m}: resposta do Benner suspeita.")
                rec["resumo"] = rs
                log("-------- 3. Escrita no ai_deployment --------")
                store.ensure_tables()
                rec["resumo"].update(store.write(rows, rec["id"] if rec["db"] else None, hoje, dry_run))
                rec["status"] = "ok"
                log("Rodada concluida" + (" (Dry-run: nada foi gravado)." if dry_run else "."))
            except Exception as e:
                rec["status"] = "erro"
                rec["erro"] = str(e) if isinstance(e, DistribError) else f"{type(e).__name__}: {e}"
                log(f"ERRO: {rec['erro']}")
                if not isinstance(e, DistribError):
                    log(traceback.format_exc())
            try:
                _maybe_alert(rec)
            except Exception as e:
                log(f"  [alerta] erro inesperado: {e}")
            rec["log"] = list(lines)
    finally:
        rec["fim"] = now().isoformat(timespec="seconds")
        rec["duracao_s"] = round(time.monotonic() - t0)
        store.finish_run(rec)
        store.prune(config.AUDIT_KEEP_RUNS)
        _run_lock.release()
    return rec


def is_running() -> bool:
    return _run_lock.locked()
