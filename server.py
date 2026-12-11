"""
Ponto de entrada no Railway (servico "web").

- Agenda as rodadas (seg 07h -> sex 22h, a cada RUN_INTERVAL_MINUTES).
- Serve uma pagina de status no padrao visual da Enter, com o historico das
  rodadas, o log de cada uma e botoes para rodar manualmente (normal ou dry-run).
- O acesso a pagina e controlado pelo Railway/Control Room (login Google da Enter).

Rotas:
  GET  /               pagina de status
  GET  /health         healthcheck (JSON); /status/200 e o caminho padrao do Control Room
  GET  /runs/<id>      detalhe de uma rodada (log)
  GET  /runs/<id>.txt  log puro em texto (download)
  GET  /runs/<id>/delta.csv  processos inseridos/alterados/removidos na rodada (download)
  POST /run            dispara uma rodada agora (?dry_run=1 para nao gravar)
  POST /alert/test     manda uma mensagem de teste para o canal de alertas do Slack
  /distribuicoes...    pagina da rotina de distribuicoes e SoW (BERG-88), que e
                       separada da ingestao: pacote `distribuicoes`, agenda propria.
"""

import csv
import html
import io
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import distribuicoes.config as dconfig
from distribuicoes import runner as druner, schedule as dschedule, web as dweb
from pipeline import audit, config, runner, schedule
from pipeline.log import capture, now
from pipeline.sources import backend_name

_next_run = {"at": None}
_started_at = now()


def scheduler_loop() -> None:
    audit.mark_interrupted()
    if config.RUN_ON_START:
        runner.run_pipeline(trigger="startup")
    while True:
        nxt = schedule.next_run_after(now())
        _next_run["at"] = nxt
        while now() < nxt:
            time.sleep(min(20, max(1, (nxt - now()).total_seconds())))
        if config.SCHEDULE_ENABLED:
            runner.run_pipeline(trigger="agendado")


# -- Visual (Design System Enter: Noto Serif + Geist, laranja #FFAE35) -------------------

ENTER_LOGO = (
    '<svg class="logo" viewBox="0 0 540 100" role="img" aria-label="Enter">'
    '<path d="M363.827 99.5207V0H404.5C422.124 0 434.327 11.3738 434.327 27.0128C434.327 39.8083 427.547 49.3338 418.735 52.1772C429.581 52.1772 432.97 56.158 432.97 66.1101V99.5207H419.413V69.6644C419.413 61.845 417.379 59.7124 409.922 59.7124H377.385V99.5207H363.827ZM377.385 46.9169H402.467C413.989 46.9169 420.769 39.0974 420.769 29.1454C420.769 18.4824 413.989 12.7955 402.467 12.7955H377.385V46.9169Z"/>'
    '<path d="M275.386 99.5207V0H344.529V12.7955H288.943V41.9408H336.395V54.7364H288.943V86.7251H345.885V99.5207H275.386Z"/>'
    '<path d="M213.457 99.5207V12.7955H179.562V0H260.907V12.7955H227.014V99.5207H213.457Z"/>'
    '<path d="M88.4414 99.5207V0H107.422L151.483 82.3178V0H165.041V99.5207H146.061L101.999 17.2029V99.5207H88.4414Z"/>'
    '<path d="M0 99.5207V0H69.1431V12.7955H13.5574V41.9408H61.0086V54.7364H13.5574V86.7251H70.4988V99.5207H0Z"/>'
    '<path class="sq" d="M538.047 0H485.118C484.502 0 484.003 0.523628 484.003 1.16956V54.4004C484.003 55.0463 483.503 55.5699 482.888 55.5699H455.25C454.635 55.5699 454.135 56.0935 454.135 56.7394V98.3511C454.135 98.997 454.635 99.5206 455.25 99.5206H538.047C538.663 99.5206 539.162 98.997 539.162 98.3511V1.16956C539.162 0.523628 538.663 0 538.047 0Z"/>'
    "</svg>"
)

FAVICON = (
    "data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'%3E"
    "%3Crect width='32' height='32' rx='7' fill='%23111113'/%3E"
    "%3Cpath d='M18 7h7v18H8v-8h10z' fill='%23FFAE35'/%3E%3C/svg%3E"
)

