import time

import config
from core.impact import ImpactDetector, para_telemetria

LOTE_FIFO = 32  # amostras lidas do FIFO por transação I2C (limita a RAM usada)
# Teto de lotes por esvaziamento. O FIFO cheio tem 170 amostras (~6 lotes); se ainda
# houver lote cheio depois disso, o sensor amostra mais rápido que o esperado e o
# laço nunca terminaria. O teto garante que o boot e o ciclo não travem.
MAX_LOTES = 8
# Eventos aguardando o main.py juntá-los ao buffer de envio (esvaziado a cada
# ciclo; o teto só protege a RAM se o main parar de retirar).
MAX_PENDENTES = 20


def _detalhes(e):
    if e["tipo"] == "QUEDA":
        return "altura~{} m, pico={} g{}, quedas={}".format(
            e["altura_estimada_m"], e["pico_g"], " (saturado)" if e["saturado"] else "",
            e["contador_quedas"])
    if e["tipo"] == "IMPACTO":
        return "pico={} g{}, duracao={} ms".format(
            e["pico_g"], " (saturado)" if e["saturado"] else "", e["duracao_ms"])
    if e["tipo"] == "TOMBAMENTO":
        return "angulo={} graus".format(e["angulo_graus"])
    if e["tipo"] == "LIMITE_QUEDAS":
        return "{} quedas > limite de {}".format(e["contador_quedas"], e["limite"])
    return ""


class ImpactMonitor:
    """
    Liga o acelerômetro (FIFO do MPU-6050 a 100 Hz) ao ImpactDetector.

    O loop principal continua com o ciclo de temperatura de SAMPLE_INTERVAL_SEC.
    Este monitor só precisa ser chamado com frequência suficiente para o FIFO
    não encher (~1,7 s a 100 Hz): atender() depois de cada trecho bloqueante e
    aguardar_ate() no lugar do sleep do fim do ciclo.
    """

    def __init__(self, sensores, storage):
        self.sensores = sensores
        self.storage = storage
        self.detector = ImpactDetector(
            sample_interval_ms=1000 // config.IMPACT_SAMPLE_HZ,
            accel_range_g=config.MPU_ACCEL_RANGE_G,
            freefall_threshold_g=config.IMPACT_FREEFALL_G,
            altura_moderada_m=config.DROP_MODERATE_M,
            altura_grave_m=config.DROP_SEVERE_M,
            max_quedas=config.MAX_DROPS,
            impact_threshold_g=config.IMPACT_THRESHOLD_G,
            impact_grave_g=config.IMPACT_SEVERE_G,
            tilt_threshold_deg=config.TILT_THRESHOLD_DEG,
            tilt_min_ms=config.TILT_MIN_MS,
        )
        self.amostras = 0      # amostras processadas desde o último resumo()
        self.eventos = 0       # eventos desde o último resumo()
        self.pendentes = []    # (ts do RTC ou None, ticks_ms, values) a enviar
        sensores.iniciar_fifo_acelerometro(config.IMPACT_SAMPLE_HZ)

    def calibrar(self, duracao_ms=500):
        """
        Define a posição "em pé" pela média de ~duracao_ms de leituras.
        Chamar no boot, com a caixa parada e na posição normal de transporte.
        Retorna False se nenhuma amostra chegou (o detector então calibra com
        a primeira amostra que receber).
        """
        self.sensores.resetar_fifo_acelerometro()
        time.sleep_ms(duracao_ms + 20)
        sx = sy = sz = 0.0
        n = 0
        for _ in range(MAX_LOTES):
            lote = self.sensores.ler_fifo_acelerometro(LOTE_FIFO)
            print("[DBG] calibrar lote:", None if lote is None else len(lote))  # DBG
            if not lote:
                break
            for ax, ay, az in lote:
                sx += ax
                sy += ay
                sz += az
            n += len(lote)
            if len(lote) < LOTE_FIFO:
                break
        else:
            print("[IMPACTO] AVISO: FIFO enche mais rápido que o esperado; "
                  "confira a taxa com tests/hardware_impact.py")
        if n == 0:
            return False
        self.detector.calibrar(sx / n, sy / n, sz / n)
        return True

    def atender(self):
        """Esvazia o FIFO e passa todas as amostras ao detector (até MAX_LOTES lotes)."""
        for _ in range(MAX_LOTES):
            lote = self.sensores.ler_fifo_acelerometro(LOTE_FIFO)
            if lote is None:
                self.detector.marcar_lacuna()
                print("[IMPACTO] AVISO: FIFO do MPU-6050 transbordou, amostras perdidas")
                return
            for ax, ay, az in lote:
                for e in self.detector.adicionar_amostra(ax, ay, az):
                    self._tratar_evento(e)
            self.amostras += len(lote)
            if len(lote) < LOTE_FIFO:
                return

    def aguardar_ate(self, prazo):
        """Substitui o time.sleep_ms do fim do ciclo: dorme em fatias de
        IMPACT_POLL_MS esvaziando o FIFO, até o instante `prazo` (ticks_ms)."""
        while True:
            self.atender()
            restante = time.ticks_diff(prazo, time.ticks_ms())
            if restante <= 0:
                return
            time.sleep_ms(min(restante, config.IMPACT_POLL_MS))

    def resumo(self, periodo_s=None):
        """Linha de status para o terminal. Zera os contadores do ciclo.
        periodo_s: duração do ciclo, para mostrar quantas amostras eram esperadas."""
        d = self.detector
        esperadas = config.IMPACT_SAMPLE_HZ * (periodo_s or config.SAMPLE_INTERVAL_SEC)
        texto = "{} amostras (~{} esperadas), {} evento(s), quedas={}, angulo={:.0f} graus, lacunas={}".format(
            self.amostras, esperadas, self.eventos, d.contador_quedas, d.angulo, d.lacunas)
        self.amostras = 0
        self.eventos = 0
        return texto

    def _tratar_evento(self, e):
        # Horário do RTC no momento em que o evento foi processado: até ~1 s
        # depois do evento real (tempo que a amostra esperou no FIFO).
        ts = self.sensores.ler_timestamp()
        self.eventos += 1
        try:
            self.storage.registrar_impacto(ts, e)
        except OSError as err:
            print("[IMPACTO] Falha ao gravar no CSV: {}".format(err))

        print("[IMPACTO] {} | {} {} | {}".format(ts, e["tipo"], e["severidade"], _detalhes(e)))

        # Todo evento (LEVE, MODERADA ou GRAVE) vai para a telemetria; o main.py
        # retira com retirar_pendentes() e junta ao buffer da temperatura.
        if len(self.pendentes) >= MAX_PENDENTES:
            self.pendentes.pop(0)
            print("[IMPACTO] AVISO: fila de envio cheia, evento mais antigo descartado")
        self.pendentes.append((ts, time.ticks_ms(), para_telemetria(e)))

    def retirar_pendentes(self):
        """Devolve e esvazia a lista de eventos a enviar: (ts, ticks_ms, values).
        ts é a string do RTC ("YYYY-MM-DD HH:MM:SS") ou None se o RTC falhou."""
        p = self.pendentes
        self.pendentes = []
        return p
