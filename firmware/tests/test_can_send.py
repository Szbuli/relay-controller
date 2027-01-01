#!/usr/bin/env python3
"""Tests how the real sending code in can_support.c behaves when the CAN bus is not available.

Needs the arm-none-eabi toolchain and "pip install unicorn".
"""

import collections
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
QUEUE_SIZE = 40
HEARTBEAT, TAMPER = 119, 118
MINUTE = 60 * 1000

Message = collections.namedtuple("Message", "created topic value")
Sent = collections.namedtuple("Sent", "time created topic value")


def build_image():
    tools = build.find_toolchain(None)
    includes = sorted({path.parent for folder in ("Inc", "Drivers", "Middlewares")
                       for path in (build.APP / folder).rglob("*.h")} | {build.APP / "Inc"})
    build.BUILD.mkdir(exist_ok=True)
    objects = build.compile_all(tools / "arm-none-eabi-gcc", [
        FIRMWARE / "tests/can_send.c", build.APP / "Src/CAN/can_support.c"], includes, "-Os",
        build.BUILD / "test-can-send")
    return build.link(tools, objects, build.APP / "slot.ld", "test-can-send",
                      ["-nostartfiles", "--specs=nosys.specs", "--specs=nano.specs",
                       f"-Wl,--defsym=__slot_origin__={build.SLOTS['a']:#x}"])


class Board:
    """Produces the heartbeat and tamper messages. The clock is simulated, in milliseconds."""

    def __init__(self, image, outage=(0, 0), opened=(), burst=0, stuck_until=0):
        self.image = image
        self.outage = outage
        self.stuck_until = stuck_until
        self.now = 0
        self.open = 0
        self.queue = collections.deque()
        self.mailboxes = {}
        self.sent = []
        self.recovered = []
        self.events = [(time, "tamper") for time in opened]
        self.events += [(time, "heartbeat") for time in range(1000, 60 * MINUTE, MINUTE // 2)]
        self.events += [(time, "state") for time in range(MINUTE, 60 * MINUTE, MINUTE)]
        self.events += [(100, "heartbeat")] * burst
        self.events.sort()

    def put(self, topic, value):
        if len(self.queue) < QUEUE_SIZE:
            self.queue.append(Message(self.now, topic, value))

    def advance(self, time):
        while self.events and self.events[0][0] <= time:
            self.now, event = self.events.pop(0)
            self.transmit()
            if event == "heartbeat":
                self.put(HEARTBEAT, 0)
            elif event == "state":
                self.put(TAMPER, self.open)
            else:
                self.open ^= 1
                self.put(TAMPER, self.open)
        self.now = time
        self.transmit()

    def transmit(self):
        if self.outage[0] <= self.now < self.outage[1]:
            return
        for message in self.mailboxes.values():
            self.sent.append(Sent(max(self.now, message.created), *message))
        self.mailboxes = {}

    def run(self, end):
        self.end = end
        uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
        uc.ctl_set_cpu_model(UC_CPU_ARM_CORTEX_M3)
        uc.mem_map(0x08000000, 64 * 1024)
        uc.mem_write(build.SLOTS["a"], self.image)
        uc.mem_map(RAM, 20 * 1024)
        uc.mem_map(PORTS, 0x1000)
        uc.hook_add(UC_HOOK_MEM_READ, self.on_read, begin=PORTS, end=PORTS + 0xFFF)
        uc.hook_add(UC_HOOK_MEM_WRITE, self.on_write, begin=PORTS, end=PORTS + 0xFFF)
        stack, reset = struct.unpack("<II", self.image[:8])
        uc.reg_write(UC_ARM_REG_MSP, stack)
        uc.reg_write(UC_ARM_REG_SP, stack)
        uc.emu_start(reset | 1, 0xFFFFFFFF)
        return self

    def on_read(self, uc, access, address, size, value, _):
        port = address - PORTS
        if port == 0x00:
            if not self.queue and self.events:
                self.advance(max(self.now, self.events[0][0]))
            answer = len(self.queue)
        elif port == 0x04:
            answer = self.queue[0].topic
        elif port == 0x08:
            self.current = self.queue.popleft()
            answer = self.current.value
        elif port == 0x1C:
            answer = 7 & ~sum(self.mailboxes)
        elif port == 0x24:
            answer = self.now >= self.stuck_until
        else:
            raise AssertionError(f"unexpected read of {address:#x}")
        uc.mem_write(address, struct.pack("<I", answer))
        if self.now >= self.end:
            uc.emu_stop()

    def on_write(self, uc, access, address, size, value, _):
        port = address - PORTS
        if port == 0x0C:
            self.queue.clear()
        elif port == 0x10:
            self.advance(self.now + value)
        elif port == 0x18:
            self.value = value
        elif port == 0x14:
            free = 7 & ~sum(self.mailboxes)
            self.mailboxes[free & -free] = Message(self.current.created, (value >> 16) & 0x7FF, self.value)
            self.transmit()
        elif port == 0x20:
            self.mailboxes = {number: message for number, message in self.mailboxes.items() if not number & value}
        elif port == 0x28:
            self.recovered.append(self.now)
        if self.now >= self.end:
            uc.emu_stop()


class CanSendTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.image = build_image()

    def test_sends_everything_while_the_bus_works(self):
        board = Board(self.image, opened=(90_000, 95_000), burst=30).run(3 * MINUTE + 2000)
        self.assertEqual(sum(sent.topic == HEARTBEAT for sent in board.sent), 30 + 7)
        self.assertEqual([sent.value for sent in board.sent if sent.topic == TAMPER], [0, 1, 0, 0, 0])
        self.assertEqual(board.recovered, [])

    def test_a_short_disturbance_loses_nothing(self):
        board = Board(self.image, outage=(MINUTE - 100, MINUTE + 400)).run(2 * MINUTE - 1000)
        self.assertEqual({sent.topic for sent in board.sent}, {HEARTBEAT, TAMPER})
        self.assertEqual(board.recovered, [])

    def test_sends_no_old_messages_after_an_outage(self):
        for start in (0, 5 * MINUTE):
            with self.subTest(start=start):
                end = start + 15 * MINUTE + 10_000
                board = Board(self.image, outage=(start, end),
                              opened=(start + 2 * MINUTE, start + 3 * MINUTE, start + 13 * MINUTE)).run(end + 65_000)
                after = [sent for sent in board.sent if sent.time >= end]
                self.assertLess(max(sent.time - sent.created for sent in after), 2000)
                self.assertEqual({sent.value for sent in after if sent.topic == TAMPER}, {1})
                self.assertIn(HEARTBEAT, {sent.topic for sent in after})
                self.assertEqual(len(board.recovered), 1)

    def test_starts_the_controller_when_the_bus_is_no_longer_stuck(self):
        end = 5 * MINUTE + 10_000
        board = Board(self.image, stuck_until=end, opened=(2 * MINUTE,)).run(end + 65_000)
        self.assertGreaterEqual(min(sent.time for sent in board.sent), end)
        self.assertLess(max(sent.time - sent.created for sent in board.sent), 2000)
        self.assertEqual({sent.value for sent in board.sent if sent.topic == TAMPER}, {1})
        self.assertEqual(len(board.recovered), 1)


if __name__ == "__main__":
    unittest.main()
