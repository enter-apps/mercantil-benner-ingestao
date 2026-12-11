"""
Agenda da rotina de distribuicoes: dias uteis, 18h30 (horario de Brasilia).

Os horarios seguintes de DISTRIB_HORARIOS (19h00 e 19h30) sao repescagem: so
rodam se ainda nao houve rodada real concluida no dia. Fica dentro do mesmo
processo do servico web, numa thread propria, sem tocar na agenda da ingestao.
"""

import time
from datetime import datetime, timedelta

from . import config, runner, store
from .log import now

_next = {"at": None, "repescagem": False}


def _slots(dia: datetime) -> list[tuple[datetime, bool]]:
    out = []
    for i, hhmm in enumerate(config.HORARIOS):
        h, m = (int(x) for x in hhmm.split(":"))
        out.append((dia.replace(hour=h, minute=m, second=0, microsecond=0), i > 0))
    return out


def next_slot(dt: datetime) -> tuple[datetime, bool]:
    for d in range(0, 9):
        dia = dt + timedelta(days=d)
        if dia.isoweekday() not in config.DIAS_SEMANA:
            continue
        for at, rep in _slots(dia):
            if at > dt:
                return at, rep
    raise RuntimeError("Agenda sem horarios validos (confira DISTRIB_HORARIOS e DISTRIB_DIAS_SEMANA).")


def next_run():
    return _next["at"], _next["repescagem"]


def loop() -> None:
    store.mark_interrupted()
    while True:
        at, rep = next_slot(now())
        _next.update(at=at, repescagem=rep)
        while now() < at:
            time.sleep(min(20, max(1, (at - now()).total_seconds())))
        if not config.SCHEDULE_ENABLED:
            continue
        if rep and store.ok_run_today(at.date()):
            continue
        runner.run(trigger="repescagem" if rep else "agendado")
