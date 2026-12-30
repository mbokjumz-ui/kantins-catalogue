"""Linux directory change tracking between catalog synchronizations."""
import ctypes
import os
import struct
from weakref import finalize

_libc = ctypes.CDLL(None, use_errno=True)
_event = struct.Struct("iIII")
_MODIFY = 0x02
_ATTRIB = 0x04
_CLOSE_WRITE = 0x08
_MOVED_FROM = 0x40
_MOVED_TO = 0x80
_CREATE = 0x100
_DELETE = 0x200
_DELETE_SELF = 0x400
_MOVE_SELF = 0x800
_UNMOUNT = 0x2000
_OVERFLOW = 0x4000
_IGNORED = 0x8000
_ONLYDIR = 0x01000000
_DONT_FOLLOW = 0x02000000
_MASK = (_MODIFY | _ATTRIB | _CLOSE_WRITE | _MOVED_FROM | _MOVED_TO | _CREATE |
         _DELETE | _DELETE_SELF | _MOVE_SELF | _ONLYDIR | _DONT_FOLLOW)


class ChangeLog:
    def __init__(self, root, signature, excluded):
        self.root = root
        self.signature = signature
        self.excluded = excluded
        self.watch_paths = {}
        self.pending = set()
        self.fd = _libc.inotify_init1(os.O_NONBLOCK | os.O_CLOEXEC)
        if self.fd >= 0:
            self.close = finalize(self, os.close, self.fd)

    def watch(self, parent):
        if self.fd < 0:
            return
        descriptor = _libc.inotify_add_watch(self.fd, os.path.join(self.root, parent), _MASK)
        if descriptor < 0:
            self.close()
            self.fd = -1
            return
        self.watch_paths[descriptor] = parent

    def has_changes(self):
        # Index-only removals queued for manual sync are not filesystem events.
        manual = self.pending
        self.pending = set()
        dirty = self.changes()
        self.pending.update(manual)
        if dirty is None:
            if self.fd >= 0:
                self.close()
                self.fd = -1
            return True
        self.pending.update(dirty)
        return bool(dirty)

    def changes(self):
        """None means the event history is incomplete and metadata must be checked."""
        if self.fd < 0:
            return None
        dirty, self.pending = self.pending, set()
        while True:
            try:
                data = os.read(self.fd, 65536)
            except BlockingIOError:
                return dirty
            offset = 0
            while offset < len(data):
                descriptor, mask, _, length = _event.unpack_from(data, offset)
                offset += _event.size
                name = data[offset:offset + length].split(b"\0", 1)[0]
                offset += length
                if mask & (_OVERFLOW | _UNMOUNT) or descriptor not in self.watch_paths:
                    return None
                parent = self.watch_paths[descriptor]
                if name and os.path.join(self.root, parent, name) in self.excluded:
                    continue
                if mask & (_DELETE_SELF | _MOVE_SELF | _IGNORED):
                    if not parent:
                        return None
                    dirty.add(os.path.dirname(parent))
                    if mask & _IGNORED:
                        self.watch_paths.pop(descriptor, None)
                else:
                    dirty.add(parent)
