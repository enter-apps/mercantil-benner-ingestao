"""
Ponto de entrada no Railway (servico "web").

- Agenda as rodadas (seg 07h -> sex 22h, a cada RUN_INTERVAL_MINUTES).
- Serve uma pagina de status com o historico das rodadas e o log de cada uma,
  e um botao para rodar manualmente (normal ou dry-run).
- O acesso a pagina e controlado pelo Railway/Control Room (login Google da Enter).

Rotas:
  GET  /             pagina de status
  GET  /health       healthcheck (JSON); /status/200 e o caminho padrao do Control Room
  GET  /runs/<id>    log completo de uma rodada (texto)
  POST /run          dispara uma rodada agora (?dry_run=1 para nao gravar)
"""

import html
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from pipeline import config, runner, schedule
from pipeline.log import now
from pipeline.sources import backend_name

_next_run = {"at": None}


def scheduler_loop() -> None:
    if config.RUN_ON_START:
        runner.run_pipeline(trigger="startup")
    while True:
        nxt = schedule.next_run_after(now())
        _next_run["at"] = nxt
        while now() < nxt:
            time.sleep(min(20, max(1, (nxt - now()).total_seconds())))
        if config.SCHEDULE_ENABLED:
            runner.run_pipeline(trigger="agendado")


def _render_index() -> str:
    rows = []
    for r in list(runner.HISTORY):
        cor = {"ok": "#1a7f37", "erro": "#cf222e", "rodando": "#9a6700"}.get(r["status"], "#57606a")
        resumo = ", ".join(f"{k}={v}" for k, v in r.get("resumo", {}).items())
        rows.append(
            f"<tr><td><a href='/runs/{r['id']}'>#{r['id']}</a></td>"
            f"<td>{html.escape(r['inicio'][:19].replace('T', ' '))}</td>"
            f"<td>{html.escape(r['trigger'])}{' (dry-run)' if r['dry_run'] else ''}</td>"
            f"<td style='color:{cor};font-weight:600'>{r['status']}</td>"
            f"<td>{r.get('duracao_s', '')}</td>"
            f"<td>{html.escape(r['erro'] or resumo)}</td></tr>"
        )
    nxt = _next_run["at"]
    prox = f"{nxt:%d/%m %H:%M}" if nxt else "-"
    estado = "rodando agora" if runner.is_running() else "ocioso"
    agenda = (f"a cada {config.RUN_INTERVAL_MINUTES} min, seg 07h - sex 22h"
              if config.SCHEDULE_ENABLED else "DESLIGADO (SCHEDULE_ENABLED=false)")
    return f"""<!DOCTYPE html><html lang="pt-BR"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Mercantil - ingestao Benner</title>
<style>
 body{{font-family:-apple-system,Segoe UI,Roboto,sans-serif;margin:32px;color:#1f2328;max-width:1100px}}
 h1{{font-size:20px;margin:0 0 4px}} .sub{{color:#57606a;margin-bottom:20px}}
 .cards{{display:flex;gap:12px;flex-wrap:wrap;margin-bottom:20px}}
 .card{{border:1px solid #d0d7de;border-radius:8px;padding:10px 14px;min-width:180px}}
 .card b{{display:block;font-size:12px;color:#57606a;font-weight:500}}
 table{{border-collapse:collapse;width:100%;font-size:14px}}
 th,td{{text-align:left;padding:6px 8px;border-bottom:1px solid #eaeef2;vertical-align:top}}
 th{{color:#57606a;font-weight:500}} button{{padding:6px 12px;border-radius:6px;border:1px solid #d0d7de;background:#f6f8fa;cursor:pointer}}
 form{{display:inline;margin-right:8px}}
</style></head><body>
<h1>Mercantil - ingestao Benner &rarr; ai_deployment</h1>
<div class="sub">Tabela destino: <code>{html.escape(config.LAKE_SCHEMA)}.{html.escape(config.LAKE_TABLE)}</code></div>
<div class="cards">
 <div class="card"><b>Estado</b>{estado}</div>
 <div class="card"><b>Proxima rodada</b>{prox}</div>
 <div class="card"><b>Agenda</b>{agenda}</div>
 <div class="card"><b>Fonte dados Enter</b>{html.escape(backend_name())}</div>
</div>
<p>
 <form method="post" action="/run"><button>Rodar agora</button></form>
 <form method="post" action="/run?dry_run=1"><button>Dry-run (nao grava)</button></form>
</p>
<table><tr><th>#</th><th>Inicio</th><th>Disparo</th><th>Status</th><th>Duracao (s)</th><th>Resumo / erro</th></tr>
{''.join(rows) or "<tr><td colspan=6>Nenhuma rodada desde o ultimo deploy.</td></tr>"}
</table></body></html>"""


class Handler(BaseHTTPRequestHandler):
    def _send(self, code: int, body: str, ctype: str = "text/html; charset=utf-8") -> None:
        data = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        path = urlparse(self.path).path
        if path in ("/health", "/status/200"):
            last = runner.HISTORY[0] if runner.HISTORY else None
            self._send(200, json.dumps({
                "ok": True, "running": runner.is_running(),
                "last_status": last["status"] if last else None,
            }), "application/json")
        elif path == "/":
            self._send(200, _render_index())
        elif path.startswith("/runs/"):
            try:
                rid = int(path.rsplit("/", 1)[1])
            except ValueError:
                return self._send(404, "not found", "text/plain")
            run = next((r for r in runner.HISTORY if r["id"] == rid), None)
            if not run:
                return self._send(404, "rodada nao encontrada (o historico zera a cada deploy)", "text/plain; charset=utf-8")
            self._send(200, "\n".join(run["log"]), "text/plain; charset=utf-8")
        else:
            self._send(404, "not found", "text/plain")

    def do_POST(self):
        url = urlparse(self.path)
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
        if "/health" not in (args[0] if args else ""):
            super().log_message(fmt, *args)


def main() -> None:
    threading.Thread(target=scheduler_loop, daemon=True).start()
    server = ThreadingHTTPServer(("0.0.0.0", config.PORT), Handler)
    print(f"Servidor no ar na porta {config.PORT} | agenda: {config.SCHEDULE_ENABLED} "
          f"a cada {config.RUN_INTERVAL_MINUTES} min | destino {config.LAKE_SCHEMA}.{config.LAKE_TABLE}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
