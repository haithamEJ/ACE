import tkinter as tk
from tkinter import ttk, filedialog, messagebox
import serial
import serial.tools.list_ports
import threading
import time
import csv
from collections import deque
from matplotlib.figure import Figure
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg

MAX_POINTS = 300
BAUDRATE = 115200


class ThermalIHM:
    def __init__(self, root):
        self.root = root
        root.title("Asservissement Température - IHM")

        self.ser = None
        self.reading = False
        self.logging = False
        self.log_file = None
        self.log_writer = None
        self.t0 = None

        self.t_data = deque(maxlen=MAX_POINTS)
        self.temp_data = deque(maxlen=MAX_POINTS)
        self.sp_data = deque(maxlen=MAX_POINTS)
        self.pwm_data = deque(maxlen=MAX_POINTS)

        self._build_ui()
        root.protocol("WM_DELETE_WINDOW", self._on_close)

    def _build_ui(self):
        top = ttk.Frame(self.root, padding=8)
        top.pack(fill="x")

        ttk.Label(top, text="Port:").grid(row=0, column=0)
        self.port_cb = ttk.Combobox(top, values=self._list_ports(), width=15)
        self.port_cb.grid(row=0, column=1)
        ttk.Button(top, text="Rafraîchir", command=self._refresh_ports).grid(row=0, column=2)
        self.connect_btn = ttk.Button(top, text="Connecter", command=self.toggle_connect)
        self.connect_btn.grid(row=0, column=3, padx=5)

        ttk.Label(top, text="Consigne (°C):").grid(row=1, column=0, pady=5)
        self.sp_entry = ttk.Entry(top, width=10)
        self.sp_entry.insert(0, "30.0")
        self.sp_entry.grid(row=1, column=1)
        ttk.Button(top, text="Envoyer", command=self.send_setpoint).grid(row=1, column=2)

        ttk.Label(top, text="Kp / Ki / Kd:").grid(row=2, column=0)
        self.kp_entry = ttk.Entry(top, width=6); self.kp_entry.insert(0, "2.0")
        self.ki_entry = ttk.Entry(top, width=6); self.ki_entry.insert(0, "0.1")
        self.kd_entry = ttk.Entry(top, width=6); self.kd_entry.insert(0, "0.0")
        self.kp_entry.grid(row=2, column=1)
        self.ki_entry.grid(row=2, column=2)
        self.kd_entry.grid(row=2, column=3)
        ttk.Button(top, text="Envoyer PID", command=self.send_pid).grid(row=2, column=4)

        self.fan_var = tk.BooleanVar()
        ttk.Checkbutton(top, text="Ventilateur", variable=self.fan_var, command=self.send_fan).grid(row=1, column=4)

        self.log_btn = ttk.Button(top, text="Démarrer log CSV", command=self.toggle_logging)
        self.log_btn.grid(row=2, column=5, padx=10)

        self.status_lbl = ttk.Label(top, text="T: -- °C | SP: -- °C | PWM: -- %")
        self.status_lbl.grid(row=3, column=0, columnspan=4, pady=5, sticky="w")

        self.fig = Figure(figsize=(7, 4))
        self.ax = self.fig.add_subplot(111)
        self.ax.set_xlabel("Temps (s)")
        self.ax.set_ylabel("Température (°C)")
        self.line_temp, = self.ax.plot([], [], label="Mesurée")
        self.line_sp, = self.ax.plot([], [], label="Consigne", linestyle="--")
        self.ax.legend()

        self.canvas = FigureCanvasTkAgg(self.fig, master=self.root)
        self.canvas.get_tk_widget().pack(fill="both", expand=True)

    def _list_ports(self):
        return [p.device for p in serial.tools.list_ports.comports()]

    def _refresh_ports(self):
        self.port_cb["values"] = self._list_ports()

    def toggle_connect(self):
        if self.ser is None:
            port = self.port_cb.get()
            if not port:
                messagebox.showerror("Erreur", "Sélectionne un port")
                return
            try:
                self.ser = serial.Serial(port, BAUDRATE, timeout=0.5)
            except Exception as e:
                messagebox.showerror("Erreur", str(e))
                return
            self.reading = True
            self.t0 = time.time()
            threading.Thread(target=self._read_loop, daemon=True).start()
            self.connect_btn.config(text="Déconnecter")
        else:
            self.reading = False
            self.ser.close()
            self.ser = None
            self.connect_btn.config(text="Connecter")

    def _read_loop(self):
        while self.reading and self.ser:
            try:
                line = self.ser.readline().decode(errors="ignore").strip()
            except Exception:
                break
            if not line.startswith("DATA,"):
                continue
            parts = line.split(",")
            if len(parts) != 5:
                continue
            _, ts_ms, temp, sp, pwm = parts
            try:
                temp, sp, pwm = float(temp), float(sp), float(pwm)
            except ValueError:
                continue
            t = time.time() - self.t0
            self.root.after(0, self._on_data, t, temp, sp, pwm)

    def _on_data(self, t, temp, sp, pwm):
        self.t_data.append(t)
        self.temp_data.append(temp)
        self.sp_data.append(sp)
        self.pwm_data.append(pwm)

        self.status_lbl.config(text=f"T: {temp:.2f} °C | SP: {sp:.2f} °C | PWM: {pwm:.1f} %")

        self.line_temp.set_data(self.t_data, self.temp_data)
        self.line_sp.set_data(self.t_data, self.sp_data)
        self.ax.relim()
        self.ax.autoscale_view()
        self.canvas.draw_idle()

        if self.logging and self.log_writer:
            self.log_writer.writerow([t, temp, sp, pwm])

    def send_setpoint(self):
        self._send(f"SET_SP,{self.sp_entry.get()}\n")

    def send_pid(self):
        self._send(f"SET_PID,{self.kp_entry.get()},{self.ki_entry.get()},{self.kd_entry.get()}\n")

    def send_fan(self):
        self._send(f"SET_FAN,{1 if self.fan_var.get() else 0}\n")

    def _send(self, msg):
        if self.ser:
            self.ser.write(msg.encode())

    def toggle_logging(self):
        if not self.logging:
            path = filedialog.asksaveasfilename(defaultextension=".csv")
            if not path:
                return
            self.log_file = open(path, "w", newline="")
            self.log_writer = csv.writer(self.log_file)
            self.log_writer.writerow(["t_s", "temp_C", "setpoint_C", "pwm_pct"])
            self.logging = True
            self.log_btn.config(text="Arrêter log CSV")
        else:
            self.logging = False
            self.log_file.close()
            self.log_btn.config(text="Démarrer log CSV")

    def _on_close(self):
        self.reading = False
        if self.ser:
            self.ser.close()
        if self.log_file:
            self.log_file.close()
        self.root.destroy()


if __name__ == "__main__":
    root = tk.Tk()
    app = ThermalIHM(root)
    root.mainloop()
