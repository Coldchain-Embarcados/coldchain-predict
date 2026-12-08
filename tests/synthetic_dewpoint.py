import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from core.predictor import ColdChainPredictor, ponto_orvalho

# Só a UMIDADE do DHT22 é usada; a temperatura é a do DS18B20 (carga). Ar fechado = Td constante.


def ur_do_orvalho(temp, td):
    """UR (%) do ar a `temp` °C com ponto de orvalho `td` (inversa de ponto_orvalho)."""
    ur = 100.0 * math.exp((17.62 * td) / (243.12 + td) - (17.62 * temp) / (243.12 + temp))
    return min(100.0, ur)


def cenario_falha_compressor():
    """Câmara fechada: T sobe, UR cai, Td constante. Não deve haver troca de ar."""
    td = ponto_orvalho(4.0, 75.0)
    return [(4.0 + 0.3 * i, ur_do_orvalho(4.0 + 0.3 * i, td)) for i in range(25)]


def cenario_porta_aberta():
    """Estável a ~4°C, porta abre no minuto 15: entra ar mais úmido (Td salta) e a carga sobe."""
    td_antes, td_depois = ponto_orvalho(4.0, 75.0), 3.0
    dados = []
    for i in range(30):
        t = 4.0 if i < 15 else 4.0 + 0.4 * (i - 14)
        dados.append((t, ur_do_orvalho(t, td_antes if i < 15 else td_depois)))
    return dados


def cenario_risco_condensacao():
    """Carga a 4°C e o ar do compartimento ficando saturado: a margem T - Td cai abaixo do limiar."""
    dados = []
    for i in range(25):
        td = -1.0 + 0.2 * i          # Td sobe devagar (sem salto) até quase igualar a carga
        dados.append((4.0, ur_do_orvalho(4.0, td)))
    return dados


def rodar(nome, dados):
    p = ColdChainPredictor(2.0, 8.0, window_size=10, sample_interval_min=1.0, alert_horizon_min=15.0)
    print("=" * 96)
    print(nome)
    print("=" * 96)
    print(f"{'Min':<4} | {'Carga':<6} | {'UR%':<5} | {'Td':<6} | {'Margem':<6} | {'Condens.':<8} | {'TrocaAr':<7} | {'Janela':<6} | Status")
    print("-" * 96)
    trocas = riscos = 0
    for m, (t, ur) in enumerate(dados, start=1):
        p.adicionar_leitura(t, ur)
        r = p.avaliacao()
        trocas += r["troca_ar"]
        riscos += r["risco_condensacao"]
        print(f"{m:<4} | {t:<6.2f} | {ur:<5.1f} | {r['ponto_orvalho']:<6} | {r['margem_condensacao']:<6} | "
              f"{str(r['risco_condensacao']):<8} | {str(r['troca_ar']):<7} | {len(p.window):<6} | {r['tipo']}")
    print(f"-> Trocas de ar detectadas: {trocas} | Amostras com risco de condensação: {riscos}\n")


if __name__ == "__main__":
    rodar("CENÁRIO A: falha de compressor (porta fechada) - Td constante, janela nunca descartada", cenario_falha_compressor())
    rodar("CENÁRIO B: porta aberta no min 15 - Td salta, janela descartada", cenario_porta_aberta())
    rodar("CENÁRIO C: ar saturando perto da carga - margem de condensação cai", cenario_risco_condensacao())
