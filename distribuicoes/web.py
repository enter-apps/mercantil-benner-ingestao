"""
Pagina da rotina de distribuicoes (/distribuicoes), no mesmo visual da pagina
de status da ingestao. O server.py so encaminha as rotas para ca.
"""

import html

from . import benner, config, graficos, runner, schedule, store
from .log import now

PILL = {"ok": "Concluída", "erro": "Erro", "rodando": "Rodando", "interrompida": "Interrompida"}
TRIGGER = {"agendado": "Agendada", "repescagem": "Repescagem", "manual": "Manual", "cli": "Terminal"}
BASE = "/distribuicoes"


def _dt(iso):
    return f"{iso[8:10]}/{iso[5:7]} {iso[11:16]}" if iso else "-"


def _dur(s):
    if s in (None, ""):
        return "-"
    s = int(s)
    return f"{s // 60}min {s % 60:02d}s" if s >= 60 else f"{s}s"


def _n(v):
    if v is None:
        return "-"
    if isinstance(v, float):
        return f"{round(v + 1e-9, 1):.1f}".replace(".", ",")  # 31,95 -> 32,0, igual aos graficos
    return f"{v:,}".replace(",", ".") if isinstance(v, int) else html.escape(str(v))


def _pill(r):
    out = f'<span class="pill {r["status"]}">{PILL.get(r["status"], r["status"])}</span>'
    return out + (' <span class="pill dry">Dry-run</span>' if r.get("dry_run") else "")


def _runs():
    runs = store.list_runs(50)
    return (runs, True) if runs is not None else (list(runner.HISTORY), False)


def _kpis(rs: dict, titulo: str, sub: str) -> str:
    sow = rs.get("sow_mtd")
    esc = rs.get("mtd_por_escritorio") or {}
    esc_html = ""
    if esc:
        linhas = "".join(f'<tr><td>{html.escape(g)}</td><td class="num">{_n(q)}</td></tr>' for g, q in sorted(esc.items()))
        esc_html = (f'<div class="tbl-wrap"><table class="dtbl" style="min-width:0;max-width:520px">'
                    f'<thead><tr><th>Escritório da Enter</th><th>MTD</th></tr></thead><tbody>{linhas}</tbody></table></div>')
    return f"""<section><div><span class="label">{titulo}</span><p class="sub" style="margin-top:8px">{sub}</p></div>
 <div class="kpis">
  <div class="kpi accent"><span class="v">{_n(rs.get('distribuicao_dia'))}</span><h4>Distribuição do dia</h4></div>
  <div class="kpi accent"><span class="v">{_n(rs.get('distribuicao_mtd'))}</span><h4>Distribuição MTD</h4></div>
  <div class="kpi accent"><span class="v">{(_n(sow) + '%') if sow is not None else '-'}</span><h4>SoW MTD</h4></div>
  <div class="kpi"><span class="v">{_n(rs.get('total_dia'))}</span><h4>Total do dia (todos)</h4></div>
  <div class="kpi"><span class="v">{_n(rs.get('total_mtd'))}</span><h4>Total MTD (todos)</h4></div>
 </div>{esc_html}</section>"""


def _graficos() -> str:
    hoje = now().date()
    serie = store.serie(hoje.replace(month=1, day=1))
    css = f"<style>{graficos.CSS}</style>"
    if serie is None:
        return css + '<section><p class="note">Gráficos indisponíveis: sem acesso à tabela de distribuições.</p></section>'
    if not serie:
        return (css + '<section><div><span class="label">Evolução</span></div><div class="empty">'
                'Os gráficos aparecem depois da primeira rodada gravada (Dry-run não grava).</div></section>')
    return (css + '<section><div><span class="label">Evolução</span><p class="sub" style="margin-top:8px">'
            'Da tabela gravada. Passe o mouse sobre um dia ou mês para ver os números.</p></div>'
            f'<div class="charts">{graficos.grafico_mes(serie, hoje)}{graficos.grafico_ano(serie, hoje)}</div></section>')


