import math
from stockage import StorageError
import time
from collections import deque
import tkinter as tk
from tkinter import ttk, filedialog
from liaison import LiaisonError
from matplotlib.figure import Figure
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg

MAX_POINTS = 300
SAVE_INTERVAL = 1.0


class ThermalIHM:
    def __init__(self, root, liaison, stockage):
        self.liaison = liaison
        self.stockage = stockage
        self.root = root
        self.root.title('ACE')
        self.root.geometry('980x740')
        self.session_id = None
        self.last_session_id = None
        self.started_at = None
        self.last_save = None
        self.times = deque(maxlen=MAX_POINTS)
        self.temperatures = deque(maxlen=MAX_POINTS)
        self.setpoints = deque(maxlen=MAX_POINTS)
        self._build_ui()
        self._refresh_ports()
        self.root.protocol('WM_DELETE_WINDOW', self._close)
        self.poll_id = self.root.after(50, self._poll)

    def _build_ui(self):
        self.connection = tk.StringVar(value='Carte non connectée à l’application')
        self.message = tk.StringVar(value='')
        self.temperature = tk.StringVar(value='-- °C')
        self.measurement_state = tk.StringVar(value='Aucune mesure reçue')
        self.port = tk.StringVar()
        self.setpoint = tk.StringVar(value='30.0')
        self.duty = tk.IntVar(value=0)
        self.fan = tk.IntVar(value=0)
        ttk.Label(self.root, textvariable=self.connection).pack(anchor='w', padx=16, pady=(12, 4))
        self.setup = ttk.LabelFrame(self.root, text='Préparation de la séance', padding=12)
        self.setup.pack(fill='x', padx=16, pady=8)
        ttk.Label(self.setup, text='Port série').grid(row=0, column=0, sticky='w')
        self.port_box = ttk.Combobox(self.setup, textvariable=self.port, width=24)
        self.port_box.grid(row=0, column=1, padx=8)
        ttk.Button(self.setup, text='Actualiser les ports', command=self._refresh_ports).grid(row=0, column=2, padx=4)
        self.connect_button = ttk.Button(self.setup, text='Connecter', command=self._toggle_connection)
        self.connect_button.grid(row=0, column=3, padx=4)
        ttk.Label(self.setup, text='Consigne (°C)').grid(row=1, column=0, sticky='w', pady=12)
        ttk.Entry(self.setup, textvariable=self.setpoint, width=12).grid(row=1, column=1, sticky='w', padx=8)
        self.start_button = ttk.Button(self.setup, text='Démarrer la séance', command=self._start, state='disabled')
        self.start_button.grid(row=1, column=2, padx=4)
        ttk.Button(self.setup, text='Réinitialiser les champs', command=self._reset_fields).grid(row=2, column=0, columnspan=2, sticky='w')
        self.export_button = ttk.Button(self.setup, text='Exporter la dernière séance', command=self._export)
        self.export_button.grid(row=2, column=2, columnspan=2)
        self.live = ttk.Frame(self.root, padding=(16, 8))
        self.live.pack(fill='x')
        ttk.Label(self.live, text='Température mesurée').pack(anchor='w')
        ttk.Label(self.live, textvariable=self.temperature, font=('TkDefaultFont', 27, 'bold')).pack(anchor='w')
        ttk.Label(self.live, textvariable=self.measurement_state).pack(anchor='w')
        self.controls = ttk.LabelFrame(self.live, text='Commandes manuelles', padding=10)
        self.controls.pack(fill='x', pady=10)
        self.controls.columnconfigure(1, weight=1)
        self.sliders = []
        self.send_buttons = []
        for row, (label, variable, command) in enumerate((('Chauffage (%)', self.duty, 'SET_PWM'), ('Ventilateur (%)', self.fan, 'SET_FAN'))):
            ttk.Label(self.controls, text=label).grid(row=row, column=0, sticky='w', padx=(0, 12))
            slider = tk.Scale(self.controls, from_=0, to=100, resolution=1, orient='horizontal', variable=variable, state='disabled')
            slider.grid(row=row, column=1, sticky='ew')
            button = ttk.Button(self.controls, text='Envoyer', state='disabled', command=lambda c=command, v=variable: self._send_percent(c, v))
            button.grid(row=row, column=2, padx=10)
            self.sliders.append(slider)
            self.send_buttons.append(button)
        self.stop_button = ttk.Button(self.live, text='Arrêter la séance', command=self._stop)
        self.fig = Figure(figsize=(8, 3.5), dpi=100)
        self.ax = self.fig.add_subplot(111)
        self.ax.set_xlabel('Temps (s)')
        self.ax.set_ylabel('Température (°C)')
        self.line_temp, = self.ax.plot([], [], color='#ac3036', label='Température')
        self.line_sp, = self.ax.plot([], [], color='#777777', linestyle='--', label='Consigne reçue')
        self.ax.legend()
        self.fig.tight_layout()
        self.canvas = FigureCanvasTkAgg(self.fig, master=self.root)
        self.canvas.get_tk_widget().pack(fill='both', expand=True, padx=16)
        ttk.Label(self.root, textvariable=self.message, wraplength=900).pack(fill='x', padx=16, pady=8)

    def _refresh_ports(self):
        devices = self.liaison.list_ports()
        self.port_box['values'] = devices
        if not self.port.get() and devices:
            self.port.set(devices[0])
        self.message.set(f'{len(devices)} port(s) détecté(s)')

    def _reset_fields(self):
        self.setpoint.set('30.0')
        self.duty.set(0)
        self.fan.set(0)
        if not self.liaison.connected:
            self.port.set('')
        self.message.set('Champs réinitialisés ; aucune commande envoyée')

    def _toggle_connection(self):
        if self.liaison.connected:
            self.liaison.close()
            self._connection_state(False)
            return
        if not self.port.get().strip():
            self.message.set('Choisis le port série de la carte.')
            return
        try:
            self.liaison.open(self.port.get().strip())
        except (LiaisonError, OSError, ValueError) as error:
            self.message.set(f'Connexion impossible : {error}')
            return
        self._connection_state(True)
        self.message.set('Port ouvert')

    def _connection_state(self, connected):
        self.connection.set(f'Connecté : {self.liaison.port}' if connected else 'Carte non connectée à l’application')
        self.connect_button.config(text='Déconnecter' if connected else 'Connecter')
        self.port_box.config(state='disabled' if connected else 'normal')
        self.start_button.config(state='normal' if connected else 'disabled')

    def _write(self, command):
        if not self.liaison.connected:
            self.message.set('Le port série n’est pas ouvert.')
            return False
        try:
            self.liaison.send(command)
        except (LiaisonError, OSError) as error:
            self.message.set(f'Erreur série : {error}')
            return False
        return True

    def _start(self):
        try:
            target = float(self.setpoint.get().replace(',', '.'))
            if not math.isfinite(target):
                raise ValueError
        except ValueError:
            self.message.set('Consigne invalide.')
            return
        if not self.liaison.connected:
            self.message.set('Connecte le port série avant de démarrer.')
            return
        try:
            self.liaison.reset_input()
            self.session_id = self.stockage.start_session(self.liaison.port, target)
        except (StorageError, LiaisonError, OSError) as error:
            self.message.set(f'Démarrage impossible : {error}')
            return
        self.last_session_id = self.session_id
        if not self._write(f'SET_SP,{target}\n'):
            self._finish_session('start_failed')
            return
        self.started_at = time.monotonic()
        self.last_save = None
        for data in (self.times, self.temperatures, self.setpoints):
            data.clear()
        self.line_temp.set_data([], [])
        self.line_sp.set_data([], [])
        self.canvas.draw_idle()
        self.temperature.set('-- °C')
        self.measurement_state.set('En attente des mesures de la carte')
        self.setup.pack_forget()
        self.stop_button.pack(anchor='e', pady=4)
        for widget in self.sliders + self.send_buttons:
            widget.config(state='normal')
        self.message.set('Séance démarrée ; consigne transmise, application non confirmée')

    def _send_percent(self, command, variable):
        if self.session_id is None:
            return
        value = max(0, min(100, int(variable.get())))
        if self._write(f'{command},{value}\n'):
            self.message.set(f'Envoyé : {command},{value} ; application non confirmée')

    def _finish_session(self, status):
        if self.session_id is not None:
            self.stockage.finish_session(self.session_id, status)
            self.session_id = None

    def _show_setup(self):
        for widget in self.sliders + self.send_buttons:
            widget.config(state='disabled')
        self.stop_button.pack_forget()
        self.setup.pack(fill='x', padx=16, pady=8, before=self.live)

    def _stop(self):
        if self.session_id is None:
            return
        pwm_sent = self._write('SET_PWM,0\n')
        fan_sent = self._write('SET_FAN,0\n')
        try:
            self._finish_session('stopped')
        except StorageError as error:
            self.message.set(f'Erreur de stockage : {error}')
            return
        self._reset_fields()
        self._show_setup()
        self.measurement_state.set('Dernière mesure de la séance arrêtée')
        self.message.set('Séance arrêtée ; commandes à 0 % transmises, arrêt matériel non confirmé' if pwm_sent and fan_sent else 'Séance arrêtée ; arrêt matériel non confirmé, vérifier la carte')

    def _poll(self):
        dirty = False
        try:
            if self.liaison.connected:
                for raw in self.liaison.read_lines():
                    dirty = self._receive(raw) or dirty
        except (LiaisonError, OSError) as error:
            if self.liaison.connected:
                self.liaison.close()
            self._finish_session('connection_lost')
            self._show_setup()
            self._connection_state(False)
            self.measurement_state.set('Mesure non actualisée : connexion perdue')
            self.message.set(f'Connexion perdue : {error}. État du chauffage inconnu.')
        except StorageError as error:
            self.message.set(f'Erreur de stockage : {error}')
        if dirty:
            self.line_temp.set_data(list(self.times), list(self.temperatures))
            self.line_sp.set_data(list(self.times), list(self.setpoints))
            self.ax.relim()
            self.ax.autoscale_view()
            self.canvas.draw_idle()
        self.poll_id = self.root.after(50, self._poll)

    def _receive(self, raw):
        if self.session_id is None:
            return False
        measurement = self.liaison.parse_measurement(raw)
        if measurement is None:
            return False
        board_ms, temperature, setpoint, duty = measurement
        now = time.monotonic()
        elapsed = now - self.started_at
        self.times.append(elapsed)
        self.temperatures.append(temperature)
        self.setpoints.append(setpoint)
        self.temperature.set(f'{temperature:.2f} °C')
        self.measurement_state.set(f'Mesure reçue à {elapsed:.1f} s')
        if self.last_save is None or now - self.last_save >= SAVE_INTERVAL:
            self.stockage.save_measurement(self.session_id, elapsed, board_ms, temperature, setpoint, duty)
            self.last_save = now
        return True

    def _export(self):
        session_id = self.last_session_id
        if session_id is None:
            session_id = self.stockage.last_session()
        if session_id is None:
            self.message.set('Aucune séance à exporter.')
            return
        path = filedialog.asksaveasfilename(defaultextension='.csv', initialfile=f'seance_{session_id}.csv')
        if not path:
            return
        try:
            self.stockage.export_csv(session_id, path)
        except (OSError, StorageError) as error:
            self.message.set(f'Export impossible : {error}')
            return
        self.message.set('Export terminé')

    def _close(self):
        if self.session_id is not None:
            self._stop()
        self.root.after_cancel(self.poll_id)
        if self.liaison.connected:
            self.liaison.close()
        self.stockage.close()
        self.root.destroy()

