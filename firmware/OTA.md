# Firmware update over CAN

A board can be updated from the gateway, without opening its box. The relays keep working during the download, and the board returns to the previous firmware if the new one does not work.

**All relays switch off when the board restarts at the end of the update, and stay off until the next command.** If the new firmware fails, the board restarts once more.

## Install an update

The board needs a firmware that was flashed once with an ST-LINK from the `.hex` file, see [Build and flash](../README.md#build-and-flash).

1. Raise the version in `home_config.h` and run `python firmware/tools/build.py`.
2. Copy `firmware/tools/can_ota.py` and `firmware/build/relay-controller-<version>.ota` to the gateway.
3. Run this on the gateway, with the device ID of the board:

   ```sh
   python3 can_ota.py update 5 relay-controller-1.1.0.ota
   ```

The updater watches the new firmware for 20 seconds and then confirms it. Do not interrupt it: without the confirmation the board returns to the previous version. An interrupted update can be started again.

`python3 can_ota.py info relay-controller 5` shows the version that a board is running.

`mqtt-gateway` can keep running. It logs about 150 `conversion config not found` warnings during an update, because it does not know the replies of the board. They are harmless.

A package can be installed only on the type of device that it was built for. The updater and the board both check this before they erase anything.

Anyone with access to the CAN bus can install a firmware, because the packages are not signed.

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

The frames have the usual extended ID, with these topic IDs. They are not in `config.csv` of the gateway. Devices of different types can have the same device ID, so each type needs its own topic IDs: the relay controller uses 310-312, the alarm controller 300-302.

| Topic ID | Direction | Contents |
|---|---|---|
| 310 | to the board | byte 0: command, then its parameters |
| 311 | to the board | byte 0: frame number within the block, bytes 1-7: data |
| 312 | from the board | byte 0: command, byte 1: status (0 is success), then the result |

| Command | Parameters | Result |
|---|---|---|
| 1 info | | device type, slot, on trial, version (3 bytes) |
| 2 begin | device type, size (2 bytes), CRC-32 (4 bytes) | |
| 3 resync | | offset of the next block (2 bytes) |
| 4 end | | |
| 5 restart | | |
| 6 confirm | | |

Numbers are little-endian. The image is sent in blocks of 256 bytes. After each block the board sends a reply with command 16 and the offset of the next block. If it does not arrive, the updater asks for the offset with *resync* and continues from there.

## Tests

The tests run the real bootloader and update code in an emulated microcontroller. They cover lost frames, faulty firmware and power cuts. `test_can_send.py` covers the messages of the firmware during a CAN outage, `test_settings.py` the settings when the EEPROM has errors, and `test_tamper.py` the tamper switch.

```sh
pip install unicorn
python firmware/tools/build.py
python firmware/tests/test_ota.py
python firmware/tests/test_can_send.py
python firmware/tests/test_settings.py
python firmware/tests/test_tamper.py
```
