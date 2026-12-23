"""Writes a finished HFS+ volume in one sequential pass.

Windows cannot create HFS+, the file system Apple's own installer USB uses. The whole tree is known beforehand, so
every file gets a single extent and nothing has to be updated afterwards. Names must be ASCII (Apple's are): the
catalog is sorted case-insensitively, and that order is only trivial for ASCII.
"""
import os
import struct
import time

BLOCK = 4096
NODE = 8192
MAC_EPOCH = 2082844800
ROOT_ID = 2
FIRST_ID = 16
DIRECTORY, REGULAR, SYMLINK = 0o040000, 0o100000, 0o120000


def blocks_for(size):
    return (size + BLOCK - 1) // BLOCK


class Node:
    def __init__(self, name, mode, size=0, chunks=None):
        self.name, self.mode, self.size, self.chunks = name, mode, size, chunks
        self.children = {}
        self.id = self.parent_id = self.start = 0

    @property
    def is_dir(self):
        return self.mode & 0o170000 == DIRECTORY


class Volume:
    def __init__(self, name):
        self.root = Node(name, DIRECTORY | 0o755)
        self.bless = None

    def _folder(self, parts):
        node = self.root
        for part in parts:
            node = node.children.setdefault(part.lower(), Node(self._name(part), DIRECTORY | 0o755))
            if not node.is_dir:
                raise ValueError("{} no es una carpeta".format(part))
        return node

    @staticmethod
    def _name(name):
        if not name or len(name) > 255 or not name.isascii() or "/" in name or ":" in name:
            raise ValueError("Nombre no admitido en HFS+: {!r}".format(name))
        return name

    @staticmethod
    def _split(path):
        parts = [part for part in path.split("/") if part and part != "."]
        if ".." in parts:
            raise ValueError("Ruta no admitida: {}".format(path))
        return parts

    def add_dir(self, path, mode=0o755):
        self._folder(self._split(path)).mode = DIRECTORY | (mode & 0o7777)

    def add_file(self, path, size, chunks, mode=0o644):
        """chunks() must return an iterable of bytes adding up to size."""
        self._add(path, Node("", REGULAR | (mode & 0o7777), size, chunks))

    def add_bytes(self, path, data, mode=0o644):
        self.add_file(path, len(data), lambda: (data,), mode)

    def add_symlink(self, path, target):
        data = target if isinstance(target, bytes) else target.encode()
        self._add(path, Node("", SYMLINK | 0o755, len(data), lambda: (data,)))

    def _add(self, path, node):
        *folder, name = self._split(path)
        node.name = self._name(name)
        siblings = self._folder(folder).children
        if name.lower() in siblings:
            raise ValueError("Archivo repetido: {}".format(path))
        siblings[name.lower()] = node

    def find(self, path):
        node = self.root
        for part in self._split(path):
            node = node.children[part.lower()]
        return node

    def set_boot_file(self, path):
        self.bless = path

    # Layout

    def _walk(self):
        """Folders before their contents; children in catalog order."""
        pending = [self.root]
        while pending:
            node = pending.pop(0)
            yield node
            pending.extend(node.children[key] for key in sorted(node.children))

    def _number(self):
        self.root.id, self.root.parent_id = ROOT_ID, 1
        following = FIRST_ID
        nodes = list(self._walk())
        for node in nodes:
            if node is not self.root:
                node.id = following
                following += 1
            for child in node.children.values():
                child.parent_id = node.id
        return nodes, following

    def data_size(self):
        """Bytes needed for the files plus generous room for the metadata."""
        files = sum(blocks_for(node.size) for node in self._walk() if not node.is_dir) * BLOCK
        return files + files // 16384 + 32 * 1024 ** 2

    def write(self, out, size, progress=None, now=None):
        """Writes the volume to out (positioned at its start), filling exactly size bytes of layout.

        Only whole, 4 KiB aligned blocks are written, so out may be a raw disk. Free space is skipped, not written.
        """
        stamp = int(now or time.time()) + MAC_EPOCH
        total = size // BLOCK
        if size % BLOCK:
            raise ValueError("El tamaño del volumen debe ser múltiplo de {}.".format(BLOCK))
        nodes, next_id = self._number()
        base = out.tell()

        # Block 0 holds the boot blocks and the volume header; then bitmap, extents tree, catalog and the files.
        bitmap_start, bitmap_blocks = 1, blocks_for((total + 7) // 8)
        extents_start, extents_blocks = bitmap_start + bitmap_blocks, NODE // BLOCK
        catalog_start = extents_start + extents_blocks
        catalog_blocks = len(self._catalog(nodes, stamp)) // BLOCK  # its size does not depend on the file positions
        cursor = first_data = catalog_start + catalog_blocks
        files = [node for node in nodes if not node.is_dir]
        for node in files:
            node.start = cursor if node.size else 0
            cursor += blocks_for(node.size)
        if cursor > total - 1:
            raise ValueError("No cabe: hacen falta {} bytes y la partición tiene {}.".format((cursor + 1) * BLOCK, size))
        catalog = self._catalog(nodes, stamp)

        bitmap = bytearray(bitmap_blocks * BLOCK)
        bitmap[:cursor // 8] = b"\xff" * (cursor // 8)
        used_tail = list(range(cursor // 8 * 8, cursor)) + [total - 1]
        # Bits past the end of the volume stay clear, as newfs_hfs leaves them.
        for block in used_tail:
            bitmap[block // 8] |= 0x80 >> (block % 8)
        used = cursor + 1

        def fork(length, start, count):
            return struct.pack(">QIIII", length, count * BLOCK, count, start, count) + bytes(56)
        finder = [0] * 8
        if self.bless:
            boot = self.find(self.bless)
            finder[0] = finder[5] = boot.parent_id
            finder[1] = boot.id
        finder[6], finder[7] = struct.unpack(">II", os.urandom(8))
        header = self._header(stamp, len(files), len(nodes) - len(files) - 1, total, total - used, cursor, next_id, finder)
        header += fork(len(bitmap), bitmap_start, bitmap_blocks)
        header += fork(extents_blocks * BLOCK, extents_start, extents_blocks)
        header += fork(len(catalog), catalog_start, catalog_blocks)
        header += bytes(160)
        assert len(header) == 512

        # The first block goes last: until everything else is in place the partition is not a valid volume.
        out.seek(base)
        out.write(bytes(BLOCK))
        out.write(bytes(bitmap))
        out.write(self._tree([], 10, 2))
        out.write(catalog)
        assert out.tell() == base + first_data * BLOCK
        done, amount = 0, max(1, (cursor - first_data) * BLOCK)
        writer = _BlockWriter(out)
        for node in files:
            written = 0
            for chunk in node.chunks() if node.size else ():
                writer.write(chunk)
                written += len(chunk)
                done += len(chunk)
                if progress:
                    progress(min(done, amount), amount)
            if written != node.size:
                raise ValueError("{}: se esperaban {} bytes y hay {}.".format(node.name, node.size, written))
            writer.align()
        writer.flush()
        out.seek(base + (total - 1) * BLOCK)
        out.write(bytes(BLOCK - 1024) + header + bytes(512))
        out.seek(base)
        out.write(bytes(1024) + header + bytes(BLOCK - 1536))
        return files

    @staticmethod
    def _header(stamp, files, folders, total, free, cursor, next_id, finder):
        return (
            struct.pack(">2sHI4sI", b"H+", 4, 1 << 8, b"10.0", 0)
            + struct.pack(">4I", stamp, stamp, 0, stamp)
            + struct.pack(">5I", files, folders, BLOCK, total, free)
            + struct.pack(">5I", cursor, 65536, 65536, next_id, 1)
            + struct.pack(">Q", 1)
            + struct.pack(">8I", *finder)
        )

    # Catalog

    @staticmethod
    def _key(parent_id, name):
        text = name.encode("utf-16-be")
        return struct.pack(">HIH", 6 + len(text), parent_id, len(name)) + text

    def _catalog(self, nodes, stamp):
        records = []
        for node in nodes:
            thread = struct.pack(">hhI", 3 if node.is_dir else 4, 0, node.parent_id) + self._key(0, node.name)[6:]
            records.append(((node.id, ""), self._key(node.id, ""), thread))
            permissions = struct.pack(">IIBBHI", 0, 0, 0, 0, node.mode, 0 if node.is_dir else 1)
            dates = struct.pack(">5I", stamp, stamp, stamp, stamp, 0)
            if node.is_dir:
                record = struct.pack(">hHII", 1, 0, len(node.children), node.id) + dates + permissions + bytes(40)
            else:
                kind = b"slnkrhap" if node.mode & 0o170000 == SYMLINK else bytes(8)
                count = blocks_for(node.size)
                record = struct.pack(">hHII", 2, 2, 0, node.id) + dates + permissions + kind + bytes(32)
                record += struct.pack(">QIIII", node.size, 0, count, node.start, count) + bytes(56) + bytes(80)
            records.append(((node.parent_id, node.name.lower()), self._key(node.parent_id, node.name), record))
        records.sort(key=lambda entry: entry[0])
        return self._tree([(key, record) for _, key, record in records], 516, 6)

    @staticmethod
    def _tree(records, max_key, attributes):
        """A whole B-tree file: header node, leaves, then each index level."""
        def fill(items):
            groups, group, room = [], [], NODE - 14 - 2
            for key, data in items:
                need = len(key) + len(data) + 2
                if need > room:
                    groups.append(group)
                    group, room = [], NODE - 14 - 2
                group.append((key, data))
                room -= need
            if group:
                groups.append(group)
            return groups

        nodes, following, depth, items, first_leaf, last_leaf = [], 1, 0, records, 0, 0
        while items:
            groups = fill(items)
            depth += 1
            parents = []
            for index, group in enumerate(groups):
                number = following + index
                body = bytearray(struct.pack(
                    ">IIbBHH", number + 1 if index < len(groups) - 1 else 0, number - 1 if index else 0,
                    -1 if depth == 1 else 0, depth, len(group), 0))
                offsets = []
                for key, data in group:
                    offsets.append(len(body))
                    body += key + data
                offsets.append(len(body))
                body += bytes(NODE - len(body) - 2 * len(offsets))
                body += struct.pack(">{}H".format(len(offsets)), *reversed(offsets))
                nodes.append(bytes(body))
                parents.append((group[0][0], struct.pack(">I", number)))
            if depth == 1:
                first_leaf, last_leaf = following, following + len(groups) - 1
            following += len(groups)
            if len(groups) == 1:
                break
            items = parents
        count = following
        map_size = NODE - 14 - 106 - 128 - 8
        if count > map_size * 8:
            raise ValueError("Demasiados archivos para el catálogo.")
        header = struct.pack(">HIIIIHHIIHIBBI", depth, following - 1 if records else 0, len(records), first_leaf, last_leaf,
                             NODE, max_key, count, 0, 0, NODE, 0, 0, attributes) + bytes(64)
        assert len(header) == 106
        usage = bytearray(map_size)
        for index in range(count):
            usage[index // 8] |= 0x80 >> (index % 8)
        head = struct.pack(">IIbBHH", 0, 0, 1, 0, 3, 0) + header + bytes(128) + bytes(usage)
        head += struct.pack(">4H", 14 + 106 + 128 + map_size, 14 + 106 + 128, 14 + 106, 14)
        assert len(head) == NODE
        return head + b"".join(nodes)


class _BlockWriter:
    """Gathers small pieces so the disk only sees large, aligned writes."""
    SIZE = 4 * 1024 ** 2

    def __init__(self, out):
        self.out, self.buffer = out, bytearray()

    def write(self, data):
        self.buffer += data
        if len(self.buffer) >= self.SIZE:
            whole = len(self.buffer) // self.SIZE * self.SIZE
            self.out.write(bytes(self.buffer[:whole]))
            del self.buffer[:whole]

    def align(self):
        self.buffer += bytes(-len(self.buffer) % BLOCK)

    def flush(self):
        self.align()
        if self.buffer:
            self.out.write(bytes(self.buffer))
            self.buffer.clear()
