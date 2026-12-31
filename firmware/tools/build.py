#!/usr/bin/env python3
"""Builds the release files of the relay controller into firmware/build.

relay-controller-<version>.hex  bootloader and firmware, for the first flashing with an ST-LINK
relay-controller-<version>.ota  update package for can_ota.py
"""

import argparse
import concurrent.futures
import json
import os
import pathlib
import re
import shutil
import struct
import subprocess
import sys
import zipfile
import zlib

FIRMWARE = pathlib.Path(__file__).resolve().parent.parent
APP = FIRMWARE / "bluepill-can-relay-controller"
BUILD = FIRMWARE / "build"

# Repeats Inc/ota/ota_flash.h
BOOTLOADER = 0x08000000
BOOTLOADER_SIZE = 4 * 1024
SLOTS = {"a": 0x08001000, "b": 0x08008800}
IMAGE_MAX_SIZE = 30 * 1024 - 32
TRAILER_MAGIC = 0x3141544F

CPU = ["-mcpu=cortex-m3", "-mthumb", "-mfloat-abi=soft"]
CFLAGS = CPU + ["--specs=nano.specs", "-std=gnu11", "-ffunction-sections", "-fdata-sections", "-Wall",
                "-DUSE_HAL_DRIVER", "-DSTM32F103xB"]
SOURCE_FLAGS = {"port.c": ["-Wno-int-conversion"]}  # see CMakeLists.txt


def find_toolchain(path):
    if path:
        return pathlib.Path(path)
    pinned = json.loads((APP / ".settings/bundles.store.json").read_text())["bundles"]
    version = next(bundle["version"] for bundle in pinned if bundle["name"] == "gnu-tools-for-stm32")
    bundles = os.environ.get("CUBE_BUNDLE_PATH") or os.path.expandvars("%LOCALAPPDATA%/stm32cube/bundles")
    installed = pathlib.Path(bundles) / "gnu-tools-for-stm32" / version / "bin"
    if installed.is_dir():
        return installed
    compiler = shutil.which("arm-none-eabi-gcc")
    if compiler:
        return pathlib.Path(compiler).parent
    sys.exit(f"gnu-tools-for-stm32 {version} not found. Open the project in VS Code with the STM32 extension, "
             "or give the directory of arm-none-eabi-gcc with --toolchain.")


def run(command):
    result = subprocess.run([str(part) for part in command], capture_output=True, text=True)
    if result.returncode != 0:
        sys.exit(result.stderr or result.stdout)
    return result


def compile_all(gcc, sources, includes, optimization, directory):
    directory.mkdir(parents=True, exist_ok=True)
    include_flags = [f"-I{include}" for include in includes]

    def compile_one(source):
        target = directory / ("_".join(source.relative_to(FIRMWARE).parts) + ".o")
        language = ["-x", "assembler-with-cpp"] if source.suffix == ".s" else []
        result = run([gcc, *CFLAGS, optimization, *include_flags, *language,
                      *SOURCE_FLAGS.get(source.name, []), "-c", source, "-o", target])
        if source.is_relative_to(APP / "Src") and result.stderr:
            print(result.stderr, end="")
        return target

    with concurrent.futures.ThreadPoolExecutor(os.cpu_count()) as pool:
        return list(pool.map(compile_one, sources))


def link(tools, objects, script, name, flags):
    elf = BUILD / f"{name}.elf"
    binary = BUILD / f"{name}.bin"
    run([tools / "arm-none-eabi-gcc", *CPU, *objects, f"-T{script}", "-Wl,--gc-sections", "-static", *flags,
         f"-Wl,-Map={BUILD / name}.map", "-o", elf])
    run([tools / "arm-none-eabi-objcopy", "-O", "binary", elf, binary])
    data = binary.read_bytes()
    return data + b"\xff" * (-len(data) % 4)


def confirmed_trailer(image):
    return struct.pack("<IIIIHH", TRAILER_MAGIC, len(image), zlib.crc32(image), 1, 0, 0) + b"\xff" * 12


def intel_hex(segments):
    lines = []

    def record(address, kind, data):
        body = struct.pack(">BHB", len(data), address, kind) + data
        lines.append(":" + (body + bytes([-sum(body) & 0xFF])).hex().upper())

    for start, data in segments:
        upper = None
        for position in range(0, len(data), 16):
            address = start + position
            if address >> 16 != upper:
                upper = address >> 16
                record(0, 4, struct.pack(">H", upper))
            record(address & 0xFFFF, 0, data[position:position + 16])
    record(0, 1, b"")
    return "\n".join(lines) + "\n"


def read_define(name):
    text = (APP / "Inc/config/home_config.h").read_text(encoding="utf-8", errors="replace")
    return int(re.search(rf"#define\s+{name}\s+(\d+)", text).group(1))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--toolchain", help="directory of arm-none-eabi-gcc")
    parser.add_argument("--optimization", default="-Os", help="default: -Os")
    arguments = parser.parse_args()

    tools = find_toolchain(arguments.toolchain)
    gcc = tools / "arm-none-eabi-gcc"
    folders = [APP / "Inc", APP / "Src", APP / "Drivers", APP / "Middlewares"]
    sources = sorted(path for folder in folders for path in folder.rglob("*") if path.suffix in (".c", ".s"))
    sources.append(APP / "startup_stm32f103xb.s")
    includes = sorted({path.parent for folder in folders for path in folder.rglob("*.h")} | {APP / "Inc"})

    BUILD.mkdir(exist_ok=True)
    objects = compile_all(gcc, sources, includes, arguments.optimization, BUILD / "app")
    images = {}
    for slot, address in SLOTS.items():
        images[slot] = link(tools, objects, APP / "slot.ld", f"relay-controller-slot-{slot}",
                            ["--specs=nosys.specs", "--specs=nano.specs", f"-Wl,--defsym=__slot_origin__={address:#x}",
                             "-Wl,--start-group", "-lc", "-lm", "-Wl,--end-group"])

    bootloader_sources = [FIRMWARE / "bootloader/main.c", APP / "Src/ota/ota_flash.c"]
    bootloader_objects = compile_all(gcc, bootloader_sources, includes, "-Os", BUILD / "bootloader")
    bootloader = link(tools, bootloader_objects, FIRMWARE / "bootloader/bootloader.ld", "bootloader",
                      ["-nostartfiles", "--specs=nosys.specs", "--specs=nano.specs"])

    version = ".".join(str(read_define(f"VERSION_{part}")) for part in ("MAJOR", "MINOR", "PATCH"))
    name = BUILD / f"relay-controller-{version}"
    manifest = {"name": "relay-controller", "version": version,
                "deviceType": read_define("DEVICE_TYPE_ID_RELAY_CONTROLLER")}
    with zipfile.ZipFile(f"{name}.ota", "w", zipfile.ZIP_DEFLATED) as package:
        package.writestr("manifest.json", json.dumps(manifest, indent=2))
        for slot, image in images.items():
            package.writestr(f"slot_{slot}.bin", image)

    image = images["a"]
    pathlib.Path(f"{name}.hex").write_text(intel_hex([
        (BOOTLOADER, bootloader), (SLOTS["a"], image), (SLOTS["a"] + IMAGE_MAX_SIZE, confirmed_trailer(image))]))

    print(f"bootloader: {len(bootloader)} of {BOOTLOADER_SIZE} bytes")
    largest = max(len(image) for image in images.values())
    print(f"firmware:   {largest} of {IMAGE_MAX_SIZE} bytes, {IMAGE_MAX_SIZE - largest} free")
    print(f"created {name}.hex and {name.name}.ota")


if __name__ == "__main__":
    main()
