import math
import serial
import serial.tools.list_ports

LiaisonError = serial.SerialException


class LiaisonSerie:
    def __init__(self, baudrate=115200):
        self.baudrate = baudrate
        self.serial = None
        self.buffer = bytearray()
        self.discard_line = False

    @property
    def connected(self):
        return self.serial is not None and self.serial.is_open

    @property
    def port(self):
        return self.serial.port if self.serial is not None else ''

    @staticmethod
    def list_ports():
        ports = sorted(serial.tools.list_ports.comports(), key=lambda p: (p.vid is None, p.device))
        return [p.device for p in ports]

    def open(self, port):
        self.close()
        self.serial = serial.Serial(port, self.baudrate, timeout=0, write_timeout=0.3)
        self.buffer.clear()
        self.discard_line = False

    def close(self):
        if self.serial is not None:
            self.serial.close()
            self.serial = None

    def reset_input(self):
        if not self.connected:
            raise LiaisonError('Port non connecté')
        self.serial.reset_input_buffer()
        self.buffer.clear()
        self.discard_line = False

    def send(self, command):
        if not self.connected:
            raise LiaisonError('Port non connecté')
        payload = command.encode('ascii')
        if self.serial.write(payload) != len(payload):
            raise LiaisonError('Envoi incomplet')

    def read_lines(self):
        if not self.connected:
            return []
        lines = []
        data = self.serial.read(min(self.serial.in_waiting, 8192))
        for byte in data:
            if byte == 10:
                if not self.discard_line:
                    lines.append(bytes(self.buffer))
                self.buffer.clear()
                self.discard_line = False
            elif not self.discard_line:
                self.buffer.append(byte)
                if len(self.buffer) > 256:
                    self.buffer.clear()
                    self.discard_line = True
        return lines

    @staticmethod
    def parse_measurement(raw):
        try:
            parts = raw.decode('ascii').strip().split(',')
            if len(parts) != 5 or parts[0] != 'DATA':
                return None
            values = tuple(map(float, parts[1:]))
            if not all(map(math.isfinite, values)) or not 0 <= values[3] <= 100:
                return None
            return values
        except (ValueError, UnicodeDecodeError):
            return None