CSS = """
:root{
  --orange:#FFAE35; --black:#111113;
  --bg:#FFFFFF; --bg-2:#F6F5F2; --line:#E6E3DD; --fg:#111113; --fg-2:#55524C; --mute:#8E8B84; --accent-ink:#B76B00;
  --ok:#1F7A4D; --ok-bg:#E7F3EC; --err:#B42318; --err-bg:#FDECEA; --run-bg:#FFF3DF;
  --display:'Noto Serif', Georgia, serif; --body:'Geist','Helvetica Neue',Arial,sans-serif;
  color-scheme:light;
}
@media (prefers-color-scheme: dark){:root{
  --bg:#0F0F11; --bg-2:#1A1A1D; --line:#2C2B2F; --fg:#F5F3EF; --fg-2:#B5B1A9; --mute:#7F7C76; --accent-ink:#FFAE35;
  --ok:#6FCF97; --ok-bg:#16291F; --err:#FF8A80; --err-bg:#2E1715; --run-bg:#2B2213; color-scheme:dark}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);font-family:var(--body);font-size:15px;line-height:1.55;-webkit-font-smoothing:antialiased}
.wrap{max-width:1120px;margin:0 auto;padding:28px 24px 96px}
.top{display:flex;justify-content:space-between;align-items:center;gap:16px;padding-bottom:18px;border-bottom:1px solid var(--line)}
.logo{height:18px;width:auto;fill:var(--fg);display:block}
.logo .sq{fill:var(--orange)}
.crumb{font-size:13px;color:var(--mute)}
.crumb a{color:inherit;text-decoration:none;border-bottom:1px solid var(--line)}
h1,h2,h3{font-family:var(--display);font-weight:400;letter-spacing:-.015em;margin:0}
h1{font-size:clamp(34px,5vw,52px);line-height:1.05;font-weight:300}
h2{font-size:26px;line-height:1.15}
.dotend{display:inline-block;width:.16em;height:.16em;border-radius:50%;background:var(--orange);margin-left:.06em}
.label{display:inline-flex;align-items:center;gap:10px;font-size:12px;font-weight:500;letter-spacing:.14em;text-transform:uppercase;color:var(--fg-2)}
.label::before{content:"";width:8px;height:8px;border-radius:50%;background:var(--orange)}
.hero{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:24px;align-items:end;padding:44px 0 36px}
.hero p{margin:12px 0 0;color:var(--fg-2);max-width:640px}
.hero code{font-family:var(--body);font-size:14px;background:var(--bg-2);border-radius:6px;padding:2px 7px;color:var(--fg)}
.actions{display:flex;gap:10px;flex-wrap:wrap}
.btn{all:unset;cursor:pointer;display:inline-flex;align-items:center;gap:8px;font-size:14px;font-weight:500;border-radius:999px;padding:10px 18px;border:1px solid var(--line);color:var(--fg);background:var(--bg);transition:border-color .15s,opacity .15s}
.btn:hover{border-color:var(--fg-2)}
.btn.solid{background:var(--fg);color:var(--bg);border-color:var(--fg)}
.btn.solid:hover{opacity:.88}
.btn[disabled]{opacity:.45;cursor:not-allowed}
.btn:focus-visible{outline:2px solid var(--orange);outline-offset:2px}
.cards{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:14px}
.card{border:1px solid var(--line);border-radius:16px;padding:18px 20px;display:grid;gap:6px;min-width:0}
.card b{font-size:12px;font-weight:500;letter-spacing:.08em;text-transform:uppercase;color:var(--mute)}
.card .v{font-family:var(--display);font-weight:300;font-size:28px;line-height:1.1;font-variant-numeric:tabular-nums;overflow-wrap:anywhere}
.card .s{font-size:13px;color:var(--fg-2)}
.live{display:inline-flex;align-items:center;gap:10px}
.live i{width:10px;height:10px;border-radius:50%;background:var(--mute);flex:none}
.live.on i{background:var(--orange);box-shadow:0 0 0 0 rgba(255,174,53,.6);animation:pulse 1.6s infinite}
@keyframes pulse{70%{box-shadow:0 0 0 10px rgba(255,174,53,0)}100%{box-shadow:0 0 0 0 rgba(255,174,53,0)}}
section{margin-top:44px;display:grid;gap:18px}
.kpis{display:grid;grid-template-columns:repeat(5,minmax(0,1fr));border-top:1px solid var(--fg)}
.kpi{padding:18px 18px 18px 0;border-bottom:1px solid var(--line);display:grid;gap:4px}
.kpi .v{font-family:var(--display);font-weight:300;font-size:40px;line-height:1;font-variant-numeric:tabular-nums}
.kpi.accent .v{color:var(--accent-ink)}
.kpi h4{margin:0;font-size:13px;font-weight:500;color:var(--fg-2)}
.sub{font-size:14px;color:var(--fg-2);margin:0}
.tbl-wrap{overflow-x:auto}
table{width:100%;border-collapse:collapse;font-size:14px;min-width:720px}
th{text-align:left;font-weight:500;color:var(--mute);padding:10px 14px 10px 0;border-bottom:1px solid var(--fg);white-space:nowrap}
td{padding:13px 14px 13px 0;border-bottom:1px solid var(--line);color:var(--fg-2);vertical-align:top}
td.id a{color:var(--fg);font-weight:600;text-decoration:none}
td.id a:hover{text-decoration:underline}
td.num{font-variant-numeric:tabular-nums;white-space:nowrap}
tr.err td.msg{color:var(--err)}
.pill{display:inline-flex;align-items:center;gap:6px;font-size:12px;font-weight:600;border-radius:999px;padding:3px 10px;white-space:nowrap}
.pill.ok{background:var(--ok-bg);color:var(--ok)}
.pill.erro{background:var(--err-bg);color:var(--err)}
.pill.rodando{background:var(--run-bg);color:var(--accent-ink)}
.pill.dry{background:var(--bg-2);color:var(--fg-2);font-weight:500}
.pill.interrompida{background:var(--bg-2);color:var(--fg-2)}
td.aud a{color:var(--fg-2);text-decoration:none;border-bottom:1px solid var(--line);margin-right:10px;white-space:nowrap}
td.aud a:hover{color:var(--fg);border-color:var(--fg-2)}
.note{font-size:13px;color:var(--mute);margin:0}
.tables{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:14px}
.tcard{border:1px solid var(--line);border-radius:16px;padding:18px 20px;display:grid;gap:8px;align-content:start;min-width:0}
.tcard.main{border-color:var(--fg)}
.tcard code{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:12.5px;background:var(--bg-2);border-radius:6px;padding:4px 8px;overflow-wrap:anywhere;color:var(--fg);user-select:all}
.tcard b{font-size:12px;font-weight:500;letter-spacing:.08em;text-transform:uppercase;color:var(--mute)}
.tcard p{margin:0;font-size:14px;color:var(--fg-2)}
@media (max-width:860px){.tables{grid-template-columns:1fr}}
.dtbl td{padding:8px 14px 8px 0;font-size:13px}
.dtbl td.cols{color:var(--fg-2);overflow-wrap:anywhere}
.nav{display:flex;gap:18px;font-size:13px}
.nav a{color:var(--mute);text-decoration:none;padding-bottom:2px;border-bottom:1px solid transparent}
.nav a.on{color:var(--fg);border-color:var(--orange)}
.empty{padding:28px 0;color:var(--mute);border-bottom:1px solid var(--line)}
.alert{border:1px solid var(--line);border-left:4px solid var(--err);background:var(--err-bg);border-radius:12px;padding:14px 18px;color:var(--fg)}
.alert b{display:block;margin-bottom:2px}
.alert a{color:inherit;font-weight:600}
.log{background:var(--bg-2);border-radius:14px;padding:18px 20px;font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:13px;line-height:1.6;white-space:pre-wrap;overflow-wrap:anywhere;color:var(--fg);max-height:70vh;overflow:auto}
.log .e{color:var(--err);font-weight:600}
.log .st{color:var(--accent-ink);font-weight:600}
.meta{display:flex;flex-wrap:wrap;gap:10px 28px;font-size:14px;color:var(--fg-2)}
.meta b{color:var(--fg);font-weight:600;margin-right:6px}
footer{margin-top:56px;padding-top:18px;border-top:1px solid var(--line);font-size:13px;color:var(--mute);display:flex;justify-content:space-between;gap:16px;flex-wrap:wrap}
@media (max-width:860px){.cards{grid-template-columns:repeat(2,minmax(0,1fr))}.kpis{grid-template-columns:repeat(2,minmax(0,1fr))}.hero{grid-template-columns:1fr}}
@media (prefers-reduced-motion:reduce){*{animation:none!important;transition:none!important}}
"""

