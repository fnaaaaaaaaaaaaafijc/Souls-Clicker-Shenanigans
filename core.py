"""Dependency-free validation helpers shared by the desktop app and tests."""

ACTIVATION_TOGGLE = "Toggle Clicker"
ACTIVATION_SINGLE = "Single Press"
APP_VERSION = "0.1.0"
LAYOUT_VERSION = 2

CLICK_DELIVERY_NO_CURSOR = "No cursor movement"
CLICK_DELIVERY_MOVE_CURSOR = "Move cursor (compatibility)"


def defaults():
    return {"cps": 10, "button": "left", "delivery": CLICK_DELIVERY_NO_CURSOR}


def sanitize_defaults(value):
    result = defaults()
    if isinstance(value, dict):
        result.update({key: value[key] for key in ("cps", "button", "delivery") if key in value})
    if result.get("button") not in ("left", "right", "middle"):
        result["button"] = "left"
    if result.get("delivery") not in (CLICK_DELIVERY_NO_CURSOR, CLICK_DELIVERY_MOVE_CURSOR):
        result["delivery"] = CLICK_DELIVERY_NO_CURSOR
    try:
        result["cps"] = max(1, min(100, int(result.get("cps", 10))))
    except (TypeError, ValueError):
        result["cps"] = 10
    return result


def sanitize_circle(value, inherited_defaults, source_version=LAYOUT_VERSION):
    if not isinstance(value, dict):
        raise ValueError("A circle entry is not a valid object.")
    circle = sanitize_defaults({**inherited_defaults, **value})
    if "x" not in value or "y" not in value:
        raise ValueError("A circle is missing its screen coordinates.")
    circle["x"] = int(value["x"])
    circle["y"] = int(value["y"])
    circle["key"] = str(value.get("key", ""))[:32]

    activation = value.get("activation")
    if activation not in (ACTIVATION_TOGGLE, ACTIVATION_SINGLE):
        # Migrate legacy layouts: old repeating Rate becomes Toggle; Burst becomes Single.
        old_mode = value.get("mode", "Rate")
        activation = ACTIVATION_SINGLE if old_mode == "Burst" else ACTIVATION_TOGGLE
    circle["activation"] = activation
    return circle
