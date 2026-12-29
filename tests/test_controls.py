import asyncio
import io
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

from PIL import Image

# Hardware behavior is tested through a fake HID device; no native library is needed.
with patch.dict(sys.modules, {"hid": SimpleNamespace(HIDException=OSError, Device=object)}):
    from sd_controls import sdsystem
    from sd_controls.sdsystem import Orientation, SDSystem, _SDApp
    from sd_controls.streamdeck import StreamDeck, StreamDeckMini, StreamDeckMk2, StreamDeckOriginalV2, StreamDeckXL


class FakeDeck(StreamDeck):
    _KEY_COUNT = 15

    def set_key_image(self, key, image):
        return True

    def _get_data(self):
        self.stop()
        return None


class SystemTests(unittest.TestCase):
    def setUp(self):
        self.deck = FakeDeck()
        self.system = SDSystem(deck=self.deck)
        self.addCleanup(self.system.close)

    def test_brightness_returned(self):
        self.system.set_brightness(42)
        self.assertEqual(self.system.get_brightness(), 42)

    def test_lock_released_after_image_error(self):
        with patch.object(self.deck, "set_key_image", side_effect=ValueError):
            with self.assertRaises(ValueError):
                self.system.set_key(1, Image.new("RGB", (70, 70)))
        self.assertTrue(self.system._key_lock.acquire(blocking=False))
        self.system._key_lock.release()

    def test_invalid_keys_rejected(self):
        for key in (-1, 15):
            self.assertFalse(self.system.set_key(key, Image.new("RGB", (70, 70))))

    def test_flipped_events_match_logical_keys(self):
        self.system._orientation = Orientation.FLIPPED_180
        self.system._create_key_map()
        app = Mock(spec=_SDApp)
        self.system._running_app = app
        before, after = [False] * 15, [False] * 15
        after[13] = True
        self.system._system_key_listener(self.deck, before, after)
        expected = [False] * 15
        expected[1] = True
        app.key_event.assert_called_once_with(before, expected)

    def test_close_is_idempotent(self):
        with patch.object(self.deck, "stop") as stop:
            self.system.close()
            self.system.close()
            stop.assert_called_once()

    def test_start_closes_on_read_failure(self):
        with patch.object(self.deck, "_get_data", side_effect=OSError("disconnected")):
            with self.assertRaises(OSError):
                self.system.start()
        self.assertTrue(self.system._closed)
        self.assertFalse(self.deck._running)

    def test_shutdown_stops_deck_after_disconnect(self):
        with patch.object(self.deck, "set_standby_timeout", side_effect=OSError("disconnected")):
            with self.assertLogs(level="ERROR"):
                self.system.close()
        self.assertTrue(self.system._closed)
        self.assertFalse(self.deck._running)

    def test_sync_callback_without_event_loop(self):
        app = _SDApp()
        callback = Mock()
        app._key_down_callbacks[1].append(callback)
        app.key_event([False, False], [False, True])
        callback.assert_called_once()


