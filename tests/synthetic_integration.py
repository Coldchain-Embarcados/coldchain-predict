# Teste de integração do firmware no PC: roda o main.py de verdade com o
# hardware emulado (relógio virtual, MPU-6050 com FIFO, DS3231, DS18B20, DHT22).
#
# Confere que a detecção de impacto funciona junto com o ciclo de temperatura:
#   - queda que acontece DURANTE os 750 ms de conversão do DS18B20 (loop bloqueado);
#   - tombamento;
#   - bloqueio longo (ex.: envio 4G) que faz o FIFO transbordar;
#   - todo evento de impacto (qualquer severidade) é publicado junto com a
#     temperatura (o modem 4G é substituído por um falso que guarda os pontos).
#
# O MPU-6050 aqui é uma emulação dos registradores usados (0x19, 0x1A, 0x1C,
# 0x23, 0x6A, 0x72, 0x74), feita a partir do register map. Ela valida a lógica
# do firmware, não substitui o teste na placa (tests/hardware_impact.py).
#
#   py tests/synthetic_integration.py
import os
import sys
import tempfile
import types

RAIZ = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, RAIZ)

try:
    sys.stdout.reconfigure(encoding="utf-8")
except AttributeError:
    pass

import calendar
import io
import math
import struct
import time
from contextlib import redirect_stdout


class FimSimulacao(Exception):
    pass


# ----------------------------------------------------------------------
# Relógio virtual (substitui ticks_ms / sleep_ms do MicroPython)
# ----------------------------------------------------------------------
class Relogio:
    def __init__(self, fim_ms):
        self.ms = 0.0
        self.fim_ms = fim_ms

    def avancar(self, ms):
        self.ms += ms
        if self.ms > self.fim_ms:
            raise FimSimulacao()


relogio = None


def instalar_time():
    time.ticks_ms = lambda: int(relogio.ms)
    time.ticks_add = lambda a, b: a + b
    time.ticks_diff = lambda a, b: a - b
    time.sleep_ms = lambda ms: relogio.avancar(ms)
    # mktime do MicroPython: tupla de 8 campos, segundos desde 2000-01-01
    time.mktime = lambda t: calendar.timegm(tuple(t[:6]) + (0, 0, 0)) - 946684800


# ----------------------------------------------------------------------
# MPU-6050 emulado (FIFO) + DS3231
# ----------------------------------------------------------------------
class MPUEmulado:
    LSB = {0x00: 16384.0, 0x08: 8192.0, 0x10: 4096.0, 0x18: 2048.0}

    def __init__(self, perfil):
        self.perfil = perfil       # f(t_s) -> (ax, ay, az) em g
        self.regs = {0x19: 0, 0x1A: 0, 0x1C: 0, 0x23: 0, 0x6A: 0}
        self.fifo = bytearray()
        self.proxima_amostra_ms = None
        self.transbordos = 0

    def _periodo_ms(self):
        base = 8000 if self.regs[0x1A] & 0x07 in (0, 7) else 1000
        return 1000.0 * (1 + self.regs[0x19]) / base

    def _atualizar(self):
        """Gera as amostras que o sensor teria gravado no FIFO até agora."""
        ligado = self.regs[0x6A] & 0x40 and self.regs[0x23] & 0x08
        if not ligado:
            self.proxima_amostra_ms = None
            return
        if self.proxima_amostra_ms is None:
            self.proxima_amostra_ms = relogio.ms + self._periodo_ms()
        lsb = self.LSB[self.regs[0x1C]]
        while self.proxima_amostra_ms <= relogio.ms:
            ax, ay, az = self.perfil(self.proxima_amostra_ms / 1000.0)
            vals = [max(-32768, min(32767, int(round(v * lsb)))) for v in (ax, ay, az)]
            self.fifo += struct.pack(">hhh", *vals)
            if len(self.fifo) > 1024:          # cheio: descarta os bytes mais antigos
                del self.fifo[:len(self.fifo) - 1024]
                self.transbordos += 1
            self.proxima_amostra_ms += self._periodo_ms()

    def escrever(self, reg, data):
        self._atualizar()
        v = data[0]
        if reg == 0x6A and v & 0x04:           # FIFO_RESET
            self.fifo = bytearray()
            v &= ~0x04
        self.regs[reg] = v
        self._atualizar()

    def ler(self, reg, n):
        self._atualizar()
        if reg == 0x72:
            c = len(self.fifo)
            return bytes([c >> 8, c & 0xFF])
        if reg == 0x74:
            dados = bytes(self.fifo[:n])
            del self.fifo[:n]
            return dados
        if reg == 0x3B:                         # leitura direta (read_all)
            ax, ay, az = self.perfil(relogio.ms / 1000.0)
            lsb = self.LSB[self.regs[0x1C]]
            return struct.pack(">hhhhhhh", int(ax * lsb), int(ay * lsb), int(az * lsb), 0, 0, 0, 0)
        return bytes(n)