PILL_LABEL = {"ok": "Concluída", "erro": "Erro", "rodando": "Rodando", "interrompida": "Interrompida"}
TRIGGER_LABEL = {"agendado": "Agendada", "manual": "Manual", "cli": "Terminal", "startup": "Ao iniciar"}


def _fmt_dt(iso: str | None) -> str:
    if not iso:
        return "-"
    return f"{iso[8:10]}/{iso[5:7]} {iso[11:16]}"


def _fmt_dur(s) -> str:
    if s is None or s == "":
        return "-"
    s = int(s)
    return f"{s // 60}min {s % 60:02d}s" if s >= 60 else f"{s}s"


def _n(v) -> str:
    if isinstance(v, bool):
        return "Sim" if v else "Não"
    return f"{v:,}".replace(",", ".") if isinstance(v, int) else html.escape(str(v))


def _page(title: str, body: str, refresh: bool = False, area: str = "ingestao") -> str:
    if area == "distribuicoes":
        rodape = (f'<span>Rotina BERG-88 · Benner &rarr; <code style="font-family:inherit">{html.escape(dconfig.table_fq())}</code></span>'
                  f'<span>No ar desde {_started_at:%d/%m %H:%M} · horário de Brasília</span>')
    else:
        rodape = (f'<span>Rotina BERG-52 · Benner &rarr; <code style="font-family:inherit">{html.escape(config.LAKE_SCHEMA)}.{html.escape(config.LAKE_TABLE)}</code></span>'
                  f'<span>No ar desde {_started_at:%d/%m %H:%M} · horário de Brasília · '
                  '<form method="post" action="/alert/test" style="display:inline"><button style="all:unset;cursor:pointer;border-bottom:1px solid var(--line)">Testar alerta no Slack</button></form></span>')
    nav = (f'<nav class="nav"><a href="/" class="{"on" if area == "ingestao" else ""}">Ingestão da carteira</a>'
           f'<a href="/distribuicoes" class="{"on" if area == "distribuicoes" else ""}">Distribuições e SoW</a></nav>')
    meta_refresh = '<meta http-equiv="refresh" content="8">' if refresh else ""
    return f"""<!DOCTYPE html><html lang="pt-BR"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">{meta_refresh}
<title>{html.escape(title)}</title><link rel="icon" href="{FAVICON}">
<link rel="preconnect" href="https://fonts.googleapis.com"><link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Geist:wght@300;400;500;600&family=Noto+Serif:ital,wght@0,300;0,400;1,300&display=swap">
<style>{CSS}</style></head><body><div class="wrap">
<header class="top"><a href="/" aria-label="Início">{ENTER_LOGO}</a>{nav}<span class="crumb">Mercantil · Acompanhamento processual</span></header>
{body}
<footer>{rodape}</footer>
</div></body></html>"""


