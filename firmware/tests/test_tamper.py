#!/usr/bin/env python3
"""Tests the real code of the tamper switch.

Needs the arm-none-eabi toolchain and "pip install unicorn". Run tools/build.py first.
"""

import pathlib
import struct
import subprocess
import sys
import unittest

from unicorn import UC_ARCH_ARM, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MODE_MCLASS, UC_MODE_THUMB, Uc
from unicorn.arm_const import UC_ARM_REG_MSP, UC_ARM_REG_SP, UC_CPU_ARM_CORTEX_M3

FIRMWARE = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(FIRMWARE / "tools"))
import build  # noqa: E402

RAM, PORTS = 0x20000000, 0x50000000
TAMPER = 118
CLOSED, OPEN = 0, 1
EXTI9_5_VECTOR = 16 + 23


def build_image():
    tools = build.find_toolchain(None)
    includes = sorted({path.parent for folder in ("Inc", "Drivers", "Middlewares")
                       for path in (build.APP / folder).rglob("*.h")} | {build.APP / "Inc"})
    source = build.APP / "Src"
    build.BUILD.mkdir(exist_ok=True)
    objects = build.compile_all(tools / "arm-none-eabi-gcc", [
        FIRMWARE / "tests/tamper.c", source / "tamper/tamper.c", source / "stm32f1xx_it.c"],
        includes, "-Os", build.BUILD / "test-tamper")
    return build.link(tools, objects, build.APP / "slot.ld", "test-tamper",
                      ["-nostartfiles", "--specs=nosys.specs", "--specs=nano.specs",
                       f"-Wl,--defsym=__slot_origin__={build.SLOTS['a']:#x}"])


class Board:
    """The box opens and closes at the times in toggles. The clock is simulated, in milliseconds."""

    def __init__(self, image, toggles=(), enabled=1):
        self.image = image
        self.toggles = sorted(toggles)
        self.enabled = enabled
        self.now = self.edges = 0
        self.closed = 1
        self.deleted = False
        self.sent = []

    def run(self, end):
        self.end = end
        uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
        uc.ctl_set_cpu_model(UC_CPU_ARM_CORTEX_M3)
        uc.mem_map(0x08000000, 64 * 1024)
        uc.mem_write(build.SLOTS["a"], self.image)
        uc.mem_map(RAM, 20 * 1024)
        uc.mem_map(PORTS, 0x1000)
        uc.mem_map(0xE000E000, 0x1000)
        uc.hook_add(UC_HOOK_MEM_READ, self.on_read, begin=PORTS, end=PORTS + 0xFFF)
        uc.hook_add(UC_HOOK_MEM_WRITE, self.on_write, begin=PORTS, end=PORTS + 0xFFF)
        stack, reset = struct.unpack("<II", self.image[:8])
        uc.reg_write(UC_ARM_REG_MSP, stack)
        uc.reg_write(UC_ARM_REG_SP, stack)
        uc.emu_start(reset | 1, 0xFFFFFFFF)
        return self

    def advance(self, time):
        while self.toggles and self.toggles[0] <= time:
            self.toggles.pop(0)
            self.closed ^= 1
            self.edges += 1
        self.now = time

    def on_read(self, uc, access, address, size, value, _):
        port = address - PORTS
        if port == 0x00:
            answer = self.enabled
        elif port == 0x04:
            answer = self.closed
        elif port == 0x0C:
            answer = self.edges
            self.edges = max(0, self.edges - 1)
        else:
            raise AssertionError(f"unexpected read of {address:#x}")
        uc.mem_write(address, struct.pack("<I", answer))

    def on_write(self, uc, access, address, size, value, _):
        port = address - PORTS
        if port == 0x08:
            self.advance(self.now + value)
        elif port == 0x10:
            self.advance(min([self.now + value, *self.toggles[:1]]))
        elif port == 0x14:
            self.sent.append((self.now, value))
        elif port == 0x18:
            self.deleted = True
            uc.emu_stop()
        if self.now >= self.end:
            uc.emu_stop()


class TamperTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.image = build_image()

    @staticmethod
    def message(state):
        return TAMPER << 16 | 1 << 8 | state

    def test_reports_opening_and_closing(self):
        board = Board(self.image, toggles=(10_000, 20_000)).run(25_000)
        self.assertEqual(board.sent, [(50, self.message(CLOSED)), (10_050, self.message(OPEN)),
                                      (20_050, self.message(CLOSED))])

    def test_repeats_the_state_every_minute(self):
        board = Board(self.image, toggles=(10_000,)).run(135_000)
        self.assertEqual([value for _, value in board.sent],
                         [self.message(CLOSED)] + [self.message(OPEN)] * 3)

    def test_reports_the_final_state_of_a_bouncing_switch(self):
        board = Board(self.image, toggles=(10_000, 10_005, 10_012, 10_049, 10_051)).run(15_000)
        self.assertEqual(board.sent[-1][1], self.message(OPEN))
        self.assertLess(board.sent[-1][0], 10_200)

    def test_sends_nothing_when_it_is_turned_off(self):
        board = Board(self.image, toggles=(10_000,), enabled=0).run(20_000)
        self.assertTrue(board.deleted)
        self.assertEqual(board.sent, [])

    def test_the_real_firmware_handles_the_interrupt(self):
        tools = build.find_toolchain(None)
        symbols = subprocess.run([str(tools / "arm-none-eabi-nm"), str(build.BUILD / "relay-controller-slot-a.elf")],
                                 capture_output=True, text=True, check=True).stdout
        address = {line.split()[2]: int(line.split()[0], 16) for line in symbols.splitlines() if len(line.split()) == 3}
        image = (build.BUILD / "relay-controller-slot-a.bin").read_bytes()
        handler = struct.unpack_from("<I", image, 4 * EXTI9_5_VECTOR)[0] & ~1
        self.assertEqual(handler, address["EXTI9_5_IRQHandler"])
        self.assertNotEqual(handler, address["Default_Handler"])


if __name__ == "__main__":
    unittest.main()
