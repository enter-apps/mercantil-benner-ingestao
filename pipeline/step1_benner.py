"""
Step 1 - Consulta Benner
------------------------
Puxa o datasource K_ENTER_PROCESSOS_ENTER_1 da API do Benner (paginado de 1000
em 1000), aplica as transformacoes de colunas e so devolve o resultado quando
ha 0 casos duplicados por `identificador` (ate 5 tentativas).

Mesma logica do step1_benner_casos.py original; a diferenca e que devolve os
registros em memoria em vez de salvar JSON/CSV em disco.
"""

import base64
import hashlib
import time

import requests
from requests.adapters import HTTPAdapter

from . import PipelineError, config
from .log import log

TIMEOUT = 60
PAGE_SIZE = 1000
MAX_ATTEMPTS = 5
RETRY_WAIT = 10  # segundos entre tentativas


class _ProxyAuthAdapter(HTTPAdapter):
    """Envia a credencial do proxy do Control Room como no exemplo oficial:
    Proxy-Authorization: Basic base64(HTTP_PROXY_CREDENTIALS)."""

    def proxy_headers(self, proxy):
        cred = base64.b64encode(config.HTTP_PROXY_CREDENTIALS.encode()).decode()
        return {"Proxy-Authorization": "Basic " + cred}


def _session() -> requests.Session:
    """Sessao HTTP so para o Benner. Usa o proxy apenas aqui: token do Control Room
    e bancos da Enter continuam saindo direto, como o guia do proxy recomenda."""
    s = requests.Session()
    s.trust_env = False  # ignora HTTP(S)_PROXY genericos do ambiente
    if config.HTTPS_PROXY_URL:
        s.proxies = {"https": config.HTTPS_PROXY_URL, "http": config.HTTPS_PROXY_URL}
        if config.HTTP_PROXY_CREDENTIALS:
            s.mount("https://", _ProxyAuthAdapter())
            s.mount("http://", _ProxyAuthAdapter())
    return s


_SESSION = None


def fetch_page(token: str, start_index: int, count: int):
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
    }
    params = {"startIndex": start_index, "count": count}
    global _SESSION
    if _SESSION is None:
        _SESSION = _session()
    response = _SESSION.get(config.BENNER_ENDPOINT, headers=headers, params=params, timeout=TIMEOUT)
    if response.status_code in (401, 403):
        # Mensagem e cabecalhos de autenticacao devolvidos pelo Benner (nao contem o token):
        # ajudam a distinguir token invalido de bloqueio por IP/origem.
        motivo = " ".join((response.text or "").split())[:300]
        www = response.headers.get("WWW-Authenticate", "")
        raise PipelineError(
            f"Benner recusou a chamada ({response.status_code}). Resposta: {motivo or '(vazia)'}"
            + (f" | WWW-Authenticate: {www[:200]}" if www else "")
        )
    response.raise_for_status()
    return response.json()


def extract_records(data):
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for key in ("data", "items", "records", "result", "results"):
            if key in data and isinstance(data[key], list):
                return data[key]
    return []


def fetch_all(token: str):
    all_records = []
    start_index = 0
    log("  Buscando dados do Benner" + (" (via proxy HTTPS do Control Room)..." if config.HTTPS_PROXY_URL else "..."))

    while True:
        data = fetch_page(token, start_index, PAGE_SIZE)
        page_records = extract_records(data)

        if not page_records:
            if start_index == 0:
                return data
            break

        all_records.extend(page_records)
        if len(page_records) < PAGE_SIZE:
            break
        start_index += PAGE_SIZE

    log(f"    {len(all_records)} registros em {start_index // PAGE_SIZE + 1} pagina(s)")
    return all_records


def count_cases(records, label: str, case_key: str = "identificador"):
    """Conta casos totais e distintos por case_key. Devolve (total, distintos)."""
    if not isinstance(records, list) or not records or not isinstance(records[0], dict):
        log(f"  [{label}] sem registros para contar.")
        return (0, 0)

    real_key = next((k for k in records[0] if k.lower() == case_key.lower()), None)
    if real_key is None:
        log(f"  [{label}] chave '{case_key}' nao encontrada nos registros.")
        return (len(records), None)

    valores = [r.get(real_key) for r in records]
    total = len(valores)
    distintos = len(set(valores))
    log(f"  [{label}] casos totais: {total} | distintos ({real_key}): {distintos} | duplicados: {total - distintos}")
    return (total, distintos)


