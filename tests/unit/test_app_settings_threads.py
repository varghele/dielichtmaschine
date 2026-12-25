"""utils/app_settings.py from several threads."""

import threading
import time

from utils import app_settings


def test_settings_are_made_one_at_a_time(monkeypatch):
    """Qt crashes when several threads make the first QSettings."""
    inside, most = [], []

    class Slow:
        Scope = app_settings.QSettings.Scope

        def __init__(self, *_):
            inside.append(1)
            most.append(len(inside))
            time.sleep(0.01)
            inside.pop()
    monkeypatch.setattr(app_settings, "QSettings", Slow)
    threads = [threading.Thread(target=app_settings.app_settings)
               for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert most == [1] * 8
