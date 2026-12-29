import asyncio
import io
from abc import ABC, abstractmethod
from typing import Callable

import hid
from PIL import Image


class StreamDeck(ABC):
    _ICON_SIZE: int = 0
    _KEY_COUNT: int = 0

    def __init__(self) -> None:
        self._event_listeners: list[Callable[["StreamDeck", list[bool], list[bool]], None]] = []
        self._keys: list[bool] = [False] * self._KEY_COUNT
        self._running = False
        self._brightness = 100
        self._timeout = 0

    def set_brightness(self, percentage: int) -> None:
        self._brightness = percentage

    def get_brightness(self) -> int:
        return self._brightness

    def set_standby_timeout(self, timeout_secs: int) -> None:
        self._timeout = timeout_secs

    def get_standby_timeout(self) -> int:
        return self._timeout

    def get_key_count(self) -> int:
        return self._KEY_COUNT

    def get_keys(self) -> list[bool]:
        return self._keys

    async def run(self) -> None:
        self._running = True
        try:
            while self._running:
                data = self._get_data()
                if data is None:
                    await asyncio.sleep(0)
                    continue

                keys_before = self._keys.copy()
                self._keys = data
                for listener in self._event_listeners:
                    listener(self, keys_before, self._keys.copy())
                await asyncio.sleep(0)
        finally:
            self._running = False

    def stop(self) -> None:
        self._running = False

    def add_event_listener(self, callback: Callable[["StreamDeck", list[bool], list[bool]], None]) -> None:
        self._event_listeners.append(callback)

    def clear_event_listeners(self) -> None:
        self._event_listeners.clear()

    @abstractmethod
    def set_key_image(self, key: int, image: Image.Image) -> bool: ...

    @abstractmethod
    def _get_data(self) -> list[bool] | None: ...


class HardwareStreamDeck(StreamDeck):
    _PID: int = 0
    _ICON_SIZE: int = 0
    _KEY_DATA_OFFSET: int = 0
    _IMAGE_CMD_HEADER_LENGTH: int = 0
    _IMAGE_CMD_MAX_PAYLOAD_LENGTH: int = 0
    _IMAGE_FORMAT: str = "JPEG"
    _IMAGE_TRANSFORM: Image.Transpose | None = None

    def __init__(self, device: hid.Device, read_interval: int = 1, buffer_size: int = 1024) -> None:
        super().__init__()
        self._device = device
        self._read_interval = read_interval
        self._buffer_size = buffer_size

    def __str__(self) -> str:
        return f"{self._device.product} ({self._device.manufacturer})"

    @abstractmethod
    def _get_send_image_command_header(
        self, key: int, is_last_package: bool, payload_length: int, package_index: int
    ) -> bytes: ...

    def __del__(self):
        if getattr(self, "_device", None) is not None:
            self._device.close()

    def _get_data(self) -> list[bool] | None:
        data = self._device.read(self._buffer_size, self._read_interval)
        if len(data) >= self._KEY_DATA_OFFSET + self._KEY_COUNT:
            return [bool(k) for k in data[self._KEY_DATA_OFFSET : self._KEY_DATA_OFFSET + self._KEY_COUNT]]
        return None

    def set_key_image(self, key: int, image: Image.Image) -> bool:
        if not 0 <= key < self._KEY_COUNT:
            return False
        max_payload_length = self._IMAGE_CMD_MAX_PAYLOAD_LENGTH

        img_byte_buffer = io.BytesIO()
        if self._ICON_SIZE and image.size != (self._ICON_SIZE, self._ICON_SIZE):
            image = image.resize((self._ICON_SIZE, self._ICON_SIZE), Image.Resampling.LANCZOS)
        if self._IMAGE_TRANSFORM is not None:
            image = image.transpose(self._IMAGE_TRANSFORM)
        image.convert("RGB").save(img_byte_buffer, format=self._IMAGE_FORMAT)
        img_bytes = img_byte_buffer.getvalue()

        package = 0
        offset = 0
        remaining_data = len(img_bytes)
        try:
            while remaining_data > 0:
                payload_length = min(max_payload_length, remaining_data)
                remaining_data -= payload_length

                header = self._get_send_image_command_header(
                    key,
                    remaining_data == 0,
                    payload_length,
                    package,
                )
                data = (
                    header
                    + img_bytes[offset : offset + payload_length]
                    + bytes([0x0] * (max_payload_length - payload_length))
                )

                self._device.write(data)

                offset += payload_length
                package += 1
        except hid.HIDException:
            return False
        return True