def _status_pill(r) -> str:
    st = r["status"]
    out = f'<span class="pill {st}">{PILL_LABEL.get(st, st)}</span>'
    if r.get("dry_run"):
        out += ' <span class="pill dry">Dry-run</span>'
    return out


def _runs_for_page():
    runs = audit.list_runs(config.AUDIT_KEEP_RUNS)
    return (runs, True) if runs is not None else (list(runner.HISTORY), False)


def _tables_section(last_ok) -> str:
    """As tabelas que a rotina escreve no ai_deployment, para saber onde consultar."""
    principal = f"{config.LAKE_SCHEMA}.{config.LAKE_TABLE}"
    runs_t, delta_t = audit.table_names()
    linhas = _n(last_ok["resumo"]["linhas_finais"]) if last_ok and "linhas_finais" in last_ok.get("resumo", {}) else None
    cards = [
        ("main", "Dados", principal,
         "A carteira do Benner cruzada com casos e tarefas da Enter: uma linha por processo. É a base dos painéis."
         + (f" Hoje com {linhas} linhas." if linhas else "")),
        ("", "Auditoria · rodadas", runs_t,
         f"Uma linha por rodada: início, fim, status, resumo e log completo. Guarda as últimas {config.AUDIT_KEEP_RUNS}."),
        ("", "Auditoria · mudanças", delta_t,
         "Uma linha por processo inserido, alterado ou removido em cada rodada, com as colunas que mudaram."),
    ]
    html_cards = "".join(
        f'<div class="tcard {cls}"><b>{html.escape(rot)}</b><code>{html.escape(nome)}</code><p>{html.escape(desc)}</p></div>'
        for cls, rot, nome, desc in cards)
    return (f'<section><div><span class="label">Onde ficam os dados</span>'
            f'<p class="sub" style="margin-top:8px">Tabelas que esta rotina escreve no banco talisman-prod, consultáveis no Metabase.</p></div>'
            f'<div class="tables">{html_cards}</div></section>')


