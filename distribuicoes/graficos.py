"""
Graficos da pagina de distribuicoes, em SVG gerado no servidor (sem biblioteca JS).

Cada grafico tem duas faixas com o mesmo eixo X e escalas separadas (nunca dois
eixos Y no mesmo plot): barras com a distribuicao da Enter e, abaixo, a linha do SoW.
Hover: cada coluna tem uma area de toque da altura toda com <title> (tooltip nativo).
Os dados vem da tabela diaria ja gravada; Dry-run nao aparece aqui.
"""

import html
from calendar import monthrange
from datetime import date, timedelta

MESES = ["jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez"]
DIAS = ["seg", "ter", "qua", "qui", "sex", "sáb", "dom"]


# -- Dias uteis (feriados nacionais, inclusive os moveis) ---------------------------------

def _pascoa(ano: int) -> date:
    a, b, c = ano % 19, ano // 100, ano % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l_ = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l_) // 451
    mes = (h + l_ - 7 * m + 114) // 31
    dia = (h + l_ - 7 * m + 114) % 31 + 1
    return date(ano, mes, dia)


def feriados(ano: int) -> set[date]:
    fixos = [(1, 1), (4, 21), (5, 1), (9, 7), (10, 12), (11, 2), (11, 15), (11, 20), (12, 25)]
    p = _pascoa(ano)
    moveis = [p - timedelta(days=48), p - timedelta(days=47), p - timedelta(days=2), p + timedelta(days=60)]
    return {date(ano, m, d) for m, d in fixos} | set(moveis)


def dias_uteis(ano: int, mes: int) -> list[date]:
    fer = feriados(ano)
    return [date(ano, mes, d) for d in range(1, monthrange(ano, mes)[1] + 1)
            if date(ano, mes, d).isoweekday() <= 5 and date(ano, mes, d) not in fer]


# -- Formatacao ---------------------------------------------------------------------------

def _n(v: int) -> str:
    return f"{v:,}".replace(",", ".")


def _pct(v) -> str:
    return "-" if v is None else f"{v:.1f}%".replace(".", ",")


def _sow(enter: int, total: int):
    return round(enter * 100 / total, 1) if total else None


# -- SVG ------------------------------------------------------------------------------------

W, PAD_L, PAD_R = 1072, 44, 16
BAR_TOP, BAR_H = 26, 190          # faixa das barras
SOW_TOP, SOW_H = 262, 64          # faixa do SoW
AXIS_Y = SOW_TOP + SOW_H + 22
H = AXIS_Y + 8


