# Firmware update over CAN

A board can be updated from the gateway, without opening its box. The relays keep working during the download, and the board returns to the previous firmware if the new one does not work.

**All relays switch off when the board restarts at the end of the update, and stay off until the next command.** If the new firmware fails, the board restarts once more.

## Install an update

The board needs a firmware that was flashed once with an ST-LINK from the `.hex` file, see [Build and flash](../README.md#build-and-flash).

1. Raise the version in `home_config.h` and run `python firmware/tools/build.py`.
2. Copy `firmware/build/relay-controller-<version>.ota` to the gateway.
3. Install it on the gateway with [can-ota](https://github.com/Szbuli/smart-gateway/blob/master/firmware/can-ota/README.md), which is part of the smart-gateway repository. The name of this board there is `relay-controller`.

## How it works

| Address | Size | Contents |
|---|---|---|
| `0x08000000` | 4 KB | bootloader, never changed by an update |
| `0x08001000` | 30 KB | slot A |
| `0x08008800` | 30 KB | slot B |

The running firmware writes the new one to the other slot. The firmware is not relocatable, so a package contains it twice, linked for each slot. The last 32 bytes of a slot are its trailer, with the size, CRC, sequence number and two flags: *tried* and *confirmed*.

At every start the bootloader checks the CRC of both slots and starts the newest one that is confirmed or was not tried yet. It sets *tried* before it starts a firmware that is not confirmed, so such a firmware gets one chance. The board returns to the previous version if, before the confirmation,

- the firmware hangs or crashes, and the watchdog restarts the board after about 26 seconds,
- no confirmation arrives in 90 seconds, for example because CAN does not work,
- the board loses power, or restarts because someone changed one of its settings. Do not change settings during an update.

After the confirmation there is no automatic return. The settings in the EEPROM are not part of the update, so a new version must keep their layout, or the previous one could not read them.

## Protocol

The board uses the topic IDs 310-312. The commands and the package are described in [can-ota](https://github.com/Szbuli/smart-gateway/blob/master/firmware/can-ota/README.md#protocol), because they are the same for every type of device.

## Tests

The tests run the real bootloader and update code in an emulated microcontroller. They cover lost frames, faulty firmware and power cuts. `test_can_send.py` covers the messages of the firmware during a CAN outage, `test_settings.py` the settings when the EEPROM has errors, and `test_tamper.py` the tamper switch.

`test_ota.py` uses `can_ota.py` from a clone of smart-gateway next to this repository. If yours is elsewhere, set its path in the environment variable `SMART_GATEWAY`.

```sh
pip install unicorn
python firmware/tools/build.py
python firmware/tests/test_ota.py
python firmware/tests/test_can_send.py
python firmware/tests/test_settings.py
python firmware/tests/test_tamper.py
```