def _render_index() -> str:
    runs, persistente = _runs_for_page()
    running = runner.is_running()
    nxt = _next_run["at"]
    last = runs[0] if runs else None
    last_ok = next((r for r in runs if r["status"] == "ok" and "novas" in r.get("resumo", {})), None)

    agenda_v = f"A cada {config.RUN_INTERVAL_MINUTES} min" if config.SCHEDULE_ENABLED else "Desligada"
    agenda_s = (f"Seg a sex, {config.RUN_START_HOUR:02d}h às {config.RUN_END_HOUR:02d}h") if config.SCHEDULE_ENABLED else "Só rodadas manuais (SCHEDULE_ENABLED=false)"
    prox_v = f"{nxt:%H:%M}" if (nxt and config.SCHEDULE_ENABLED) else "-"
    prox_s = f"{nxt:%d/%m}" if (nxt and config.SCHEDULE_ENABLED) else "Agenda desligada"
    ult_v = PILL_LABEL.get(last["status"], "-") if last else "-"
    ult_s = (f"#{last['id']} · {_fmt_dt(last['inicio'])} · {_fmt_dur(last.get('duracao_s'))}") if last else "Nenhuma desde o último deploy"

    cards = f"""<div class="cards">
 <div class="card"><b>Estado</b><span class="v live{' on' if running else ''}"><i></i>{'Rodando' if running else 'Ocioso'}</span><span class="s">Fonte Enter: {html.escape(backend_name().split(' (')[0])}</span></div>
 <div class="card"><b>Próxima rodada</b><span class="v">{prox_v}</span><span class="s">{prox_s}</span></div>
 <div class="card"><b>Agenda</b><span class="v">{agenda_v}</span><span class="s">{agenda_s}</span></div>
 <div class="card"><b>Última rodada</b><span class="v">{ult_v}</span><span class="s">{html.escape(ult_s)}</span></div>
</div>"""

    alert = ""
    if last and last["status"] == "erro":
        alert = (f'<div class="alert"><b>A última rodada falhou</b>{html.escape(last["erro"] or "")} '
                 f'· <a href="/runs/{last["id"]}">ver log</a></div>')

    kpis = ""
    if last_ok:
        rs = last_ok["resumo"]
        tag = " (dry-run, nada gravado)" if last_ok.get("dry_run") else ""
        kpis = f"""<section><div><span class="label">Última carga concluída</span>
 <p class="sub" style="margin-top:8px">Rodada #{last_ok['id']} · {_fmt_dt(last_ok['inicio'])}{tag}</p></div>
 <div class="kpis">
  <div class="kpi"><span class="v">{_n(rs.get('casos_benner', '-'))}</span><h4>Casos no Benner</h4></div>
  <div class="kpi accent"><span class="v">{_n(rs.get('linhas_finais', '-'))}</span><h4>Linhas na tabela</h4></div>
  <div class="kpi"><span class="v">{_n(rs.get('novas', '-'))}</span><h4>Novas</h4></div>
  <div class="kpi"><span class="v">{_n(rs.get('alteradas', '-'))}</span><h4>Alteradas</h4></div>
  <div class="kpi"><span class="v">{_n(rs.get('deletadas', '-'))}</span><h4>Removidas</h4></div>
 </div></section>"""

    rows = []
    for r in runs:
        rs = r.get("resumo", {})
        if r["status"] in ("erro", "interrompida"):
            msg = html.escape(r["erro"] or "")
        elif "novas" in rs:
            msg = (f"{_n(rs['novas'])} novas · {_n(rs['alteradas'])} alteradas · {_n(rs['deletadas'])} removidas"
                   + (" · carga cheia" if rs.get("carga_cheia") else ""))
        elif r["status"] == "rodando":
            msg = "Em andamento..."
        else:
            msg = "-"
        rows.append(
            f'<tr class="{r["status"]}"><td class="id"><a href="/runs/{r["id"]}">#{r["id"]}</a></td>'
            f'<td class="num">{_fmt_dt(r["inicio"])}</td><td>{TRIGGER_LABEL.get(r["trigger"], r["trigger"])}</td>'
            f'<td>{_status_pill(r)}</td><td class="num">{_fmt_dur(r.get("duracao_s"))}</td>'
            f'<td class="msg">{msg}</td>'
            f'<td class="aud"><a href="/runs/{r["id"]}">Ver</a><a href="/runs/{r["id"]}.txt">Log</a>'
            + (f'<a href="/runs/{r["id"]}/delta.csv">Delta</a>' if persistente else "")
            + '</td></tr>'
        )
    table = (f'<div class="tbl-wrap"><table><thead><tr><th>#</th><th>Início</th><th>Disparo</th><th>Status</th>'
             f'<th>Duração</th><th>Resultado</th><th>Auditoria</th></tr></thead><tbody>{"".join(rows)}</tbody></table></div>'
             if rows else '<div class="empty">Nenhuma rodada registrada ainda.</div>')
    runs_t, delta_t = audit.table_names()
    if persistente:
        total = audit.count_runs()
        nota = (f'<p class="note">Mostrando as últimas {len(runs)} de {_n(total) if total is not None else "-"} rodadas guardadas. '
                f'Mais antigas que as últimas {config.AUDIT_KEEP_RUNS} são apagadas.</p>')
    else:
        nota = (f'<p class="note">Auditoria persistente indisponível ({html.escape(audit.motivo_indisponivel() or "sem acesso ao banco")}). '
                'O histórico abaixo é só desta execução do serviço e zera a cada deploy.</p>')

    dis = " disabled" if running else ""
    body = f"""<div class="hero"><div><span class="label">Rotina de ingestão</span>
 <h1 style="margin-top:14px">Benner &rarr; ai_deployment<span class="dotend"></span></h1>
 <p>Carteira do Banco Mercantil no Benner cruzada com casos e tarefas da Enter, gravada em <code>{html.escape(config.LAKE_SCHEMA)}.{html.escape(config.LAKE_TABLE)}</code>.</p></div>
 <div class="actions">
  <form method="post" action="/run?dry_run=1"><button class="btn"{dis} title="Roda tudo e desfaz no fim, sem gravar">Dry-run</button></form>
  <form method="post" action="/run" onsubmit="return confirm('Rodar agora e gravar na tabela?')"><button class="btn solid"{dis}>Rodar agora</button></form>
 </div></div>
{cards}
{('<section>' + alert + '</section>') if alert else ''}
{kpis}
{_tables_section(last_ok)}
<section><div><span class="label">Histórico e auditoria</span></div>{nota}{table}</section>"""
    return _page("Mercantil · Ingestão Benner", body, refresh=running)


