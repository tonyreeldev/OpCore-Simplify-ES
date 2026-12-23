"""Readers for the containers Apple ships macOS installers in: xar, pbzx/cpio, UDIF (.dmg) and HFS+.

Standard library only, and everything is read lazily: an 18 GB InstallAssistant.pkg never has to be unpacked.
"""
import bisect
import bz2
import io
import lzma
import plistlib
import struct
import xml.etree.ElementTree as ElementTree
import zlib

SECTOR = 512


class ImageError(RuntimeError):
    pass


class Window(io.RawIOBase):
    """Seekable read-only view over anything with a read_at(offset, size) callable."""

    def __init__(self, read_at, size):
        super().__init__()
        self._read_at, self.size, self._pos = read_at, size, 0

    def readable(self):
        return True

    def seekable(self):
        return True

    def tell(self):
        return self._pos

    def seek(self, offset, whence=0):
        self._pos = max(0, offset + (0, self._pos, self.size)[whence])
        return self._pos

    def readinto(self, buffer):
        data = self.read_at(self._pos, len(buffer))
        buffer[:len(data)] = data
        self._pos += len(data)
        return len(data)

    def read_at(self, offset, size):
        size = max(0, min(size, self.size - offset))
        if not size:
            return b""
        data = self._read_at(offset, size)
        if len(data) != size:
            raise ImageError("Lectura incompleta: el archivo está dañado o cortado.")
        return data


def file_window(f, offset=0, size=None):
    """Window over an open binary file."""
    if size is None:
        size = f.seek(0, 2) - offset

    def read_at(position, count):
        f.seek(offset + position)
        return f.read(count)
    return Window(read_at, size)


def sub_window(parent, offset, size):
    if offset < 0 or size < 0 or offset + size > parent.size:
        raise ImageError("El contenido apunta fuera del archivo.")
    return Window(lambda position, count: parent.read_at(offset + position, count), size)


def xar_members(window):
    """{path: (Window, encoding)} of a xar archive (.pkg)."""
    magic, header_size, _, toc_size, _, _ = struct.unpack(">4sHHQQI", window.read_at(0, 28))
    if magic != b"xar!":
        raise ImageError("No es un paquete .pkg de Apple.")
    toc = ElementTree.fromstring(zlib.decompress(window.read_at(header_size, toc_size))).find("toc")
    heap = header_size + toc_size
    members = {}

    def walk(node, prefix):
        for entry in node.findall("file"):
            path = prefix + entry.findtext("name")
            data = entry.find("data")
            if data is not None:
                encoding = data.find("encoding").get("style")
                members[path] = (sub_window(window, heap + int(data.findtext("offset")), int(data.findtext("length"))), encoding)
            walk(entry, path + "/")
    walk(toc, "")
    return members


def pbzx_chunks(stream):
    """Decompressed pieces of a pbzx stream (anything with read)."""
    if _read_exactly(stream, 12)[:4] != b"pbzx":
        raise ImageError("Se esperaba un contenido en formato pbzx.")
    while True:
        head = stream.read(16)
        if not head:
            return
        _, size = struct.unpack(">QQ", head)
        chunk = _read_exactly(stream, size)
        yield lzma.decompress(chunk) if chunk[:6] == b"\xfd7zXZ\0" else chunk


def _read_exactly(stream, size):
    data = stream.read(size)
    while len(data) < size:
        more = stream.read(size - len(data))
        if not more:
            raise ImageError("Contenido cortado.")
        data += more
    return data


def payload_data(window):
    """The cpio archive in a package's Payload: pbzx since Ventura, gzip before."""
    window.seek(0)
    if window.read_at(0, 4) == b"pbzx":
        return b"".join(pbzx_chunks(window))
    return zlib.decompress(window.read_at(0, window.size), 47)


def bxdiff_replacement(stream):
    """(size, sha1, chunks) of a BXDIFF50 patch that carries the whole file, as Apple ships BaseSystem.dmg."""
    magic, _, size, control, extra = struct.unpack("<8sQQQQ", _read_exactly(stream, 40))
    digest = _read_exactly(stream, 20)
    if magic != b"BXDIFF50" or control:
        raise ImageError("El sistema base viene como un parche que no se sabe aplicar.")
    return size, digest.hex(), pbzx_chunks(stream)


def cpio_entries(data):
    """Yields (path, mode, content) from an 'odc' cpio archive."""
    position = 0
    while True:
        if data[position:position + 6] != b"070707":
            raise ImageError("Payload con un formato cpio inesperado.")
        mode = int(data[position + 18:position + 24], 8)
        name_size = int(data[position + 59:position + 65], 8)
        size = int(data[position + 65:position + 76], 8)
        start = position + 76 + name_size
        name = data[position + 76:start - 1].decode("utf-8")
        position = start + size
        if name == "TRAILER!!!":
            return
        yield name, mode, data[start:position]


def lzfse_unsupported(_):
    raise ImageError("La imagen usa LZFSE, que no se puede leer aquí.")


DECODERS = {
    0x80000005: zlib.decompress,
    0x80000006: bz2.decompress,
    0x80000007: lzfse_unsupported,
    0x80000008: lzma.decompress,
}


def udif_partitions(window):
    """[(name, Window)] of a .dmg."""
    koly = window.read_at(window.size - SECTOR, SECTOR)
    if koly[:4] != b"koly":
        raise ImageError("No es una imagen .dmg.")
    data_offset, = struct.unpack_from(">Q", koly, 24)
    xml_offset, xml_size = struct.unpack_from(">QQ", koly, 216)
    tables = plistlib.loads(window.read_at(xml_offset, xml_size))["resource-fork"]["blkx"]
    return [(table["Name"], _udif_partition(window, data_offset, table["Data"])) for table in tables]


