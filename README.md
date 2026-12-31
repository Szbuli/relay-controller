# Relay controller

A 5-channel relay board for a smart home, controlled over CAN bus. The [smart gateway](https://github.com/Szbuli/smart-gateway) forwards the commands from MQTT and registers the relays as switches in Home Assistant.

```mermaid
flowchart LR
  ha[Home Assistant] <--> broker[MQTT broker]
  broker <--> gw[mqtt-gateway on a Raspberry Pi]
  gw <-->|CAN, 500 kbit/s| board[Relay controller]
  board --> loads[Low voltage loads]
```

## Features

- 5 relays with changeover contacts
- Home Assistant discovery
- Tamper switch input
- All settings are changed over MQTT and stored on the board
- [Firmware update over CAN](firmware/OTA.md), with automatic return to the previous version

## Repository layout

| Path | Contents |
|---|---|
| [firmware/bluepill-can-relay-controller](firmware/bluepill-can-relay-controller) | Firmware |
| [firmware/bootloader](firmware/bootloader) | Bootloader that selects the firmware to start |
| [firmware/tools](firmware/tools) | Build script and CAN updater |
| [firmware/tests](firmware/tests) | Tests that run the firmware in an emulator |
| [board](board) | Autodesk EAGLE schematic and board |

## Hardware

| Part | Type |
|---|---|
| Microcontroller | STM32F103C8T6 (64 KB flash, 20 KB RAM), 8 MHz crystal |
| Relays | 5 × Omron G6K-2F-Y |
| Settings | AT24C EEPROM on I2C |
| CAN transceiver | SN65HVD230 |
| Supply | 12 V, HW-613 converter to 3.3 V |

**The relays are for low voltage only: at most 48 V and 0.6 A for each relay. Never connect mains voltage to the board.**

Each relay has a screw terminal, marked with the number of the relay:

| Terminal | Contact |
|---|---|
| NC | connected to C while the relay is off |
| C | common |
| NO | connected to C while the relay is on |

The two RJ45 sockets are wired in parallel, so boards can be chained. They carry both CAN and the supply:

| RJ45 pin | Signal |
|---|---|
| 1 | CAN H |
| 2 | CAN L |
| 3, 7, 8 | GND |
| 4, 5, 6 | 12 V supply, before the fuse |

Close the `CAN TERM` jumper (JP2) only on a board at the end of the bus. It connects the 120 Ω terminating resistor.

## Set up a board

1. Connect **only one** unconfigured board to the bus. Every board without a device ID accepts the ID sent in the next step.
2. Publish the device ID, a number from 1 to 65534, to `smarthome/relay_controller/config`. The board restarts and appears in Home Assistant with its five relays.

## State of the relays

All relays are off after every start of the board: after a power cut, a firmware update, a factory reset, and also after a change of a setting, because the board restarts to apply it. The board ignores a value that is already set.

The board does not report the state of the relays. Home Assistant shows the last command that it sent, so after a restart of the board a relay can be off while Home Assistant shows it as on. Send the command again in this case, for example from an automation that runs when `status` changes to `online`.

## MQTT topics

All topics start with `smarthome/relay_controller/<device ID>/`.

| Topic | Direction | Payload |
|---|---|---|
| `relay/<1-5>/set` | to the board | `ON` or `OFF` |
| `status` | from the board | `online` or `offline`, from the heartbeat that the board sends every 30 seconds |
| `tamper` | from the board | `1` if the box is open, `0` if it is closed, on change and every minute. Only if `tamper/config` is `ON`. The switch must be closed while the box is closed. |
| `tamper/config` | to the board | `ON` or `OFF`, default `OFF` |
| `heartbeat/config` | to the board | `ON` or `OFF`: blinking of the status LED, default `ON`. The heartbeat message is always sent. |
| `factory_reset` | to the board | any number from 0 to 255 |

The CAN frame format is described in the [CAN protocol](https://github.com/Szbuli/smart-gateway/blob/master/docs/can-protocol.md) of the gateway. The IDs are defined twice and must match: in [can-ids.h](firmware/bluepill-can-relay-controller/Inc/CAN/can-ids.h) here and in [config.csv](https://github.com/Szbuli/smart-gateway/blob/master/firmware/mqtt-gateway/config.csv) in the gateway.

## Factory reset

Hold the `factory reset` button (S2), restart the board with `reset` (S1), and keep S2 pressed for 5 seconds until the LED blinks rapidly. This clears the device ID and the settings.

## Build and flash

1. Install [VS Code](https://code.visualstudio.com) and its [STM32 extension](https://marketplace.visualstudio.com/items?itemName=stmicroelectronics.stm32-vscode-extension).
2. Open the root folder of the repository. Let the extension set up the project and download the compiler. The versions are pinned in `firmware/bluepill-can-relay-controller/.settings/bundles.store.json`.
3. Build the release files. This needs Python 3.9 or newer, and uses the compiler of the extension:

   ```sh
   python firmware/tools/build.py
   ```

4. Flash a board for the first time: connect an ST-LINK to the `PROGRAMMER` header (SWCLK, GND, SWDIO), power the board, and run this command. It erases the whole chip, writes the bootloader and the firmware, verifies them and restarts the board.

   ```sh
   STM32_Programmer_CLI -c port=SWD freq=480 mode=UR reset=HWrst -e all -w firmware/build/relay-controller-<version>.hex -v -rst
   ```

   `STM32_Programmer_CLI` is part of STM32CubeProgrammer. The extension also installs it, in `%LOCALAPPDATA%\stm32cube\bundles\programmer\<version>\bin`. If it reports `Cannot connect to access port 0` or `DEV_TARGET_CMD_ERR`, use a lower `freq`: the default 4000 kHz can be too fast for the cable.
5. Install later versions [over CAN](firmware/OTA.md).

Flashing does not erase the settings, because they are in the EEPROM.

**Debug with ST-LINK** in VS Code builds and writes only the firmware, so the board needs the bootloader from step 4. If the board was updated over CAN since then, repeat step 4 first. Otherwise the bootloader may start the updated firmware instead of yours.

The firmware can be at most 30,688 bytes. Both presets of `CMakePresets.json` use size optimization (`-Os`).

Set `VERSION_MAJOR`, `VERSION_MINOR` and `VERSION_PATCH` in [home_config.h](firmware/bluepill-can-relay-controller/Inc/config/home_config.h) before a release. Home Assistant shows this version. Keep `VERSION_MAJOR` above 0, because the gateway treats 0 as a request to remove the entity.

The pin and peripheral settings are in `bluepill-can-relay-controller.ioc`, which [STM32CubeMX](https://www.st.com/en/development-tools/stm32cubemx.html) opens. Only changes to these need CubeMX. Put your own code between the `USER CODE` markers in generated files, or the next code generation deletes it.

CubeMX overwrites `cmake/stm32cubemx/CMakeLists.txt`, which lists the generated sources. Add your own source files to `CMakeLists.txt` in the project folder. The firmware is linked with `slot.ld`, not with the generated `STM32F103C8Tx_FLASH.ld`.

### Source code

| File in `Src` | Purpose |
|---|---|
| `freertos.c` | FreeRTOS tasks and the startup sequence |
| `relay/relay.c` | switches the relays |
| `tamper/tamper.c` | tamper switch |
| `CAN/can_support.c` | sends and receives CAN messages |
| `config/home_config.c` | settings, factory reset |
| `config/ha_auto_discovery.c` | Home Assistant discovery messages |
| `eeprom/eeprom.c` | EEPROM access |
| `ota/ota.c`, `ota/ota_flash.c` | firmware update |

## License

[MIT](LICENSE)