def _render_run(run, delta_rows=None) -> str:
    lines = []
    for ln in run["log"]:
        e = html.escape(ln)
        if "ERRO" in ln or "Traceback" in ln:
            e = f'<span class="e">{e}</span>'
        elif "-------- STEP" in ln:
            e = f'<span class="st">{e}</span>'
        lines.append(e)
    rs = run.get("resumo", {})
    labels = [("casos_benner", "Casos no Benner"), ("linhas_finais", "Linhas na tabela"), ("novas", "Novas"),
              ("alteradas", "Alteradas"), ("deletadas", "Removidas"), ("carga_cheia", "Carga cheia")]
    resumo = "".join(f'<div class="kpi"><span class="v" style="font-size:30px">{_n(rs[k])}</span><h4>{t}</h4></div>'
                     for k, t in labels if k in rs)
    erro = (f'<div class="alert"><b>Erro</b>{html.escape(run["erro"])}</div>' if run.get("erro") else "")
    delta_btn = (f'<a class="btn solid" href="/runs/{run["id"]}/delta.csv">Baixar delta (.csv)</a>' if run.get("db") else "")
    delta_html = ""
    if delta_rows:
        cont = {}
        for _, a, _ in delta_rows:
            cont[a] = cont.get(a, 0) + 1
        resumo_d = " · ".join(f"{_n(v)} {k.lower()}s" for k, v in cont.items())
        linhas = "".join(
            f'<tr><td class="num">{html.escape(k)}</td><td>{html.escape(a.title())}</td>'
            f'<td class="cols">{html.escape(c.replace(",", ", "))}</td></tr>'
            for k, a, c in delta_rows[:300])
        mais = (f'<p class="note">Mostrando 300 de {_n(len(delta_rows))}. O arquivo .csv traz todos.</p>'
                if len(delta_rows) > 300 else "")
        titulo = "Processos que mudaram" + (" (simulação, nada foi gravado)" if run.get("dry_run") else "")
        delta_html = (f'<section><div><span class="label">{titulo}</span>'
                      f'<p class="sub" style="margin-top:8px">{resumo_d}</p></div>'
                      f'<div class="tbl-wrap"><table class="dtbl"><thead><tr><th>Processo</th><th>Ação</th>'
                      f'<th>Colunas alteradas</th></tr></thead><tbody>{linhas}</tbody></table></div>{mais}</section>')
    body = f"""<div class="hero" style="padding-bottom:24px"><div><span class="label"><a href="/" style="color:inherit;text-decoration:none">&larr; Histórico</a></span>
 <h1 style="margin-top:14px">Rodada #{run['id']}<span class="dotend"></span></h1></div>
 <div class="actions"><a class="btn" href="/runs/{run['id']}.txt">Baixar log (.txt)</a>{delta_btn}</div></div>
<div class="meta"><span>{_status_pill(run)}</span><span><b>Disparo</b>{TRIGGER_LABEL.get(run['trigger'], run['trigger'])}</span>
<span><b>Início</b>{_fmt_dt(run['inicio'])}</span><span><b>Fim</b>{_fmt_dt(run.get('fim'))}</span><span><b>Duração</b>{_fmt_dur(run.get('duracao_s'))}</span></div>
{('<section>' + erro + '</section>') if erro else ''}
{('<section><div class="kpis" style="grid-template-columns:repeat(6,minmax(0,1fr))">' + resumo + '</div></section>') if resumo else ''}
{delta_html}
<section><div><span class="label">Log</span></div><div class="log">{chr(10).join(lines) or 'Sem linhas de log.'}</div></section>"""
    return _page(f"Rodada #{run['id']} · Mercantil", body, refresh=run["status"] == "rodando")


