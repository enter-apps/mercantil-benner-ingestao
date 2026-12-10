"""
Agendamento (substitui launchd + launch_gate.sh).

Janela permitida: de segunda a sexta, das RUN_START_HOUR (07h) ate antes das
RUN_END_HOUR (22h), horario de Brasilia. Madrugadas e fins de semana nao rodam.
(O launch_gate.sh do Mac usava uma janela continua de seg 07h a sex 22h, que
rodava tambem de madrugada; foi trocada a pedido em 10/12/2026.)
Dentro da janela, roda a cada RUN_INTERVAL_MINUTES, alinhado ao relogio
(ex.: 30 -> :00 e :30).
"""

from datetime import datetime, timedelta

from . import config


def in_window(dt: datetime) -> bool:
    if dt.isoweekday() >= 6:  # sabado e domingo
        return False
    return config.RUN_START_HOUR <= dt.hour < config.RUN_END_HOUR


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
