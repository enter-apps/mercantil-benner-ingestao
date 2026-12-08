"""Pipeline Mercantil: Benner -> joins com dados da Enter -> ai_deployment."""


class PipelineError(Exception):
    """Falha esperada/explicada do pipeline (aborta a rodada sem retry)."""