class Handler(BaseHTTPRequestHandler):
    def _send(self, code: int, body: str, ctype: str = "text/html; charset=utf-8") -> None:
        data = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _find_run(self, rid: int):
        # rodada em andamento neste processo tem o log ao vivo; o resto vem da auditoria
        live = next((r for r in runner.HISTORY if r["id"] == rid and r["status"] == "rodando"), None)
        return live or audit.get_run(rid) or next((r for r in runner.HISTORY if r["id"] == rid), None)

    def _download(self, body: str, filename: str, ctype: str) -> None:
        data = body.encode("utf-8-sig" if ctype.startswith("text/csv") else "utf-8")
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _distrib_get(self, path: str):
        page = lambda t, b, refresh=False: _page(t, b, refresh, area="distribuicoes")
        if path in ("/distribuicoes", "/distribuicoes/"):
            return self._send(200, dweb.render_index(page))
        tail = path.rsplit("/", 1)[1]
        as_text = tail.endswith(".txt")
        try:
            rid = int(tail[:-4] if as_text else tail)
        except ValueError:
            return self._send(404, "not found", "text/plain")
        run = dweb.find_run(rid)
        if not run:
            return self._send(404, page("Rodada não encontrada", '<div class="hero"><div><h1>Rodada não encontrada<span class="dotend"></span></h1>'
                              '<p><a href="/distribuicoes">Voltar</a></p></div></div>'))
        if as_text:
            return self._download("\n".join(run["log"]), f"mercantil_distribuicoes_rodada_{rid}.txt", "text/plain; charset=utf-8")
        self._send(200, dweb.render_run(page, run))

    def do_GET(self):
        path = urlparse(self.path).path
        if path.startswith("/distribuicoes"):
            return self._distrib_get(path)
        if path in ("/health", "/status/200"):
            last = runner.HISTORY[0] if runner.HISTORY else None
            self._send(200, json.dumps({
                "ok": True, "running": runner.is_running(),
                "last_status": last["status"] if last else None,
            }), "application/json")
        elif path == "/":
            self._send(200, _render_index())
        elif path.startswith("/runs/") and path.endswith("/delta.csv"):
            try:
                rid = int(path.split("/")[2])
            except ValueError:
                return self._send(404, "not found", "text/plain")
            buf = io.StringIO()
            w = csv.writer(buf, delimiter=";")
            w.writerow(["numerodistribuicao", "acao", "colunas_alteradas"])
            w.writerows(audit.get_delta(rid))
            self._download(buf.getvalue(), f"mercantil_delta_rodada_{rid}.csv", "text/csv; charset=utf-8")
        elif path.startswith("/runs/"):
            tail = path.rsplit("/", 1)[1]
            as_text = tail.endswith(".txt")
            try:
                rid = int(tail[:-4] if as_text else tail)
            except ValueError:
                return self._send(404, "not found", "text/plain")
            run = self._find_run(rid)
            if not run:
                return self._send(404, _page("Rodada não encontrada", '<div class="hero"><div><h1>Rodada não encontrada<span class="dotend"></span></h1>'
                                  '<p><a href="/">Voltar ao histórico</a></p></div></div>'))
            if as_text:
                return self._download("\n".join(run["log"]), f"mercantil_log_rodada_{rid}.txt", "text/plain; charset=utf-8")
            delta = audit.get_delta(rid) if run.get("db") and run["status"] != "rodando" else None
            self._send(200, _render_run(run, delta))
        else:
            self._send(404, "not found", "text/plain")

    def do_POST(self):
        url = urlparse(self.path)
        if url.path == "/distribuicoes/diagnostico":
            page = lambda t, b, refresh=False: _page(t, b, refresh, area="distribuicoes")
            return self._send(200, dweb.render_diagnostico(page))
        if url.path == "/distribuicoes/run":
            dry = parse_qs(url.query).get("dry_run", ["0"])[0] in ("1", "true")
            if not druner.is_running():
                threading.Thread(target=druner.run, kwargs={"trigger": "manual", "dry_run": dry}, daemon=True).start()
                time.sleep(0.5)
            self.send_response(303)
            self.send_header("Location", "/distribuicoes")
            self.end_headers()
            return
        if url.path == "/alert/test":
            with capture() as lines:
                runner._send_alert(":white_check_mark: Teste de alerta · Ingestão Benner Mercantil",
                                   f"Mensagem de teste disparada pela página de status às {now():%H:%M}. "
                                   "Se chegou, os alertas da rotina estão funcionando.\n"
                                   f"Página: {config.APP_URL}")
            ok = any("enviado ao Slack" in l for l in lines)
            titulo = "Alerta de teste enviado" if ok else "O alerta de teste não foi enviado"
            detalhe = ("Confira o canal de alertas no Slack." if ok else
                       "Veja o motivo abaixo. O mais comum é o secret slack_webhook sem acesso aprovado para o serviço web.")
            corpo = (f'<div class="hero"><div><span class="label"><a href="/" style="color:inherit;text-decoration:none">&larr; Voltar</a></span>'
                     f'<h1 style="margin-top:14px">{titulo}<span class="dotend"></span></h1><p>{detalhe}</p></div></div>'
                     f'<section><div class="log">{html.escape(chr(10).join(lines))}</div></section>')
            return self._send(200, _page("Teste de alerta", corpo))
        if url.path != "/run":
            return self._send(404, "not found", "text/plain")
        dry = parse_qs(url.query).get("dry_run", ["0"])[0] in ("1", "true")
        if not runner.is_running():
            threading.Thread(
                target=runner.run_pipeline, kwargs={"trigger": "manual", "dry_run": dry}, daemon=True
            ).start()
            time.sleep(0.5)
        self.send_response(303)
        self.send_header("Location", "/")
        self.end_headers()

    def log_message(self, fmt, *args):
        req = args[0] if args else ""
        if "/health" not in req and "/status/200" not in req:
            super().log_message(fmt, *args)


def main() -> None:
    threading.Thread(target=scheduler_loop, daemon=True).start()
    threading.Thread(target=dschedule.loop, daemon=True).start()  # distribuicoes (BERG-88), independente
    server = ThreadingHTTPServer(("0.0.0.0", config.PORT), Handler)
    print(f"Servidor no ar na porta {config.PORT} | agenda: {config.SCHEDULE_ENABLED} "
          f"a cada {config.RUN_INTERVAL_MINUTES} min | destino {config.LAKE_SCHEMA}.{config.LAKE_TABLE}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
