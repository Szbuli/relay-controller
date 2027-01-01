#!/usr/bin/env python3
"""Tests the update with the real bootloader, ota.c and can_ota.py, in an emulated STM32F103.

Needs the arm-none-eabi toolchain, "pip install unicorn" and a clone of smart-gateway next to this repository,
or its path in the environment variable SMART_GATEWAY. Run tools/build.py first.
"""

import os
import pathlib
import random
import struct
import subprocess
import sys
import unittest
import zlib

from unicorn import UC_ARCH_ARM, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MODE_MCLASS, UC_MODE_THUMB, Uc
from unicorn.arm_const import UC_ARM_REG_MSP, UC_ARM_REG_PC, UC_ARM_REG_SP, UC_CPU_ARM_CORTEX_M3

FIRMWARE = pathlib.Path(__file__).resolve().parent.parent
SMART_GATEWAY = pathlib.Path(os.environ.get("SMART_GATEWAY", FIRMWARE.parent.parent / "smart-gateway"))
sys.path[:0] = [str(FIRMWARE / "tools"), str(SMART_GATEWAY / "firmware/can-ota")]
import build  # noqa: E402
import can_ota  # noqa: E402

FLASH, FLASH_SIZE, PAGE = 0x08000000, 64 * 1024, 1024
RAM = 0x20000000
FLASH_REGISTERS, IWDG, PORTS = 0x40022000, 0x40003000, 0x50000000
WATCHDOG_SECONDS = 26
GOOD, HANGS, MUTE = 0, 1, 2
DEVICE_TYPE = 2
MANIFEST = {"name": "test", "version": "9.9.9", "deviceType": DEVICE_TYPE}


def build_test_images():
    tools = build.find_toolchain(None)
    includes = sorted({path.parent for folder in ("Inc", "Drivers", "Middlewares")
                       for path in (build.APP / folder).rglob("*.h")} | {build.APP / "Inc"})
    core = build.APP / "Src/ota"
    images = {}
    for number, behavior in ((1, GOOD), (2, GOOD), (3, HANGS), (4, MUTE), (5, GOOD)):
        directory = build.BUILD / f"test-{number}"
        flags = build.CFLAGS
        build.CFLAGS = flags + [f"-DBUILD_NUMBER={number}", f"-DBEHAVIOR={behavior}"]
        try:
            objects = build.compile_all(tools / "arm-none-eabi-gcc", [
                FIRMWARE / "tests/device.c", core / "ota.c", core / "ota_flash.c"], includes, "-Os", directory)
        finally:
            build.CFLAGS = flags
        images[number] = [
            build.link(tools, objects, build.APP / "slot.ld", f"test-{number}-{slot}",
                       ["-nostartfiles", "--specs=nosys.specs", "--specs=nano.specs",
                        f"-Wl,--defsym=__slot_origin__={address:#x}"])
            for slot, address in build.SLOTS.items()]
    return images


class PowerCut(Exception):
    pass