class DeckTests(unittest.TestCase):
    @patch.object(sdsystem, "hid")
    def test_discovery_selects_only_supported_elgato_devices(self, hid):
        models = {
            0x0080: StreamDeckMk2,
            0x00A5: StreamDeckMk2,
            0x006D: StreamDeckOriginalV2,
            0x006C: StreamDeckXL,
            0x008F: StreamDeckXL,
            0x0063: StreamDeckMini,
            0x0090: StreamDeckMini,
            0x00B3: StreamDeckMini,
        }
        hid.enumerate.return_value = [
            {"vendor_id": 0x0FD9, "product_id": pid, "path": bytes([pid])} for pid in models
        ] + [
            {"vendor_id": 0x1234, "product_id": 0x0063, "path": b"other"},
            {"vendor_id": 0x0FD9, "product_id": 0x0060, "path": b"unsupported"},
        ]
        decks = SDSystem.find_streamdecks()
        self.assertEqual([type(deck) for deck in decks], list(models.values()))
        self.assertEqual(hid.Device.call_args_list, [call(path=bytes([pid])) for pid in models])

    def test_model_key_reports_and_last_key(self):
        for model, count, offset in (
            (StreamDeckMini, 6, 1),
            (StreamDeckOriginalV2, 15, 4),
            (StreamDeckMk2, 15, 4),
            (StreamDeckXL, 32, 4),
        ):
            with self.subTest(model=model):
                device = Mock()
                deck = model(device)
                self.assertEqual(deck.get_key_count(), count)
                report = b"\x01" * offset + bytes(count - 1) + b"\x01"
                device.read.side_effect = [report[:-1], report + b"\x01"]
                self.assertIsNone(deck._get_data())
                self.assertEqual(deck._get_data(), [False] * (count - 1) + [True])
                self.assertFalse(deck.set_key_image(count, Image.new("RGB", (72, 72))))
                device.write.assert_not_called()

    def test_mini_bitmap_packets_and_orientation(self):
        image = Image.new("RGBA", (80, 80))
        image.putpixel((10, 20), (255, 0, 0, 255))
        for orientation, key_id, pixel in (
            (Orientation.DEFAULT, 6, (20, 10)),
            (Orientation.FLIPPED_180, 1, (59, 69)),
        ):
            with self.subTest(orientation=orientation):
                device = Mock()
                system = SDSystem(orientation, deck=StreamDeckMini(device))
                self.addCleanup(system.close)
                self.assertTrue(system.set_key(5, image))
                packets = [c.args[0] for c in device.write.call_args_list]
                self.assertEqual(len(packets), 20)
                for page, packet in enumerate(packets):
                    self.assertEqual(len(packet), 1024)
                    self.assertEqual(packet[:16], bytes([2, 1, page, 0, page == 19, key_id]) + bytes(10))
                payload = b"".join(packet[16:] for packet in packets)
                bitmap_length = 54 + 80 * 80 * 3
                self.assertEqual(int.from_bytes(payload[2:6], "little"), bitmap_length)
                self.assertEqual(payload[bitmap_length:], bytes(len(payload) - bitmap_length))
                with Image.open(io.BytesIO(payload)) as bitmap:
                    self.assertEqual(bitmap.format, "BMP")
                    self.assertEqual(bitmap.size, (80, 80))
                    self.assertEqual(bitmap.getpixel(pixel), (255, 0, 0))

    def test_mini_brightness_and_timeout(self):
        device = Mock()
        deck = StreamDeckMini(device)
        deck.set_brightness(50)
        deck.set_standby_timeout(30)
        self.assertEqual(deck.get_brightness(), 50)
        self.assertEqual(deck.get_standby_timeout(), 30)
        device.send_feature_report.assert_called_once_with(b"\x05\x55\xaa\xd1\x01\x32" + bytes(11))

    def test_jpeg_deck_feature_reports(self):
        for model in (StreamDeckMk2, StreamDeckOriginalV2, StreamDeckXL):
            with self.subTest(model=model):
                device = Mock()
                deck = model(device)
                deck.set_brightness(50)
                deck.set_standby_timeout(300)
                self.assertEqual(
                    device.send_feature_report.call_args_list,
                    [call(b"\x03\x08\x32" + bytes(29)), call(b"\x03\x0d\x2c\x01")],
                )

    def test_initial_timeout(self):
        self.assertEqual(FakeDeck().get_standby_timeout(), 0)

    def test_run_resets_running_after_error(self):
        deck = FakeDeck()
        with patch.object(deck, "_get_data", side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                asyncio.run(deck.run())
        self.assertFalse(deck._running)

    def test_short_hid_report_ignored(self):
        device = Mock()
        device.read.return_value = b"\x00" * 5
        self.assertIsNone(StreamDeckMk2(device)._get_data())

    def test_rgba_image_encoded_and_packet_padded(self):
        for model, key, size in ((StreamDeckMk2, 14, 72), (StreamDeckOriginalV2, 14, 72), (StreamDeckXL, 31, 96)):
            with self.subTest(model=model):
                device = Mock()
                deck = model(device)
                self.assertTrue(deck.set_key_image(key, Image.new("RGBA", (70, 70))))
                packets = [c.args[0] for c in device.write.call_args_list]
                self.assertTrue(all(len(packet) == 1024 for packet in packets))
                self.assertEqual(packets[-1][:4], bytes([2, 7, key, 1]))
                payload = b"".join(packet[8 : 8 + int.from_bytes(packet[4:6], "little")] for packet in packets)
                with Image.open(io.BytesIO(payload)) as image:
                    self.assertEqual(image.format, "JPEG")
                    self.assertEqual(image.mode, "RGB")
                    self.assertEqual(image.size, (size, size))

    def test_invalid_hardware_key_does_not_write(self):
        device = Mock()
        deck = StreamDeckMk2(device)
        for key in (-1, 15):
            self.assertFalse(deck.set_key_image(key, Image.new("RGB", (70, 70))))
        device.write.assert_not_called()
