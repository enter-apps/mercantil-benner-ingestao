"""
Configuracao do pipeline, toda via variaveis de ambiente.

No Railway, as variaveis ENTER_POSTGRES_MAIN_URL e ENTER_POSTGRES_AID_URL sao
criadas automaticamente pelo Control Room (servico "connector"). Localmente,
um arquivo .env na raiz do projeto e carregado (veja .env.example).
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

# -- Step 1: Benner -------------------------------------------------------------
# Localmente o token vem do .env (BENNER_TOKEN). No Railway ele NAO fica em variavel
# de ambiente: e um secret gerenciado do Control Room (alias "benner_token"), lido
# sob demanda em get_benner_token() via BRAVEHEART_SECRETS_URL + BRAVEHEART_WORKLOAD_TOKEN.
BENNER_TOKEN = os.environ.get("BENNER_TOKEN") or os.environ.get("benner_token", "")
BENNER_SECRET_ALIAS = os.environ.get("BENNER_SECRET_ALIAS", "benner_token")
# Proxy de saida para o Benner (opcional). O Benner do Mercantil recusa chamadas que saem
# do Railway (EUA) e aceita as que saem da rede da Enter no Brasil; o projeto
# Control Room oferece um proxy HTTPS governado para isso.
# Capability "HTTPS Proxy" do Control Room: proxy CONNECT interno (connector.railway.internal)
# + credencial enviada como Proxy-Authorization: Basic base64(credencial).
HTTPS_PROXY_URL = os.environ.get("HTTPS_PROXY_URL", "") or os.environ.get("BENNER_PROXY_URL", "")
HTTP_PROXY_CREDENTIALS = os.environ.get("HTTP_PROXY_CREDENTIALS", "")
BRAVEHEART_SECRETS_URL = os.environ.get("BRAVEHEART_SECRETS_URL", "")
BRAVEHEART_WORKLOAD_TOKEN = os.environ.get("BRAVEHEART_WORKLOAD_TOKEN", "")


class SecretNotGranted(RuntimeError):
    """O secret nao existe ou o servico ainda nao tem acesso aprovado a ele."""


def get_managed_secret(alias: str) -> str:
    """Le um secret gerenciado do Control Room (Braveheart) pelo alias. '' se nao houver broker."""
    if not (BRAVEHEART_SECRETS_URL and BRAVEHEART_WORKLOAD_TOKEN):
        return ""

    import time
    import requests

    url = BRAVEHEART_SECRETS_URL.rstrip("/") + "/runtime/v1/credentials:acquire"
    for _ in range(4):
        r = requests.post(
            url,
            headers={"Authorization": "Bearer " + BRAVEHEART_WORKLOAD_TOKEN},
            json={"binding": alias},
            timeout=10,
            allow_redirects=False,
        )
        if r.status_code == 202:  # setup em andamento
            time.sleep(min(int(r.headers.get("Retry-After", "5") or 5), 30))
            continue
        if r.status_code in (403, 404):
            raise SecretNotGranted(f"Secret '{alias}': sem acesso aprovado ({r.status_code})")
        if r.status_code != 200:
            # nunca logar o corpo: pode conter o valor do secret
            raise RuntimeError(f"Secret '{alias}': o Control Room respondeu {r.status_code}")
        data = r.json().get("data") or {}
        return data.get("value") or data.get("token") or data.get("url") or ""
    raise RuntimeError(f"Secret '{alias}': ainda em preparacao (202) apos varias tentativas")


def get_benner_token() -> str:
    """Devolve o token do Benner: .env/variavel se existir, senao o secret gerenciado."""
    if BENNER_TOKEN:
        return BENNER_TOKEN
    return get_managed_secret(BENNER_SECRET_ALIAS)


BENNER_ENDPOINT = os.environ.get(
    "BENNER_ENDPOINT",
    "https://bancomercantil.bennercloud.com.br/juridico_ext/api/DATASOURCES/K_ENTER_PROCESSOS_ENTER_1",
)

# -- Steps 2 / 2.1: dados da Enter ------------------------------------------------
# Preferencia: replica de leitura do Postgres principal (conector do Railway).
# Fallback (uso local): API do Metabase, igual ao pipeline antigo.
MAIN_DB_URL = os.environ.get("ENTER_POSTGRES_MAIN_URL", "")
METABASE_URL = os.environ.get("METABASE_URL", "https://metabase.getenter.ai")
METABASE_API_KEY = os.environ.get("METABASE_API_KEY", "")
METABASE_DATABASE_ID = int(os.environ.get("METABASE_DATABASE_ID", "2"))

# -- Step 3: escrita no ai_deployment --------------------------------------------
AID_DB_URL = os.environ.get("ENTER_POSTGRES_AID_URL", "")
LAKE_SCHEMA = os.environ.get("LAKE_SCHEMA", "ai_deployment")
# Permite rodar primeiro numa tabela "sombra" (ex.: mercantil_enteros_dados_erp_railway)
# para comparar com a tabela oficial antes de virar a chave.
LAKE_TABLE = os.environ.get("LAKE_TABLE", "mercantil_enteros_dados_erp")
LAKE_KEY_COL = "numerodistribuicao"

# Pasta opcional para guardar snapshot do lake e delta log de cada rodada.
# No Railway, so persiste se houver um Volume montado nesse caminho.
DATA_DIR = os.environ.get("DATA_DIR", "")

# -- Agendamento (substitui launchd + launch_gate.sh) ----------------------------
SCHEDULE_ENABLED = _bool("SCHEDULE_ENABLED", True)
RUN_INTERVAL_MINUTES = int(os.environ.get("RUN_INTERVAL_MINUTES", "30"))
RUN_ON_START = _bool("RUN_ON_START", False)
# Janela diaria, seg a sex, horario de Brasilia: roda de RUN_START_HOUR ate antes de RUN_END_HOUR.
RUN_START_HOUR = int(os.environ.get("RUN_START_HOUR", "7"))
RUN_END_HOUR = int(os.environ.get("RUN_END_HOUR", "22"))

# -- Alertas de erro (todos opcionais) -------------------------------------------
# Alerta no Slack: webhook do canal. No Railway fica como secret do Control Room
# (alias "slack_webhook"); localmente pode vir do .env como SLACK_WEBHOOK_URL.
SLACK_WEBHOOK_URL = os.environ.get("SLACK_WEBHOOK_URL", "")
SLACK_SECRET_ALIAS = os.environ.get("SLACK_SECRET_ALIAS", "slack_webhook")
APP_URL = os.environ.get("APP_URL", "https://mercantil-benner-ingestao.enter-apps.ai").rstrip("/")
# Com a falha persistindo, repete o alerta no maximo a cada N minutos.
ALERT_REPEAT_MINUTES = int(os.environ.get("ALERT_REPEAT_MINUTES", "120"))
# Auditoria: quantas rodadas manter (as mais antigas sao apagadas, com o delta delas).
AUDIT_KEEP_RUNS = int(os.environ.get("AUDIT_KEEP_RUNS", "100"))
# Quem e marcado em cada alerta (IDs do Slack separados por virgula):
# Matheus Mendes (U0CFCJ3AQ0K) e Arthur Ew (U0ARVDZLBPU).
SLACK_MENTION_IDS = [u.strip() for u in os.environ.get("SLACK_MENTION_IDS", "U0CFCJ3AQ0K,U0ARVDZLBPU").split(",") if u.strip()]


def get_slack_webhook() -> str:
    """Webhook do Slack ou '' se nao configurado (sem secret aprovado nao e erro)."""
    if SLACK_WEBHOOK_URL:
        return SLACK_WEBHOOK_URL
    try:
        return get_managed_secret(SLACK_SECRET_ALIAS)
    except SecretNotGranted:
        return ""
GMAIL_USER = os.environ.get("GMAIL_USER", "")
GMAIL_APP_PASSWORD = os.environ.get("GMAIL_APP_PASSWORD", "")
ALERT_EMAIL_TO = os.environ.get("ALERT_EMAIL_TO", GMAIL_USER)

PORT = int(os.environ.get("PORT", "8080"))