def render_index(page) -> str:
    runs, persistente = _runs()
    running = runner.is_running()
    nxt, rep = schedule.next_run()
    last = runs[0] if runs else None
    last_ok = next((r for r in runs if r["status"] == "ok" and "distribuicao_mtd" in r.get("resumo", {})), None)

    agenda_v = "Ligada" if config.SCHEDULE_ENABLED else "Desligada"
    dias = "Seg a sex" if config.DIAS_SEMANA == [1, 2, 3, 4, 5] else f"Dias {','.join(map(str, config.DIAS_SEMANA))}"
    agenda_s = (f"{dias}, {config.HORARIOS[0]}" + (f" · repescagem {', '.join(config.HORARIOS[1:])}" if len(config.HORARIOS) > 1 else "")
                if config.SCHEDULE_ENABLED else "Só manual (DISTRIB_SCHEDULE_ENABLED=false)")
    prox_v = f"{nxt:%H:%M}" if (nxt and config.SCHEDULE_ENABLED) else "-"
    prox_s = (f"{nxt:%d/%m}" + (" · repescagem, só se a anterior falhar" if rep else "")) if (nxt and config.SCHEDULE_ENABLED) else "Agenda desligada"
    ult_v = PILL.get(last["status"], "-") if last else "-"
    ult_s = f"#{last['id']} · {_dt(last['inicio'])} · {_dur(last.get('duracao_s'))}" if last else "Nenhuma ainda"

    cards = f"""<div class="cards">
 <div class="card"><b>Estado</b><span class="v live{' on' if running else ''}"><i></i>{'Rodando' if running else 'Ocioso'}</span><span class="s">Datasource {html.escape(config.DATASOURCE)}</span></div>
 <div class="card"><b>Próxima rodada</b><span class="v">{prox_v}</span><span class="s">{html.escape(prox_s)}</span></div>
 <div class="card"><b>Agenda</b><span class="v">{agenda_v}</span><span class="s">{html.escape(agenda_s)}</span></div>
 <div class="card"><b>Última rodada</b><span class="v">{ult_v}</span><span class="s">{html.escape(ult_s)}</span></div>
</div>"""

    alert = ""
    if last and last["status"] == "erro":
        alert = (f'<section><div class="alert"><b>A última rodada falhou</b>{html.escape(last["erro"] or "")} '
                 f'· <a href="{BASE}/runs/{last["id"]}">ver log</a></div></section>')

    kpis = ""
    if last_ok:
        rs = last_ok["resumo"]
        tag = " · Dry-run, nada gravado" if last_ok.get("dry_run") else ""
        ref = rs.get("data_referencia", "")
        kpis = _kpis(rs, "Últimos números", f"Rodada #{last_ok['id']} · {_dt(last_ok['inicio'])} · referência "
                     f"{ref[8:10]}/{ref[5:7]}{tag}")
        if rs.get("enter_nao_mapeados"):
            kpis += (f'<section><div class="alert"><b>Escritório da Enter fora da lista conhecida</b>'
                     f'{html.escape(", ".join(rs["enter_nao_mapeados"]))} já entra na Enter (regra "ENTER - …"). '
                     'Se for mesmo da Enter, inclua em DISTRIB_ESCRITORIOS_ENTER.</div></section>')

    tables = f"""<section><div><span class="label">Onde ficam os dados</span>
 <p class="sub" style="margin-top:8px">Só volumetria: escritórios da Enter pelo nome e um único total "NAO ENTER" para os demais.</p></div>
 <div class="tables" style="grid-template-columns:repeat(2,minmax(0,1fr))">
  <div class="tcard main"><b>Dados</b><code>{html.escape(config.table_fq())}</code><p>Uma linha por dia de cadastro e grupo, com a quantidade de pastas. Base da aba Distribuições e SoW do Metabase.</p></div>
  <div class="tcard"><b>Auditoria · rodadas</b><code>{html.escape(config.runs_table_fq())}</code><p>Uma linha por rodada, inclusive Dry-run: status, números do dia e log completo.</p></div>
 </div></section>"""

    rows = []
    for r in runs:
        rs = r.get("resumo", {})
        if r["status"] in ("erro", "interrompida"):
            msg = html.escape(r["erro"] or "")
        elif "distribuicao_mtd" in rs:
            msg = (f"Dia {_n(rs.get('distribuicao_dia'))} · MTD {_n(rs.get('distribuicao_mtd'))} · "
                   f"SoW {_n(rs.get('sow_mtd'))}%")
        elif r["status"] == "rodando":
            msg = "Em andamento..."
        else:
            msg = "-"
        rows.append(f'<tr class="{r["status"]}"><td class="id"><a href="{BASE}/runs/{r["id"]}">#{r["id"]}</a></td>'
                    f'<td class="num">{_dt(r["inicio"])}</td><td>{TRIGGER.get(r["trigger"], r["trigger"])}</td>'
                    f'<td>{_pill(r)}</td><td class="num">{_dur(r.get("duracao_s"))}</td><td class="msg">{msg}</td>'
                    f'<td class="aud"><a href="{BASE}/runs/{r["id"]}">Ver</a><a href="{BASE}/runs/{r["id"]}.txt">Log</a></td></tr>')
    table = (f'<div class="tbl-wrap"><table><thead><tr><th>#</th><th>Início</th><th>Disparo</th><th>Status</th>'
             f'<th>Duração</th><th>Resultado</th><th>Auditoria</th></tr></thead><tbody>{"".join(rows)}</tbody></table></div>'
             if rows else '<div class="empty">Nenhuma rodada registrada ainda.</div>')
    nota = ("" if persistente else
            '<p class="note">Auditoria indisponível (sem acesso ao banco). O histórico abaixo é só desta execução do serviço.</p>')

    dis = " disabled" if running else ""
    body = f"""<div class="hero"><div><span class="label">Rotina de distribuições · BERG-88</span>
 <h1 style="margin-top:14px">Distribuições e SoW<span class="dotend"></span></h1>
 <p>Pastas cadastradas no Benner por dia: quanto foi para a Enter e quanto foi para todos os escritórios, gravado em <code>{html.escape(config.table_fq())}</code>.</p></div>
 <div class="actions">
  <form method="post" action="{BASE}/diagnostico"><button class="btn" title="Chamadas de teste ao Benner, sem gravar nada">Diagnóstico</button></form>
  <form method="post" action="{BASE}/run?dry_run=1"><button class="btn"{dis} title="Roda tudo e desfaz no fim, sem gravar">Dry-run</button></form>
  <form method="post" action="{BASE}/run" onsubmit="return confirm('Rodar agora e gravar na tabela?')"><button class="btn solid"{dis}>Rodar agora</button></form>
 </div></div>
{cards}{alert}{kpis}{_graficos()}{tables}
<section><div><span class="label">Histórico e auditoria</span></div>{nota}{table}</section>"""
    return page("Mercantil · Distribuições e SoW", body, refresh=running)


