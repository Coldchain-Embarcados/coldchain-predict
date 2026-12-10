"""Módulo 4G (comandos AT via UART) publicando telemetria no ThingsBoard por MQTT.

Baseado em codigos_testes_sensores/modulo_4g.py (testado em bancada).
Os comandos AT bloqueiam por alguns segundos; para o FIFO do MPU-6050 não
estourar (~1,7 s a 100 Hz), as esperas chamam a função `ocioso` passada no
construtor (no main.py, impactos.atender).
"""
import json
import time

from machine import UART, Pin

import config

# Limite de bytes por AT+CMQTTPAYLOAD; lotes maiores são quebrados em partes.
MAX_PAYLOAD = 4000


class Modem4G:
    def __init__(self, ocioso=None, verbose=False):
        self.uart = UART(config.MODEM_UART_ID, baudrate=config.MODEM_BAUD,
                         tx=Pin(config.PIN_MODEM_TX), rx=Pin(config.PIN_MODEM_RX),
                         timeout=500)
        self.ocioso = ocioso
        self.verbose = verbose
        self.conectado = False

    # ---------- AT ----------
    def at(self, cmd, espera=b"OK", timeout=3000):
        self.uart.read()  # limpa o buffer
        self.uart.write(cmd + "\r\n")
        resp = b""
        t0 = time.ticks_ms()
        while time.ticks_diff(time.ticks_ms(), t0) < timeout:
            dados = self.uart.read()
            if dados:
                resp += dados
                if espera in resp or b"ERROR" in resp:
                    break
            if self.ocioso:
                self.ocioso()
            time.sleep_ms(20)
        if self.verbose:
            print(">>", cmd, "\n<<", resp.decode("utf-8", "ignore").strip())
        return resp

    def _pausa(self, ms):
        t0 = time.ticks_ms()
        while time.ticks_diff(time.ticks_ms(), t0) < ms:
            if self.ocioso:
                self.ocioso()
            time.sleep_ms(20)

    # ---------- rede ----------
    def iniciar_rede(self):
        for _ in range(10):
            if b"OK" in self.at("AT", timeout=1000):
                break
            self._pausa(1000)
        else:
            print("[4G] Modem não respondeu.")
            return False

        self.at("ATE0")
        self.at("AT+CMEE=2")
        self.at("AT+CFUN=1", timeout=5000)
        if b"READY" not in self.at("AT+CPIN?"):
            print("[4G] Falha no SIM card.")
            return False

        self.at('AT+CGDCONT=1,"IP","{}"'.format(config.MODEM_APN))
        self.at("AT+CGATT=1", timeout=5000)

        for _ in range(30):
            r_cereg = self.at("AT+CEREG?")
            r_creg = self.at("AT+CREG?")
            r_cgatt = self.at("AT+CGATT?")
            registrado = (b",1" in r_cereg or b",5" in r_cereg or
                          b",1" in r_creg or b",5" in r_creg)
            if registrado and b"+CGATT: 1" in r_cgatt:
                print("[4G] Registrado na rede, dados ativos.")
                return True
            self._pausa(2000)

        print("[4G] Timeout: não registrou na rede.")
        return False

    def conectar_mqtt(self):
        self.conectado = False
        # Encerra sessões pendentes (MQTT e NETOPEN de testes anteriores)
        self.at("AT+CMQTTDISC=0,60", timeout=2000)
        self.at("AT+CMQTTREL=0", timeout=2000)
        self.at("AT+CMQTTSTOP", timeout=3000)
        self.at("AT+NETCLOSE", timeout=3000)

        self.at("AT+CGACT=1,1", timeout=5000)

        if b"+CMQTTSTART: 0" not in self.at("AT+CMQTTSTART", b"+CMQTTSTART: 0", 10000):
            print("[4G] Falha ao iniciar stack MQTT.")
            return False
        # Último parâmetro 0 = TCP sem SSL/TLS
        if b"OK" not in self.at('AT+CMQTTACCQ=0,"{}",0'.format(config.MQTT_CLIENT_ID)):
            print("[4G] Falha no CMQTTACCQ.")
            return False
        cmd = 'AT+CMQTTCONNECT=0,"tcp://{}:{}",60,1,"{}"'.format(
            config.TB_HOST, config.TB_PORT, config.TB_TOKEN)
        if b"+CMQTTCONNECT: 0,0" not in self.at(cmd, b"+CMQTTCONNECT: 0,0", 15000):
            print("[4G] Falha ao conectar no broker.")
            return False
        print("[4G] MQTT conectado em {}.".format(config.TB_HOST))
        self.conectado = True
        return True

    def iniciar(self):
        return self.iniciar_rede() and self.conectar_mqtt()

    # ---------- publicação ----------
    def _publicar_bruto(self, payload):
        topico = config.TB_TOPIC
        self.at("AT+CMQTTTOPIC=0,%d" % len(topico), b">", 2000)
        self.uart.write(topico)
        self._pausa(200)
        self.at("AT+CMQTTPAYLOAD=0,%d" % len(payload), b">", 2000)
        self.uart.write(payload)
        self._pausa(200)
        r = self.at("AT+CMQTTPUB=0,1,60", b"+CMQTTPUB: 0,0", 8000)
        return b"+CMQTTPUB: 0,0" in r

    def publicar(self, pontos):
        """Publica uma lista de {"ts": ms, "values": {...}} (formato ThingsBoard).

        Quebra em partes se passar de MAX_PAYLOAD. Devolve quantos pontos do
        início da lista foram enviados (o chamador remove só esses do buffer).
        Em falha tenta reconectar uma vez.
        """
        if not self.conectado and not self.conectar_mqtt():
            return 0
        enviados = 0
        while enviados < len(pontos):
            # Monta a maior parte possível que caiba no limite
            n = len(pontos) - enviados
            while True:
                payload = json.dumps(pontos[enviados:enviados + n])
                if len(payload) <= MAX_PAYLOAD or n == 1:
                    break
                n = max(1, n // 2)
            if not self._publicar_bruto(payload):
                print("[4G] Falha ao publicar, reconectando...")
                if not self.conectar_mqtt() or not self._publicar_bruto(payload):
                    self.conectado = False
                    return enviados
            enviados += n
        return enviados
