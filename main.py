import json
import sys
import time
import threading
import traceback
from pathlib import Path

import pyautogui
from pynput import keyboard, mouse
from PySide6.QtCore import Qt, Signal, QObject
from PySide6.QtGui import QPainter, QColor, QPen, QFont
from core import (
    ACTIVATION_TOGGLE, ACTIVATION_SINGLE, LAYOUT_VERSION,
    CLICK_DELIVERY_NO_CURSOR, CLICK_DELIVERY_MOVE_CURSOR,
    APP_VERSION, defaults, sanitize_defaults, sanitize_circle,
)
from click_backend import click_without_moving_pointer
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QLabel,
    QPushButton, QSpinBox, QComboBox, QDialog, QDialogButtonBox, QMenu,
    QMessageBox, QListWidget, QListWidgetItem, QGroupBox, QFormLayout,
    QRadioButton, QButtonGroup, QFileDialog,
)

APP_DIR = Path.home() / "AppData" / "Local" / "SoulsClickerShenanigans"
LEGACY_APP_DIR = Path.home() / "AppData" / "Local" / "KeyCircleClicker"
CFG = APP_DIR / "settings.json"
LOG_PATH = APP_DIR / "diagnostics.log"
# Keep the existing layout identifier so previously exported .dot files remain importable.
LAYOUT_FORMAT = "KeyCircleClickerLayout"

# Disable PyAutoGUI's built-in post-action pause so configured click rates are honored.
pyautogui.FAILSAFE = True
pyautogui.PAUSE = 0


def log_error(message):
    try:
        APP_DIR.mkdir(parents=True, exist_ok=True)
        with LOG_PATH.open("a", encoding="utf-8") as stream:
            stream.write(f"\n[{time.strftime('%Y-%m-%d %H:%M:%S')}] {message}\n")
    except Exception:
        pass


def load_preferences():
    """Load reusable defaults only. Circle layouts are never loaded automatically."""
    try:
        source = CFG if CFG.exists() else LEGACY_APP_DIR / "settings.json"
        if source.exists():
            stored = json.loads(source.read_text(encoding="utf-8"))
            result = sanitize_defaults(stored.get("defaults", {}) if isinstance(stored, dict) else {})
            # Copy legacy preferences to the renamed app's data folder on next save.
            if source != CFG:
                save_preferences(result)
            return result
    except Exception as exc:
        log_error(f"Could not load preferences: {exc}\n{traceback.format_exc()}")
    return defaults()


def save_preferences(saved_defaults):
    APP_DIR.mkdir(parents=True, exist_ok=True)
    CFG.write_text(json.dumps({"defaults": sanitize_defaults(saved_defaults)}, indent=2), encoding="utf-8")


def key_name(key):
    if isinstance(key, keyboard.KeyCode) and key.char:
        return key.char.upper()
    return str(key).replace("Key.", "").upper()



class Bus(QObject):
    insert = Signal()
    place = Signal(int, int)
    cancel_place = Signal()
    click = Signal(int, int, str, str)
    click_error = Signal(str)
    status = Signal(str)


