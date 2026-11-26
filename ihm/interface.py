import math
import time
from collections import deque
from pathlib import Path
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from liaison import LiaisonError
from stockage import StorageError
from matplotlib.figure import Figure
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg

MAX_POINTS = 300
ACK_TIMEOUT = 1.5
PING_INTERVAL = 1.0
MEASUREMENT_TIMEOUT = 2.5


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
        self.times = deque(maxlen=MAX_POINTS)
        self.temperatures = deque(maxlen=MAX_POINTS)
        self.powers = deque(maxlen=MAX_POINTS)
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
        for col, (title, var) in enumerate((('Température', self.temperature), ('PWM commandé*', self.actual_pwm), ('Courant moyen', self.current), ('Puissance estimée', self.power), ('Consigne reçue', self.actual_setpoint))):
            metrics.columnconfigure(col, weight=1)
            box = ttk.LabelFrame(metrics, text=title, padding=8)
            box.grid(row=0, column=col, sticky='nsew', padx=3)
            ttk.Label(box, textvariable=var, font=('TkDefaultFont', 16, 'bold')).pack()
        ttk.Label(self.live, text='* PWM commandé par le firmware, non mesuré physiquement.').pack(anchor='w')
        ttk.Label(self.live, textvariable=self.measurement_state).pack(anchor='w', pady=5)
        self.controls = ttk.LabelFrame(self.live, text='Commande manuelle du chauffage', padding=8)
        self.controls.columnconfigure(0, weight=1)
        self.slider = tk.Scale(self.controls, from_=0, to=100, resolution=1, orient='horizontal', variable=self.duty)
        self.slider.grid(row=0, column=0, sticky='ew')
        self.send_button = ttk.Button(self.controls, text='Appliquer le PWM', command=self._send_pwm)
        self.send_button.grid(row=0, column=1, padx=10)
        self.stop_button = ttk.Button(self.live, text='Arrêter la séance', command=self._stop)
        self.stop_button.pack(anchor='e', pady=8)
        self.end_controls = ttk.Frame(self.live)
        self.resume_button = ttk.Button(self.end_controls, text='Reprendre (nouvelle séance)', command=self._start)
        self.resume_button.pack(side='left', padx=4)
        ttk.Button(self.end_controls, text='Exporter les séances', command=self._export).pack(side='left', padx=4)
        ttk.Button(self.end_controls, text='Quitter la séance', command=self._leave_session).pack(side='right', padx=4)
        self.fig = Figure(figsize=(8, 3.5), dpi=100)
        self.ax = self.fig.add_subplot(111)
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
                self.message.set('Port ouvert ; communication vérifiée au démarrage.')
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
            if not math.isfinite(target) or not 0 <= target <= 40:
                raise ValueError('Consigne entre 0 et 40 °C requise.')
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
        self.duty.set(0)
        for variable, value in ((self.temperature, '-- °C'), (self.actual_pwm, '-- %'), (self.current, '-- A'), (self.power, '-- W'), (self.actual_setpoint, '-- °C')):
            variable.set(value)
        for data in (self.times, self.temperatures, self.powers):
            data.clear()
        self.ax.clear()
        self.end_controls.pack_forget()
        if not self.stop_button.winfo_manager():
            self.stop_button.pack(anchor='e', pady=8, before=self.canvas.get_tk_widget())
        if mode == 'MANUAL':
            self.ax.set_xlabel('Temps (s)')
            self.line_temp, = self.ax.plot([], [], label='Température')
            self.controls.pack(fill='x', before=self.stop_button, pady=8)
        else:
            self.ax.set_xlabel('Puissance moyenne estimée (W)')
            self.line_temp, = self.ax.plot([], [], linestyle='none', marker='o', markersize=3, label='Température')
            self.controls.pack_forget()
        self.ax.set_ylabel('Température (°C)')
        self.ax.grid(True, alpha=.3)
        self.fig.tight_layout()
        self.canvas.draw_idle()
        self.session_title.set('Séance manuelle' if mode == 'MANUAL' else 'Séance automatique')
        self.measurement_state.set('En attente des mesures')
        self.setup.pack_forget()
        self.live.pack(fill='both', expand=True)
        self._controls_state()
        self.start_commands = deque(['STOP', f'MODE,{mode}', 'PWM,0' if mode == 'MANUAL' else f'SETPOINT,{target}', 'START'])
        self.message.set('Configuration de la carte…')
        self._next_start_command()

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
            self.message.set('START accepté ; fonctionnement physique non confirmé.')
            self._controls_state()

    def _controls_state(self):
        enabled = self.state == 'active' and self.pending is None and self.active_mode == 'MANUAL'
        self.slider.config(state='normal' if self.state == 'active' and self.active_mode == 'MANUAL' else 'disabled')
        self.send_button.config(state='normal' if enabled else 'disabled')
        self.stop_button.config(state='disabled' if self.state == 'stopping' else 'normal')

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
        self.measurement_state.set('Séance terminée — dernières mesures conservées')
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
            self._finish(self.stop_status, 'STOP confirmé par le firmware (sortie physique non vérifiée).')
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
        if dirty and self.state == 'active':
            x = self.times if self.active_mode == 'MANUAL' else self.powers
            self.line_temp.set_data(list(x), list(self.temperatures))
            self.ax.relim()
            self.ax.autoscale_view()
            self.canvas.draw_idle()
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
