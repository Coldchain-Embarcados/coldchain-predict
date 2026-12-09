# Teste de bancada da detecção de impacto (roda no ESP32, não no PC).
# Copie para a placa e rode via: import tests.hardware_impact
#
# 1. Mede a taxa real do FIFO do MPU-6050 (deve dar ~IMPACT_SAMPLE_HZ amostras/s).
# 2. Mostra eventos ao vivo: solte o sensor numa almofada, dê batidas, deite-o.
#    Para calibrar alturas, solte de alturas conhecidas e compare altura_estimada_m.
import time

import config
from core.impact_monitor import ImpactMonitor
from core.sensors import SensorManager
from core.storage import LocalStorage

sensores = SensorManager()
monitor = ImpactMonitor(sensores, LocalStorage(impact_filename="teste_impactos.csv"))

print("Calibrando (deixe o sensor parado, em pé)...")
print("Calibração OK" if monitor.calibrar() else "FALHA: FIFO sem amostras")

# Taxa efetiva: conta amostras durante 5 s cronometrados pelo ESP32
monitor.resumo()
t0 = time.ticks_ms()
monitor.aguardar_ate(time.ticks_add(t0, 5000))
monitor.atender()
dt = time.ticks_diff(time.ticks_ms(), t0)
n = monitor.amostras
print("Taxa medida: {:.1f} amostras/s (esperado {}) | {} amostras em {} ms".format(
    n * 1000 / dt, config.IMPACT_SAMPLE_HZ, n, dt))

print("\nMonitorando eventos (Ctrl+C para sair)...")
while True:
    # Simula o ciclo do main.py: 750 ms bloqueado (DS18B20) e o resto atendendo o FIFO
    time.sleep_ms(750)
    prazo = time.ticks_add(time.ticks_ms(), 4250)
    monitor.aguardar_ate(prazo)
    print(monitor.resumo(periodo_s=5))
