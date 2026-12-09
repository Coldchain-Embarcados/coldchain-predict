import os

import config

CABECALHO = "timestamp,tipo,alerta,temp_atual,temp_projetada,taxa_variacao_min,ttv_min,ponto_orvalho,margem_condensacao,risco_condensacao,troca_ar\n"

# Colunas do log de impactos (mesmos nomes do evento de core/impact.py)
COLUNAS_IMPACTO = ("tipo", "severidade", "alerta", "altura_estimada_m", "queda_livre_ms", "pico_g",
                   "saturado", "duracao_ms", "angulo_graus", "contador_quedas")
CABECALHO_IMPACTO = "timestamp," + ",".join(COLUNAS_IMPACTO) + "\n"


def _campo(valor):
    return "" if valor is None else str(valor)


def _criar_se_nao_existe(filename, cabecalho):
    try:
        os.stat(filename)
    except OSError:
        with open(filename, "w") as f:
            f.write(cabecalho)


class LocalStorage:
    """Logger CSV na Flash do ESP32: uma linha por avaliação do predictor
    e, em outro arquivo, uma linha por evento de impacto."""
    def __init__(self, filename=None, impact_filename=None):
        self.filename = filename or config.LOG_FILENAME
        self.impact_filename = impact_filename or config.IMPACT_LOG_FILENAME
        _criar_se_nao_existe(self.filename, CABECALHO)
        _criar_se_nao_existe(self.impact_filename, CABECALHO_IMPACTO)

    def registrar_impacto(self, timestamp, evento):
        """Acrescenta um evento do ImpactDetector ao log de impactos."""
        linha = ",".join([_campo(timestamp)] + [_campo(evento.get(k)) for k in COLUNAS_IMPACTO]) + "\n"
        with open(self.impact_filename, "a") as f:
            f.write(linha)

    def registrar(self, timestamp, res):
        """Acrescenta uma linha ao CSV. Campos ausentes ficam vazios."""
        linha = ",".join([
            _campo(timestamp),
            _campo(res.get("tipo", res.get("status"))),
            _campo(res.get("alerta", False)),
            _campo(res.get("temp_atual")),
            _campo(res.get("temp_projetada")),
            _campo(res.get("taxa_variacao_min")),
            _campo(res.get("ttv_min")),
            _campo(res.get("ponto_orvalho")),
            _campo(res.get("margem_condensacao")),
            _campo(res.get("risco_condensacao")),
            _campo(res.get("troca_ar")),
        ]) + "\n"
        with open(self.filename, "a") as f:
            f.write(linha)
