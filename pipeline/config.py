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
# No Railway o token vem do secret "benner_token" do Control Room; localmente, do .env.
BENNER_TOKEN = os.environ.get("BENNER_TOKEN") or os.environ.get("benner_token", "")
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

# -- Alertas de erro (todos opcionais) -------------------------------------------
SLACK_WEBHOOK_URL = os.environ.get("SLACK_WEBHOOK_URL", "")
GMAIL_USER = os.environ.get("GMAIL_USER", "")
GMAIL_APP_PASSWORD = os.environ.get("GMAIL_APP_PASSWORD", "")
ALERT_EMAIL_TO = os.environ.get("ALERT_EMAIL_TO", GMAIL_USER)

PORT = int(os.environ.get("PORT", "8080"))
