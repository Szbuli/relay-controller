#!/usr/bin/env python3
"""Updates the firmware of a device over CAN. Runs on the gateway, needs only Python 3.7 or newer.

  can_ota.py info alarm-controller 5               show the firmware version of alarm controller 5
  can_ota.py update 5 alarm-controller-1.1.0.ota   install a package on alarm controller 5
"""

import argparse
import errno
import json
import socket
import struct
import sys
import time
import zipfile
import zlib

# Devices of different types can have the same device ID, so each type has its own topic IDs
FIRST_TOPIC_ID = {1: 300, 2: 310}
DEVICE_TYPES = {"alarm-controller": 1, "relay-controller": 2}
COMMAND_TOPIC, DATA_TOPIC, REPLY_TOPIC = 0, 1, 2
INFO, BEGIN, RESYNC, END, RESTART, CONFIRM = 1, 2, 3, 4, 5, 6
BLOCK = 16
BLOCK_SIZE = 256
STATUS = {
    1: "the package is for another type of device",
    2: "wrong image size",
    3: "the running firmware is not confirmed yet, try again in two minutes",
    4: "no update is in progress",
    5: "flash error",
    6: "the received image is damaged",
}


class OtaError(Exception):
    pass


class CanBus:
    FRAME = struct.Struct("=IB3x8s")

    def __init__(self, interface, device_type, device):
        self.first_topic = FIRST_TOPIC_ID[device_type]
        self.device = device
        self.socket = socket.socket(socket.AF_CAN, socket.SOCK_RAW, socket.CAN_RAW)
        # mqtt-gateway should not see the frames of the update
        self.socket.setsockopt(socket.SOL_CAN_RAW, socket.CAN_RAW_LOOPBACK, 0)
        self.socket.setsockopt(socket.SOL_CAN_RAW, socket.CAN_RAW_FILTER, struct.pack(
            "=II", self.can_id(REPLY_TOPIC), socket.CAN_EFF_FLAG | socket.CAN_RTR_FLAG | socket.CAN_EFF_MASK))
        self.socket.bind((interface,))

    def can_id(self, topic):
        return (self.first_topic + topic) << 16 | self.device | socket.CAN_EFF_FLAG

    def send(self, topic, data):
        frame = self.FRAME.pack(self.can_id(topic), len(data), data.ljust(8, b"\0"))
        deadline = time.monotonic() + 2
        while True:
            try:
                self.socket.send(frame)
                return
            except OSError as error:
                if error.errno != errno.ENOBUFS or time.monotonic() > deadline:
                    raise
                time.sleep(0.005)

    def receive(self, timeout):
        self.socket.settimeout(max(timeout, 0.001))
        try:
            _, length, data = self.FRAME.unpack(self.socket.recv(self.FRAME.size))
            return data[:length]
        except socket.timeout:
            return None


