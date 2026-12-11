"""
Rotina de distribuicoes e share of wallet (SoW) do Mercantil (Linear BERG-88).

Separada da ingestao da carteira (pacote `pipeline`, BERG-52): tem cliente do
Benner, gravacao, auditoria, alertas e agenda proprios. As duas so dividem o
servico `web` do Railway (e com ele as capabilities e secrets do Control Room)
e a pagina de status.

Guarda so volumetria: pastas cadastradas por dia, por escritorio da Enter, e um
unico total "NAO ENTER" para o resto. Nenhum dado de outro escritorio sai do Benner.
"""


class DistribError(Exception):
    """Falha esperada e explicada (aborta a rodada com mensagem clara)."""
