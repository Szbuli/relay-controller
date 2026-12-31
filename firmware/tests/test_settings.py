#!/usr/bin/env python3
"""Tests the real code of the settings, with a simulated EEPROM.

Needs the arm-none-eabi toolchain and "pip install unicorn".
"""

import pathlib
import struct
import sys
import unittest

from unicorn import UC_ARCH_ARM, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MODE_MCLASS, UC_MODE_THUMB, Uc
from unicorn.arm_const import UC_ARM_REG_MSP, UC_ARM_REG_SP, UC_CPU_ARM_CORTEX_M3

FIRMWARE = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(FIRMWARE / "tools"))
import build  # noqa: E402

RAM, PORTS = 0x20000000, 0x50000000
TAMPER, HEARTBEAT = 1, 2


def build_image():
    tools = build.find_toolchain(None)
    includes = sorted({path.parent for folder in ("Inc", "Drivers", "Middlewares")
                       for path in (build.APP / folder).rglob("*.h")} | {build.APP / "Inc"})
    source = build.APP / "Src"
    build.BUILD.mkdir(exist_ok=True)
    objects = build.compile_all(tools / "arm-none-eabi-gcc", [
        FIRMWARE / "tests/settings.c", source / "config/home_config.c", source / "eeprom/eeprom.c"],
        includes, "-Os", build.BUILD / "test-settings")
    return build.link(tools, objects, build.APP / "slot.ld", "test-settings",
                      ["-nostartfiles", "--specs=nosys.specs", "--specs=nano.specs",
                       f"-Wl,--defsym=__slot_origin__={build.SLOTS['a']:#x}"])


class Board:
    """Starts with device ID 0x1234, tamper off and heartbeat on. Accesses numbered in failures fail."""

    def __init__(self, image, command=0, value=0, failures=()):
        self.command, self.value, self.failures = command, value, failures
        self.memory = {build.read_define("ADDRESS_DEVICE_ID_PART_0"): 0x34,
                       build.read_define("ADDRESS_DEVICE_ID_PART_1"): 0x12,
                       build.read_define("ADDRESS_TAMPER"): 0, build.read_define("ADDRESS_HEARTBEAT"): 1}
        self.accesses = self.address = self.writes = 0
        self.restarted = self.done = False

        uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
        uc.ctl_set_cpu_model(UC_CPU_ARM_CORTEX_M3)
        uc.mem_map(0x08000000, 64 * 1024)
        uc.mem_write(build.SLOTS["a"], image)
        uc.mem_map(RAM, 20 * 1024)
        uc.mem_map(PORTS, 0x1000)
        uc.hook_add(UC_HOOK_MEM_READ, self.on_read, begin=PORTS, end=PORTS + 0xFFF)
        uc.hook_add(UC_HOOK_MEM_WRITE, self.on_write, begin=PORTS, end=PORTS + 0xFFF)
        stack, reset = struct.unpack("<II", image[:8])
        uc.reg_write(UC_ARM_REG_MSP, stack)
        uc.reg_write(UC_ARM_REG_SP, stack)
        uc.emu_start(reset | 1, 0xFFFFFFFF, timeout=10_000_000)

    def on_read(self, uc, access, address, size, value, _):
        port = address - PORTS
        if port == 0x00:
            answer = self.accesses in self.failures
            self.accesses += 1
        else:
            answer = {0x08: self.memory.get(self.address, 0xFF), 0x1C: self.command, 0x20: self.value}[port]
        uc.mem_write(address, struct.pack("<I", answer))

    def on_write(self, uc, access, address, size, value, _):
        port = address - PORTS
        if port == 0x04:
            self.address = value
        elif port == 0x08:
            self.memory[self.address] = value
            self.writes += 1
        elif port == 0x0C:
            self.restarted = True
            uc.emu_stop()
        elif port == 0x10:
            self.status = value
        elif port == 0x14:
            self.device_id = value
        elif port == 0x18:
            self.settings = value
        elif port == 0x24:
            self.done = True
            uc.emu_stop()


class SettingsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.image = build_image()

    def test_reads_the_settings(self):
        board = Board(self.image)
        self.assertEqual((board.status, board.device_id, board.settings), (0, 0x1234, 0x0001))

    def test_repeats_a_failed_read(self):
        board = Board(self.image, failures=(0, 2, 5))
        self.assertEqual((board.status, board.device_id, board.settings), (0, 0x1234, 0x0001))

    def test_reports_that_the_settings_cannot_be_read(self):
        # device ID 0xFFFF would mean an unconfigured board, which accepts any new ID
        board = Board(self.image, failures=range(1000))
        self.assertNotEqual(board.status, 0)

    def test_does_not_restart_for_unchanged_settings(self):
        for command, value in ((TAMPER, 0), (HEARTBEAT, 1)):
            with self.subTest(command=command):
                board = Board(self.image, command, value)
                self.assertEqual((board.done, board.restarted, board.writes), (True, False, 0))

    def test_saves_a_changed_setting_and_restarts(self):
        for command, value, name in ((TAMPER, 1, "TAMPER"), (HEARTBEAT, 0, "HEARTBEAT")):
            with self.subTest(command=command):
                board = Board(self.image, command, value)
                self.assertTrue(board.restarted)
                self.assertEqual(board.memory[build.read_define(f"ADDRESS_{name}")], value)


if __name__ == "__main__":
    unittest.main()
