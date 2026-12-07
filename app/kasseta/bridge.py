"""Связь с лаунчером (снаружи песочницы): строки JSON по stdin/stdout. Всё, что «за стенкой» — интернет,
Gemma, выбор папки — только так."""
import itertools
import json
import os
import sys
import threading

from PyQt6.QtCore import QObject, pyqtSignal


class Bridge(QObject):
    message = pyqtSignal(dict)

    def __init__(self):
        super().__init__()
        # Канал — исходный stdout. Сам stdout отправляем в stderr, чтобы случайный print не сломал протокол.
        self.out = os.fdopen(os.dup(1), "wb", buffering=0)
        os.dup2(2, 1)
        sys.stdout = sys.stderr
        self.lock = threading.Lock()
        self.ids = itertools.count(1)
        self.callbacks = {}
        self.alive = True
        self.message.connect(self._dispatch)
        threading.Thread(target=self._read, daemon=True, name="bridge").start()

    def _read(self):
        f = os.fdopen(0, "rb", buffering=0)
        buf = b""
        while True:
            try:
                chunk = f.read(65536)
            except OSError:
                chunk = b""
            if not chunk:
                self.alive = False
                return
            buf += chunk
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue
                if isinstance(msg, dict):
                    self.message.emit(msg)

    def send(self, msg):
        data = json.dumps(msg, ensure_ascii=False).encode() + b"\n"
        with self.lock:
            try:
                self.out.write(data)
            except OSError:
                self.alive = False

    def request(self, msg, on_result=None, on_progress=None):
        """Запрос с ответом: on_result(dict) — когда придёт *-result; on_progress(dict) — промежуточные."""
        rid = next(self.ids)
        self.callbacks[rid] = (on_result, on_progress)
        self.send({**msg, "rid": rid})
        return rid

    def _dispatch(self, msg):
        rid = msg.get("rid")
        if rid in self.callbacks:
            on_result, on_progress = self.callbacks[rid]
            if msg.get("t", "").endswith("-result"):
                del self.callbacks[rid]
                if on_result:
                    on_result(msg)
            elif on_progress:
                on_progress(msg)
