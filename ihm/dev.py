import subprocess
from watchdog.observers import Observer
from watchdog.events import FileSystemEventHandler


class RestartOnChange(FileSystemEventHandler):
    def __init__(self):
        self.process = subprocess.Popen(["python3", "ihm/main.py"])

    def on_modified(self, event):
        if event.src_path.endswith(".py") and not event.is_directory:
            self.process.terminate()
            self.process = subprocess.Popen(["python3", "ihm/main.py"])


handler = RestartOnChange()

observer = Observer()
observer.schedule(handler, ".", recursive=True)
observer.start()

try:
    while True:
        pass
except KeyboardInterrupt:
    handler.process.terminate()
    observer.stop()

observer.join()