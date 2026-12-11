import ast
from pathlib import Path

import core

PROJECT_DIR = Path(__file__).resolve().parents[1]
MAIN_SOURCE = PROJECT_DIR / "main.py"


def test_defaults_are_valid():
    assert core.sanitize_defaults({}) == {
        "cps": 10, "button": "left", "delivery": core.CLICK_DELIVERY_NO_CURSOR
    }


def test_click_rate_and_button_are_sanitized():
    assert core.sanitize_defaults({"cps": 0, "button": "invalid"}) == {
        "cps": 1, "button": "left", "delivery": core.CLICK_DELIVERY_NO_CURSOR
    }
    assert core.sanitize_defaults({"cps": 500, "button": "right"}) == {
        "cps": 100, "button": "right", "delivery": core.CLICK_DELIVERY_NO_CURSOR
    }


def test_legacy_rate_and_burst_layouts_migrate():
    base = {"x": 125, "y": 240, "key": "Q", "cps": 12, "button": "middle"}
    repeating = core.sanitize_circle({**base, "mode": "Rate"}, core.defaults(), 1)
    one_shot = core.sanitize_circle({**base, "mode": "Burst"}, core.defaults(), 1)
    assert repeating["activation"] == core.ACTIVATION_TOGGLE
    assert one_shot["activation"] == core.ACTIVATION_SINGLE
    assert (repeating["x"], repeating["y"]) == (125, 240)
    assert repeating["button"] == "middle"
    assert repeating["delivery"] == core.CLICK_DELIVERY_NO_CURSOR


def test_invalid_circle_coordinates_are_rejected():
    try:
        core.sanitize_circle({"x": 10}, core.defaults())
    except ValueError as exc:
        assert "coordinates" in str(exc)
    else:
        raise AssertionError("Expected invalid circle coordinates to be rejected")


def test_status_signal_connection_occurs_after_status_label_creation():
    tree = ast.parse(MAIN_SOURCE.read_text(encoding="utf-8"))
    main_class = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "Main")
    init = next(node for node in main_class.body if isinstance(node, ast.FunctionDef) and node.name == "__init__")
    status_assignment_line = None
    status_connection_line = None
    for node in ast.walk(init):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if (isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name)
                        and target.value.id == "self" and target.attr == "status"):
                    status_assignment_line = node.lineno
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
            call = node.value
            if (isinstance(call.func, ast.Attribute) and call.func.attr == "connect"
                    and isinstance(call.func.value, ast.Attribute)
                    and call.func.value.attr == "status"):
                status_connection_line = node.lineno
    assert status_assignment_line is not None
    assert status_connection_line is not None
    assert status_assignment_line < status_connection_line


def test_product_name_is_used_for_application_branding():
    source = MAIN_SOURCE.read_text(encoding="utf-8")
    assert 'window_title = "Souls Clicker Shenanigans"' in source
    assert 'app.setApplicationName("Souls Clicker Shenanigans"' in source
    assert 'title = QLabel("SOULS CLICKER SHENANIGANS"' in source
    assert "APP_VERSION" in source


def test_developer_tools_are_only_exposed_in_dev_mode():
    source = MAIN_SOURCE.read_text(encoding="utf-8")
    assert 'if self.dev_mode and self.developer_dialog_class is not None:' in source
    assert 'def open_developer_tools(self):' in source


def test_existing_dot_layout_identifier_is_preserved():
    source = MAIN_SOURCE.read_text(encoding="utf-8")
    assert 'LAYOUT_FORMAT = "KeyCircleClickerLayout"' in source
    assert "LEGACY_APP_DIR" in source


def test_delivery_setting_is_sanitized_and_saved_per_circle():
    cursor_mode = core.sanitize_defaults({"delivery": core.CLICK_DELIVERY_MOVE_CURSOR})
    assert cursor_mode["delivery"] == core.CLICK_DELIVERY_MOVE_CURSOR
    invalid_mode = core.sanitize_defaults({"delivery": "unknown"})
    assert invalid_mode["delivery"] == core.CLICK_DELIVERY_NO_CURSOR
    circle = core.sanitize_circle(
        {"x": 20, "y": 30, "key": "Q", "delivery": core.CLICK_DELIVERY_MOVE_CURSOR},
        core.defaults(),
    )
    assert circle["delivery"] == core.CLICK_DELIVERY_MOVE_CURSOR


def test_no_cursor_click_backend_is_the_default_app_path():
    source = MAIN_SOURCE.read_text(encoding="utf-8")
    assert "click_without_moving_pointer(int(x), int(y), button)" in source
    assert 'pyautogui.click(x=int(x), y=int(y), button=button)' in source
    assert "CLICK_DELIVERY_NO_CURSOR" in source
    assert "CLICK_DELIVERY_MOVE_CURSOR" in source
