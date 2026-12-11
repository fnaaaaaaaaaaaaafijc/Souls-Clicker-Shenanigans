"""Windows click delivery methods.

The default backend sends mouse messages directly to the window under a screen
coordinate. It does not move the physical mouse cursor. Some applications,
especially games using Raw Input/DirectInput, may ignore synthesized window
messages; the UI offers an explicit cursor-moving compatibility fallback.
"""

import ctypes
import os
from ctypes import wintypes

WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_RBUTTONDOWN = 0x0204
WM_RBUTTONUP = 0x0205
WM_MBUTTONDOWN = 0x0207
WM_MBUTTONUP = 0x0208

MK_LBUTTON = 0x0001
MK_RBUTTON = 0x0002
MK_MBUTTON = 0x0010

SMTO_ABORTIFHUNG = 0x0002
SEND_TIMEOUT_MS = 100

BUTTON_MESSAGES = {
    "left": (MK_LBUTTON, WM_LBUTTONDOWN, WM_LBUTTONUP),
    "right": (MK_RBUTTON, WM_RBUTTONDOWN, WM_RBUTTONUP),
    "middle": (MK_MBUTTON, WM_MBUTTONDOWN, WM_MBUTTONUP),
}


def pack_client_coordinates(x, y):
    """Pack signed client coordinates into the LPARAM format for WM_MOUSE*.

    Windows stores the low 16 bits of x in the low word and y in the high
    word. Masking preserves negative coordinates in two's-complement form.
    """
    return ((int(y) & 0xFFFF) << 16) | (int(x) & 0xFFFF)


def build_mouse_message_sequence(x, y, button):
    """Return WM_MOUSEMOVE, button-down, and button-up messages."""
    if button not in BUTTON_MESSAGES:
        raise ValueError(f"Unsupported mouse button: {button!r}")
    flag, down_message, up_message = BUTTON_MESSAGES[button]
    position = pack_client_coordinates(x, y)
    return (
        (WM_MOUSEMOVE, 0, position),
        (down_message, flag, position),
        (up_message, 0, position),
    )


def _last_error_code():
    """Return the Windows last-error code, or 0 on non-Windows test hosts."""
    getter = getattr(ctypes, "get_last_error", None)
    return int(getter()) if getter is not None else 0


def _load_user32():
    if os.name != "nt":
        raise OSError("No-cursor clicking is only available on Windows.")

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.WindowFromPoint.argtypes = [wintypes.POINT]
    user32.WindowFromPoint.restype = wintypes.HWND
    user32.ScreenToClient.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
    user32.ScreenToClient.restype = wintypes.BOOL
    user32.SendMessageTimeoutW.argtypes = [
        wintypes.HWND,
        wintypes.UINT,
        ctypes.c_size_t,
        ctypes.c_ssize_t,
        wintypes.UINT,
        wintypes.UINT,
        ctypes.POINTER(ctypes.c_size_t),
    ]
    user32.SendMessageTimeoutW.restype = ctypes.c_size_t
    return user32


def click_without_moving_pointer(x, y, button="left", user32=None):
    """Send a mouse click to the HWND under (x, y), without moving the cursor.

    `user32` is injectable for automated tests. Normal application use leaves
    it unset and loads the Windows user32 API.
    """
    if user32 is None:
        user32 = _load_user32()

    screen_point = wintypes.POINT(int(x), int(y))
    hwnd = user32.WindowFromPoint(screen_point)
    if not hwnd:
        raise RuntimeError(f"No target window exists at screen position ({x}, {y}).")

    client_point = wintypes.POINT(int(x), int(y))
    if not user32.ScreenToClient(hwnd, ctypes.byref(client_point)):
        error_code = _last_error_code()
        raise OSError(error_code, f"Could not convert screen coordinates for window at ({x}, {y}).")

    messages = build_mouse_message_sequence(client_point.x, client_point.y, button)
    result = ctypes.c_size_t()
    sent_button_down = False

    try:
        for message, key_state, packed_position in messages:
            lparam = ctypes.c_ssize_t(packed_position).value
            sent = user32.SendMessageTimeoutW(
                hwnd,
                message,
                key_state,
                lparam,
                SMTO_ABORTIFHUNG,
                SEND_TIMEOUT_MS,
                ctypes.byref(result),
            )
            if not sent:
                error_code = _last_error_code()
                raise RuntimeError(
                    f"The target window did not accept mouse message 0x{message:04X} "
                    f"(Windows error {error_code})."
                )
            if message == messages[1][0]:
                sent_button_down = True
            elif message == messages[2][0]:
                sent_button_down = False
    finally:
        # Avoid leaving a pressed state behind if the button-up message itself
        # fails after the button-down message was delivered.
        if sent_button_down:
            up_message = messages[2][0]
            lparam = ctypes.c_ssize_t(messages[2][2]).value
            user32.SendMessageTimeoutW(
                hwnd,
                up_message,
                0,
                lparam,
                SMTO_ABORTIFHUNG,
                SEND_TIMEOUT_MS,
                ctypes.byref(result),
            )

    return True
