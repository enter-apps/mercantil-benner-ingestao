"""
Agendamento (substitui launchd + launch_gate.sh).

Janela permitida, igual ao launch_gate.sh: de segunda 07h ate sexta 22h
(America/Sao_Paulo). Fins de semana e as pontas ficam sem rodar.
Dentro da janela, roda a cada RUN_INTERVAL_MINUTES, alinhado ao relogio
(ex.: 30 -> :00 e :30).
"""

from datetime import datetime, timedelta

from . import config


def in_window(dt: datetime) -> bool:
    wd = dt.isoweekday()  # 1=seg .. 7=dom
    if wd >= 6:
        return False
    if wd == 1 and dt.hour < 7:
        return False
    if wd == 5 and dt.hour >= 22:
        return False
    return True


def next_run_after(dt: datetime) -> datetime:
    step = max(config.RUN_INTERVAL_MINUTES, 1)
    base = dt.replace(second=0, microsecond=0)
    minutes = base.hour * 60 + base.minute
    nxt = base.replace(hour=0, minute=0) + timedelta(minutes=(minutes // step + 1) * step)
    for _ in range(60 * 24 * 8 // step + 2):
        if in_window(nxt):
            return nxt
        nxt += timedelta(minutes=step)
    return nxt
