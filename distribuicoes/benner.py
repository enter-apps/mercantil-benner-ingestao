"""
Leitura do datasource de distribuicoes no Benner.

O datasource devolve uma linha por dia de cadastro e grupo, onde grupo e o nome
do escritorio quando ele e da Enter ('ENTER - ...') e 'NAO ENTER' para todos os
outros, juntos. Colunas esperadas (maiusculas ou minusculas): DATA_CADASTRO,
GRUPO, QTD.

Como na ingestao, a chamada sai pelo proxy HTTPS do Control Room (o Benner recusa
chamadas diretas do Railway) e o token e lido do secret `benner_token` na hora.
"""

import base64
import hashlib
import time
from datetime import date, datetime

import requests
from requests.adapters import HTTPAdapter

from . import DistribError, config
from .log import log

TIMEOUT = 60
PAGE_SIZE = 1000
MAX_ATTEMPTS = 3
RETRY_WAIT = 15


# -- Credenciais -----------------------------------------------------------------------

def _managed_secret(alias: str) -> str:
    """Secret do Control Room (Braveheart) pelo alias. '' se nao houver broker."""
    if not (config.BRAVEHEART_SECRETS_URL and config.BRAVEHEART_WORKLOAD_TOKEN):
        return ""
    url = config.BRAVEHEART_SECRETS_URL.rstrip("/") + "/runtime/v1/credentials:acquire"
    for _ in range(4):
        r = requests.post(url, headers={"Authorization": "Bearer " + config.BRAVEHEART_WORKLOAD_TOKEN},
                          json={"binding": alias}, timeout=10, allow_redirects=False)
        if r.status_code == 202:
            time.sleep(min(int(r.headers.get("Retry-After", "5") or 5), 30))
            continue
        if r.status_code in (403, 404):
            raise DistribError(f"Secret '{alias}' sem acesso aprovado no Control Room ({r.status_code}).")
        if r.status_code != 200:
            raise DistribError(f"Secret '{alias}': o Control Room respondeu {r.status_code}.")  # nunca logar o corpo
        data = r.json().get("data") or {}
        return data.get("value") or data.get("token") or data.get("url") or ""
    raise DistribError(f"Secret '{alias}' ainda em preparacao no Control Room.")


def benner_token() -> str:
    token = config.BENNER_TOKEN or _managed_secret(config.BENNER_SECRET_ALIAS)
    token = (token or "").strip()
    if token.lower().startswith("bearer "):
        token = token[7:].strip()
    if not token:
        raise DistribError("Token do Benner ausente (secret benner_token ou BENNER_TOKEN local).")
    return token


def slack_webhook() -> str:
    if config.SLACK_WEBHOOK_URL:
        return config.SLACK_WEBHOOK_URL
    try:
        return _managed_secret(config.SLACK_SECRET_ALIAS)
    except DistribError:
        return ""


# -- HTTP ----------------------------------------------------------------------------

class _ProxyAuthAdapter(HTTPAdapter):
    def proxy_headers(self, proxy):
        cred = base64.b64encode(config.HTTP_PROXY_CREDENTIALS.encode()).decode()
        return {"Proxy-Authorization": "Basic " + cred}


def _session() -> requests.Session:
    s = requests.Session()
    s.trust_env = False
    if config.HTTPS_PROXY_URL:
        s.proxies = {"https": config.HTTPS_PROXY_URL, "http": config.HTTPS_PROXY_URL}
        if config.HTTP_PROXY_CREDENTIALS:
            s.mount("https://", _ProxyAuthAdapter())
            s.mount("http://", _ProxyAuthAdapter())
    return s


def _extract(data):
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for key in ("data", "items", "records", "result", "results"):
            if isinstance(data.get(key), list):
                return data[key]
    return None


def _fetch_all(session: requests.Session, token: str) -> list:
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
    out, start = [], 0
    while True:
        r = session.get(config.endpoint(), headers=headers,
                        params={"startIndex": start, "count": PAGE_SIZE}, timeout=TIMEOUT)
        if r.status_code in (401, 403):
            motivo = " ".join((r.text or "").split())[:300]
            raise DistribError(f"Benner recusou a chamada ({r.status_code}). Resposta: {motivo or '(vazia)'}")
        if r.status_code == 404:
            raise DistribError(f"Datasource {config.DATASOURCE} nao encontrado no Benner (404). "
                               "Confira o nome em DISTRIB_DATASOURCE.")
        if r.status_code >= 400:
            # O corpo do erro do Benner (ex.: ORA-xxxxx da consulta do datasource) nao contem o token.
            corpo = " ".join((r.text or "").split())[:800]
            raise DistribError(f"Benner respondeu {r.status_code} para o datasource {config.DATASOURCE} "
                               f"(startIndex={start}). Resposta: {corpo or '(vazia)'}")
        page = _extract(r.json())
        if page is None:
            raise DistribError(f"Benner: formato de resposta inesperado: {r.text[:300]}")
        out.extend(page)
        if len(page) < PAGE_SIZE:
            return out
        start += PAGE_SIZE