def process_records(result: list):
    """Aplica todas as transformacoes nos registros brutos da API e devolve a lista processada."""
    # Renomeia colunas .toui para o nome base, removendo a original
    for record in result:
        for base in ("DATACADASTRO", "DATAEVENTO", "DATA_RELEVANTE_ENVIADO_PARA_REVISAO"):
            base_lower = base.lower()
            toui_key = next((k for k in record if k.upper() == f"{base}.TOUI"), None)
            orig_key = next((k for k in record if k.upper() == base), None)
            if toui_key:
                record[base_lower] = record.pop(toui_key)
            if orig_key and orig_key != base_lower:
                record.pop(orig_key, None)

    # Prefixa com "benner_" as colunas de relevante enviado para revisao
    BENNER_PREFIX_COLS = (
        "flg_relevante_enviado_para_revisao",
        "data_relevante_enviado_para_revisao",
    )
    for record in result:
        for col in BENNER_PREFIX_COLS:
            key = next((k for k in record if k.lower() == col), None)
            if key is not None:
                record[f"benner_{col}"] = record.pop(key)

    # Remove tabs, \r e \n apenas das colunas de texto listadas
    CLEAN_COLS = {
        "categoria",
        "status",
        "juizodistribuicao",
        "uf",
        "comarca",
        "nome_adversoprincipal",
        "participante",
        "assunto",
        "tipoprocesso",
    }
    for record in result:
        for k, v in record.items():
            if isinstance(v, str) and k.lower() in CLEAN_COLS:
                record[k] = v.replace("\t", " ").replace("\r", " ").replace("\n", " ").strip()

    # project_id com base no PARTICIPANTE (escritorio credenciado -> projeto na Enter)
    PROJECT_ID_MAP = {
        "ENTER - MASCARENHAS":     "019b27ca-54f4-7582-b72b-9a324e742e8c",
        "ENTER - RENNO E MACHADO": "019b27c7-0cab-706c-b65a-75a8ab1a5970",
        "ENTER - TPC":             "019b27c9-9751-7d52-9774-9fb34616ab6f",
        "ENTER - LACERDA DINIZ":   "01a1a7eb-ef6a-79ae-a49c-d353075ae29e",
    }
    for record in result:
        participante = next(
            (record[k] for k in record if k.upper() == "PARTICIPANTE"), None
        )
        record["project_id"] = PROJECT_ID_MAP.get(participante, None)

    # Renomeia NUM_ANO_MES_EVENTO para num_ano_mes_processo
    for record in result:
        old_key = next((k for k in record if k.upper() == "NUM_ANO_MES_EVENTO"), None)
        if old_key:
            record["num_ano_mes_processo"] = record.pop(old_key)

    # Renomeia NUM_ANO_MES_ENVIO_ESCRITORIO -> num_ano_mes_envio_escritorio (lowercase).
    for record in result:
        old_key = next((k for k in record if k.upper() == "NUM_ANO_MES_ENVIO_ESCRITORIO"), None)
        if old_key and old_key != "num_ano_mes_envio_escritorio":
            record["num_ano_mes_envio_escritorio"] = record.pop(old_key)

    # Reordena: DATACADASTRO e DATAEVENTO antes de num_ano_mes_processo;
    # num_ano_mes_envio_escritorio logo APOS num_ano_mes_processo.
    def reorder(record):
        keys = list(record.keys())
        anchor = next((k for k in keys if k == "num_ano_mes_processo"), None)
        for col in ("datacadastro", "dataevento"):
            if col in keys and anchor:
                keys.remove(col)
                keys.insert(keys.index(anchor), col)
        envio = "num_ano_mes_envio_escritorio"
        if envio in keys and anchor:
            keys.remove(envio)
            keys.insert(keys.index(anchor) + 1, envio)
        return {k: record[k] for k in keys}

    result = [reorder(r) for r in result]

    # Converte colunas de flag (0/1) para int, evitando "1.0"
    FLAG_COLS = {"flg_criado_benner", "flg_contestado_benner"}
    for record in result:
        for k in list(record.keys()):
            if k.lower() in FLAG_COLS and record[k] is not None:
                try:
                    record[k] = int(float(record[k]))
                except (ValueError, TypeError):
                    pass

    return result


def run() -> list:
    """Puxa e processa, repetindo enquanto houver duplicados. Devolve os registros."""
    try:
        token = config.get_benner_token()
    except Exception as e:
        raise PipelineError(f"Nao foi possivel obter o token do Benner: {e}")
    if not token:
        raise PipelineError("Token do Benner ausente: defina BENNER_TOKEN (local) ou o secret benner_token no Control Room.")
    token = token.strip()
    if token.lower().startswith("bearer "):
        token = token[7:].strip()
    # Diagnostico seguro: tamanho + inicio do hash (nunca o valor) para comparar com o token que funciona.
    origem = "variavel de ambiente" if config.BENNER_TOKEN else "secret do Control Room"
    log(f"  Token do Benner obtido ({origem}): {len(token)} caracteres, sha256 {hashlib.sha256(token.encode()).hexdigest()[:10]}")

    for attempt in range(1, MAX_ATTEMPTS + 1):
        log(f"  Tentativa {attempt}/{MAX_ATTEMPTS}")
        try:
            result = fetch_all(token)
        except requests.exceptions.ProxyError as e:
            raise PipelineError(f"Benner: falha no proxy HTTPS do Control Room ({e}).")
        except requests.exceptions.ConnectionError as e:
            raise PipelineError(f"Benner: falha de conexao ({e}).")
        except requests.exceptions.Timeout:
            raise PipelineError(f"Benner: timeout apos {TIMEOUT}s.")
        except requests.exceptions.HTTPError as e:
            detalhe = ""
            try:
                detalhe = f" | {e.response.text[:500]}"
            except Exception:
                pass
            raise PipelineError(f"Benner: erro HTTP {e}{detalhe}")

        if not (isinstance(result, list) and result and isinstance(result[0], dict)):
            raise PipelineError(f"Benner: formato de resposta inesperado: {str(result)[:500]}")

        api_total, api_distintos = count_cases(result, "API")
        processed = process_records(result)
        csv_total, csv_distintos = count_cases(processed, "PROCESSADO")

        if not (api_total == csv_total and api_distintos == csv_distintos):
            log(f"  DIVERGENCIA: API(total={api_total}, dist={api_distintos}) "
                f"!= PROCESSADO(total={csv_total}, dist={csv_distintos}).")

        duplicados = (csv_total - csv_distintos) if csv_distintos is not None else None
        if duplicados == 0:
            log(f"  OK: {len(processed)} registros, 0 duplicados.")
            return processed

        motivo = "contagem invalida (chave ausente)" if duplicados is None else f"{duplicados} casos duplicados"
        if attempt < MAX_ATTEMPTS:
            log(f"  ATENCAO: {motivo} -- refazendo consulta em {RETRY_WAIT}s...")
            time.sleep(RETRY_WAIT)

    raise PipelineError(f"Benner: apos {MAX_ATTEMPTS} tentativas ainda ha duplicados.")