class ActivationDialog(QDialog):
    """Choose how a newly placed circle responds to its assigned keyboard key."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Choose circle behavior")
        self.setMinimumWidth(350)
        self.toggle_radio = QRadioButton(ACTIVATION_TOGGLE)
        self.single_radio = QRadioButton(ACTIVATION_SINGLE)
        self.toggle_radio.setChecked(True)
        group = QButtonGroup(self)
        group.addButton(self.toggle_radio)
        group.addButton(self.single_radio)
        explanation = QLabel(
            "Toggle Clicker: press the assigned key once to start clicking at the selected rate; "
            "press it again to stop.\n\n"
            "Single Press: each press of the assigned key produces exactly one click."
        )
        explanation.setWordWrap(True)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addWidget(explanation)
        layout.addWidget(self.toggle_radio)
        layout.addWidget(self.single_radio)
        layout.addWidget(buttons)

    def activation(self):
        return ACTIVATION_TOGGLE if self.toggle_radio.isChecked() else ACTIVATION_SINGLE


class Settings(QDialog):
    def __init__(self, data, title="Click settings", parent=None, is_default=False):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.is_default = is_default
        self.cps = QSpinBox()
        self.cps.setRange(1, 100)
        self.cps.setValue(int(data.get("cps", 10)))
        self.button = QComboBox()
        self.button.addItems(["left", "right", "middle"])
        self.button.setCurrentText(data.get("button", "left"))
        self.delivery = QComboBox()
        self.delivery.addItems([CLICK_DELIVERY_NO_CURSOR, CLICK_DELIVERY_MOVE_CURSOR])
        self.delivery.setCurrentText(data.get("delivery", CLICK_DELIVERY_NO_CURSOR))

        form = QFormLayout()
        if not is_default:
            self.activation = QComboBox()
            self.activation.addItems([ACTIVATION_TOGGLE, ACTIVATION_SINGLE])
            self.activation.setCurrentText(data.get("activation", ACTIVATION_TOGGLE))
            form.addRow("Activation", self.activation)
        else:
            self.activation = None
        form.addRow("Clicks per second", self.cps)
        form.addRow("Mouse button", self.button)
        form.addRow("Click delivery", self.delivery)

        note = QLabel(
            "No cursor movement sends click messages directly to the window under the saved position. "
            "Some games and apps ignore these messages; choose Move cursor (compatibility) for those. "
            "Clicks per second applies to Toggle Clicker. Single Press always makes one click per key press."
        )
        note.setWordWrap(True)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(note)
        layout.addWidget(buttons)

    def values(self):
        result = {
            "cps": self.cps.value(),
            "button": self.button.currentText(),
            "delivery": self.delivery.currentText(),
        }
        if self.activation is not None:
            result["activation"] = self.activation.currentText()
        return result


class Capture(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Assign a key")
        self.key = ""
        self.setFocusPolicy(Qt.StrongFocus)
        self.label = QLabel("Press the keyboard key you want to assign, then click Save.")
        self.label.setStyleSheet("font-size:16px;padding:18px;color:#dfc5ff")
        self.label.setWordWrap(True)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addWidget(self.label)
        layout.addWidget(buttons)

    def keyPressEvent(self, event):
        special_keys = {
            Qt.Key_Control: "CTRL_L",
            Qt.Key_Shift: "SHIFT_L",
            Qt.Key_Alt: "ALT_L",
            Qt.Key_Meta: "CMD",
            Qt.Key_Insert: "INSERT",
            Qt.Key_Space: "SPACE",
            Qt.Key_Return: "ENTER",
            Qt.Key_Enter: "ENTER",
            Qt.Key_Backspace: "BACKSPACE",
            Qt.Key_Delete: "DELETE",
            Qt.Key_PageUp: "PAGE_UP",
            Qt.Key_PageDown: "PAGE_DOWN",
        }
        self.key = special_keys.get(event.key()) or (
            event.text().upper() if event.text() else event.keyCombination().toString().upper()
        )
        self.label.setText("Assigned key: " + (self.key or "(unsupported key)"))


class Circle(QWidget):
    def __init__(self, app, index, data):
        super().__init__()
        self.app = app
        self.index = index
        self.data = data
        self.setWindowFlags(Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setFixedSize(56, 56)
        self.setCursor(Qt.PointingHandCursor)
        self.move(int(data["x"]) - 28, int(data["y"]) - 28)
        self.show()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setBrush(QColor(133, 75, 205, 220))
        painter.setPen(QPen(QColor(235, 218, 255), 2))
        painter.drawEllipse(3, 3, 50, 50)
        painter.setPen(Qt.white)
        painter.setFont(QFont("Segoe UI", 10, QFont.Bold))
        label = self.data.get("key") or "?"
        painter.drawText(self.rect(), Qt.AlignCenter, label[:5])

    def mousePressEvent(self, event):
        if event.button() == Qt.RightButton:
            menu = QMenu(self)
            assign_action = menu.addAction("Assign / change key")
            settings_action = menu.addAction("Click settings")
            move_action = menu.addAction("Move circle")
            remove_action = menu.addAction("Delete circle")
            picked = menu.exec(event.globalPosition().toPoint())
            if picked == assign_action:
                self.app.assign(self.index)
            elif picked == settings_action:
                self.app.edit(self.index)
            elif picked == move_action:
                self.app.move_circle(self.index)
            elif picked == remove_action:
                self.app.remove(self.index)
        elif event.button() == Qt.LeftButton:
            self.app.assign(self.index)


class Main(QMainWindow):
    def __init__(self, dev_mode=False, developer_dialog_class=None):
        super().__init__()
        self.dev_mode = bool(dev_mode)
        self.developer_dialog_class = developer_dialog_class
        window_title = "Souls Clicker Shenanigans" + (" — DEV" if self.dev_mode else "")
        self.setWindowTitle(window_title)
        self.resize(960 if self.dev_mode else 760, 560)
        self.data = {"defaults": load_preferences(), "circles": []}
        self.circles = {}
        self.held_keys = set()
        self.toggle_events = {}
        self.listener = None
        self.place_listener = None
        self.placing = False
        self.placement_target = None
        self.pending_activation = ACTIVATION_TOGGLE
        self.hidden = False
        self.bus = Bus()
        self.bus.insert.connect(self.toggle)
        self.bus.place.connect(self.finish_placement)
        self.bus.cancel_place.connect(self.cancel_placement)
        self.bus.click.connect(self.perform_click)
        self.bus.click_error.connect(self.show_click_error)
        self.capturing_key = False

        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        title = QLabel("SOULS CLICKER SHENANIGANS" + ("  •  DEV" if self.dev_mode else ""))
        title.setStyleSheet("font-size:26px;font-weight:800;color:#dfc5ff")
        root.addWidget(title)
        root.addWidget(QLabel(f"v{APP_VERSION} • Screen-position hotkeys • global keyboard control"))

        toolbar = QHBoxLayout()
        for label, callback in [
            ("+ Add click position", self.add),
            ("Import .dot", self.import_layout),
            ("Default settings", self.edit_defaults),
            ("Hide / show (Insert)", self.toggle),
        ]:
            button = QPushButton(label)
            button.clicked.connect(callback)
            toolbar.addWidget(button)
        if self.dev_mode and self.developer_dialog_class is not None:
            self.dev_tools_button = QPushButton("Publish Release")
            self.dev_tools_button.clicked.connect(self.open_developer_tools)
            toolbar.addWidget(self.dev_tools_button)
        root.addLayout(toolbar)

        group = QGroupBox("Current session positions")
        group_layout = QVBoxLayout(group)
        self.list = QListWidget()
        self.list.itemDoubleClicked.connect(lambda item: self.edit(item.data(Qt.UserRole)))
        group_layout.addWidget(self.list)
        group_layout.addWidget(QLabel(
            "Circles are temporary until exported. Left-click a circle to assign a key; right-click for options."
        ))
        root.addWidget(group, 1)

        footer = QHBoxLayout()
        self.status = QLabel("Starting global hotkeys…")
        # Connect only after the QLabel exists; otherwise startup raises
        # AttributeError before the main window has finished initializing.
        self.bus.status.connect(self.status.setText)
        footer.addWidget(self.status, 1)
        self.start = QPushButton("Enable")
        self.start.clicked.connect(self.start_hooks)
        footer.addWidget(self.start)
        self.stop = QPushButton("Disable")
        self.stop.clicked.connect(self.stop_hooks)
        footer.addWidget(self.stop)
        root.addLayout(footer)

        self.setStyleSheet("""
            QWidget { background:#17121f; color:#f3ebff; font-family:'Segoe UI'; }
            QGroupBox { border:1px solid #49365f; border-radius:9px; margin-top:10px; padding:10px; }
            QGroupBox::title { color:#dfc5ff; subcontrol-origin:margin; left:12px; padding:0 5px; }
            QPushButton { background:#342343; border:1px solid #684b88; border-radius:7px; padding:9px; }
            QPushButton:hover { background:#4b3263; }
            QListWidget { background:#211a2b; border:1px solid #49365f; border-radius:7px; padding:5px; }
            QRadioButton { spacing:8px; padding:5px; }
        """)
        self.rebuild()
        self.start_hooks()

    def open_developer_tools(self):
        if not self.dev_mode or self.developer_dialog_class is None:
            return
        dialog = self.developer_dialog_class(self)
        dialog.exec()

    def add(self):
        choice = ActivationDialog(self)
        if choice.exec() != QDialog.Accepted:
            return
        self.pending_activation = choice.activation()
        self.begin_placement(target_index=None)

    def move_circle(self, index):
        if index < 0 or index >= len(self.data["circles"]):
            return
        self.stop_toggle(index)
        self.begin_placement(target_index=index)

    def begin_placement(self, target_index=None):
        if self.place_listener and self.place_listener.is_alive():
            self.place_listener.stop()
        self.placement_target = target_index
        self.placing = True
        if target_index is None:
            message = "PLACEMENT: move the mouse freely and left-click a new position • Esc cancels"
        else:
            message = f"MOVE CIRCLE {target_index + 1}: move freely and left-click its new position • Esc cancels"
        self.status.setText(message)
        self.showMinimized()
        # Do not suppress mouse events: the pointer remains movable and the placement
        # click passes through to the app underneath.
        self.place_listener = mouse.Listener(on_click=self.capture_placement_click, suppress=False)
        self.place_listener.start()

    def capture_placement_click(self, x, y, button, pressed):
        if pressed and button == mouse.Button.left and self.placing:
            self.placing = False
            self.bus.place.emit(int(x), int(y))
            return False

    def finish_placement(self, x, y):
        target_index = self.placement_target
        self.placement_target = None
        self.placing = False
        self.place_listener = None
        self.showNormal()
        self.raise_()
        self.activateWindow()
        if target_index is None:
            self.create(x, y, self.pending_activation)
        elif 0 <= target_index < len(self.data["circles"]):
            self.data["circles"][target_index]["x"] = int(x)
            self.data["circles"][target_index]["y"] = int(y)
            self.rebuild()
            self.status.setText(f"Moved circle {target_index + 1}")

    def cancel_placement(self):
        self.placing = False
        self.placement_target = None
        if self.place_listener:
            self.place_listener.stop()
            self.place_listener = None
        self.showNormal()
        self.raise_()
        self.activateWindow()
        self.status.setText("Placement cancelled")

    def create(self, x, y, activation):
        circle = self.data["defaults"].copy()
        circle.update({"x": int(x), "y": int(y), "key": "", "activation": activation})
        self.data["circles"].append(circle)
        self.rebuild()
        self.assign(len(self.data["circles"]) - 1)

    def rebuild(self):
        self.stop_all_toggles()
        for circle in self.circles.values():
            circle.close()
        self.circles = {}
        for index, data in enumerate(self.data["circles"]):
            circle = Circle(self, index, data)
            self.circles[index] = circle
            if self.hidden:
                circle.hide()
        self.refresh()

    def refresh(self):
        self.list.clear()
        for index, data in enumerate(self.data["circles"]):
            activation = data.get("activation", ACTIVATION_TOGGLE)
            detail = f'{data.get("cps", 10)} clicks/sec' if activation == ACTIVATION_TOGGLE else "1 click per press"
            delivery = "no cursor" if data.get("delivery", CLICK_DELIVERY_NO_CURSOR) == CLICK_DELIVERY_NO_CURSOR else "cursor compatibility"
            item = QListWidgetItem(
                f'Circle {index + 1}  |  {data.get("key") or "Unassigned"}  |  '
                f'{activation}  |  {detail}  |  {data.get("button", "left")} click  |  {delivery}'
            )
            item.setData(Qt.UserRole, index)
            self.list.addItem(item)
        for circle in self.circles.values():
            circle.update()

    def assign(self, index):
        if index < 0 or index >= len(self.data["circles"]):
            return
        self.stop_toggle(index)
        dialog = Capture(self)
        self.capturing_key = True
        try:
            accepted = dialog.exec() == QDialog.Accepted
        finally:
            self.capturing_key = False
        if accepted and dialog.key:
            if dialog.key == "INSERT":
                QMessageBox.information(
                    self, "Insert is reserved", "Insert is reserved for hiding and showing circles. Choose another key."
                )
                return
            self.data["circles"][index]["key"] = dialog.key
            self.refresh()

    def edit(self, index):
        if index < 0 or index >= len(self.data["circles"]):
            return
        self.stop_toggle(index)
        dialog = Settings(self.data["circles"][index], parent=self)
        if dialog.exec() == QDialog.Accepted:
            self.data["circles"][index].update(dialog.values())
            self.data["circles"][index] = sanitize_circle(
                self.data["circles"][index], self.data["defaults"]
            )
            self.refresh()

    def edit_defaults(self):
        dialog = Settings(self.data["defaults"], "Default click settings", self, is_default=True)
        if dialog.exec() == QDialog.Accepted:
            self.data["defaults"] = sanitize_defaults(dialog.values())
            save_preferences(self.data["defaults"])

    def remove(self, index):
        if 0 <= index < len(self.data["circles"]):
            self.stop_all_toggles()
            del self.data["circles"][index]
            self.rebuild()

    def toggle(self):
        self.hidden = not self.hidden
        for circle in self.circles.values():
            circle.setVisible(not self.hidden)
        self.status.setText("Circles hidden • hotkeys still active" if self.hidden else "Circles visible • hotkeys active")

    def import_layout(self):
        file_path, _ = QFileDialog.getOpenFileName(
            self, "Import Souls Clicker Shenanigans layout", "", "Souls Clicker Shenanigans layout (*.dot);;All files (*.*)"
        )
        if not file_path:
            return
        try:
            payload = json.loads(Path(file_path).read_text(encoding="utf-8"))
            if not isinstance(payload, dict) or payload.get("format") != LAYOUT_FORMAT:
                raise ValueError("This file is not a supported Souls Clicker Shenanigans .dot layout.")
            version = payload.get("version")
            if version not in (1, LAYOUT_VERSION):
                raise ValueError(f"Layout version {version} is not supported by this app version.")
            incoming_defaults = sanitize_defaults(payload.get("defaults", defaults()))
            raw_circles = payload.get("circles", [])
            if not isinstance(raw_circles, list):
                raise ValueError("The layout's circles section is invalid.")
            incoming_circles = [
                sanitize_circle(item, incoming_defaults, version) for item in raw_circles
            ]
        except Exception as exc:
            log_error(f"Layout import failed: {exc}\n{traceback.format_exc()}")
            QMessageBox.critical(self, "Import failed", f"Could not import this .dot file:\n\n{exc}")
            return

        if self.data["circles"]:
            answer = QMessageBox.question(
                self, "Replace current circles?",
                "Importing this layout will replace the circles in your current session. Continue?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
            )
            if answer != QMessageBox.Yes:
                return

        self.data["defaults"] = incoming_defaults
        self.data["circles"] = incoming_circles
        save_preferences(self.data["defaults"])
        self.rebuild()
        self.status.setText(f"Imported {len(incoming_circles)} circle(s) from {Path(file_path).name}")

    def export_layout(self):
        file_path, _ = QFileDialog.getSaveFileName(
            self, "Save Souls Clicker Shenanigans layout", "Souls-Clicker-Shenanigans.dot", "Souls Clicker Shenanigans layout (*.dot)"
        )
        if not file_path:
            return False
        destination = Path(file_path)
        if destination.suffix.lower() != ".dot":
            destination = destination.with_suffix(".dot")
        payload = {
            "format": LAYOUT_FORMAT,
            "version": LAYOUT_VERSION,
            "defaults": self.data["defaults"],
            "circles": self.data["circles"],
        }
        try:
            destination.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            return True
        except Exception as exc:
            log_error(f"Layout export failed: {exc}\n{traceback.format_exc()}")
            QMessageBox.critical(self, "Save failed", f"Could not save the .dot layout:\n\n{exc}")
            return False

    def press(self, key):
        name = key_name(key)
        if self.capturing_key:
            return
        if self.placing:
            if name in ("ESC", "ESCAPE"):
                self.bus.cancel_place.emit()
            return
        if name == "INSERT":
            self.bus.insert.emit()
            return
        if name in self.held_keys:
            return
        self.held_keys.add(name)

        for index, data in enumerate(self.data["circles"]):
            if data.get("key", "").upper() != name:
                continue
            snapshot = data.copy()
            if snapshot.get("activation", ACTIVATION_TOGGLE) == ACTIVATION_TOGGLE:
                if index in self.toggle_events:
                    self.stop_toggle(index)
                    self.bus.status.emit(f"Toggle Clicker stopped: circle {index + 1} ({name})")
                else:
                    stop_event = threading.Event()
                    self.toggle_events[index] = stop_event
                    thread = threading.Thread(
                        target=self.repeat_clicks, args=(snapshot, stop_event), daemon=True
                    )
                    thread.start()
                    self.bus.status.emit(f"Toggle Clicker started: circle {index + 1} ({name}) at {snapshot.get('cps', 10)} CPS")
            else:
                self.bus.click.emit(
                    int(snapshot["x"]), int(snapshot["y"]), snapshot.get("button", "left"),
                    snapshot.get("delivery", CLICK_DELIVERY_NO_CURSOR),
                )
                self.bus.status.emit(f"Single Press triggered: circle {index + 1} ({name})")

    def release(self, key):
        self.held_keys.discard(key_name(key))

    def repeat_clicks(self, data, stop_event):
        delay = 1.0 / max(1, min(100, int(data.get("cps", 10))))
        while not stop_event.is_set():
            self.bus.click.emit(
                int(data["x"]), int(data["y"]), data.get("button", "left"),
                data.get("delivery", CLICK_DELIVERY_NO_CURSOR),
            )
            stop_event.wait(delay)

    def stop_toggle(self, index):
        event = self.toggle_events.pop(index, None)
        if event:
            event.set()

    def stop_all_toggles(self):
        for event in self.toggle_events.values():
            event.set()
        self.toggle_events.clear()

    def perform_click(self, x, y, button, delivery=CLICK_DELIVERY_NO_CURSOR):
        """Send a click to the chosen position without moving the pointer by default."""
        visible_circles = [circle for circle in self.circles.values() if circle.isVisible()]
        try:
            # The markers are topmost windows. Hide them so hit-testing resolves
            # the actual target window underneath the saved screen coordinates.
            for circle in visible_circles:
                circle.hide()
            QApplication.processEvents()

            if delivery == CLICK_DELIVERY_NO_CURSOR:
                click_without_moving_pointer(int(x), int(y), button)
            elif delivery == CLICK_DELIVERY_MOVE_CURSOR:
                # Explicit fallback for apps/games that ignore window messages.
                pyautogui.click(x=int(x), y=int(y), button=button)
            else:
                raise ValueError(f"Unknown click delivery method: {delivery}")
        except Exception as exc:
            if delivery == CLICK_DELIVERY_NO_CURSOR:
                tip = (
                    " The target may not accept window messages; try 'Move cursor (compatibility)' "
                    "in that circle's Click settings."
                )
            else:
                tip = ""
            details = f"Click failed at ({x}, {y}) using {button}: {exc}.{tip}"
            log_error(details + "\n" + traceback.format_exc())
            self.bus.click_error.emit(details)
        finally:
            if not self.hidden:
                for circle in visible_circles:
                    circle.show()

    def show_click_error(self, message):
        self.status.setText(message)

    def start_hooks(self):
        if self.listener and self.listener.is_alive():
            return
        self.listener = keyboard.Listener(on_press=self.press, on_release=self.release)
        self.listener.start()
        self.status.setText("Global hotkeys enabled")
        self.start.setEnabled(False)
        self.stop.setEnabled(True)

    def stop_hooks(self):
        if self.listener:
            self.listener.stop()
            self.listener = None
        self.held_keys.clear()
        self.stop_all_toggles()
        self.status.setText("Global hotkeys disabled")
        self.start.setEnabled(True)
        self.stop.setEnabled(False)

    def closeEvent(self, event):
        if self.placing:
            self.cancel_placement()

        if self.data["circles"]:
            prompt = QMessageBox(self)
            prompt.setWindowTitle("Save your circles?")
            prompt.setText("Would you like to save the current circles as a .dot layout?")
            prompt.setInformativeText(
                "Save .dot exports a file you can import later. Discard closes without saving circles."
            )
            save_button = prompt.addButton("Save .dot", QMessageBox.AcceptRole)
            prompt.addButton("Discard", QMessageBox.DestructiveRole)
            cancel_button = prompt.addButton("Cancel", QMessageBox.RejectRole)
            prompt.setDefaultButton(save_button)
            prompt.exec()
            clicked = prompt.clickedButton()
            if clicked == cancel_button:
                event.ignore()
                return
            if clicked == save_button and not self.export_layout():
                event.ignore()
                return

        try:
            save_preferences(self.data["defaults"])
        except Exception as exc:
            log_error(f"Could not save defaults on exit: {exc}\n{traceback.format_exc()}")
        if self.place_listener:
            self.place_listener.stop()
            self.place_listener = None
        self.stop_hooks()
        for circle in self.circles.values():
            circle.close()
        event.accept()


def main(dev_mode=False, developer_dialog_class=None):
    app = QApplication(sys.argv)
    app.setApplicationName("Souls Clicker Shenanigans" + (" DEV" if dev_mode else ""))
    try:
        window = Main(dev_mode=dev_mode, developer_dialog_class=developer_dialog_class)
    except Exception as exc:
        details = f"Application startup failed: {exc}\n{traceback.format_exc()}"
        log_error(details)
        QMessageBox.critical(None, "Souls Clicker Shenanigans - Startup failed", details)
        raise
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
