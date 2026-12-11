"""
Configuracao da rotina de distribuicoes, toda por variaveis de ambiente.

As variaveis do Control Room (proxy, Postgres do AID, broker de secrets) sao as
mesmas do servico web; as especificas desta rotina comecam com DISTRIB_.
"""

import os
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent


def _load_dotenv() -> None:
    env_file = ROOT_DIR / ".env"
    if not env_file.exists():
        return
    with open(env_file, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, _, value = line.partition("=")
                os.environ.setdefault(key.strip(), value.strip())


_load_dotenv()


def _bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in ("1", "true", "yes", "sim", "on")


TZ = "America/Sao_Paulo"

# -- Benner -------------------------------------------------------------------------
# Datasource cadastrado no Benner com a consulta agregada (ver README, secao Distribuicoes).
DATASOURCE = os.environ.get("DISTRIB_DATASOURCE", "K_ENTER_DISTRIBUICOES_DRILL")
BENNER_BASE_URL = os.environ.get(
    "DISTRIB_BENNER_BASE_URL",
    "https://bancomercantil.bennercloud.com.br/juridico_ext/api/DATASOURCES",
).rstrip("/")
BENNER_TOKEN = os.environ.get("BENNER_TOKEN", "")  # so uso local; no Railway vem do secret
BENNER_SECRET_ALIAS = os.environ.get("BENNER_SECRET_ALIAS", "benner_token")
HTTPS_PROXY_URL = os.environ.get("HTTPS_PROXY_URL", "") or os.environ.get("BENNER_PROXY_URL", "")
HTTP_PROXY_CREDENTIALS = os.environ.get("HTTP_PROXY_CREDENTIALS", "")
BRAVEHEART_SECRETS_URL = os.environ.get("BRAVEHEART_SECRETS_URL", "")
BRAVEHEART_WORKLOAD_TOKEN = os.environ.get("BRAVEHEART_WORKLOAD_TOKEN", "")

# Escritorios da Enter conhecidos. A regra de classificacao fica no Benner
# (NOME LIKE 'ENTER - %'); esta lista so serve para avisar quando aparece um novo.
ESCRITORIOS_ENTER = [s.strip() for s in os.environ.get(
    "DISTRIB_ESCRITORIOS_ENTER",
    "ENTER - MASCARENHAS,ENTER - RENNO E MACHADO,ENTER - TPC,ENTER - LACERDA DINIZ",
).split(",") if s.strip()]
GRUPO_FORA = "NAO ENTER"

# -- Destino no ai_deployment ---------------------------------------------------------
AID_DB_URL = os.environ.get("ENTER_POSTGRES_AID_URL", "")
SCHEMA = os.environ.get("DISTRIB_SCHEMA", "ai_deployment")
TABLE = os.environ.get("DISTRIB_TABLE", "mercantil_distribuicoes_diarias")
# Uma queda de um mes fechado acima destes limites aborta a rodada (resposta parcial do Benner).
QUEDA_MAX_PCT = float(os.environ.get("DISTRIB_QUEDA_MAX_PCT", "10"))
QUEDA_MAX_PASTAS = int(os.environ.get("DISTRIB_QUEDA_MAX_PASTAS", "50"))
AUDIT_KEEP_RUNS = int(os.environ.get("DISTRIB_AUDIT_KEEP_RUNS", "200"))

# -- Agenda -----------------------------------------------------------------------------
# Desligada por padrao: so liga depois do Dry-run validado.
SCHEDULE_ENABLED = _bool("DISTRIB_SCHEDULE_ENABLED", False)
# Primeiro horario e a rodada do dia; os seguintes so rodam se ainda nao houve rodada ok no dia.
HORARIOS = [h.strip() for h in os.environ.get("DISTRIB_HORARIOS", "18:30,19:00,19:30").split(",") if h.strip()]
DIAS_SEMANA = [int(d) for d in os.environ.get("DISTRIB_DIAS_SEMANA", "1,2,3,4,5").split(",") if d.strip()]

# -- Alertas ------------------------------------------------------------------------------
SLACK_WEBHOOK_URL = os.environ.get("SLACK_WEBHOOK_URL", "")
SLACK_SECRET_ALIAS = os.environ.get("SLACK_SECRET_ALIAS", "slack_webhook")
SLACK_MENTION_IDS = [u.strip() for u in os.environ.get(
    "SLACK_MENTION_IDS", "U0CFCJ3AQ0K,U0ARVDZLBPU").split(",") if u.strip()]
APP_URL = os.environ.get("APP_URL", "https://mercantil-benner-ingestao.enter-apps.ai").rstrip("/")


def endpoint() -> str:
    return f"{BENNER_BASE_URL}/{DATASOURCE}"


def table_fq() -> str:
    return f"{SCHEMA}.{TABLE}"


def runs_table_fq() -> str:
    return f"{SCHEMA}.{TABLE.removesuffix('_diarias')}_runs"
