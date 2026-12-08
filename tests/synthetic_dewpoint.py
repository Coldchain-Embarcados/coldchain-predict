import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from core.predictor import ColdChainPredictor, ponto_orvalho

# Ar da câmara: 5°C com UR 70% (Td ~ -0.2°C). Ar externo: 25°C com UR 60% (Td ~ 16.7°C).


def cenario_falha_compressor():
    """Câmara fechada: T sobe, UR cai, Td constante. Não deve haver troca de ar."""
    dados = []
    for i in range(25):
        t_carga = 4.0 + 0.3 * i
        t_ar = 5.0 + 0.3 * i
        # UR cai de modo a manter o mesmo Td
        td = ponto_orvalho(5.0, 70.0)
        ur = 100.0 * pow(2.718281828, (17.62 * td) / (243.12 + td) - (17.62 * t_ar) / (243.12 + t_ar))
        dados.append((t_carga, t_ar, ur))
    return dados


def cenario_porta_aberta():
    """Estável a ~4°C, porta abre no minuto 15: entra ar úmido e a carga começa a subir."""
    dados = []
    for i in range(30):
        if i < 15:
            dados.append((4.0, 5.0, 70.0))
        else:
            k = i - 14
            dados.append((4.0 + 0.4 * k, 9.0 + 0.5 * k, 85.0))  # ar úmido entra de uma vez
    return dados


def rodar(nome, dados):
    p = ColdChainPredictor(2.0, 8.0, window_size=10, sample_interval_min=1.0, alert_horizon_min=15.0)
    print("=" * 92)
    print(nome)
    print("=" * 92)
    print(f"{'Min':<4} | {'Carga':<6} | {'Ar':<6} | {'UR%':<5} | {'Td':<6} | {'Spread':<6} | {'TrocaAr':<7} | {'Janela':<6} | Status")
    print("-" * 92)
    trocas = 0
    for m, (t, t_ar, ur) in enumerate(dados, start=1):
        p.adicionar_leitura(t, t_ar, ur)
        r = p.avaliacao()
        trocas += r["troca_ar"]
        print(f"{m:<4} | {t:<6.2f} | {t_ar:<6.2f} | {ur:<5.1f} | {r['ponto_orvalho']:<6} | {r['spread']:<6} | "
              f"{str(r['troca_ar']):<7} | {len(p.window):<6} | {r['tipo']}")
    print(f"-> Trocas de ar detectadas: {trocas}\n")


if __name__ == "__main__":
    rodar("CENÁRIO A: falha de compressor (porta fechada) - Td constante, janela nunca descartada", cenario_falha_compressor())
    rodar("CENÁRIO B: porta aberta no min 15 - Td salta, janela descartada", cenario_porta_aberta())
