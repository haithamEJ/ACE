import math
import time
from collections import deque
from pathlib import Path
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from liaison import LiaisonError
from stockage import StorageError
from matplotlib.figure import Figure
from matplotlib.ticker import MaxNLocator, AutoMinorLocator
from bisect import bisect_left
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg

MAX_POINTS = 12000
ACK_TIMEOUT = 1.5
PING_INTERVAL = 1.0
MEASUREMENT_TIMEOUT = 2.5

# Paramètres thermiques provisoires du modèle de l'équipe.
M = 0.024          # kg
CP = 897.0         # J/(kg K)
A = 0.005815       # m²
H = 5.5            # W/(m² K)
T_AMBIANTE = 20.0  # °C
R_TH = 1.0 / (H * A)
TAU_TH = M * CP * R_TH
MAX_SETPOINT = 50.0


def temperature_theorique(temperature_precedente, puissance, dt):
    equilibre = T_AMBIANTE + R_TH * puissance
    return equilibre + (temperature_precedente - equilibre) * math.exp(-dt / TAU_TH)



class ThermalIHM:
    def __init__(self, root, liaison, stockage):
        self.root, self.liaison, self.stockage = root, liaison, stockage
        root.title('ACE - Banc thermique')
        root.geometry('980x740')
        self.session_id = None
        self.started_at = None
        self.active_mode = None
        self.state = 'idle'
        self.pending = None  
        self.start_commands = deque()
        self.last_ping = 0.0
        self.last_measurement = None
        self.stop_status = 'stopped'
        self.last_chart_draw = 0.0
        self.chart_dirty = False
        self.times = deque(maxlen=MAX_POINTS)
        self.temperatures = deque(maxlen=MAX_POINTS)
        self.powers = deque(maxlen=MAX_POINTS)
        self.setpoints = deque(maxlen=MAX_POINTS)
        self.duties = deque(maxlen=MAX_POINTS)
        self.theoretical = deque(maxlen=MAX_POINTS)
        self.model_temperature = None
        self.model_time = None
        self.model_power = None
        self._build_ui()
        self._refresh_ports()
        root.protocol('WM_DELETE_WINDOW', self._close)
        self.poll_id = root.after(50, self._poll)

    def _build_ui(self):
        self.connection = tk.StringVar(value='Carte non connectée')
        self.message = tk.StringVar()
        self.port = tk.StringVar()
        self.mode = tk.StringVar(value='MANUAL')
        self.setpoint = tk.StringVar(value='30.0')
        self.duty = tk.IntVar(value=0)
        self.temperature = tk.StringVar(value='-- °C')
        self.actual_pwm = tk.StringVar(value='-- %')
        self.current = tk.StringVar(value='-- A')
        self.power = tk.StringVar(value='-- W')
        self.actual_setpoint = tk.StringVar(value='-- °C')
        self.measurement_state = tk.StringVar(value='Aucune mesure reçue')
        self.session_title = tk.StringVar()
        self.time_window = tk.StringVar(value='2 min')
        ttk.Label(self.root, textvariable=self.connection).pack(anchor='w', padx=16, pady=10)
        ttk.Label(self.root, textvariable=self.message, wraplength=900).pack(side='bottom', fill='x', padx=16, pady=8)

        self.setup = ttk.LabelFrame(self.root, text='Préparation de la séance', padding=20)
        self.setup.pack(fill='x', padx=16, pady=8)
        ttk.Label(self.setup, text='Port série').grid(row=0, column=0, sticky='w')
        self.port_box = ttk.Combobox(self.setup, textvariable=self.port, state='readonly', width=24)
        self.port_box.grid(row=0, column=1, padx=8)
        self.refresh_button = ttk.Button(self.setup, text='Actualiser', command=self._refresh_ports)
        self.refresh_button.grid(row=0, column=2, padx=4)
        self.connect_button = ttk.Button(self.setup, text='Connecter', command=self._toggle_connection)
        self.connect_button.grid(row=0, column=3, padx=4)
        ttk.Label(self.setup, text='Mode').grid(row=1, column=0, sticky='w', pady=18)
        self.manual_radio = ttk.Radiobutton(self.setup, text='Manuel', variable=self.mode, value='MANUAL', command=self._mode_changed)
        self.manual_radio.grid(row=1, column=1, sticky='w')
        self.auto_radio = ttk.Radiobutton(self.setup, text='Automatique', variable=self.mode, value='AUTO', command=self._mode_changed)
        self.auto_radio.grid(row=1, column=2, sticky='w')
        self.sp_label = ttk.Label(self.setup, text='Consigne (°C)')
        self.sp_label.grid(row=2, column=0, sticky='w')
        self.sp_entry = ttk.Entry(self.setup, textvariable=self.setpoint, width=12)
        self.sp_entry.grid(row=2, column=1, sticky='w', padx=8)
        self.start_button = ttk.Button(self.setup, text='Démarrer la séance', command=self._start, state='disabled')
        self.start_button.grid(row=3, column=1, sticky='w', pady=22)
        self.export_button = ttk.Button(self.setup, text='Exporter les séances', command=self._export)
        self.export_button.grid(row=3, column=2, columnspan=2, sticky='w')
        self._mode_changed()

        self.live = ttk.Frame(self.root, padding=16)
        ttk.Label(self.live, textvariable=self.session_title, font=('TkDefaultFont', 16, 'bold')).pack(anchor='w')
        metrics = ttk.Frame(self.live)
        metrics.pack(fill='x', pady=12)
        for col, (title, var) in enumerate((('Température', self.temperature), ('PWM commandé', self.actual_pwm), ('Courant moyen', self.current), ('Puissance estimée', self.power), ('Consigne reçue', self.actual_setpoint))):
            metrics.columnconfigure(col, weight=1)
            box = ttk.LabelFrame(metrics, text=title, padding=8)
            box.grid(row=0, column=col, sticky='nsew', padx=3)
            ttk.Label(box, textvariable=var, font=('TkDefaultFont', 16, 'bold')).pack()
        ttk.Label(self.live, textvariable=self.measurement_state).pack(anchor='w', pady=5)
        self.controls = ttk.LabelFrame(self.live, text='Commande manuelle du chauffage', padding=8)
        self.controls.columnconfigure(0, weight=1)
        self.slider = tk.Scale(self.controls, from_=0, to=100, resolution=1, orient='horizontal', variable=self.duty)
        self.slider.grid(row=0, column=0, sticky='ew')
        self.send_button = ttk.Button(self.controls, text='Appliquer le PWM', command=self._send_pwm)
        self.send_button.grid(row=0, column=1, padx=10)
        self.auto_controls = ttk.LabelFrame(self.live, text='Consigne', padding=8)
        ttk.Label(self.auto_controls, text='Consigne (°C)').pack(side='left')
        ttk.Entry(self.auto_controls, textvariable=self.setpoint, width=12).pack(side='left', padx=8)
        self.apply_setpoint_button = ttk.Button(self.auto_controls, text='Appliquer la consigne', command=self._send_setpoint)
        self.apply_setpoint_button.pack(side='left', padx=8)
        self.stop_button = ttk.Button(self.live, text='Arrêter la séance', command=self._stop)
        self.stop_button.pack(anchor='e', pady=8)
        self.end_controls = ttk.Frame(self.live)
        self.resume_button = ttk.Button(self.end_controls, text='Reprendre (nouvelle séance)', command=self._start)
        self.resume_button.pack(side='left', padx=4)
        ttk.Button(self.end_controls, text='Exporter les séances', command=self._export).pack(side='left', padx=4)
        ttk.Button(self.end_controls, text='Quitter la séance', command=self._leave_session).pack(side='right', padx=4)
        chart_options = ttk.Frame(self.live)
        chart_options.pack(fill='x', pady=(3, 5))
        ttk.Label(chart_options, text='Temps affiché :').pack(side='left')
        for name in ('30 s', '2 min', '5 min', 'Tout'):
            ttk.Radiobutton(chart_options, text=name, value=name, variable=self.time_window,
                            command=self._update_graphs).pack(side='left', padx=5)
        self.fig = Figure(figsize=(8, 5), dpi=100, layout='constrained')
        self.ax, self.ax_secondary = self.fig.subplots(2, 1, sharex=True)
        self.canvas = FigureCanvasTkAgg(self.fig, master=self.live)
        self.canvas.get_tk_widget().pack(fill='both', expand=True)

    def _mode_changed(self):
        if self.mode.get() == 'AUTO':
            self.sp_label.grid()
            self.sp_entry.grid()
        else:
            self.sp_label.grid_remove()
            self.sp_entry.grid_remove()

    def _refresh_ports(self):
        if self.liaison.connected:
            return
        devices = self.liaison.list_ports()
        self.port_box['values'] = devices
        if self.port.get() not in devices:
            self.port.set('/dev/ttyACM0' if '/dev/ttyACM0' in devices else (devices[0] if devices else ''))
        self.message.set(f'{len(devices)} port(s) détecté(s)')

    def _connection_state(self):
        connected = self.liaison.connected
        self.connection.set(f'Port ouvert : {self.liaison.port}' if connected else 'Carte non connectée')
        self.connect_button.config(text='Déconnecter' if connected else 'Connecter')
        self.port_box.config(state='disabled' if connected else 'readonly')
        self.refresh_button.config(state='disabled' if connected else 'normal')
        self.start_button.config(state='normal' if connected and self.state == 'idle' else 'disabled')

    def _toggle_connection(self):
        if self.state != 'idle':
            return
        try:
            if self.liaison.connected:
                self.liaison.close()
            elif self.port.get():
                self.liaison.open(self.port.get())
                self.message.set('Port connecté.')
            else:
                self.message.set('Sélectionne un port série.')
        except (LiaisonError, OSError, ValueError) as error:
            self.message.set(f'Connexion impossible : {error}')
        self._connection_state()

    def _send(self, command):
        self.liaison.send(command)
        self.pending = (command, time.monotonic() + ACK_TIMEOUT)

    def _start(self):
        if self.state not in ('idle', 'finished') or not self.liaison.connected:
            return
        mode = self.mode.get()
        try:
            target = float(self.setpoint.get().replace(',', '.')) if mode == 'AUTO' else 0.0
            if not math.isfinite(target) or not 0 <= target <= MAX_SETPOINT:
                raise ValueError('Consigne entre 0 et {MAX_SETPOINT:g} °C requise.')
            self.liaison.reset_input()
            self.session_id = self.stockage.start_session(self.liaison.port, target, mode)
        except (ValueError, StorageError, LiaisonError, OSError) as error:
            self.message.set(f'Démarrage impossible : {error}')
            return
        self.active_mode = mode
        self.state = 'starting'
        self.started_at = None
        self.last_measurement = None
        self.stop_status = 'stopped'
        self.last_chart_draw = 0.0
        self.chart_dirty = False
        self.duty.set(0)
        for variable, value in ((self.temperature, '-- °C'), (self.actual_pwm, '-- %'), (self.current, '-- A'), (self.power, '-- W'), (self.actual_setpoint, '-- °C')):
            variable.set(value)
        for data in (self.times, self.temperatures, self.powers, self.setpoints, self.duties, self.theoretical):
            data.clear()
        self.model_temperature = None
        self.model_time = None
        self.model_power = None
        self.end_controls.pack_forget()
        if not self.stop_button.winfo_manager():
            self.stop_button.pack(anchor='e', pady=8, before=self.canvas.get_tk_widget())
        self._setup_graphs(mode)
        if mode == 'MANUAL':
            self.auto_controls.pack_forget()
            self.controls.pack(fill='x', before=self.stop_button, pady=8)
        else:
            self.controls.pack_forget()
            self.auto_controls.pack(fill='x', before=self.stop_button, pady=8)
        self.canvas.draw_idle()
        self.session_title.set('Séance manuelle' if mode == 'MANUAL' else 'Séance automatique')
        self.measurement_state.set('En attente des mesures')
        self.setup.pack_forget()
        self.live.pack(fill='both', expand=True)
        self._controls_state()
        self.start_commands = deque(['STOP', f'MODE,{mode}', 'PWM,0' if mode == 'MANUAL' else f'SETPOINT,{target}', 'START'])
        self.message.set('Configuration de la carte…')
        self._next_start_command()

    def _setup_graphs(self, mode):
        self.ax.clear()
        self.ax_secondary.clear()
        self.ax.set_title('Évolution de la température')
        self.ax.set_ylabel('Température (°C)')
        self.line_temp, = self.ax.plot([], [], color='#0a789e', label='Température mesurée', linewidth=2.2)
        if mode == 'MANUAL':
            self.line_reference, = self.ax.plot([], [], '--', color='#db7d21', label='Température théorique', linewidth=1.8)
            self.ax_secondary.set_title('Évolution de la puissance moyenne estimée')
            self.ax_secondary.set_ylabel('Puissance (W)')
            self.line_secondary, = self.ax_secondary.plot([], [], label='Puissance estimée', color='tab:orange', linewidth=2)
            self.ax_secondary.set_ylim(0, 15)
        else:
            self.line_reference, = self.ax.plot([], [], '--', color='#db7d21', label='Consigne', linewidth=1.8)
            self.ax_secondary.set_title('Évolution du rapport cyclique commandé')
            self.ax_secondary.set_ylabel('Rapport cyclique (%)')
            self.line_secondary, = self.ax_secondary.step([], [], where='post', label='PWM commandé', color='tab:orange', linewidth=2)
            self.ax_secondary.set_ylim(-2, 102)
        self.ax.set_ylim(20, 40)
        self.ax_secondary.set_xlabel('Temps (s)')
        for ax in (self.ax, self.ax_secondary):
            self._style_axis(ax)
            ax.legend(loc='upper left', fontsize=8)
        self.ax.tick_params(labelbottom=False)
        self._update_graphs()

    @staticmethod
    def _style_axis(ax):
        ax.grid(True, which='major', alpha=.22, linewidth=.85)
        ax.grid(True, which='minor', alpha=.07, linewidth=.5)
        ax.set_axisbelow(True)
        ax.tick_params(labelsize=10)
        ax.xaxis.set_major_locator(MaxNLocator(nbins=8, integer=True, min_n_ticks=3))
        ax.yaxis.set_major_locator(MaxNLocator(nbins=7, min_n_ticks=4))
        ax.yaxis.set_minor_locator(AutoMinorLocator(2))
        for edge in ('top', 'right'):
            ax.spines[edge].set_alpha(.25)
        ax.spines['left'].set_alpha(.5)
        ax.spines['bottom'].set_alpha(.5)

    @staticmethod
    def _set_visible_ylim(ax, values, min_span, min_padding, baseline=None):
        values = [v for v in values if math.isfinite(v)]
        if baseline is not None:
            values.extend(baseline)
        if not values:
            return
        lo, hi = min(values), max(values)
        padding = max(min_padding, (hi - lo) * .12)
        ymin, ymax = lo - padding, hi + padding
        if ymax - ymin < min_span:
            mid = (hi + lo) / 2
            ymin, ymax = mid - min_span / 2, mid + min_span / 2
        ax.set_ylim(ymin, ymax)

    def _update_graphs(self):
        if not hasattr(self, 'line_temp'):
            return
        x = list(self.times)
        span = {'30 s': 30.0, '2 min': 120.0, '5 min': 300.0}.get(self.time_window.get())
        tlast = x[-1] if x else 0.0
        if span is None:
            xmin = x[0] if x else 0.0
            xmax = max(xmin + 30.0, tlast + 2.0)
        else:
            xmin = max(0.0, tlast - span)
            xmax = xmin + span
        self.ax_secondary.set_xlim(xmin, xmax)
        if x:
            start = bisect_left(x, xmin)
            # Keep the preceding sample for continuity at the window boundary.
            first = max(0, start - 1)
            manual = self.active_mode == 'MANUAL'
            temps = list(self.temperatures)
            reference = list(self.theoretical if manual else self.setpoints)
            secondary = list(self.powers if manual else self.duties)
            self.line_temp.set_data(x[first:], temps[first:])
            self.line_reference.set_data(x[first:], reference[first:])
            self.line_secondary.set_data(x[first:], secondary[first:])
            self._set_visible_ylim(self.ax, temps[first:] + reference[first:], 4.0 if manual else 5.0, .45)
            if manual:
                self._set_visible_ylim(self.ax_secondary, secondary[first:], 15.0, .25, baseline=(0.0, 15.0))
            else:
                self.ax_secondary.set_ylim(-2, 102)
        self.canvas.draw_idle()
        self.last_chart_draw = time.monotonic()
        self.chart_dirty = False

    def _next_start_command(self):
        if self.start_commands:
            try:
                self._send(self.start_commands.popleft())
            except (LiaisonError, OSError, ValueError) as error:
                self._fail(f'Envoi impossible : {error}')
        else:
            self.state = 'active'
            self.started_at = self.last_ping = time.monotonic()
            self.last_measurement = self.started_at
            self.message.set('Séance en cours.')
            self._controls_state()

    def _controls_state(self):
        enabled = self.state == 'active' and self.pending is None and self.active_mode == 'MANUAL'
        self.slider.config(state='normal' if self.state == 'active' and self.active_mode == 'MANUAL' else 'disabled')
        self.send_button.config(state='normal' if enabled else 'disabled')
        auto_enabled = self.state == 'active' and self.pending is None and self.active_mode == 'AUTO'
        self.apply_setpoint_button.config(state='normal' if auto_enabled else 'disabled')
        self.stop_button.config(state='disabled' if self.state == 'stopping' else 'normal')

    def _send_setpoint(self):
        if self.state != 'active' or self.pending or self.active_mode != 'AUTO':
            return
        try:
            target = float(self.setpoint.get().replace(',', '.'))
            if not math.isfinite(target) or not 0 <= target <= MAX_SETPOINT:
                raise ValueError('Consigne entre 0 et 100 °C requise.')
            self._send(f'SETPOINT,{target}')
            self._controls_state()
        except (LiaisonError, OSError, ValueError) as error:
            self.message.set(f'Consigne invalide ou non envoyée : {error}')

    def _send_pwm(self):
        if self.state != 'active' or self.pending or self.active_mode != 'MANUAL':
            return
        try:
            self._send(f'PWM,{int(self.duty.get())}')
            self._controls_state()
        except (LiaisonError, OSError, ValueError) as error:
            self._fail(f'Commande PWM impossible : {error}')

    def _stop(self, status='stopped'):
        if self.state not in ('active', 'starting'):
            return
        self.state = 'stopping'
        self.stop_status = status
        self.start_commands.clear()
        self._controls_state()
        try:
            self._send('STOP')
            self.message.set('Arrêt demandé ; en attente de confirmation.')
        except (LiaisonError, OSError, ValueError) as error:
            self._fail(f'Arrêt non confirmé : {error}')

    def _finish(self, status, message):
        self.pending = None
        self.start_commands.clear()
        if self.session_id is not None:
            try:
                self.stockage.finish_session(self.session_id, status)
            except StorageError as error:
                message += f' Erreur stockage : {error}'
        self.session_id = None
        self.state = 'finished'
        self._controls_state()
        self.stop_button.pack_forget()
        self.end_controls.pack(fill='x', pady=8, before=self.canvas.get_tk_widget())
        self.resume_button.config(state='normal' if status == 'stopped' and self.liaison.connected else 'disabled')
        if status in ('stopped', 'timeout'):
            self.actual_pwm.set('0 %')
        self.measurement_state.set('Séance terminée')
        self.message.set(message)

    def _leave_session(self):
        if self.state != 'finished':
            return
        self.state = 'idle'
        self.end_controls.pack_forget()
        self.live.pack_forget()
        self.setup.pack(fill='x', padx=16, pady=8)
        self._connection_state()

    def _fail(self, message):
        try:
            if self.liaison.connected:
                try:
                    self.liaison.stop()
                finally:
                    self.liaison.close()
        except (LiaisonError, OSError, ValueError):
            pass
        self._finish('unconfirmed', message + ' Chauffage non confirmé arrêté ; vérifier la carte.')

    def _response(self, response):
        status, text = response
        if self.state in ('idle', 'finished'):
            return
        if status == 'ERR':
            if text == 'TIMEOUT':
                self._finish('timeout', 'La carte signale un arrêt par timeout.')
            elif self.state == 'stopping':
                self._fail(f'Erreur pendant l’arrêt : {text}')
            else:
                self.message.set(f'Commande refusée : {text}')
                self._stop('command_error')
            return
        if self.pending is None or text != self.pending[0]:
            return
        self.pending = None
        if self.state == 'starting':
            self._next_start_command()
        elif self.state == 'stopping':
            self._finish(self.stop_status, 'Séance arrêtée (STOP confirmé).')
        elif self.state == 'active':
            if text != 'PING':
                self.message.set(f'Commande acceptée : {text}')
            self._controls_state()

    def _receive(self, raw):
        response = self.liaison.parse_response(raw)
        if response is not None:
            self._response(response)
            return False
        measurement = self.liaison.parse_measurement(raw)
        if measurement is None or self.state != 'active':
            return False
        temperature, setpoint, duty, current, power = measurement
        now = time.monotonic()
        elapsed = now - self.started_at
        self.last_measurement = now
        self.temperature.set(f'{temperature:.2f} °C')
        self.actual_pwm.set(f'{duty:.0f} %')
        self.current.set(f'{current:.2f} A')
        self.power.set(f'{power:.2f} W')
        self.actual_setpoint.set(f'{setpoint:.1f} °C' if self.active_mode == 'AUTO' else '—')
        self.measurement_state.set(f'Dernière mesure : {elapsed:.1f} s')
        self.times.append(elapsed)
        self.temperatures.append(temperature)
        self.powers.append(power)
        self.setpoints.append(setpoint)
        self.duties.append(duty)
        if self.active_mode == 'MANUAL':

            if self.model_temperature is None:
                self.model_temperature = temperature
            else:
                dt = max(0.0, elapsed - self.model_time)
                self.model_temperature = temperature_theorique(self.model_temperature, self.model_power, dt)
            self.model_time = elapsed
            self.model_power = power
            self.theoretical.append(self.model_temperature)
        self.stockage.save_measurement(self.session_id, elapsed, temperature, setpoint, duty, current, power)
        return True

    def _poll(self):
        dirty = False
        try:
            if self.liaison.connected:
                for raw in self.liaison.read_lines():
                    dirty = self._receive(raw) or dirty
                now = time.monotonic()
                if self.pending and now >= self.pending[1]:
                    self._fail(f'Aucune confirmation de {self.pending[0]} dans le délai.')
                elif self.state == 'active':
                    if now - self.last_measurement >= MEASUREMENT_TIMEOUT:
                        self._stop('measurement_timeout')
                    elif self.pending is None and now - self.last_ping >= PING_INTERVAL:
                        self._send('PING')
                        self.last_ping = now
                        self._controls_state()
            elif self.state not in ('idle', 'finished'):
                self._fail('Connexion perdue.')
        except (LiaisonError, OSError, ValueError) as error:
            self._fail(f'Erreur série : {error}')
        except StorageError as error:
            self._stop('storage_error')
            self.message.set(f'Erreur stockage : {error} ; arrêt demandé.')
        self.chart_dirty = self.chart_dirty or dirty
        if self.chart_dirty and self.state in ('active', 'stopping', 'finished'):
            if self.state == 'finished' or time.monotonic() - self.last_chart_draw >= 0.25:
                self._update_graphs()
        self.poll_id = self.root.after(50, self._poll)

    def _export(self):
        try:
            sessions = self.stockage.list_sessions()
        except StorageError as error:
            self.message.set(f'Erreur stockage : {error}')
            return
        if not sessions:
            self.message.set('Aucune séance à exporter.')
            return
        window = tk.Toplevel(self.root)
        window.title('Exporter les séances')
        window.geometry('780x400')
        window.transient(self.root)
        window.grab_set()
        tree = ttk.Treeview(window, columns=('id', 'date', 'mode', 'sp', 'status'), show='headings', selectmode='extended')
        for col, title, width in (('id', 'ID', 55), ('date', 'Début UTC', 250), ('mode', 'Mode', 100), ('sp', 'Consigne °C', 110), ('status', 'État', 140)):
            tree.heading(col, text=title)
            tree.column(col, width=width)
        for sid, date, sp, status, mode in sessions:
            tree.insert('', 'end', iid=str(sid), values=(sid, date, mode, '—' if mode == 'MANUAL' else sp, status))
        tree.pack(fill='both', expand=True, padx=10, pady=10)
        buttons = ttk.Frame(window)
        buttons.pack(fill='x', padx=10, pady=10)
        ttk.Button(buttons, text='Tout sélectionner', command=lambda: tree.selection_set(tree.get_children())).pack(side='left')

        def export_selected():
            ids = tree.selection()
            if not ids:
                messagebox.showinfo('Export', 'Sélectionne au moins une séance.', parent=window)
                return
            folder = filedialog.askdirectory(parent=window)
            if not folder:
                return
            paths = [(int(sid), Path(folder) / f'seance_{sid}.csv') for sid in ids]
            if any(path.exists() for _, path in paths) and not messagebox.askyesno('Export', 'Remplacer les fichiers existants ?', parent=window):
                return
            count = 0
            try:
                for sid, path in paths:
                    self.stockage.export_csv(sid, path)
                    count += 1
            except (OSError, StorageError) as error:
                messagebox.showerror('Export', f'{count} fichier(s) exporté(s). Erreur : {error}', parent=window)
                return
            self.message.set(f'{count} séance(s) exportée(s).')
            window.destroy()
        ttk.Button(buttons, text='Exporter la sélection', command=export_selected).pack(side='right')

    def _close(self):
        if self.state not in ('idle', 'finished'):
            self._stop()
            self.root.after(100, self._close)
            return
        self.root.after_cancel(self.poll_id)
        try:
            self.liaison.close()
        finally:
            self.stockage.close()
            self.root.destroy()