class Device:
    """The microcontroller and the CAN bus. Its clock is simulated, so waiting takes no time."""

    def __init__(self, flash, loss=0.0, seed=0):
        self.flash = bytearray(flash)
        self.random = random.Random(seed)
        self.loss = loss
        self.now = 0.0
        self.flash_operations = 0
        self.cut_after = None
        self.damaged = None
        self.starts = []
        self.outgoing = []
        self.power_on()

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        end = self.now + seconds
        while self.now < end:
            self.now = min(end, self.now + 1)
            self.run()

    def lost(self):
        return self.random.random() < self.loss

    def send(self, topic, data):
        if not self.lost():
            self.incoming.append((can_ota.FIRST_TOPIC_ID[DEVICE_TYPE] + topic, data))
            self.run()

    def receive(self, timeout):
        if self.outgoing:
            return self.outgoing.pop(0)
        self.sleep(max(timeout, 0.001))
        return self.outgoing.pop(0) if self.outgoing else None

    def power_on(self):
        self.incoming, self.reply = [], b""
        self.watchdog = None
        self.started_at = self.now
        self.control, self.locked, self.keys, self.page = 0, True, [], 0
        self.corrections = {}
        self.restart = self.hung = False
        self.error = None

        uc = self.uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
        uc.ctl_set_cpu_model(UC_CPU_ARM_CORTEX_M3)
        uc.mem_map(FLASH, FLASH_SIZE)
        uc.mem_write(FLASH, bytes(self.flash))
        uc.mem_map(RAM, 20 * 1024)
        for address in (FLASH_REGISTERS, IWDG, PORTS, 0xE000E000, 0xE0042000):
            uc.mem_map(address, 0x1000)
        uc.hook_add(UC_HOOK_MEM_WRITE, self.on_flash_write, begin=FLASH, end=FLASH + FLASH_SIZE - 1)
        uc.hook_add(UC_HOOK_MEM_WRITE, self.on_register_write, begin=0x40000000, end=0x5FFFFFFF)
        uc.hook_add(UC_HOOK_MEM_READ, self.on_register_read, begin=0x40000000, end=0x5FFFFFFF)
        stack, reset = struct.unpack("<II", self.flash[:8])
        uc.reg_write(UC_ARM_REG_MSP, stack)
        uc.reg_write(UC_ARM_REG_SP, stack)
        self.pc = reset
        self.run()

    def run(self):
        if self.watchdog is not None and self.now - self.watchdog > WATCHDOG_SECONDS:
            self.power_on()
            return
        if self.hung:
            return
        while True:
            self.idle_reads = 0
            self.uc.emu_start(self.pc | 1, 0xFFFFFFFF)
            self.pc = self.uc.reg_read(UC_ARM_REG_PC)
            if self.error:
                error, self.error = self.error, None
                raise error
            if self.restart:
                self.power_on()
                return
            if self.hung or not self.incoming:
                return

    def stop(self, error=None):
        self.error = self.error or error
        self.uc.emu_stop()

    def flash_operation(self):
        self.flash_operations += 1
        if self.cut_after is not None and self.flash_operations > self.cut_after:
            self.stop(PowerCut())
            return False
        return True

    def running_slot(self):
        return struct.unpack("<I", self.uc.mem_read(0xE000ED08, 4))[0]

    def set_flash(self, address, data):
        self.flash[address - FLASH:address - FLASH + len(data)] = data
        self.uc.mem_write(address, data)

    def on_flash_write(self, uc, access, address, size, value, _):
        old = bytes(self.flash[address - FLASH:address - FLASH + size])
        value &= (1 << 8 * size) - 1
        self.corrections[address] = old
        if size != 2 or address % 2 or self.locked or not self.control & 1:
            self.stop(AssertionError(f"invalid flash write at {address:#x}"))
        elif address < build.SLOTS["a"]:
            self.stop(AssertionError("the bootloader was overwritten"))
        elif old != b"\xff\xff" and value != 0:
            self.stop(AssertionError(f"write to flash that is not erased, at {address:#x}"))
        elif self.flash_operation() and address != self.damaged:
            self.corrections[address] = struct.pack("<H", value)

    def on_register_write(self, uc, access, address, size, value, _):
        if address == FLASH_REGISTERS + 0x04:
            self.keys.append(value & 0xFFFFFFFF)
            if self.keys[-2:] == [0x45670123, 0xCDEF89AB]:
                self.locked = False
        elif address == FLASH_REGISTERS + 0x14:
            self.page = value & 0xFFFFFFFF
        elif address == FLASH_REGISTERS + 0x10:
            if value & 0x80:
                self.locked = True
            # the hardware clears STRT when the erase is done
            self.control = value & ~0xC0
            if value & 0x42 == 0x42:
                start = self.page & ~(PAGE - 1)
                running = self.running_slot()
                if self.locked or start < build.SLOTS["a"] or running <= start < running + 30 * 1024:
                    self.stop(AssertionError(f"invalid erase of {start:#x}"))
                elif self.flash_operation():
                    self.set_flash(start, b"\xff" * PAGE)
                else:
                    # an interrupted erase leaves undefined content
                    self.set_flash(start, bytes(self.random.randrange(256) for _ in range(PAGE)))
        elif address == IWDG:
            if value == 0xCCCC or (value == 0xAAAA and self.watchdog is not None):
                self.watchdog = self.now
        elif address == PORTS:
            self.starts.append(value)
        elif address == PORTS + 0x14:
            self.restart = True
            self.stop()
        elif address == PORTS + 0x18:
            self.reply += bytes([value & 0xFF])
        elif address == PORTS + 0x1C:
            if not self.lost():
                self.outgoing.append(self.reply)
            self.reply = b""
        elif address == PORTS + 0x20:
            self.hung = True
            self.stop()

    def on_register_read(self, uc, access, address, size, value, _):
        def answer(number):
            uc.mem_write(address, struct.pack("<I", number))

        if address == FLASH_REGISTERS + 0x0C:
            for position, data in self.corrections.items():
                self.set_flash(position, data)
            self.corrections = {}
            answer(0)
        elif address == FLASH_REGISTERS + 0x10:
            answer(self.control | (0x80 if self.locked else 0))
        elif address == IWDG + 0x0C:
            answer(0)
        elif address == PORTS + 0x10:
            answer(int((self.now - self.started_at) * 1000))
        elif address == PORTS + 0x04:
            if self.incoming:
                topic, data = self.incoming.pop(0)
                uc.mem_write(PORTS + 0x08, struct.pack("<II", topic, len(data)))
                uc.mem_write(PORTS + 0x40, data.ljust(8, b"\0"))
                answer(1)
            else:
                answer(0)
                # run the loop of the firmware once more, so that it feeds the watchdog
                self.idle_reads += 1
                if self.idle_reads > 1:
                    self.stop()


