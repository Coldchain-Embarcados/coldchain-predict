import gc
import time

import config
from core.impact_monitor import ImpactMonitor
from core.predictor import ColdChainPredictor
from core.sensors import SensorManager
from core.storage import LocalStorage

# def acionar_modem_4g_stub(timestamp, resultado):
#     """Stub provisório até integrarmos o módulo 4G via UART."""
#     print("\n" + "!" * 60)
#     print(f"[GATILHO 4G ATIVADO] {timestamp} -> Motivo: {resultado['tipo']}")
#     print(f"Payload p/ envio: Temp={resultado['temp_atual']}°C | "
#           f"Taxa={resultado.get('taxa_variacao_min')}°C/min | "
#           f"TTV={resultado.get('ttv_min')} min")
#     print("!" * 60 + "\n")

def main():
    print("Iniciando Nó Sensor de Cadeia de Frio (ESP32-C3)...")
    sensores = SensorManager()
    storage = LocalStorage()
    predictor = ColdChainPredictor(
        t_min=config.TEMP_MIN,
        t_max=config.TEMP_MAX,
        window_size=config.WINDOW_SIZE,
        sample_interval_min=config.SAMPLE_INTERVAL_MIN,
        alert_horizon_min=config.ALERT_HORIZON_MIN,
        salto_orvalho=config.DEWPOINT_JUMP_C,
        amostras_mantidas=config.WINDOW_KEEP_ON_AIR_CHANGE,
        margem_condensacao_c=config.CONDENSATION_MARGIN_C
    )

    # Detecção de impacto: o MPU-6050 amostra a 100 Hz no próprio FIFO, em
    # paralelo ao ciclo de temperatura; o loop só esvazia o FIFO.
    impactos = ImpactMonitor(sensores, storage)
    print("[DBG] ImpactMonitor criado")  # DBG
    print("Calibrando orientação do acelerômetro (caixa parada, em pé)...")
    t0 = time.ticks_ms()  # DBG
    ok = impactos.calibrar()
    print("[DBG] calibrar() retornou {} em {} ms".format(ok, time.ticks_diff(time.ticks_ms(), t0)))  # DBG
    if not ok:
        print("AVISO: FIFO do MPU-6050 sem amostras na calibração; confira o sensor.")

    intervalo_ms = config.SAMPLE_INTERVAL_SEC * 1000
    proximo = time.ticks_ms()  # instante em que o ciclo atual deve começar

    ciclo = 0
    while True:
        inicio = time.ticks_ms()
        ciclo += 1
        print("[DBG] ciclo {} inicio".format(ciclo))  # DBG
        ts = sensores.ler_timestamp()
        print("[DBG] RTC ok")  # DBG
        temp = sensores.ler_temperatura()  # bloqueia ~750 ms (conversão do DS18B20)
        print("[DBG] DS18B20 ok")  # DBG
        impactos.atender()                 # esvazia o FIFO antes que encha (~1,7 s)
        print("[DBG] atender() ok")  # DBG
        temp_dht, umid = sensores.ler_ambiente()  # só a umidade é usada; temp_dht é descartada
        print("[DBG] DHT22 ok")  # DBG

        # Debug DHT22
        if umid is not None:
            print(f"[{ciclo:03d}] DHT22: Umidade={umid:.1f}% (temp {temp_dht:.1f}°C, não usada)")
        else:
            print(f"[{ciclo:03d}] Falha na leitura do DHT22.")

        # Debug detecção de impacto (amostras do ciclo anterior)
        print(f"[{ciclo:03d}] Impacto: {impactos.resumo()}")

        # Predição temperatura DS18B20
        if temp is not None:
            predictor.adicionar_leitura(temp, umid)
            res = predictor.avaliacao()

            # Salva no CSV local dentro da Flash do ESP32
            try:
                storage.registrar(ts, res)
            except OSError as e:
                print(f"[{ciclo:03d}] Falha ao gravar no CSV: {e}")

            print(f"[{ciclo:03d}] {ts} | Temp: {temp:.2f}°C | "
                  f"Status: {res['tipo']} | Taxa: {res.get('taxa_variacao_min')} | "
                  f"TTV: {res.get('ttv_min')} | Proj({config.ALERT_HORIZON_MIN:.0f}min): "
                  f"{res.get('temp_projetada')} | Td: {res.get('ponto_orvalho')} | "
                  f"Margem: {res.get('margem_condensacao')} | TrocaAr: {res.get('troca_ar')} | Janela: {len(predictor.window)}/{config.WINDOW_SIZE}")

            # Regra de negócio: só liga o 4G se houver violação prevista ou real
            # if res.get("alerta"):
            #     acionar_modem_4g_stub(ts, res)
        else:
            print(f"[{ciclo:03d}] {ts} | Falha na leitura da temperatura. Tentando no próximo ciclo...")

        gc.collect()  # Limpa memória RAM do microcontrolador

        # Período fixo: dorme só o que sobra do intervalo, sem acumular deriva
        proximo = time.ticks_add(proximo, intervalo_ms)
        restante = time.ticks_diff(proximo, time.ticks_ms())
        duracao = time.ticks_diff(time.ticks_ms(), inicio)
        if restante > 0:
            print(f"[{ciclo:03d}] Ciclo levou {duracao} ms, dormindo {restante} ms")
            impactos.aguardar_ate(proximo)  # "dorme" esvaziando o FIFO a cada IMPACT_POLL_MS
        else:
            # Ciclo passou do intervalo: não tenta "recuperar", reinicia a referência
            print(f"[{ciclo:03d}] AVISO: ciclo levou {duracao} ms (> {intervalo_ms} ms)")
            impactos.atender()
            proximo = time.ticks_ms()

if __name__ == "__main__":
    main()