import gc
import time

import config
from core.impact_monitor import ImpactMonitor
from core.modem_4g import Modem4G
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

RTC_OFFSET_H = 0

def ts_para_epoch_ms(ts):
    # ts: "YYYY-MM-DD HH:MM:SS". No MicroPython do ESP32, mktime conta desde 2000-01-01.
    d, h = ts.split(" ")
    a, mo, di = [int(x) for x in d.split("-")]
    hh, mi, ss = [int(x) for x in h.split(":")]
    seg = time.mktime((a, mo, di, hh, mi, ss, 0, 0)) + 946684800
    return (seg + RTC_OFFSET_H * 3600) * 1000

def montar_ponto(ts_ms, temp, umid, res):
    values = {"temp_atual": temp,
              "tipo": res.get("tipo", res.get("status")),
              "alerta": bool(res.get("alerta", False))}
    for k in ("temp_projetada", "taxa_variacao_min", "ttv_min", "ponto_orvalho",
              "margem_condensacao", "risco_condensacao", "troca_ar"):
        v = res.get(k)
        if v is not None:          # não enviar null: omitir a chave
            values[k] = v
    if umid is not None:
        values["umidade"] = umid
    return {"ts": ts_ms, "values": values}

def limitar_buffer(buffer):
    """Mantém no máximo BUFFER_MAX_PONTOS pontos. Descarta primeiro a leitura de
    temperatura mais antiga; um evento de impacto só sai se não houver outra."""
    while len(buffer) > config.BUFFER_MAX_PONTOS:
        for i, p in enumerate(buffer):
            if "evento" not in p["values"]:
                buffer.pop(i)
                break
        else:
            buffer.pop(0)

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

    # Modem 4G: as esperas dos comandos AT esvaziam o FIFO do MPU-6050.
    # Se a rede falhar aqui, segue medindo; publicar() tenta reconectar a cada ciclo.
    modem = Modem4G(ocioso=impactos.atender)
    print("Conectando 4G / ThingsBoard...")
    if not modem.iniciar():
        print("AVISO: sem 4G/MQTT no boot; os pontos ficam no buffer.")

    intervalo_ms = config.SAMPLE_INTERVAL_SEC * 1000
    proximo = time.ticks_ms()  # instante em que o ciclo atual deve começar

    buffer = []                         # pontos ainda não enviados (no máximo BUFFER_MAX_PONTOS)
    ref_ts_ms = None                    # último timestamp válido do RTC (epoch ms)...
    ref_tick = None                     # ...e o ticks_ms em que foi lido, p/ estimar se o RTC falhar
    ultimo_envio = time.ticks_ms()
    ultimo_ts_impacto = 0               # ts do último evento enfileirado (evita ts repetido)

    ciclo = 0
    while True:
        inicio = time.ticks_ms()
        ciclo += 1
        alerta = False
        print("[DBG] ciclo {} inicio".format(ciclo))  # DBG
        ts = sensores.ler_timestamp()
        print("[DBG] RTC ok")  # DBG

        # Timestamp do ponto (epoch ms). Se o RTC falhar, extrapola a partir da última
        # leitura válida + tempo decorrido; sem nenhuma leitura válida ainda, fica None.
        ts_ms = None
        if ts is not None:
            try:
                ts_ms = ts_para_epoch_ms(ts)
                ref_ts_ms, ref_tick = ts_ms, time.ticks_ms()
            except (ValueError, OverflowError):
                ts_ms = None
        if ts_ms is None and ref_ts_ms is not None:
            ts_ms = ref_ts_ms + time.ticks_diff(time.ticks_ms(), ref_tick)
            print(f"[{ciclo:03d}] AVISO: RTC falhou, timestamp estimado")
            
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

            if ts_ms is not None:  # sem timestamp o ThingsBoard usaria a hora de chegada: não enviar
                buffer.append(montar_ponto(ts_ms, temp, umid, res))
            alerta = bool(res.get("alerta", False))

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

        # Eventos de impacto (todas as severidades) desde o último ciclo.
        # Retirados aqui, antes do envio: os detectados durante o publicar()
        # (o modem esvazia o FIFO nas esperas) ficam para o próximo ciclo.
        for ts_ev, tick_ev, values in impactos.retirar_pendentes():
            ts_ev_ms = None
            if ts_ev is not None:
                try:
                    ts_ev_ms = ts_para_epoch_ms(ts_ev)
                except (ValueError, OverflowError):
                    ts_ev_ms = None
            if ts_ev_ms is None and ref_ts_ms is not None:
                ts_ev_ms = ref_ts_ms + time.ticks_diff(tick_ev, ref_tick)
            if ts_ev_ms is None:
                print(f"[{ciclo:03d}] AVISO: impacto sem timestamp, não enviado (fica no CSV)")
                continue
            # O RTC tem resolução de 1 s: dois eventos no mesmo segundo teriam o
            # mesmo ts e o ThingsBoard guardaria só o último. Desempata em +1 ms.
            if ts_ev_ms <= ultimo_ts_impacto:
                ts_ev_ms = ultimo_ts_impacto + 1
            ultimo_ts_impacto = ts_ev_ms
            buffer.append({"ts": ts_ev_ms, "values": values})
            alerta = alerta or values["alerta_impacto"]
        limitar_buffer(buffer)

        # Por enquanto envia toda leitura. Para voltar a só alerta + heartbeat:
        # vencido = time.ticks_diff(time.ticks_ms(), ultimo_envio) >= config.HEARTBEAT_SEC * 1000
        # if buffer and (alerta or vencido):
        if buffer:
            n = modem.publicar(buffer)
            print(f"[{ciclo:03d}] [4G] {n}/{len(buffer)} ponto(s) enviados")
            if n:
                buffer = buffer[n:]
                ultimo_envio = time.ticks_ms()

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