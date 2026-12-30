"""Windows falls back to a full metadata comparison on each synchronization."""


class ChangeLog:
    fd = -1

    def __init__(self, root, signature, excluded):
        self.root = root
        self.signature = signature
        self.excluded = excluded
        self.pending = set()

    def watch(self, parent):
        pass

    def changes(self):
        return None

    def has_changes(self):
        return True
