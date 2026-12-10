# Monitoramento de Cadeia de Frios com Previsão de Violação na Borda

Cargas termolábeis, como vacinas, insulina, produtos biológicos e carnes para exportação, perdem valor quando a temperatura sai da faixa especificada, às vezes por poucas horas. Quando isso acontece, a carga é descartada ou rejeitada, e o prejuízo financeiro pode ser alto. O problema se agrava no transporte rodoviário, em que o caminhão atravessa trechos sem cobertura Wi-Fi e o operador só descobre a violação ao chegar ao destino.




# Estrutura do projeto

```
coldchain-predict/
│
├── boot.py                 # Configurações iniciais de boot (desativar debug, etc.)
├── main.py                 # Orquestrador: Máquina de estados e loop principal
├── config.py               # Constantes: pinos (GPIO), limites de temp (min/max), tamanho da janela, limites de impacto
│
├── lib/                    # Drivers de hardware (MicroPython)
│   ├── ds18b20.py          # Temperatura da carga (1-Wire)
│   ├── ds3231.py           # RTC (I2C 0x68)
│   └── mpu6050.py          # Acelerômetro/giroscópio (I2C 0x69)
│
├── core/
│   ├── sensors.py          # Fachada que inicializa e lê todos os sensores de forma limpa
│   ├── predictor.py        # Classe da janela deslizante + Regressão Linear
│   ├── impact.py           # Detecção de impacto, queda e tombamento (lógica pura, testável no PC)
│   ├── impact_monitor.py   # Liga o FIFO do MPU-6050 (100 Hz) ao detector; log e alerta dos eventos
│   ├── storage.py          # Logger local (CSVs de temperatura e de impactos na Flash do ESP32)
│   └── modem_4g.py         # Controle do módulo 4G via comandos AT (UART) e envio do payload
│
├── docs/
│   └── deteccao_impacto.md # Critérios de impacto/queda e justificativa (OMS/PQS)
│
└── tests/
    ├── hardware_sensors.py # Teste de bancada dos sensores (roda no ESP32)
    ├── hardware_impact.py  # Teste de bancada da detecção de impacto: taxa do FIFO + eventos ao vivo (ESP32)
    ├── synthetic_sensor.py # Simulação da predição de temperatura (roda no PC)
    ├── synthetic_impact.py # Simulação de queda, batida e tombamento (roda no PC)
    └── synthetic_integration.py # main.py inteiro com hardware emulado (roda no PC)
```

# Pinagem (ESP32-C3)

| Sensor | Pino / barramento |
|---|---|
| DS18B20 | GPIO 2 (1-Wire, pull-up 4,7 kΩ) |
| DHT22 | GPIO 4 |
| I2C 0 (compartilhado) | SDA = GPIO 5, SCL = GPIO 6, 400 kHz |
| DS3231 | I2C, 0x68 |
| MPU-6050 | I2C, 0x69 (AD0 em nível alto) |

Tudo definido em [`config.py`](config.py).

# Detecção de impacto

O módulo [`core/impact.py`](core/impact.py) detecta **quedas**, **impactos** e **tombamento** com o MPU-6050. A severidade das quedas vem da altura estimada pelo tempo de queda livre, comparada com os ensaios de qualificação da OMS para caixas de vacina (WHO/PQS/E004: quedas de 1 m, 22 repetições). Critérios, fontes e limitações estão em [`docs/deteccao_impacto.md`](docs/deteccao_impacto.md).

> **Os valores padrão são só uma referência:** parte vem da OMS (válidos para caixas PQS E004) e da literatura, o resto foi definido pelo grupo. Todos devem ser calibrados com a caixa real. Os principais estão em [`config.py`](config.py) (`IMPACT_*`, `DROP_*`, `MAX_DROPS`, `TILT_*`).

**Integração com o ciclo de temperatura.** O detector precisa de amostras a 100 Hz sem falhas, mas o loop do `main.py` roda a cada `SAMPLE_INTERVAL_SEC` e fica ~750 ms bloqueado na conversão do DS18B20. Por isso o MPU-6050 amostra sozinho no **FIFO interno** (relógio do sensor, cabe ~1,7 s), e o [`core/impact_monitor.py`](core/impact_monitor.py) só esvazia o FIFO: logo depois da leitura do DS18B20 e, no lugar do `sleep` do fim do ciclo, a cada `IMPACT_POLL_MS`. O código da temperatura não mudou. Na partida, a orientação "em pé" é calibrada com a média de 0,5 s, então **ligue o nó com a caixa parada e na posição de transporte**. Os eventos vão para `log_impactos.csv` e, todos eles (LEVE, MODERADA e GRAVE), entram no buffer de envio junto com as leituras de temperatura e são publicados no ThingsBoard no ciclo seguinte (campos de `para_telemetria`).

```
py tests/synthetic_impact.py        # detector
py tests/synthetic_integration.py   # main.py com hardware emulado
```

Na placa: `import tests.hardware_impact` mede a taxa real do FIFO (~100 amostras/s) e mostra os eventos ao vivo.