def bcd(x):
    return (x // 10) * 16 + x % 10


class I2CEmulado:
    def __init__(self, mpu):
        self.mpu = mpu

    def writeto_mem(self, addr, reg, data):
        if addr == 0x69:
            self.mpu.escrever(reg, data)

    def readfrom_mem(self, addr, reg, n):
        if addr == 0x69:
            return self.mpu.ler(reg, n)
        raise OSError(19)

    def readfrom_mem_into(self, addr, reg, buf):
        # DS3231: 2026-12-08 10:00:00 + tempo virtual
        s = int(relogio.ms // 1000)
        hh, mm, ss = 10 + s // 3600, (s // 60) % 60, s % 60
        buf[:] = bytes([bcd(ss), bcd(mm), bcd(hh), 2, bcd(8), bcd(12), bcd(26)])


# ----------------------------------------------------------------------
# Módulos do MicroPython falsos
# ----------------------------------------------------------------------
config_cenario = {}


def instalar_modulos(perfil):
    mpu = MPUEmulado(perfil)

    machine = types.ModuleType("machine")
    machine.Pin = type("Pin", (), {"IN": 0, "PULL_UP": 1, "__init__": lambda self, *a, **k: None})
    machine.I2C = lambda *a, **k: I2CEmulado(mpu)

    onewire = types.ModuleType("onewire")
    onewire.OneWire = lambda pin: None

    ds18x20 = types.ModuleType("ds18x20")

    class DS18X20:
        def __init__(self, ow):
            pass

        def scan(self):
            return [bytearray(b"\x28\x01\x02\x03\x04\x05\x06\x07")]

        def convert_temp(self):
            pass

        def read_temp(self, rom):
            return 4.0 + 0.05 * math.sin(relogio.ms / 60000.0)

    ds18x20.DS18X20 = DS18X20

    dht = types.ModuleType("dht")

    class DHT22:
        def __init__(self, pin):
            self.n = 0

        def measure(self):
            self.n += 1
            bloqueio = config_cenario.get("bloqueio_dht_ms", {}).get(self.n, 25)
            relogio.avancar(bloqueio)

        def temperature(self):
            return 5.0

        def humidity(self):
            return 70.0

    dht.DHT22 = DHT22

    for nome, mod in (("machine", machine), ("onewire", onewire),
                      ("ds18x20", ds18x20), ("dht", dht)):
        sys.modules[nome] = mod
    return mpu


# ----------------------------------------------------------------------
# Perfis de aceleração (em g, função do tempo em s)
# ----------------------------------------------------------------------
def perfil_transporte(queda_inicio_s, tomb_inicio_s, batida_s=None):
    t_queda = math.sqrt(2 * 1.2 / 9.80665)  # 1,2 m -> ~495 ms

    def f(t):
        # Queda de 1,2 m e impacto que satura o sensor
        if queda_inicio_s <= t < queda_inicio_s + t_queda:
            return 0.01, 0.01, 0.02
        dt = t - (queda_inicio_s + t_queda)
        if 0 <= dt < 0.04:
            return 0.3, 0.2, 20.0
        # Batida sem queda livre de 5 g por 30 ms (IMPACTO MODERADA)
        if batida_s is not None and batida_s <= t < batida_s + 0.03:
            return 0.0, 0.0, 5.0
        # Tombamento: deitada de lado por 4 s
        if tomb_inicio_s <= t < tomb_inicio_s + 4.0:
            return 1.0, 0.0, 0.0
        return 0.0, 0.0, 1.0

    return f


# ----------------------------------------------------------------------
def rodar(titulo, perfil, duracao_s, esperados, lacunas_min=0, bloqueio_dht_ms=None):
    global relogio
    print("=" * 90)
    print(titulo)
    print("=" * 90)

    relogio = Relogio(duracao_s * 1000)
    instalar_time()
    config_cenario["bloqueio_dht_ms"] = bloqueio_dht_ms or {}
    mpu = instalar_modulos(perfil)
    for m in [m for m in sys.modules if m in ("main", "config") or m.startswith(("core", "lib"))]:
        del sys.modules[m]

    # Modem 4G falso: publica sempre com sucesso e guarda os pontos enviados
    publicados = []
    modem_4g = types.ModuleType("core.modem_4g")

    class Modem4G:
        def __init__(self, ocioso=None, verbose=False):
            pass

        def iniciar(self):
            return True

        def publicar(self, pontos):
            publicados.extend(pontos)
            return len(pontos)

    modem_4g.Modem4G = Modem4G
    sys.modules["core.modem_4g"] = modem_4g

    pasta = tempfile.mkdtemp(prefix="coldtrace_")
    cwd = os.getcwd()
    os.chdir(pasta)
    saida = io.StringIO()
    try:
        import main
        with redirect_stdout(saida):
            try:
                main.main()
            except FimSimulacao:
                pass
        with open("log_impactos.csv") as f:
            linhas_imp = f.read().strip().splitlines()
        with open("log_cadeia_frio.csv") as f:
            linhas_temp = f.read().strip().splitlines()
    finally:
        os.chdir(cwd)

    for linha in saida.getvalue().splitlines():
        if "[IMPACTO]" in linha or "Impacto:" in linha or "GATILHO" in linha or "Payload" in linha:
            print(linha)

    obtidos = [tuple(l.split(",")[1:3]) for l in linhas_imp[1:]]
    lacunas = sum(1 for linha in saida.getvalue().splitlines() if "transbordou" in linha)
    print("-" * 90)
    print("CSV de temperatura: {} linhas | CSV de impactos: {} eventos".format(
        len(linhas_temp) - 1, len(obtidos)))
    print("Eventos: obtidos {} / esperados {}".format(obtidos, esperados))
    print("Transbordos do FIFO: {} (mínimo esperado: {})".format(lacunas, lacunas_min))
    ok = obtidos == esperados and lacunas >= lacunas_min and (lacunas_min > 0 or lacunas == 0)
    ok = ok and len(linhas_temp) - 1 >= duracao_s // 10 - 1

    # Telemetria: todo evento do CSV tem de ter sido publicado, com ts único
    env_imp = [p for p in publicados if "evento" in p["values"]]
    env_temp = [p for p in publicados if "temp_atual" in p["values"]]
    obtidos_env = [(p["values"]["evento"], p["values"]["severidade"]) for p in env_imp]
    ts_unicos = len({p["ts"] for p in env_imp}) == len(env_imp)
    print("Publicados: {} pontos de temperatura | impactos {}".format(len(env_temp), obtidos_env))
    ok = ok and obtidos_env == obtidos and ts_unicos and len(env_temp) > 0
    print("RESULTADO: {}\n".format("OK" if ok else "FALHOU"))
    return ok


if __name__ == "__main__":
    # Boot ~0,6 s (wake do MPU + calibração); ciclos começam em ~0,6 s, 10,6 s, 20,6 s...
    # O DS18B20 bloqueia de ~20,6 s a ~21,4 s: a queda em 20,7 s cai nesse intervalo.
    # A batida de 5 g em 15 s gera um IMPACTO MODERADA: também tem de ser enviado.
    ok1 = rodar("INTEGRAÇÃO 1: batida + queda de 1,2 m durante a conversão do DS18B20 + tombamento",
                perfil_transporte(queda_inicio_s=20.7, tomb_inicio_s=45.0, batida_s=15.0),
                duracao_s=60,
                esperados=[("IMPACTO", "MODERADA"), ("QUEDA", "GRAVE"), ("TOMBAMENTO", "GRAVE")])

    # Bloqueio de 2,5 s no 3º ciclo (como um envio 4G): o FIFO (1,7 s) transborda.
    # O detector descarta o que estava em andamento e segue; a queda depois é detectada.
    ok2 = rodar("INTEGRAÇÃO 2: bloqueio de 2,5 s (FIFO transborda) e queda depois",
                perfil_transporte(queda_inicio_s=35.0, tomb_inicio_s=999.0), duracao_s=50,
                esperados=[("QUEDA", "GRAVE")], lacunas_min=1,
                bloqueio_dht_ms={3: 2500})
    sys.exit(0 if ok1 and ok2 else 1)
