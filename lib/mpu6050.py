import struct
import time

# Fundo de escala do acelerômetro: g -> (valor do registrador 0x1C, LSB/g)
_ACCEL_RANGES = {
    2: (0x00, 16384.0),
    4: (0x08, 8192.0),
    8: (0x10, 4096.0),
    16: (0x18, 2048.0),
}

# Registradores do FIFO (MPU-6000/6050 Register Map, rev. 4.2)
_REG_SMPLRT_DIV = 0x19
_REG_CONFIG = 0x1A
_REG_FIFO_EN = 0x23
_REG_USER_CTRL = 0x6A
_REG_FIFO_COUNT_H = 0x72
_REG_FIFO_R_W = 0x74

_FIFO_ACCEL_EN = 0x08      # FIFO_EN: só o acelerômetro (6 bytes por amostra)
_USER_FIFO_EN = 0x40
_USER_FIFO_RESET = 0x04
_FIFO_TAMANHO = 1024
_BYTES_AMOSTRA = 6
# Com 1020 bytes (170 amostras) não cabe outra amostra inteira: trata como
# transbordo, porque a próxima escrita sobrescreve dados e desalinha os quadros.
_FIFO_LIMITE = _FIFO_TAMANHO - _FIFO_TAMANHO % _BYTES_AMOSTRA


class MPU6050:
    def __init__(self, i2c, addr=0x69, accel_range_g=2):
        """
        i2c: objeto machine.I2C já inicializado (compartilhado com o DS3231).
        accel_range_g: 2, 4, 8 ou 16. Para o ImpactDetector use 16.
        """
        self.i2c = i2c
        self.addr = addr
        reg, self.accel_lsb = _ACCEL_RANGES[accel_range_g]
        self.wake_up()
        self.i2c.writeto_mem(self.addr, 0x1C, bytes([reg]))

    def wake_up(self):
        self.i2c.writeto_mem(self.addr, 0x6B, b'\x00')
        time.sleep_ms(100)

    def read_all(self):
        """
        Lê os 14 bytes a partir do registrador 0x3B.
        Retorna dict (ax/ay/az em g, gx/gy/gz em °/s, temp em °C)
        ou None se a leitura I2C falhar.
        """
        try:
            buf = self.i2c.readfrom_mem(self.addr, 0x3B, 14)
        except Exception as e:
            print("Erro ao ler MPU6050: {}".format(e))
            # None (e não zeros): ax=ay=az=0 seria lido como queda livre
            return None

        def parse_16bit(offset):
            val = buf[offset] * 256 + buf[offset + 1]
            if val > 32767:
                val -= 65536
            return val

        return {
            'ax': parse_16bit(0) / self.accel_lsb,
            'ay': parse_16bit(2) / self.accel_lsb,
            'az': parse_16bit(4) / self.accel_lsb,
            'temp': parse_16bit(6) / 340.0 + 36.53,
            'gx': parse_16bit(8) / 131.0,
            'gy': parse_16bit(10) / 131.0,
            'gz': parse_16bit(12) / 131.0,
        }

    # ------------------------------------------------------------------
    # FIFO: amostragem a taxa fixa pelo relógio do próprio sensor
    # ------------------------------------------------------------------
    # O ImpactDetector mede tempo contando amostras, então precisa de 100 Hz
    # sem falhas. O loop principal fica ~750 ms bloqueado no DS18B20; com o
    # FIFO o sensor continua amostrando sozinho e o firmware só esvazia o
    # buffer de tempos em tempos (cabem 170 amostras = 1,7 s a 100 Hz).

    def configurar_fifo(self, taxa_hz=100, dlpf_cfg=1):
        """
        Liga o FIFO só com o acelerômetro, a taxa_hz amostras por segundo.

        dlpf_cfg=1 liga o filtro passa-baixa (acelerômetro ~184 Hz). Com o filtro
        ligado (1 a 6) a base é 1 kHz e taxa = 1000 / (1 + SMPLRT_DIV).
        Não usar 0: com o filtro desligado a base é 8 kHz e módulos vendidos como
        MPU-6050 que usam chip MPU-6500 (ou clones) IGNORAM o divisor: o FIFO enche
        a 8 kHz, transborda sem parar e os dados saem desalinhados (falsos impactos).
        A 100 Hz o filtro também evita aliasing, e ~184 Hz ainda preserva os choques.
        """
        base = 8000 if dlpf_cfg in (0, 7) else 1000
        div = base // taxa_hz - 1
        if base % taxa_hz or not 0 <= div <= 255:
            raise ValueError("taxa_hz deve dividir {} Hz exatamente".format(base))
        self.taxa_hz = taxa_hz
        self.i2c.writeto_mem(self.addr, _REG_CONFIG, bytes([dlpf_cfg]))
        self.i2c.writeto_mem(self.addr, _REG_SMPLRT_DIV, bytes([div]))
        self.i2c.writeto_mem(self.addr, _REG_FIFO_EN, bytes([_FIFO_ACCEL_EN]))
        self.resetar_fifo()

    def resetar_fifo(self):
        """Esvazia o FIFO e volta a enchê-lo do zero."""
        self.i2c.writeto_mem(self.addr, _REG_USER_CTRL, b'\x00')
        self.i2c.writeto_mem(self.addr, _REG_USER_CTRL, bytes([_USER_FIFO_RESET]))
        self.i2c.writeto_mem(self.addr, _REG_USER_CTRL, bytes([_USER_FIFO_EN]))

    def ler_fifo(self, max_amostras=32):
        """
        Lê até max_amostras do FIFO, na ordem em que foram medidas.

        Retorna:
          - lista de (ax, ay, az) em g (vazia se não houver amostra nova ou se
            o I2C falhar; nesse caso os dados continuam no FIFO);
          - None se o FIFO transbordou: amostras foram perdidas e o FIFO é
            zerado. Quem chama deve avisar o detector (marcar_lacuna).
        """
        try:
            c = self.i2c.readfrom_mem(self.addr, _REG_FIFO_COUNT_H, 2)
            count = (c[0] << 8) | c[1]
            if count >= _FIFO_LIMITE:
                self.resetar_fifo()
                return None
            n = min(count // _BYTES_AMOSTRA, max_amostras)
            if n == 0:
                return []
            buf = self.i2c.readfrom_mem(self.addr, _REG_FIFO_R_W, n * _BYTES_AMOSTRA)
        except OSError as e:
            print("Erro ao ler FIFO do MPU6050: {}".format(e))
            return []

        lsb = self.accel_lsb
        amostras = []
        for i in range(0, n * _BYTES_AMOSTRA, _BYTES_AMOSTRA):
            ax, ay, az = struct.unpack_from(">hhh", buf, i)
            amostras.append((ax / lsb, ay / lsb, az / lsb))
        return amostras