def _svg(cols: list[dict], titulo_sow: str) -> str:
    """cols: [{rotulo, valor|None, sow|None, tip, destaque}]. valor None = futuro."""
    n = len(cols)
    if not n:
        return ""
    passo = (W - PAD_L - PAD_R) / n
    larg = max(4.0, min(36.0, passo * 0.62))
    vals = [c["valor"] for c in cols if c["valor"] is not None]
    vmax = max(vals) if vals and max(vals) > 0 else 1
    # escala "redonda" para a grade
    mag = 10 ** (len(str(int(vmax))) - 1)
    topo = max(mag, -(-vmax // mag) * mag)
    sows = [c["sow"] for c in cols if c["sow"] is not None]
    s_min = (min(sows) if sows else 0) - 2
    s_max = (max(sows) if sows else 100) + 2

    out = [f'<svg class="chart" viewBox="0 0 {W} {H}" role="img" aria-label="{html.escape(titulo_sow)}">']
    # grade recessiva da faixa de barras
    for frac in (0, 0.5, 1):
        y = BAR_TOP + BAR_H - frac * BAR_H
        out.append(f'<line class="grid" x1="{PAD_L}" x2="{W - PAD_R}" y1="{y:.1f}" y2="{y:.1f}"/>')
        out.append(f'<text class="ax" x="{PAD_L - 8}" y="{y + 4:.1f}" text-anchor="end">{_n(int(topo * frac))}</text>')
    # faixa do SoW
    out.append(f'<line class="grid" x1="{PAD_L}" x2="{W - PAD_R}" y1="{SOW_TOP + SOW_H}" y2="{SOW_TOP + SOW_H}"/>')
    out.append(f'<text class="ax strong" x="{PAD_L}" y="{SOW_TOP - 10}">{html.escape(titulo_sow)}</text>')
    if sows:
        for v in sorted({min(sows), max(sows)}):
            sy = SOW_TOP + SOW_H - (v - s_min) / (s_max - s_min) * SOW_H
            out.append(f'<line class="grid" x1="{PAD_L}" x2="{W - PAD_R}" y1="{sy:.1f}" y2="{sy:.1f}" stroke-dasharray="2 4"/>')
            out.append(f'<text class="ax" x="{PAD_L - 8}" y="{sy + 4:.1f}" text-anchor="end">{_pct(v).replace(",0%", "%")}</text>')

    pts = []
    ultimo = max((i for i, c in enumerate(cols) if c["valor"] is not None), default=None)
    for i, c in enumerate(cols):
        cx = PAD_L + passo * (i + 0.5)
        if c["valor"] is not None:
            h = c["valor"] / topo * BAR_H
            y = BAR_TOP + BAR_H - h
            if h > 0:
                r = min(4, larg / 2, h)
                x0, x1 = cx - larg / 2, cx + larg / 2
                yb = BAR_TOP + BAR_H
                out.append(f'<path class="bar{" hi" if c.get("destaque") else ""}" d="M{x0:.1f},{yb} L{x0:.1f},{y + r:.1f} '
                           f'Q{x0:.1f},{y:.1f} {x0 + r:.1f},{y:.1f} L{x1 - r:.1f},{y:.1f} Q{x1:.1f},{y:.1f} {x1:.1f},{y + r:.1f} '
                           f'L{x1:.1f},{yb} Z"/>')
            if i == ultimo:
                out.append(f'<text class="val" x="{cx:.1f}" y="{y - 7:.1f}" text-anchor="middle">{_n(c["valor"])}</text>')
        else:
            out.append(f'<line class="fut" x1="{cx - larg / 2:.1f}" x2="{cx + larg / 2:.1f}" '
                       f'y1="{BAR_TOP + BAR_H}" y2="{BAR_TOP + BAR_H}"/>')
        if c["sow"] is not None:
            sy = SOW_TOP + SOW_H - (c["sow"] - s_min) / (s_max - s_min) * SOW_H
            pts.append((cx, sy, c["sow"], i == ultimo))
        out.append(f'<text class="ax" x="{cx:.1f}" y="{AXIS_Y}" text-anchor="middle">{html.escape(c["rotulo"])}</text>')

    if len(pts) > 1:
        out.append('<polyline class="line" points="' + " ".join(f"{x:.1f},{y:.1f}" for x, y, _, _ in pts) + '"/>')
    for x, y, v, last in pts:
        out.append(f'<circle class="dot{" last" if last else ""}" cx="{x:.1f}" cy="{y:.1f}" r="{4 if last else 2.5}"/>')
        if last:
            out.append(f'<text class="val" x="{x:.1f}" y="{y - 10:.1f}" text-anchor="middle">{_pct(v)}</text>')

    # areas de toque com tooltip (maiores que a marca)
    for i, c in enumerate(cols):
        x = PAD_L + passo * i
        out.append(f'<rect class="hit" x="{x:.1f}" y="{BAR_TOP - 10}" width="{passo:.1f}" height="{AXIS_Y - BAR_TOP}">'
                   f'<title>{html.escape(c["tip"])}</title></rect>')
    out.append("</svg>")
    return "".join(out)


def _tabela(cab: list[str], linhas: list[list[str]]) -> str:
    th = "".join(f"<th>{html.escape(h)}</th>" for h in cab)
    tr = "".join("<tr>" + "".join(f'<td class="num">{html.escape(v)}</td>' for v in ln) + "</tr>" for ln in linhas)
    return (f'<details class="tview"><summary>Ver como tabela</summary><div class="tbl-wrap">'
            f'<table class="dtbl" style="min-width:0"><thead><tr>{th}</tr></thead><tbody>{tr}</tbody></table></div></details>')


# -- Os dois graficos -----------------------------------------------------------------------

def grafico_mes(serie: dict[date, tuple[int, int]], hoje: date) -> str:
    """Barras: distribuicao da Enter em cada dia util do mes. Linha: SoW MTD.
    Cadastros de fim de semana e feriado entram no MTD e no SoW, mas nao viram barra."""
    uteis = dias_uteis(hoje.year, hoje.month)
    ini = hoje.replace(day=1)
    cols, linhas = [], []
    acum_e = acum_t = 0
    dias_mes = [ini + timedelta(days=i) for i in range(monthrange(hoje.year, hoje.month)[1])]
    acum = {}
    for d in dias_mes:
        e, t = serie.get(d, (0, 0))
        if d <= hoje:
            acum_e += e
            acum_t += t
        acum[d] = (acum_e, acum_t)
    passados = [d for d in uteis if d <= hoje]
    for d in uteis:
        if d <= hoje:
            e, t = serie.get(d, (0, 0))
            me, mt = acum[d]
            s = _sow(me, mt)
            tip = (f"{DIAS[d.weekday()]} {d:%d/%m} · dia útil {passados.index(d) + 1} de {len(uteis)}\n"
                   f"Distribuição do dia: {_n(e)} (de {_n(t)} no total)\nDistribuição MTD: {_n(me)}\nSoW MTD: {_pct(s)}")
            cols.append({"rotulo": f"{d.day:02d}", "valor": e, "sow": s, "tip": tip, "destaque": d == hoje})
            linhas.append([f"{d:%d/%m}", _n(e), _n(t), _n(me), _pct(s)])
        else:
            cols.append({"rotulo": f"{d.day:02d}", "valor": None, "sow": None,
                         "tip": f"{DIAS[d.weekday()]} {d:%d/%m} · dia útil {uteis.index(d) + 1} de {len(uteis)} (ainda não chegou)"})
    fora = sum(serie.get(d, (0, 0))[0] for d in dias_mes if d <= hoje and d not in uteis)
    me, mt = acum[min(hoje, dias_mes[-1])]
    sub = (f"Dia útil {len(passados)} de {len(uteis)} · MTD {_n(me)} · SoW MTD {_pct(_sow(me, mt))}"
           + (f" · {_n(fora)} cadastradas em fim de semana ou feriado entram no MTD" if fora else ""))
    return (f'<div class="chartbox"><div class="chead"><h3>{MESES[hoje.month - 1].capitalize()} de {hoje.year} · dias úteis</h3>'
            f'<p class="note">{sub}</p></div>'
            f'<div class="clegend"><span><i class="kbar"></i>Distribuição do dia (Enter)</span><span><i class="kline"></i>SoW MTD</span></div>'
            f'{_svg(cols, "SoW MTD")}'
            f'{_tabela(["Dia", "Distribuição do dia", "Total do dia", "Distribuição MTD", "SoW MTD"], linhas)}</div>')


def grafico_ano(serie: dict[date, tuple[int, int]], hoje: date) -> str:
    """Barras: distribuicao da Enter por mes do ano. Linha: SoW de cada mes."""
    cols, linhas = [], []
    tot_e = tot_t = 0
    for m in range(1, 13):
        if m > hoje.month:
            cols.append({"rotulo": MESES[m - 1], "valor": None, "sow": None,
                         "tip": f"{MESES[m - 1]}/{hoje.year} (ainda não chegou)"})
            continue
        e = sum(v[0] for d, v in serie.items() if d.year == hoje.year and d.month == m)
        t = sum(v[1] for d, v in serie.items() if d.year == hoje.year and d.month == m)
        tot_e += e
        tot_t += t
        s = _sow(e, t)
        parcial = " (mês em andamento)" if m == hoje.month else ""
        cols.append({"rotulo": MESES[m - 1], "valor": e, "sow": s, "destaque": m == hoje.month,
                     "tip": f"{MESES[m - 1]}/{hoje.year}{parcial}\nDistribuição: {_n(e)} (de {_n(t)} no total)\nSoW: {_pct(s)}"})
        linhas.append([f"{MESES[m - 1]}/{hoje.year}", _n(e), _n(t), _pct(s)])
    sub = f"No ano: {_n(tot_e)} pastas na Enter de {_n(tot_t)} · SoW {_pct(_sow(tot_e, tot_t))}"
    return (f'<div class="chartbox"><div class="chead"><h3>{hoje.year} · mês a mês</h3><p class="note">{sub}</p></div>'
            f'<div class="clegend"><span><i class="kbar"></i>Distribuição do mês (Enter)</span><span><i class="kline"></i>SoW do mês</span></div>'
            f'{_svg(cols, "SoW do mês")}'
            f'{_tabela(["Mês", "Distribuição", "Total", "SoW"], linhas)}</div>')


CSS = """
.charts{display:grid;gap:18px}
.chartbox{border:1px solid var(--line);border-radius:16px;padding:20px 22px 14px;display:grid;gap:10px;min-width:0}
.chead h3{font-family:var(--display);font-weight:400;font-size:22px;margin:0}
.chead .note{margin-top:4px}
.clegend{display:flex;gap:22px;font-size:13px;color:var(--fg-2)}
.clegend span{display:inline-flex;align-items:center;gap:8px}
.kbar{width:12px;height:12px;border-radius:3px;background:var(--bar)}
.kline{width:16px;height:2px;background:var(--fg-2)}
:root{--bar:#C77A0E}
@media (prefers-color-scheme: dark){:root{--bar:#D98A1C}}
.chart{width:100%;height:auto;display:block}
.chart .grid{stroke:var(--line);stroke-width:1}
.chart .ax{font:12px var(--body);fill:var(--mute)}
.chart .ax.strong{fill:var(--fg-2);font-weight:500}
.chart .val{font:600 12px var(--body);fill:var(--fg);font-variant-numeric:tabular-nums}
.chart .bar{fill:var(--bar);opacity:.78}
.chart .bar.hi{opacity:1}
.chart .fut{stroke:var(--line);stroke-width:2;stroke-linecap:round}
.chart .line{fill:none;stroke:var(--fg-2);stroke-width:2;stroke-linejoin:round}
.chart .dot{fill:var(--fg-2);stroke:var(--bg);stroke-width:2}
.chart .dot.last{fill:var(--fg)}
.chart .hit{fill:transparent;cursor:default}
.chart .hit:hover{fill:var(--fg);fill-opacity:.05}
.tview summary{cursor:pointer;font-size:13px;color:var(--mute);width:max-content}
.tview[open] summary{margin-bottom:8px}
"""