class Updater:
    def __init__(self, bus, clock=time, log=print):
        self.bus = bus
        self.clock = clock
        self.log = log

    def wait_reply(self, command, timeout):
        deadline = self.clock.monotonic() + timeout
        while True:
            reply = self.bus.receive(deadline - self.clock.monotonic())
            if reply is None:
                if self.clock.monotonic() >= deadline:
                    return None
            elif len(reply) >= 2 and reply[0] == command:
                return reply

    def command(self, command, payload=b"", timeout=1.0, attempts=5):
        for _ in range(attempts):
            self.bus.send(COMMAND_TOPIC, bytes([command]) + payload)
            reply = self.wait_reply(command, timeout)
            if reply is not None:
                if reply[1] != 0:
                    raise OtaError(STATUS.get(reply[1], f"error {reply[1]}"))
                return reply
        raise OtaError("the device does not answer")

    def info(self, attempts=5):
        reply = self.command(INFO, attempts=attempts)
        if len(reply) != 8:
            raise OtaError("unexpected answer")
        return {"device_type": reply[2], "slot": reply[3], "trial": bool(reply[4]),
                "version": ".".join(map(str, reply[5:8]))}

    def send_image(self, image):
        offset = 0
        failures = 0
        shown = -1
        while offset < len(image):
            block = image[offset:offset + BLOCK_SIZE]
            for number, start in enumerate(range(0, len(block), 7)):
                self.bus.send(DATA_TOPIC, bytes([number]) + block[start:start + 7])
            reply = self.wait_reply(BLOCK, 0.5)
            if reply is not None and reply[1] != 0:
                raise OtaError(STATUS.get(reply[1], f"error {reply[1]}"))
            if reply is not None and len(reply) == 4:
                new_offset = struct.unpack("<H", reply[2:4])[0]
            else:
                new_offset = struct.unpack("<H", self.command(RESYNC)[2:4])[0]
            if new_offset > offset:
                failures = 0
            else:
                failures += 1
                if failures > 10:
                    raise OtaError("the transfer does not progress")
            offset = new_offset
            percent = offset * 100 // len(image)
            if percent // 10 != shown:
                shown = percent // 10
                self.log(f"  {percent}%")

    def update(self, manifest, images, soak=20):
        before = self.info()
        if before["device_type"] != manifest["deviceType"]:
            raise OtaError(STATUS[1])
        if before["trial"]:
            raise OtaError(STATUS[3])
        target = 1 - before["slot"]
        image = images[target]
        self.log(f"Running version {before['version']}, sending {manifest['version']} ({len(image)} bytes)")

        self.command(BEGIN, struct.pack("<BHI", manifest["deviceType"], len(image), zlib.crc32(image)))
        self.send_image(image)
        self.command(END, timeout=2)

        self.log("Restarting the device")
        # Never repeat RESTART without knowing which firmware runs: a second restart
        # would end the trial of the new one.
        self.bus.send(COMMAND_TOPIC, bytes([RESTART]))
        sent = answered = self.clock.monotonic()
        deadline = sent + 45
        after = None
        while True:
            self.clock.sleep(1)
            if after and after["slot"] != target and self.clock.monotonic() > sent + 10:
                self.bus.send(COMMAND_TOPIC, bytes([RESTART]))
                sent = self.clock.monotonic()
            try:
                after = self.info(attempts=1)
                if after["slot"] == target:
                    break
                # a planned restart is much shorter, this was the watchdog
                if self.clock.monotonic() > answered + 15:
                    deadline = 0
                answered = self.clock.monotonic()
            except OtaError:
                after = None
            if self.clock.monotonic() > deadline:
                if after:
                    raise OtaError(f"the new firmware did not start, version {after['version']} is running")
                raise OtaError("the device does not answer after the restart. "
                               "It returns to the previous version within two minutes.")

        self.log(f"Version {after['version']} is running, watching it for {soak} seconds")
        for _ in range(soak):
            self.clock.sleep(1)
            if self.info(attempts=3)["slot"] != target:
                raise OtaError("the new firmware failed, the device returned to the previous version")
        self.command(CONFIRM)
        after = self.info()
        if after["slot"] != target or after["trial"]:
            raise OtaError("the new firmware could not be confirmed")
        self.log(f"Done, version {after['version']} is installed")


def read_package(path):
    with zipfile.ZipFile(path) as package:
        return json.loads(package.read("manifest.json")), [package.read("slot_a.bin"), package.read("slot_b.bin")]


def device_id(text):
    value = int(text)
    if not 1 <= value <= 65534:
        raise argparse.ArgumentTypeError("must be from 1 to 65534")
    return value


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--interface", default="can0", help="default: can0")
    commands = parser.add_subparsers(dest="command", required=True)
    info = commands.add_parser("info", help="show the running firmware")
    info.add_argument("type", choices=DEVICE_TYPES)
    info.add_argument("device", type=device_id)
    update = commands.add_parser("update", help="install a package")
    update.add_argument("device", type=device_id)
    update.add_argument("package")
    arguments = parser.parse_args()

    try:
        if arguments.command == "info":
            result = Updater(CanBus(arguments.interface, DEVICE_TYPES[arguments.type], arguments.device)).info()
            print(f"version {result['version']}, slot {'AB'[result['slot']]}" + (", on trial" if result["trial"] else ""))
        else:
            manifest, images = read_package(arguments.package)
            Updater(CanBus(arguments.interface, manifest["deviceType"], arguments.device)).update(manifest, images)
    except (OtaError, OSError, KeyError, zipfile.BadZipFile) as error:
        sys.exit(f"Error: {error}")


if __name__ == "__main__":
    main()
