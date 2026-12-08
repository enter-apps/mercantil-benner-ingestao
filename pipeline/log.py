"""
Log simples: escreve no stdout (aparece nos logs do Railway) e, durante uma
rodada, guarda as linhas em memoria para a pagina de status.
"""

import threading
from contextlib import contextmanager
from datetime import datetime
from zoneinfo import ZoneInfo

from . import config

_local = threading.local()


def now() -> datetime:
    return datetime.now(tz=ZoneInfo(config.TZ))


def log(msg: str = "") -> None:
    line = f"[{now():%H:%M:%S}] {msg}"
    print(line, flush=True)
    buf = getattr(_local, "buffer", None)
    if buf is not None:
        buf.append(line)


@contextmanager
def capture():
    """Captura as linhas logadas nesta thread enquanto o bloco roda."""
    lines: list[str] = []
    _local.buffer = lines
    try:
        yield lines
    finally:
        _local.buffer = None
