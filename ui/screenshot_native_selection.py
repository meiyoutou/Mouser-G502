"""Scoped UIA selection geometry, no document reads, OCR or mouse hooks."""
from dataclasses import dataclass
import sys
import math
import threading
import time
from core.speech_anchor import read_native_anchor

_PROVIDER_SLOT = threading.BoundedSemaphore(1)


@dataclass(frozen=True)
class NativeSelection:
    window: int
    focus: int
    boxes: tuple
    observed_at: float


def selection_boxes(control, auto):
    if control is None or control.IsPassword:
        return ()
    pattern = control.GetPattern(auto.PatternId.TextPattern)
    if not pattern:
        return ()
    ranges = pattern.GetSelection()
    if len(ranges) != 1:
        return ()
    selected = ranges[0]
    # uiautomation's wrapper expects a raw COM range for CompareEndpoints.
    if selected.CompareEndpoints(auto.TextPatternRangeEndpoint.Start, selected.textRange,
                                 auto.TextPatternRangeEndpoint.End) == 0:
        return ()
    rects = selected.GetBoundingRectangles()
    if len(rects) > 64:
        return ()
    return tuple((float(b.left), float(b.top), float(b.right), float(b.bottom))
                 for b in rects if all(math.isfinite(v) for v in (b.left, b.top, b.right, b.bottom))
                 and b.right > b.left and b.bottom > b.top)


class NativeSelectionObserver:
    def __init__(self, window):
        self.window = window
        self._stop = threading.Event()
        self._latest = None
        self._lock = threading.Lock()
        self._thread = None

    def start(self):
        if sys.platform != "win32" or not self.window or self._thread is not None:
            return
        self._thread = threading.Thread(target=self._observe, daemon=True, name="MouserSelectionGeometry")
        self._thread.start()

    def close(self):
        self._stop.set()
        with self._lock:
            self._latest = None

    def snapshot(self):
        with self._lock:
            latest = self._latest
        if self._stop.is_set() or latest is None or time.monotonic() - latest.observed_at > .45:
            return None
        current = read_native_anchor()
        return latest if (current.window, current.focus) == (latest.window, latest.focus) else None

    def _observe(self):
        # At most one provider call can be blocked across successive screenshots.
        while not self._stop.is_set():
            if _PROVIDER_SLOT.acquire(timeout=.15):
                break
        else:
            return
        try:
            import uiautomation as auto
            with auto.UIAutomationInitializerInThread():
                while not self._stop.is_set():
                    latest = None
                    before = read_native_anchor()
                    if before.window == self.window and not before.password:
                        try:
                            boxes = selection_boxes(auto.GetFocusedControl(), auto)
                            after = read_native_anchor()
                            if boxes and (before.window, before.focus) == (after.window, after.focus):
                                latest = NativeSelection(before.window, before.focus, boxes, time.monotonic())
                        except Exception:
                            pass
                    with self._lock:
                        self._latest = None if self._stop.is_set() else latest
                    self._stop.wait(.18)
        except Exception:
            pass
        finally:
            _PROVIDER_SLOT.release()


def copy_native_selection(selection):
    """Only an explicit button click authorizes Ctrl+C to the same foreground."""
    if sys.platform != "win32" or selection is None or time.monotonic() - selection.observed_at > .45:
        return False
    current = read_native_anchor()
    if current.password or (current.window, current.focus) != (selection.window, selection.focus):
        return False
    import ctypes
    if any(ctypes.windll.user32.GetAsyncKeyState(key) & 0x8000
           for key in (0x10, 0x11, 0x12, 0x5B, 0x5C)):
        return False
    from core.key_simulator import send_copy_checked
    try:
        send_copy_checked()
        return True
    except Exception:
        return False
