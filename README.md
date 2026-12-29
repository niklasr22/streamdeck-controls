# Streamdeck controls

This project is a simple and small framework which simplifies developing and running custom apps for streamdeck devices.
It allows using streamdecks without the official software so you can use it with any major OS.

## Currently supported Streamdecks

| Model | USB product IDs | Keys | Key images |
| --- | --- | --- | --- |
| Stream Deck Mk.2 (including Scissor) | `0080`, `00a5` | 15 | 72 × 72 JPEG |
| Stream Deck Original V2 | `006d` | 15 | 72 × 72 JPEG |
| Stream Deck XL and XL V2 | `006c`, `008f` | 32 | 96 × 96 JPEG |
| Stream Deck Mini, Mini Mk.2 and Discord edition | `0063`, `0090`, `00b3` | 6 | 80 × 80 BMP |

`SDSystem` detects the model and scales icons to fit its keys. Use
`SDUserApp.get_usable_keys()` to adapt an app to the connected deck. Key 0
is reserved for the back button inside an app.

On the Mini, the standby timeout is stored locally only. The new models
have been tested with simulated HID reports. Physical device feedback is welcome.

## Installing

### Prerequisites

- Python 3.12 or newer (development targets Python 3.15)

- [hidapi](https://github.com/libusb/hidapi)

Linux:

```bash
sudo apt install libhidapi-dev
```

macOS:

```bash
brew install hidapi
```

### Installing sd-controls

```bash
pip install sd-controls
```

## Development

```bash
python3.15 -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[dev]"
python -m unittest discover -v
python -m ruff check .
python -m build
```

The virtual deck also requires Tkinter (often a separate OS package).
The test suite uses fake devices and does not require connected hardware.

## Contributing

If you are interested in this project and have a streamdeck, please consider contributing to it.
Adding support for other Streamdecks is greatly appreciated but feel free to propose any other changes too!

## Using this software with Linux (Linux udev rules)

The example below uses the Mk.2 product ID. For other models, replace
`0080` in both rules containing `idProduct` with the product ID from the table above.
Create a `/etc/udev/rules.d/50-elgato.rules` file with the following content:

```rules
SUBSYSTEM=="input", GROUP="input", MODE="0666"
SUBSYSTEM=="usb", ATTRS{idVendor}=="0fd9", ATTRS{idProduct}=="0080", MODE:="666", GROUP="plugdev"
KERNEL=="hidraw*", ATTRS{idVendor}=="0fd9", ATTRS{idProduct}=="0080", MODE:="666", GROUP="plugdev"
```

## Example app

```python
from PIL import Image
from sd_controls.sdsystem import SDSystem, SDUserApp, Sprites


class HelloWorldApp(SDUserApp):
    _KEY_GREET = 1
    _KEY_ROTATE = 2

    def __init__(self) -> None:
        super().__init__("Settings")
        self._icon = SDUserApp.generate_labeled_img(Sprites.CLEAR, "Hello World")
        self._hello = SDUserApp.generate_labeled_img(Sprites.CLEAR, "Hello")
        self._world = SDUserApp.generate_labeled_img(Sprites.CLEAR, "World")
        self._rotate_key = Sprites.GOAT

    def get_icon(self) -> Image.Image:
        return self._icon

    def init(self) -> None:
        self.set_key(self._KEY_GREET, self._hello)
        self.set_key(self._KEY_ROTATE, self._rotate_key)

    def keys_update(self, keys_before: list[bool], keys: list[bool]) -> None:
        if not keys[self._KEY_GREET] and keys_before[self._KEY_GREET]:
            self.set_key(self._KEY_GREET, self._world)
        if not keys[self._KEY_ROTATE] and keys_before[self._KEY_ROTATE]:
            self._rotate_key = self._rotate_key.rotate(90)
            self.set_key(self._KEY_ROTATE, self._rotate_key)
            

system = SDSystem()
system.register_app(HelloWorldApp())
system.start()
```