def flash_with(image, with_trailer=True):
    flash = bytearray(b"\xff" * FLASH_SIZE)
    bootloader = (build.BUILD / "bootloader.bin").read_bytes()
    flash[:len(bootloader)] = bootloader
    start = build.SLOTS["a"] - FLASH
    flash[start:start + len(image)] = image
    if with_trailer:
        position = start + build.IMAGE_MAX_SIZE
        flash[position:position + 32] = build.confirmed_trailer(image)
    return flash


class OtaTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.images = build_test_images()

    def device(self, number=1, **options):
        return Device(flash_with(self.images[number][0]), **options)

    def update(self, device, number, manifest=MANIFEST):
        can_ota.Updater(device, device, lambda text: None).update(manifest, self.images[number])

    def assert_running(self, device, number):
        self.assertEqual(device.starts[-1], number)
        device.power_on()
        self.assertEqual(device.starts[-1], number)

    def test_updates_use_the_slots_in_turn(self):
        device = self.device()
        slots = []
        for number in (2, 5, 1, 2):
            self.update(device, number)
            self.assert_running(device, number)
            slots.append(device.running_slot())
        self.assertEqual(slots, [build.SLOTS["b"], build.SLOTS["a"]] * 2)

    def test_lost_frames_are_sent_again(self):
        for seed in range(4):
            with self.subTest(seed=seed):
                device = self.device(loss=0.005, seed=seed)
                self.update(device, 2)
                device.loss = 0
                self.assert_running(device, 2)

    def test_returns_when_the_new_firmware_hangs(self):
        device = self.device()
        with self.assertRaises(can_ota.OtaError):
            self.update(device, 3)
        device.sleep(60)
        self.assertEqual(device.starts, [1, 3, 1])
        self.assert_running(device, 1)
        self.update(device, 2)
        self.assert_running(device, 2)

    def test_returns_when_the_new_firmware_does_not_communicate(self):
        device = self.device()
        with self.assertRaises(can_ota.OtaError):
            self.update(device, 4)
        device.sleep(120)
        self.assertEqual(device.starts, [1, 4, 1])
        self.assert_running(device, 1)

    def test_returns_when_the_uploader_disappears_before_confirming(self):
        device = self.device()
        uploader = can_ota.Updater(device, device, lambda text: None)
        uploader.command = self.stop_at(uploader.command, can_ota.CONFIRM)
        with self.assertRaises(KeyboardInterrupt):
            uploader.update(MANIFEST, self.images[2])
        self.assertEqual(device.starts[-1], 2)
        with self.assertRaisesRegex(can_ota.OtaError, "not confirmed"):
            self.update(device, 5)
        device.sleep(120)
        self.assert_running(device, 1)

    @staticmethod
    def stop_at(command, stop):
        def wrapper(number, *arguments, **options):
            if number == stop:
                raise KeyboardInterrupt
            return command(number, *arguments, **options)
        return wrapper

    def test_survives_a_power_cut_at_any_flash_operation(self):
        reference = self.device()
        self.update(reference, 2)
        total = reference.flash_operations
        chooser = random.Random(1)
        points = [0, 1, 2, *range(total - 14, total), *chooser.sample(range(3, total - 14), 12)]
        for point in points:
            with self.subTest(point=point, total=total):
                device = self.device()
                device.cut_after = point
                with self.assertRaises(PowerCut):
                    self.update(device, 2)
                device.cut_after = None
                device.power_on()
                device.sleep(200)
                self.assertIn(device.starts[-1], (1, 2))
                self.assertFalse(device.hung)
                self.update(device, 5)
                self.assert_running(device, 5)

    def test_refuses_a_package_for_another_device(self):
        device = self.device()
        with self.assertRaisesRegex(can_ota.OtaError, "another type"):
            self.update(device, 2, dict(MANIFEST, deviceType=1))
        self.assertEqual(device.flash_operations, 0)

    def test_refuses_an_image_for_the_wrong_slot(self):
        device = self.device()
        with self.assertRaisesRegex(can_ota.OtaError, "damaged"):
            can_ota.Updater(device, device, lambda text: None).update(MANIFEST, self.images[2][::-1])
        self.assert_running(device, 1)

    def test_refuses_a_damaged_image(self):
        device = self.device()
        bus = can_ota.Updater(device, device, lambda text: None)
        image = self.images[2][1]
        bus.command(can_ota.BEGIN, struct.pack("<BHI", DEVICE_TYPE, len(image), zlib.crc32(image) ^ 1))
        bus.send_image(image)
        with self.assertRaisesRegex(can_ota.OtaError, "damaged"):
            bus.command(can_ota.END)
        self.assert_running(device, 1)

    def test_firmware_flashed_from_the_ide_can_be_updated(self):
        device = Device(flash_with(self.images[1][0], with_trailer=False))
        device.sleep(200)
        self.assertEqual(device.starts, [1])
        self.update(device, 2)
        self.assert_running(device, 2)

    def test_returns_to_firmware_flashed_from_the_ide(self):
        without_trailer = flash_with(self.images[1][0], with_trailer=False)
        old_trailer = flash_with(self.images[1][0])
        old_trailer[build.SLOTS["a"] - FLASH + build.IMAGE_MAX_SIZE + 8] ^= 1  # checksum
        for flash in (without_trailer, old_trailer):
            for faulty in (3, 4):
                with self.subTest(old_trailer=flash is old_trailer, faulty=faulty):
                    device = Device(flash)
                    with self.assertRaises(can_ota.OtaError):
                        self.update(device, faulty)
                    device.sleep(200)
                    self.assertEqual(device.starts, [1, faulty, 1])
                    self.assert_running(device, 1)
                    self.update(device, 2)
                    self.assert_running(device, 2)

    def test_returns_when_the_trial_cannot_be_recorded(self):
        for with_trailer in (True, False):
            with self.subTest(with_trailer=with_trailer):
                device = Device(flash_with(self.images[1][0], with_trailer))
                # the tried flag of slot B
                device.damaged = build.SLOTS["b"] + build.IMAGE_MAX_SIZE + 16
                with self.assertRaises(can_ota.OtaError):
                    self.update(device, 3)
                device.sleep(120)
                self.assertNotIn(3, device.starts)
                self.assert_running(device, 1)

    def test_bootloader_accepts_the_real_firmware(self):
        for slot in "ab":
            image = (build.BUILD / f"relay-controller-slot-{slot}.bin").read_bytes()
            stack, reset = struct.unpack("<II", image[:8])
            self.assertEqual(stack, RAM + 20 * 1024)
            self.assertTrue(build.SLOTS[slot] < reset < build.SLOTS[slot] + len(image))

    def test_the_real_firmware_uses_its_own_interrupt_vectors(self):
        nm = build.find_toolchain(None) / "arm-none-eabi-nm"
        for slot, address in build.SLOTS.items():
            with self.subTest(slot=slot):
                name = build.BUILD / f"relay-controller-slot-{slot}"
                symbols = subprocess.run([str(nm), f"{name}.elf"], capture_output=True, text=True, check=True).stdout
                hal_init = next(int(line.split()[0], 16) for line in symbols.splitlines() if line.endswith(" T HAL_Init"))
                image = pathlib.Path(f"{name}.bin").read_bytes()
                flash = bytearray(b"\xff" * FLASH_SIZE)
                bootloader = (build.BUILD / "bootloader.bin").read_bytes()
                flash[:len(bootloader)] = bootloader
                start = address - FLASH
                flash[start:start + len(image)] = image
                trailer = start + build.IMAGE_MAX_SIZE
                flash[trailer:trailer + 32] = build.confirmed_trailer(image)

                uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
                uc.ctl_set_cpu_model(UC_CPU_ARM_CORTEX_M3)
                uc.mem_map(FLASH, FLASH_SIZE)
                uc.mem_write(FLASH, bytes(flash))
                uc.mem_map(RAM, 20 * 1024)
                uc.mem_map(0x40000000, 0x30000)
                uc.mem_map(0xE000E000, 0x1000)
                uc.mem_map(0xE0042000, 0x1000)
                stack, reset = struct.unpack("<II", flash[:8])
                uc.reg_write(UC_ARM_REG_MSP, stack)
                uc.reg_write(UC_ARM_REG_SP, stack)
                uc.emu_start(reset, hal_init, timeout=30_000_000)
                self.assertEqual(uc.reg_read(UC_ARM_REG_PC), hal_init)
                self.assertEqual(struct.unpack("<I", uc.mem_read(0xE000ED08, 4))[0], address)


if __name__ == "__main__":
    unittest.main()