def _udif_partition(window, data_offset, table):
    sectors, table_offset = struct.unpack_from(">QQ", table, 16)
    count, = struct.unpack_from(">I", table, 200)
    runs = []
    for index in range(count):
        kind, _, first, length, offset, size = struct.unpack_from(">IIQQQQ", table, 204 + index * 40)
        if kind in (0x7FFFFFFE, 0xFFFFFFFF) or not length:
            continue
        runs.append((first * SECTOR, length * SECTOR, kind, data_offset + table_offset + offset, size))
    starts = [run[0] for run in runs]
    cache = {}

    def read_at(position, size):
        out = bytearray()
        while size:
            index = bisect.bisect_right(starts, position) - 1
            if index < 0:
                raise ImageError("Imagen .dmg con huecos.")
            start, length, kind, offset, stored = runs[index]
            inside = position - start
            take = min(size, length - inside)
            if take <= 0:
                raise ImageError("Imagen .dmg con huecos.")
            if kind in (0, 2):
                out += bytes(take)
            elif kind == 1:
                out += window.read_at(offset + inside, take)
            elif kind in DECODERS:
                if index not in cache:
                    if len(cache) >= 8:
                        cache.pop(next(iter(cache)))
                    cache[index] = DECODERS[kind](window.read_at(offset, stored))
                out += cache[index][inside:inside + take]
            else:
                raise ImageError("Compresión .dmg desconocida: {:#x}".format(kind))
            position += take
            size -= take
        return bytes(out)
    return Window(read_at, sectors * SECTOR)


class HFSPlus:
    """Read-only HFS+ volume: just enough to list files and read their data forks."""

    def __init__(self, window):
        self.window = window
        header = window.read_at(1024, 512)
        if header[:2] not in (b"H+", b"HX"):
            raise ImageError("La partición no es HFS+.")
        self.block_size, = struct.unpack_from(">I", header, 40)
        self._extents_file = self._fork(header[192:272], None)
        self._overflow = {}
        for key, record in self._leaves(self._extents_file):
            fork, _, file_id, start = struct.unpack_from(">BBII", key, 0)
            if fork == 0:
                self._overflow.setdefault(file_id, {})[start] = self._extents(record)
        self.entries = {}
        self._load(self._fork(header[272:352], 4))

    @staticmethod
    def _extents(data):
        return [pair for pair in struct.iter_unpack(">II", data[:64]) if pair[1]]

    def _fork(self, data, file_id):
        size, _, blocks = struct.unpack_from(">QII", data, 0)
        extents = self._extents(data[16:80])
        have = sum(count for _, count in extents)
        while have < blocks:
            more = self._overflow.get(file_id, {}).get(have) if file_id is not None else None
            if not more:
                raise ImageError("Archivo HFS+ con extensiones incompletas.")
            extents += more
            have += sum(count for _, count in more)
        starts, total = [], 0
        for _, count in extents:
            starts.append(total)
            total += count * self.block_size

        def read_at(position, count):
            out = []
            while count:
                index = bisect.bisect_right(starts, position) - 1
                inside = position - starts[index]
                take = min(count, extents[index][1] * self.block_size - inside)
                out.append(self.window.read_at(extents[index][0] * self.block_size + inside, take))
                position += take
                count -= take
            return b"".join(out)
        return Window(read_at, size)

    @staticmethod
    def _leaves(tree):
        """(key, record) of every leaf record of a B-tree."""
        if not tree.size:
            return
        head = tree.read_at(0, 512)
        node, = struct.unpack_from(">I", head, 24)
        node_size, = struct.unpack_from(">H", head, 32)
        while node:
            data = tree.read_at(node * node_size, node_size)
            following, _, kind, _, count = struct.unpack_from(">IIbBH", data, 0)
            if kind != -1:
                raise ImageError("Árbol HFS+ dañado.")
            offsets = struct.unpack(">{}H".format(count + 1), data[node_size - 2 * (count + 1):])[::-1]
            for index in range(count):
                start, end = offsets[index], offsets[index + 1]
                key_size, = struct.unpack_from(">H", data, start)
                yield data[start + 2:start + 2 + key_size], data[start + 2 + key_size:end]
            node = following

    def _load(self, catalog):
        folders, items = {}, []
        for key, record in self._leaves(catalog):
            kind, = struct.unpack_from(">h", record, 0)
            if kind not in (1, 2):
                continue
            parent, length = struct.unpack_from(">IH", key, 0)
            name = key[6:6 + length * 2].decode("utf-16-be")
            file_id, = struct.unpack_from(">I", record, 8)
            mode, = struct.unpack_from(">H", record, 42)
            if kind == 1:
                folders[file_id] = (parent, name)
            items.append((parent, name, kind, file_id, mode, record))

        def path(parent):
            parts = []
            while parent != 2 and parent in folders:
                parent, name = folders[parent]
                parts.append(name)
            return "/".join(reversed(parts))
        for parent, name, kind, file_id, mode, record in items:
            if parent == 1:
                self.name = name
                continue
            prefix = path(parent)
            self.entries[prefix + "/" + name if prefix else name] = (kind == 1, mode, file_id, record)

    def open(self, path):
        entry = self.entries.get(path)
        if not entry or entry[0]:
            raise ImageError("No está {} en la imagen.".format(path))
        return self._fork(entry[3][88:168], entry[2])