# -- Normalizacao -------------------------------------------------------------------------

def _key(rec: dict, nome: str):
    """Valor da coluna `nome` sem depender de maiusculas; prefere a variante .TOUI se houver."""
    alvo = nome.lower()
    for k in rec:
        if k.lower() == alvo + ".toui":
            return rec[k]
    for k in rec:
        if k.lower() == alvo:
            return rec[k]
    raise DistribError(f"Coluna {nome.upper()} ausente no datasource. Colunas recebidas: {', '.join(rec.keys())}")


def parse_date(v) -> date:
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    s = str(v or "").strip()
    for fmt, n in (("%Y-%m-%d", 10), ("%d/%m/%Y", 10)):
        try:
            return datetime.strptime(s[:n], fmt).date()
        except ValueError:
            pass
    raise DistribError(f"Data em formato inesperado no datasource: {s!r}")


def normalize(records: list) -> list[dict]:
    """Lista de {data, grupo, qtd}. Agrega se o Benner repetir (data, grupo)."""
    agg: dict[tuple, int] = {}
    for rec in records:
        d = parse_date(_key(rec, "data_cadastro"))
        g = " ".join(str(_key(rec, "grupo") or "").split()).upper() or config.GRUPO_FORA
        try:
            q = int(float(_key(rec, "qtd") or 0))
        except (TypeError, ValueError):
            raise DistribError(f"QTD nao numerica no datasource: {rec}")
        agg[(d, g)] = agg.get((d, g), 0) + q
    return [{"data": d, "grupo": g, "qtd": q} for (d, g), q in sorted(agg.items())]


def fetch() -> list[dict]:
    token = benner_token()
    log(f"  Token do Benner obtido: {len(token)} caracteres, sha256 {hashlib.sha256(token.encode()).hexdigest()[:10]}")
    log(f"  Datasource {config.DATASOURCE}" + (" (via proxy HTTPS do Control Room)" if config.HTTPS_PROXY_URL else ""))
    session = _session()
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            raw = _fetch_all(session, token)
            break
        except (requests.exceptions.ConnectionError, requests.exceptions.Timeout) as e:
            if attempt == MAX_ATTEMPTS:
                raise DistribError(f"Benner: falha de conexao apos {MAX_ATTEMPTS} tentativas ({type(e).__name__}: {e}).")
            log(f"  Falha de conexao com o Benner ({type(e).__name__}), nova tentativa em {RETRY_WAIT}s...")
            time.sleep(RETRY_WAIT)
        except requests.exceptions.HTTPError as e:
            raise DistribError(f"Benner: erro HTTP {e}")
    if not raw:
        raise DistribError("Benner devolveu o datasource vazio.")
    rows = normalize(raw)
    log(f"  {len(raw)} linhas recebidas -> {len(rows)} combinacoes dia x grupo, "
        f"de {rows[0]['data']:%d/%m/%Y} a {rows[-1]['data']:%d/%m/%Y}")
    return rows


# -- Diagnostico ------------------------------------------------------------------------

def diagnostico() -> list[dict]:
    """Chamadas de teste ao Benner para isolar um erro do datasource.
    Mostra status e o inicio da resposta; do datasource da ingestao mostra so os nomes das colunas."""
    token = benner_token()
    session = _session()
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
    ds = config.DATASOURCE
    testes = [
        ("Datasource de distribuições, paginado (como a rotina chama)", ds, {"startIndex": 0, "count": 1000}),
        ("Datasource de distribuições, página de 10", ds, {"startIndex": 0, "count": 10}),
        ("Datasource de distribuições, sem paginação", ds, None),
        ("Datasource da ingestão (sabidamente ok), 1 linha", "K_ENTER_PROCESSOS_ENTER_1", {"startIndex": 0, "count": 1}),
        ("Nome que não existe (para comparar com o erro)", "K_ENTER_NAO_EXISTE_TESTE", {"startIndex": 0, "count": 1}),
    ]
    out = []
    for titulo, nome, params in testes:
        t0 = time.monotonic()
        try:
            r = session.get(f"{config.BENNER_BASE_URL}/{nome}", headers=headers, params=params, timeout=TIMEOUT)
            status = r.status_code
            if nome == "K_ENTER_PROCESSOS_ENTER_1" and status == 200:
                page = _extract(r.json()) or []
                resp = f"{len(page)} linha(s); colunas: {', '.join(page[0].keys()) if page else '-'}"
            else:
                resp = " ".join((r.text or "").split())[:400]
        except Exception as e:
            status, resp = "-", f"{type(e).__name__}: {e}"
        out.append({"teste": titulo, "datasource": nome, "status": status, "resposta": resp,
                    "ms": round((time.monotonic() - t0) * 1000)})
    return out
