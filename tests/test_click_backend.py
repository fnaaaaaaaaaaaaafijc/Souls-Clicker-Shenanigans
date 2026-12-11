import ctypes
from ctypes import wintypes

import pytest
import inspect

from click_backend import (
    BUTTON_MESSAGES,
    MK_LBUTTON,
    MK_MBUTTON,
    MK_RBUTTON,
    WM_LBUTTONDOWN,
    WM_LBUTTONUP,
    WM_MBUTTONDOWN,
    WM_MBUTTONUP,
    WM_MOUSEMOVE,
    WM_RBUTTONDOWN,
    WM_RBUTTONUP,
    build_mouse_message_sequence,
    click_without_moving_pointer,
    pack_client_coordinates,
)


class FakeUser32:
    """Small user32 stand-in that records window-message delivery."""
    def __init__(self, client_offset=(100, 50), reject_message=None, missing_window=False):
        self.client_offset = client_offset
        self.reject_message = reject_message
        self.missing_window = missing_window
        self.messages = []
        self.window_point = None

    def WindowFromPoint(self, point):
        self.window_point = (point.x, point.y)
        return None if self.missing_window else 0x1234

    def ScreenToClient(self, hwnd, point_pointer):
        point = ctypes.cast(point_pointer, ctypes.POINTER(wintypes.POINT)).contents
        point.x -= self.client_offset[0]
        point.y -= self.client_offset[1]
        return 1

    def SendMessageTimeoutW(self, hwnd, message, wparam, lparam, flags, timeout, result_pointer):
        self.messages.append((hwnd, message, wparam, lparam, flags, timeout))
        ctypes.cast(result_pointer, ctypes.POINTER(ctypes.c_size_t)).contents.value = 1
        return 0 if message == self.reject_message else 1


def test_pack_client_coordinates_preserves_negative_values():
    assert pack_client_coordinates(-2, 5) == (5 << 16) | 0xFFFE


@pytest.mark.parametrize(
    "button,expected",
    [
        ("left", ((WM_MOUSEMOVE, 0), (WM_LBUTTONDOWN, MK_LBUTTON), (WM_LBUTTONUP, 0))),
        ("right", ((WM_MOUSEMOVE, 0), (WM_RBUTTONDOWN, MK_RBUTTON), (WM_RBUTTONUP, 0))),
        ("middle", ((WM_MOUSEMOVE, 0), (WM_MBUTTONDOWN, MK_MBUTTON), (WM_MBUTTONUP, 0))),
    ],
)
def test_message_sequence_for_each_mouse_button(button, expected):
    sequence = build_mouse_message_sequence(12, 34, button)
    assert tuple((message, state) for message, state, _ in sequence) == expected
    assert all(position == pack_client_coordinates(12, 34) for _, _, position in sequence)


def test_click_targets_window_client_coordinates_without_cursor_api():
    fake = FakeUser32(client_offset=(300, 200))
    click_without_moving_pointer(420, 315, "left", user32=fake)

    assert fake.window_point == (420, 315)
    assert [call[1] for call in fake.messages] == [WM_MOUSEMOVE, WM_LBUTTONDOWN, WM_LBUTTONUP]
    assert [call[3] for call in fake.messages] == [
        pack_client_coordinates(120, 115),
        pack_client_coordinates(120, 115),
        pack_client_coordinates(120, 115),
    ]
    # The backend never calls SetCursorPos, SendInput, or any cursor movement API.


def test_no_target_window_is_reported():
    with pytest.raises(RuntimeError, match="No target window"):
        click_without_moving_pointer(1, 2, "left", user32=FakeUser32(missing_window=True))


def test_timeout_from_target_window_is_reported():
    fake = FakeUser32(reject_message=WM_LBUTTONDOWN)
    with pytest.raises(RuntimeError, match="did not accept mouse message"):
        click_without_moving_pointer(50, 75, "left", user32=fake)


def test_unknown_button_is_rejected_before_delivery():
    with pytest.raises(ValueError, match="Unsupported mouse button"):
        build_mouse_message_sequence(1, 2, "xbutton")


def test_button_message_constants_match_supported_buttons():
    assert set(BUTTON_MESSAGES) == {"left", "right", "middle"}


def test_no_cursor_function_uses_window_messages_not_pointer_motion():
    source = inspect.getsource(click_without_moving_pointer)
    assert "WindowFromPoint" in source
    assert "ScreenToClient" in source
    assert "SendMessageTimeoutW" in source
    assert "SetCursorPos" not in source
    assert "SendInput" not in source
