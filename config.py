# --- PINAGEM DO ESP32-C3-MINI ---
# Valores iguais aos validados em bancada na montagem de hardware.
PIN_ONEWIRE_DS18B20 = 2   # Pino de dados do sensor de temperatura DS18B20 (pull-up 4.7k externo)
PIN_DHT22 = 4             # Pino de dados do DHT22 (só a UMIDADE é usada; a temperatura da carga é a do DS18B20)

# Barramento I2C compartilhado: MPU-6050 e DS3231 usam os mesmos pinos
I2C_ID = 0
PIN_I2C_SDA = 5           # Pino SDA do barramento I2C
PIN_I2C_SCL = 6           # Pino SCL do barramento I2C
I2C_FREQ = 400000         # 400 kHz (suportado por MPU-6050 e DS3231)

I2C_ADDR_RTC = 0x68       # DS3231 (endereço fixo)
I2C_ADDR_MPU = 0x69       # MPU-6050 com AD0 em nível alto (0x68 colidiria com o RTC)
MPU_ACCEL_RANGE_G = 16    # Fundo de escala do acelerômetro (deve bater com ImpactDetector.accel_range_g)

# --- MÓDULO 4G (UART, comandos AT) + THINGSBOARD (MQTT) ---
# Valores validados em bancada (codigos_testes_sensores/modulo_4g.py).
MODEM_UART_ID = 1
PIN_MODEM_TX = 7          # TX do ESP32 -> RX do modem
PIN_MODEM_RX = 8          # RX do ESP32 <- TX do modem
MODEM_BAUD = 115200
MODEM_APN = "timbrasil.br"
TB_HOST = "mqtt.thingsboard.cloud"
TB_PORT = 1883            # MQTT sem TLS
TB_TOKEN = "6oF0aF1ArEsNDw8oMt69"   # Access token do dispositivo no ThingsBoard
TB_TOPIC = "v1/devices/me/telemetry"
MQTT_CLIENT_ID = "esp32c3lte"

# --- PARÂMETROS DA CARGA E DO MODELO ---
TEMP_MIN = 2.0            # Limite inferior (°C)
TEMP_MAX = 8.0            # Limite superior (°C)
WINDOW_SIZE = 10          # Quantidade de leituras na janela deslizante
ALERT_HORIZON_MIN = 15.0  # Antecedência do alerta (TTV em minutos)
DEWPOINT_JUMP_C = 2.0     # Salto do ponto de orvalho (°C) entre leituras que indica troca de ar (calibrar no hardware)
WINDOW_KEEP_ON_AIR_CHANGE = 3  # Amostras mantidas na janela quando há troca de ar
CONDENSATION_MARGIN_C = 1.0    # Risco de condensação quando (T_carga - ponto de orvalho) <= este valor (°C)

# --- TEMPORIZAÇÃO ---
# DICA DE TESTE DE BANCADA: Usar 10 segundos para testar rápido no ESP32 vendo no terminal!
# Na apresentação/operação real, mudar para 60 (1 minuto).
SAMPLE_INTERVAL_SEC = 10
SAMPLE_INTERVAL_MIN = SAMPLE_INTERVAL_SEC / 60.0

# Envio: por enquanto TODA leitura é publicada (monitorar tudo no dashboard).
# Para voltar a enviar só alertas + heartbeat, ver o bloco de envio no main.py.
HEARTBEAT_SEC = 60
# Teto de pontos guardados se o envio falhar (RAM do ESP32-C3). Ao passar, descarta o mais antigo.
BUFFER_MAX_PONTOS = 50

# --- DETECÇÃO DE IMPACTO (MPU-6050 + core/impact.py) ---
# Valores de referência (OMS / literatura / grupo): calibrar com a caixa real.
# Origem de cada um em docs/deteccao_impacto.md.
IMPACT_SAMPLE_HZ = 100        # Taxa do FIFO do MPU-6050 (relógio do sensor). Divisor de 1000 (filtro passa-baixa ligado).
IMPACT_POLL_MS = 100          # Intervalo para esvaziar o FIFO no tempo ocioso (o FIFO guarda ~1,7 s a 100 Hz)
IMPACT_FREEFALL_G = 0.35      # Abaixo disso = queda livre
IMPACT_THRESHOLD_G = 3.0      # A partir disso = choque (abaixo = vibração normal)
IMPACT_SEVERE_G = 10.0        # Impacto sem queda a partir disso = GRAVE
DROP_MODERATE_M = 0.305       # Queda a partir disso = MODERADA e conta para o limite (Bus-Jacobs 2024)
DROP_SEVERE_M = 1.0           # Queda a partir disso = GRAVE (ensaio WHO/PQS/E004)
MAX_DROPS = 22                # Quedas relevantes acima disso = LIMITE_QUEDAS (ensaio WHO/PQS/E004)
TILT_THRESHOLD_DEG = 60.0     # Inclinação (vs. posição calibrada) que conta como tombamento
TILT_MIN_MS = 2000            # Tempo mínimo inclinada para gerar TOMBAMENTO

LOG_FILENAME = "log_cadeia_frio.csv"
IMPACT_LOG_FILENAME = "log_impactos.csv"