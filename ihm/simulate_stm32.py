"""Virtual STM32 for ACE IHM tests (Linux). No physical board is accessed."""
import argparse
import errno
import math
import os
import pty
import random
import select
import tempfile
import threading
import time
import tty
from pathlib import Path


class VirtualSTM32:
    def __init__(self, fd, scenario='normal', fault_after=12, seed=42):
        self.fd = fd
        self.scenario = scenario
        self.fault_after = fault_after
        self.rng = random.Random(seed)
        self.done = threading.Event()
        self.mode = 'MANUAL'
        self.running = False
        self.setpoint = 40.0
        self.manual_pwm = self.pwm = self.integral = 0
        self.temperature = 22.0
        self.last_command = time.monotonic()
        self.started = None
        self.fault_used = False
        self.buffer = bytearray()
        self.discard = False

    def send(self, text):
        data = text.encode('ascii')
        if self.scenario == 'stress':
            # Deliberately split frames across reads, including CR/LF.
            while data and not self.done.is_set():
                n = self.rng.randint(1, 12)
                sent = os.write(self.fd, data[:n])
                data = data[sent:]
                self.done.wait(.002)
        else:
            while data:
                data = data[os.write(self.fd, data):]

    def stop(self):
        self.running = False
        self.manual_pwm = self.pwm = self.integral = 0

    def command(self, text):
        print('IHM ->', text, flush=True)
        error = None
        if text == 'STOP':
            self.stop()
        elif text in ('MODE,MANUAL', 'MODE,AUTO'):
            self.stop()
            self.mode = text.split(',')[1]
        elif text.startswith('SETPOINT,'):
            try:
                value = float(text[9:])
                if not math.isfinite(value) or not 0 <= value <= 40:
                    raise ValueError
                self.setpoint = value
                self.integral = 0
            except ValueError:
                error = 'SETPOINT'
        elif text.startswith('PWM,'):
            try:
                value = int(text[4:])
                if self.mode != 'MANUAL' or not 0 <= value <= 100:
                    raise ValueError
                self.manual_pwm = value
            except ValueError:
                error = 'PWM'
        elif text == 'START':
            self.running = True
            self.integral = 0
            self.started = time.monotonic()
        elif text != 'PING':
            error = 'UNKNOWN_COMMAND'
        if error:
            self.send(f'ERR,{error}\r\n')
            return
        if self.scenario == 'ack-loss' and self.due() and text == 'PING' and not self.fault_used:
            self.fault_used = True
            print('FAULT: ACK,PING suppressed', flush=True)
            return
        self.last_command = time.monotonic()
        self.send(f'ACK,{text}\r\n')

    def due(self):
        return self.started is not None and time.monotonic() - self.started >= self.fault_after

    def read(self, data):
        for b in data:
            if b == 10:
                if self.buffer and not self.discard:
                    self.command(self.buffer.decode('ascii'))
                self.buffer.clear()
                self.discard = False
            elif b != 13 and not self.discard:
                if 32 <= b <= 126 and len(self.buffer) < 63:
                    self.buffer.append(b)
                else:
                    self.discard = True

    def step(self, dt):
        # Same PI coefficients as firmware; illustrative plant only, not identified.
        if self.running and self.temperature >= 45:
            self.stop()
        if self.running and time.monotonic() - self.last_command >= 3:
            self.stop()
            self.send('ERR,TIMEOUT\r\n')
        if not self.running:
            self.pwm = 0
        elif self.mode == 'MANUAL':
            self.pwm = self.manual_pwm
        else:
            error = self.setpoint - self.temperature
            self.integral += error * dt / 10
            self.pwm = int(max(0, min(100, error + self.integral)))
        equilibrium = 22 + 100 * self.pwm / 100
        self.temperature += (equilibrium - self.temperature) * (1 - math.exp(-dt / 6))

    def telemetry(self):
        if self.scenario == 'telemetry-loss' and self.due():
            if not self.fault_used:
                print('FAULT: telemetry suppressed', flush=True)
                self.fault_used = True
            return
        if self.scenario == 'timeout' and self.due() and not self.fault_used:
            self.fault_used = True
            self.stop()
            self.send('ERR,TIMEOUT\r\n')
            print('FAULT: simulated firmware timeout', flush=True)
        current = 2 * self.pwm / 100
        temp = self.temperature + self.rng.uniform(-.025, .025)
        self.send(f'Temperature = {temp:.1f} C\r\n'
                  f'Consigne = {self.setpoint:.1f} C\r\n'
                  f'PWM = {self.pwm} %\r\n'
                  f'Courant moyen = {current:.2f} A\r\n'
                  f'Puissance moyenne estimee = {12*current:.2f} W\r\n\r\n')

    def run(self):
        last = time.monotonic()
        next_step = last + .1
        next_frame = last + .5
        while not self.done.is_set():
            now = time.monotonic()
            if now >= next_step:
                self.step(min(now-last, .5))
                last = now
                next_step = now + .1
            if now >= next_frame:
                self.telemetry()
                next_frame = now + (.08 if self.scenario == 'stress' else .5)
            ready, _, _ = select.select([self.fd], [], [], .02)
            if ready:
                try:
                    data = os.read(self.fd, 4096)
                except OSError as exc:
                    if exc.errno != errno.EIO:
                        raise
                    self.done.wait(.05)
                    continue
                self.read(data)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--scenario', choices=['normal','stress','ack-loss','telemetry-loss','timeout'], default='normal')
    parser.add_argument('--after', type=float, default=12, help='seconds after START before fault')
    args = parser.parse_args()
    import tkinter as tk
    from liaison import LiaisonSerie
    from stockage import Stockage
    from interface import ThermalIHM
    master, slave = pty.openpty()
    tty.setraw(slave)
    port = os.ttyname(slave)
    board = VirtualSTM32(master, args.scenario, args.after)
    liaison = LiaisonSerie()
    liaison.list_ports = lambda: [port]
    folder = Path(tempfile.mkdtemp(prefix='ace_sim_', dir=str(Path.cwd())))
    storage = Stockage(str(folder / 'mesures_simulation.sqlite3'))
    root = tk.Tk()
    thread = threading.Thread(target=board.run, daemon=True)
    try:
        app = ThermalIHM(root, liaison, storage)
        root.title(f'ACE — SIMULATION ({args.scenario})')
        print(f'Virtual port: {port}\nTest database: {folder}\nScenario: {args.scenario}', flush=True)
        thread.start()
        root.mainloop()
    finally:
        board.done.set()
        if thread.is_alive():
            thread.join(2)
        liaison.close()
        storage.close()
        os.close(master)
        os.close(slave)


if __name__ == '__main__':
    main()