def find_run(rid: int):
    live = next((r for r in runner.HISTORY if r["id"] == rid and r["status"] == "rodando"), None)
    return live or store.get_run(rid) or next((r for r in runner.HISTORY if r["id"] == rid), None)


def render_run(page, run) -> str:
    lines = []
    for ln in run["log"]:
        e = html.escape(ln)
        if "ERRO" in ln or "Traceback" in ln:
            e = f'<span class="e">{e}</span>'
        elif "--------" in ln:
            e = f'<span class="st">{e}</span>'
        lines.append(e)
    rs = run.get("resumo", {})
    kpis = _kpis(rs, "Números da rodada", "Simulação, nada foi gravado" if run.get("dry_run") else "Gravados na tabela") \
        if "distribuicao_mtd" in rs else ""
    meses = rs.get("meses_alterados") or {}
    meses_html = ""
    if meses:
        linhas = "".join(f'<tr><td class="num">{html.escape(m)}</td><td class="num">{_n(v["antes"])}</td>'
                         f'<td class="num">{_n(v["depois"])}</td></tr>' for m, v in meses.items())
        meses_html = (f'<section><div><span class="label">Meses que mudaram na tabela</span></div>'
                      f'<div class="tbl-wrap"><table class="dtbl" style="min-width:0;max-width:520px"><thead><tr><th>Mês</th>'
                      f'<th>Antes</th><th>Depois</th></tr></thead><tbody>{linhas}</tbody></table></div></section>')
    erro = f'<section><div class="alert"><b>Erro</b>{html.escape(run["erro"])}</div></section>' if run.get("erro") else ""
    body = f"""<div class="hero" style="padding-bottom:24px"><div><span class="label"><a href="{BASE}" style="color:inherit;text-decoration:none">&larr; Distribuições</a></span>
 <h1 style="margin-top:14px">Rodada #{run['id']}<span class="dotend"></span></h1></div>
 <div class="actions"><a class="btn" href="{BASE}/runs/{run['id']}.txt">Baixar log (.txt)</a></div></div>
<div class="meta"><span>{_pill(run)}</span><span><b>Disparo</b>{TRIGGER.get(run['trigger'], run['trigger'])}</span>
<span><b>Início</b>{_dt(run['inicio'])}</span><span><b>Fim</b>{_dt(run.get('fim'))}</span><span><b>Duração</b>{_dur(run.get('duracao_s'))}</span></div>
{erro}{kpis}{meses_html}
<section><div><span class="label">Log</span></div><div class="log">{chr(10).join(lines) or 'Sem linhas de log.'}</div></section>"""
    return page(f"Distribuições #{run['id']} · Mercantil", body, refresh=run["status"] == "rodando")


def render_diagnostico(page) -> str:
    try:
        res = benner.diagnostico()
        erro = ""
    except Exception as e:
        res, erro = [], f'<section><div class="alert"><b>Erro</b>{html.escape(str(e))}</div></section>'
    linhas = "".join(
        f'<tr><td>{html.escape(r["teste"])}<br><span class="note">{html.escape(r["datasource"])}</span></td>'
        f'<td class="num">{html.escape(str(r["status"]))}</td><td class="num">{r["ms"]} ms</td>'
        f'<td class="cols">{html.escape(r["resposta"])}</td></tr>' for r in res)
    body = f"""<div class="hero" style="padding-bottom:24px"><div><span class="label"><a href="{BASE}" style="color:inherit;text-decoration:none">&larr; Distribuições</a></span>
 <h1 style="margin-top:14px">Diagnóstico do Benner<span class="dotend"></span></h1>
 <p>Chamadas de teste pela mesma rota da rotina (proxy do Control Room). Nada é gravado.</p></div></div>
{erro}<section><div class="tbl-wrap"><table class="dtbl"><thead><tr><th>Teste</th><th>Status</th><th>Tempo</th><th>Resposta</th></tr></thead>
<tbody>{linhas}</tbody></table></div></section>"""
    return page("Diagnóstico · Distribuições", body)
