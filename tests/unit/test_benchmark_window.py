"""scripts/benchmark_window.py must measure a window of a known size: with a
large project the tabs ask for more than three screens, and the first results
of trial D (docs/trials/d.md) were those of a window of 5104 x 3452."""
from PyQt6.QtWidgets import QMainWindow, QWidget

from scripts.benchmark_window import hold_size


def shown(qapp, size):
    window = QMainWindow()
    hold_size(window, size)
    window.show()
    content = QWidget()
    content.setMinimumSize(5100, 3400)
    window.setCentralWidget(content)
    qapp.processEvents()
    try:
        return window.width(), window.height()
    finally:
        window.close()


def test_a_large_project_does_not_enlarge_the_measured_window(qapp):
    assert shown(qapp, "1600x1000") == (1600, 1000)


def test_free_shows_what_the_program_does_by_itself(qapp):
    width, height = shown(qapp, "free")
    assert width >= 5100 and height >= 3400
