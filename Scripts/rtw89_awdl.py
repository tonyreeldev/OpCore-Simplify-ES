"""Stops AirPort_RTW89 from creating awdl0 (AirDrop) on the cards that cannot run it.

On the RTL8851BE and RTL8852AE the kext attaches awdl0, finds out that the chip has no channel contexts and detaches
it while holding the Wi-Fi work loop. IOKit's termination thread wants the same lock, so macOS deadlocks: the boot or
the shutdown hangs and USB drives never show up. Refusing the request at the start avoids the attach.
"""
import os
import struct

from Scripts.datasets import pci_data

FRONT = os.path.join("Contents", "PlugIns", "AirPortRTW89Front.kext", "Contents", "MacOS", "AirPortRTW89Front")
BRIDGE = "OwlyAirLinkBridge"  # AirDrop only, and it needs awdl0
SYMBOL = b"owlyRequestAWDLCreate"
PROLOGUE = bytes.fromhex("554889e54157")
REFUSE = bytes.fromhex("b8c70200e0c3")  # mov eax, kIOReturnUnsupported; ret
# The version that was tested with this change on an RTL8852AE.
DOWNLOAD = {
    "id": 848776220,
    "url": "https://github.com/FranciumOS-org/AirPort_RTW89/releases/download/v0.8.0-BETA/AirPort_RTW89-0.8.0.zip",
    "sha256": "4660ca97301f23fc40654d93bee4aaf2605b743a964a46e3091b3a798bdade5c",
}


def is_needed(hardware_report):
    return any(device.get("Device ID") in pci_data.rtw89NoAWDLIDs
               for device in hardware_report.get("Network", {}).values())


def patch(data):
    """The front's executable with the awdl0 request refused, or None if it has no such request."""
    try:
        if data[:4] != b"\xcf\xfa\xed\xfe":
            raise ValueError("not a 64-bit Mach-O")
        segments, symtab, relocations = [], None, []
        at = 32
        for _ in range(struct.unpack_from("<I", data, 16)[0]):
            command, size = struct.unpack_from("<II", data, at)
            if command == 0x19:  # LC_SEGMENT_64
                segments.append(struct.unpack_from("<4Q", data, at + 24))
            elif command == 0x2:  # LC_SYMTAB
                symtab = struct.unpack_from("<4I", data, at + 8)
            elif command == 0xB:  # LC_DYSYMTAB
                external, external_count, local, local_count = struct.unpack_from("<4I", data, at + 64)
                for table, count in ((external, external_count), (local, local_count)):
                    relocations.extend(struct.unpack_from("<i", data, table + 8 * i)[0] for i in range(count))
            at += size

        address = None
        symbols, count, strings, _ = symtab
        for i in range(count):
            name, _, section, _, value = struct.unpack_from("<IBBHQ", data, symbols + 16 * i)
            if section and SYMBOL in data[strings + name:data.index(b"\0", strings + name)]:
                address = value
                break
        if address is None:
            return None

        offset = next(file_offset + address - start for start, _, file_offset, file_size in segments
                      if start <= address < start + file_size)
    except (struct.error, StopIteration, TypeError) as error:
        raise ValueError("unexpected Mach-O layout") from error

    end = offset + len(REFUSE)
    if data[offset:end] == REFUSE:
        return data
    if data[offset:end] != PROLOGUE or any(address - 8 < r < address + len(REFUSE) for r in relocations):
        raise ValueError("unexpected code in {}".format(SYMBOL.decode()))
    return data[:offset] + REFUSE + data[end:]


def patch_kext(kext_path):
    path = os.path.join(kext_path, FRONT)
    try:
        with open(path, "rb") as file:
            original = file.read()
        patched = patch(original)
        if patched is not None and patched != original:
            with open(path, "wb") as file:
                file.write(patched)
    except (OSError, ValueError) as error:
        # Without the change macOS would hang, so it is better not to produce the EFI.
        raise RuntimeError("Could not disable AirDrop in AirPort_RTW89 for this Wi-Fi card: {}".format(error)) from error
