"""Independent mouse lifetime; the keyboard service never owns a mouse hook."""
import threading

from PySide6.QtCore import QObject, Signal, Qt


class MouseRuntime(QObject):
    changed = Signal()
    failed = Signal(str)
    _finished = Signal(bool, str)

    def __init__(self, factory, attach, enabled=True, parent=None):
        super().__init__(parent)
        self.factory, self.attach = factory, attach
        self.enabled = bool(enabled)
        self.engine = None
        self.busy = False
        self.state = "off"
        self._thread = None
        self._closed = False
        self._frontend_visible = False
        self._pending = None
        self._finished.connect(self._complete, Qt.ConnectionType.QueuedConnection)

    def start(self):
        if self.enabled and not self._closed and not self.engine and not self.busy:
            self.set_enabled(True)

    def request_enabled(self, enabled):
        if self.busy:
            self._pending = bool(enabled)
        else:
            self.set_enabled(enabled)

    def set_enabled(self, enabled):
        if self._closed or self.busy:
            raise RuntimeError("Mouse module is changing state")
        enabled = bool(enabled)
        self.enabled = enabled
        if enabled and self.engine:
            return
        if not enabled and not self.engine:
            self.state = "off"
            self.changed.emit()
            return
        self.busy = True
        self.state = "starting" if enabled else "stopping"
        if enabled:
            try:
                self.engine = self.factory()
                self.attach(self.engine)
                self.engine.set_frontend_visible(self._frontend_visible)
            except Exception as error:
                self.attach(None)
                if self.engine:
                    self.engine.stop()
                self.engine = None
                self.busy = False
                self.state = "error"
                self.changed.emit()
                raise RuntimeError(str(error)) from error
        else:
            self.engine.set_enabled(False)
            self.attach(None)
        engine = self.engine
        self.changed.emit()

        def transition():
            error = ""
            try:
                if enabled:
                    engine.start()
                else:
                    engine.stop()
            except Exception as exc:
                error = str(exc)
                try:
                    engine.stop()
                except Exception:
                    pass
            self._finished.emit(enabled, error)

        self._thread = threading.Thread(target=transition, name="MouseModule", daemon=True)
        self._thread.start()

    def _complete(self, enabled, error):
        if self._closed:
            return
        self.busy = False
        if not enabled or error:
            self.attach(None)
            self.engine = None
        self.state = "error" if error else "on" if enabled else "off"
        if self.engine:
            self.engine.set_frontend_visible(self._frontend_visible)
        self.changed.emit()
        if error:
            self.failed.emit(error)
        if self._pending is not None:
            pending, self._pending = self._pending, None
            self.set_enabled(pending)

    def set_frontend_visible(self, visible):
        self._frontend_visible = bool(visible)
        if self.engine and not self.busy:
            self.engine.set_frontend_visible(visible)

    def stop(self):
        if self._closed:
            return
        self._closed = True
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=15)
            if self._thread.is_alive():
                return  # Do not race a stuck lifecycle worker during app exit.
        if self.engine:
            self.engine.set_enabled(False)
            self.engine.stop()
        self.engine = None