class _JPEGStreamDeck(HardwareStreamDeck):
    _KEY_DATA_OFFSET: int = 4
    _IMAGE_CMD_HEADER_LENGTH: int = 8
    _IMAGE_CMD_MAX_PAYLOAD_LENGTH: int = 1024 - _IMAGE_CMD_HEADER_LENGTH

    def __init__(self, device: hid.Device, read_interval: int = 1, buffer_size: int = 512) -> None:
        super().__init__(device, read_interval, buffer_size)

    def set_brightness(self, percentage: int) -> None:
        super().set_brightness(percentage)
        # command 0x03 0x08 (percentage as byte) ...
        command = bytes([0x03, 0x08, percentage] + [0x0] * 29)
        self._device.send_feature_report(command)

    def set_standby_timeout(self, timeout_secs: int) -> None:
        super().set_standby_timeout(timeout_secs)
        command = bytes(
            [
                0x03,
                0x0D,
                timeout_secs & 0xFF,
                timeout_secs >> 8,
            ]
        )
        self._device.send_feature_report(command)

    def _get_send_image_command_header(
        self, key: int, is_last_package: bool, payload_length: int, package_index: int
    ) -> bytes:
        return bytes(
            [
                0x02,
                0x07,
                key,
                is_last_package,
                payload_length & 0xFF,
                payload_length >> 8,
                package_index & 0xFF,
                package_index >> 8,
            ]
        )


class StreamDeckMk2(_JPEGStreamDeck):
    _PID: int = 0x0080
    _ICON_SIZE: int = 72
    _KEY_COUNT: int = 15


class StreamDeckOriginalV2(_JPEGStreamDeck):
    _PID: int = 0x006D
    _ICON_SIZE: int = 72
    _KEY_COUNT: int = 15


class StreamDeckXL(_JPEGStreamDeck):
    _PID: int = 0x006C
    _ICON_SIZE: int = 96
    _KEY_COUNT: int = 32


class StreamDeckMini(HardwareStreamDeck):
    _PID: int = 0x0063
    _ICON_SIZE: int = 80
    _KEY_COUNT: int = 6
    _KEY_DATA_OFFSET: int = 1
    _IMAGE_CMD_HEADER_LENGTH: int = 16
    _IMAGE_CMD_MAX_PAYLOAD_LENGTH: int = 1024 - _IMAGE_CMD_HEADER_LENGTH
    _IMAGE_FORMAT: str = "BMP"
    # SDSystem supplies images rotated 180 degrees by default. The Mini needs
    # a main-diagonal transpose instead, so reflect that input across the other diagonal.
    _IMAGE_TRANSFORM = Image.Transpose.TRANSVERSE

    def set_brightness(self, percentage: int) -> None:
        super().set_brightness(percentage)
        command = bytes([0x05, 0x55, 0xAA, 0xD1, 0x01, percentage]) + bytes(11)
        self._device.send_feature_report(command)

    def _get_send_image_command_header(
        self, key: int, is_last_package: bool, payload_length: int, package_index: int
    ) -> bytes:
        # Mini reports use one-based keys and zero-based pages, with no length field.
        header = bytes([0x02, 0x01, package_index, 0, is_last_package, key + 1])
        return header.ljust(self._IMAGE_CMD_HEADER_LENGTH, b"\0")
