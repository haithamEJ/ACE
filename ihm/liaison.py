import math
import serial
import serial.tools.list_ports

LiaisonError = serial.SerialException


class LiaisonSerie:
    def __init__(self, baudrate=115200):
        self.baudrate = baudrate
        self.serial = None
        self.buffer = bytearray()
        self.discard_line = False # i added it to ignore malformed messages until the next \n when True
        self.measurements = {}

    @property # no ()
    def connected(self):
        return self.serial is not None and self.serial.is_open

    @property
    def port(self):
        return self.serial.port if self.serial is not None else ''

    @staticmethod
    def list_ports():
        return[
            p.device
            for p in serial.tools.list_ports.comports()
            if p.vid is not None
        ]

    def open(self, port):
        self.close()
        self.serial = serial.Serial(port, self.baudrate, timeout=0, write_timeout=0.3)
        self.buffer.clear()
        self.discard_line = False
        self.measurements.clear()

    def close(self):
        if self.serial is not None:
            self.serial.close()
            self.serial = None
            self.measurements.clear()

    def reset_input(self):
        if not self.connected:
            raise LiaisonError('Port non connecté')
        self.serial.reset_input_buffer()
        self.buffer.clear()
        self.discard_line = False
        self.measurements.clear()

    def send(self, command):
        if not self.connected:
            raise LiaisonError('Port non connecté')

        command = command.strip()

        if not command or '\n' in command or '\r' in command:
            raise ValueError('Commande invalide')

        payload = (command + '\n').encode('ascii')

        if len(payload) > 64:
            raise ValueError('Commande trop longue')

        print("[TX]", repr(payload), flush=True)
        if self.serial.write(payload) != len(payload):
            raise LiaisonError('Envoi incomplet')

    def set_mode(self, mode):
        mode = mode.upper()

        if mode not in ('MANUAL', 'AUTO'):
            raise ValueError('Mode invalide')

        self.send(f'MODE,{mode}')


    def set_pwm(self, percent):
        if not 0 <= percent <= 100:
            raise ValueError('PWM invalide')

        self.send(f'PWM,{int(percent)}')


    def set_setpoint(self, temperature):
        if not math.isfinite(temperature) or not 0 <= temperature <= 50:
            raise ValueError('Consigne invalide')

        self.send(f'SETPOINT,{temperature}')


    def start(self):
        self.send('START')


    def stop(self):
        self.send('STOP')


    def ping(self):
        self.send('PING')


    def read_lines(self):
        if not self.connected:
            return []
        lines = []
        data = self.serial.read(min(self.serial.in_waiting, 8192))
        for byte in data:
            if byte == 10: # ascii code of \n
                if not self.discard_line:
                    lines.append(bytes(self.buffer))
                self.buffer.clear()
                self.discard_line = False
            elif not self.discard_line:
                self.buffer.append(byte)
                if len(self.buffer) > 256:
                    self.buffer.clear()
                    self.discard_line = True

        for line in lines:
            print("[RX]", repr(line), flush=True)
            
        return lines

    @staticmethod
    def parse_response(raw):
        try:
            line = raw.decode('ascii').strip()

            status, separator, message = line.partition(',')

            if separator and status in ('ACK', 'ERR'):
                return status, message

        except UnicodeDecodeError:
            pass

        return None

    def parse_measurement(self,raw):
        try:
            line = raw.decode('ascii').strip()
            
            if line.startswith(('ACK,', 'ERR,')):
                return None
            
            if not line:
                required = (
                    'temperature','setpoint','duty','current','power'
                )

                result = None

                if all(key in self.measurements for key in required):
                    result = tuple(self.measurements[key] for key in required)

                self.measurements.clear()
                return result
            name , value = line.split('=',1)
            name = name.strip()
            value = float(value.strip().split()[0])

            fields = {
                'Temperature':'temperature',
                'Consigne':'setpoint',
                'PWM':'duty',
                'Courant moyen':'current',
                'Puissance moyenne estimee':'power'
            }

            if name == 'Temperature':
                self.measurements.clear()

            if name in fields:
                if not math.isfinite(value):
                    self.measurements.clear()
                    return None
                if name == 'PWM' and not 0 <= value <= 100:
                    self.measurements.clear()
                    return None
                
                self.measurements[fields[name]] = value

        except (ValueError, UnicodeDecodeError , IndexError):
            self.measurements.clear()

        return None


