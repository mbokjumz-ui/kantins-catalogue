"""Local snapshots of mounted filesystems."""
import json
import os
import re
import shutil
import sqlite3
import stat
import subprocess
import tempfile
import time
from contextlib import closing
from functools import lru_cache
from pathlib import Path

from changes import ChangeLog
from indexing import fold, inspect_file, search_expression
from media_info import MediaIndexer
from system_tools import system_environment
import whereisit
from whereisit import field


ENTRY_COLUMNS = """
    volume_id, parent, path, name, name_folded, path_folded, directory, size, modified, date_known
"""
ENTRY_VALUES = "?, ?, ?, ?, ?, ?, ?, ?, ?, ?"


def copy_stream(reader, writer, progress):
    while chunk := reader.read(1024 * 1024):
        writer.write(chunk)
        progress(len(chunk))


class ScanCancelled(Exception):
    pass


def mount_signature(root):
    result = subprocess.run(
        ["findmnt", "--json", "--target", str(root), "--output", "TARGET,SOURCE,UUID"],
        check=False, capture_output=True, text=True, env=system_environment(),
    )
    if result.returncode:
        raise OSError("Titik kait sumber tidak dapat dikenali.")
    mount = json.loads(result.stdout)["filesystems"][0]
    return json.dumps([mount["target"], mount["uuid"] or mount["source"]])


def display_path(path):
    return os.fsdecode(path).encode("utf-8", "replace").decode("utf-8")


def entry_values(volume_id, path, directory, size, modified):
    name = display_path(os.path.basename(path))
    return (
        volume_id, os.path.dirname(path), path, name, name.casefold(),
        display_path(path).casefold(), directory, size, modified if modified is not None else 0,
        modified is not None,
    )


def other_mounts(root):
    with open("/proc/self/mountinfo", "rb") as mounts:
        for line in mounts:
            mount = line.split(b" ", 5)[4]
            path = re.sub(rb"\\([0-7]{3})", lambda match: bytes([int(match[1], 8)]), mount)
            if path != root and os.path.commonpath([root, path]) == root:
                yield path


class Catalog:
    def __init__(self, database):
        self.changes = {}
        self.database = Path(database)
        self.database.parent.mkdir(parents=True, exist_ok=True)
        with closing(self.connect()) as db:
            db.execute("PRAGMA journal_mode = WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS categories (
                    id INTEGER PRIMARY KEY,
                    parent INTEGER REFERENCES categories(id) ON DELETE RESTRICT,
                    name TEXT NOT NULL CHECK(length(trim(name)) > 0)
                );
                CREATE UNIQUE INDEX IF NOT EXISTS sibling_names
                    ON categories(ifnull(parent,0), name COLLATE NOCASE);
                CREATE TABLE IF NOT EXISTS volumes (
                    id INTEGER PRIMARY KEY,
                    label TEXT NOT NULL,
                    root TEXT NOT NULL,
                    signature TEXT NOT NULL,
                    scanned_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    files INTEGER NOT NULL DEFAULT 0,
                    folders INTEGER NOT NULL DEFAULT 0,
                    unreadable INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS entries (
                    volume_id INTEGER NOT NULL REFERENCES volumes(id) ON DELETE CASCADE,
                    parent BLOB NOT NULL,
                    path BLOB NOT NULL,
                    name TEXT NOT NULL,
                    name_folded TEXT NOT NULL,
                    path_folded TEXT NOT NULL,
                    directory INTEGER NOT NULL,
                    size INTEGER,
                    modified REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS entries_folder
                    ON entries(volume_id, parent, directory DESC, name_folded, path);
                CREATE INDEX IF NOT EXISTS entries_volume ON entries(volume_id);
                CREATE UNIQUE INDEX IF NOT EXISTS entries_path ON entries(volume_id, path);
                CREATE TABLE IF NOT EXISTS previews (
                    volume_id INTEGER, path BLOB, content TEXT, picture BLOB,
                    PRIMARY KEY(volume_id,path)
                ) WITHOUT ROWID;
                CREATE TABLE IF NOT EXISTS organization (
                    volume_id INTEGER, path BLOB, collection TEXT, borrower TEXT, custom TEXT,
                    PRIMARY KEY(volume_id,path)
                ) WITHOUT ROWID;
                CREATE INDEX IF NOT EXISTS duplicate_candidates ON entries(size,name_folded);
                CREATE TABLE IF NOT EXISTS annotations (
                    volume_id INTEGER NOT NULL REFERENCES volumes(id) ON DELETE CASCADE,
                    path BLOB NOT NULL,
                    description TEXT NOT NULL,
                    location TEXT NOT NULL,
                    PRIMARY KEY(volume_id, path)
                ) WITHOUT ROWID;
                CREATE TABLE IF NOT EXISTS item_tags (
                    volume_id INTEGER NOT NULL REFERENCES volumes(id) ON DELETE CASCADE,
                    path BLOB NOT NULL,
                    name_folded TEXT NOT NULL,
                    name TEXT NOT NULL,
                    PRIMARY KEY(volume_id, path, name_folded)
                ) WITHOUT ROWID;
                CREATE INDEX IF NOT EXISTS item_tags_name ON item_tags(name_folded);
            """)
            with db:
                db.execute("BEGIN IMMEDIATE")
                columns = {row["name"] for row in db.execute("PRAGMA table_info(volumes)")}
                if "category" not in columns:
                    db.execute("ALTER TABLE volumes ADD COLUMN category INTEGER REFERENCES categories(id) ON DELETE SET NULL")
                    db.execute("""INSERT OR IGNORE INTO categories(name)
                                  SELECT DISTINCT trim(collection) FROM organization
                                  WHERE path=x'' AND trim(collection)!='' """)
                    db.execute("""UPDATE volumes SET category=(
                        SELECT categories.id FROM organization JOIN categories
                        ON categories.name=trim(collection) COLLATE NOCASE
                        WHERE volume_id=volumes.id AND path=x'')""")
                if "capacity" not in columns:
                    db.execute("ALTER TABLE volumes ADD COLUMN capacity INTEGER")
                    db.execute("ALTER TABLE volumes ADD COLUMN free_space INTEGER")
                if "deep" not in columns:
                    db.execute("ALTER TABLE volumes ADD COLUMN deep INTEGER DEFAULT 0")
                    db.execute("ALTER TABLE volumes ADD COLUMN model TEXT DEFAULT ''")
                if "source" not in columns:
                    db.execute("ALTER TABLE volumes ADD COLUMN source TEXT NOT NULL DEFAULT ''")
                if "disk_number" not in columns:
                    db.execute("ALTER TABLE volumes ADD COLUMN disk_number TEXT NOT NULL DEFAULT ''")
                columns = {row["name"] for row in db.execute("PRAGMA table_info(entries)")}
                if "date_known" not in columns:
                    db.execute("ALTER TABLE entries ADD COLUMN date_known INTEGER NOT NULL DEFAULT 1")

                if db.execute("PRAGMA user_version").fetchone()[0] == 0:
                    for volume in db.execute("SELECT id FROM volumes"):
                        self.index_folder_sizes(db, volume["id"])
                    db.execute("PRAGMA user_version = 1")

    @staticmethod
    def update_folder_size(db, volume_id, path):
        # Unknown file sizes propagate upward. An empty folder has size zero.
        db.execute("""
            UPDATE entries SET size = (
                SELECT CASE WHEN count(size) = count(*) THEN coalesce(sum(size), 0) END
                FROM entries WHERE volume_id = ? AND parent = ?
            ) WHERE volume_id = ? AND path = ? AND directory = 1
        """, (volume_id, path, volume_id, path))

    def index_folder_sizes(self, db, volume_id, check_cancel=None):
        # Every child path is longer than its parent. Count archives by their stored size.
        folders = db.execute("""
            SELECT path FROM entries WHERE volume_id = ? AND directory = 1
            ORDER BY length(path) DESC
        """, (volume_id,))
        for folder in folders:
            if check_cancel:
                check_cancel()
            self.update_folder_size(db, volume_id, folder["path"])

    def refresh_ancestors(self, db, volume_id, paths):
        parents = set()
        for path in paths:
            parent = os.path.dirname(path)
            while parent and parent not in parents:
                parents.add(parent)
                parent = os.path.dirname(parent)
        for parent in sorted(parents, key=len, reverse=True):
            self.update_folder_size(db, volume_id, parent)

    def fill_missing_sizes(self):
        with closing(self.connect()) as db, db:
            pending = db.execute("""
                SELECT id, root, signature FROM volumes WHERE capacity IS NULL AND root != ''
            """).fetchall()
            updates = []
            for row in pending:
                try:
                    usage = shutil.disk_usage(row["root"])
                    if mount_signature(row["root"]) == row["signature"]:
                        updates.append((usage.total, usage.free, row["id"], row["signature"]))
                except OSError:
                    continue
            if updates:
                db.executemany("""
                    UPDATE volumes SET capacity=?, free_space=?
                    WHERE id=? AND signature=? AND capacity IS NULL
                """, updates)

    def connect(self):
        db = sqlite3.connect(self.database)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        db.create_function("fold", 1, fold, deterministic=True)
        db.create_function("casefold", 1, str.casefold, deterministic=True)
        return db

    def volumes(self):
        with closing(self.connect()) as db:
            return db.execute("""
                SELECT volumes.*, coalesce(annotations.location, '') AS location,
                       (SELECT CASE WHEN count(size)=count(*) THEN coalesce(sum(size),0) END
                        FROM entries WHERE volume_id=volumes.id AND parent=x'') AS indexed_size
                FROM volumes LEFT JOIN annotations ON annotations.volume_id = volumes.id
                    AND annotations.path = x''
                ORDER BY casefold(label), id
            """).fetchall()

    def is_local_entry(self, volume_id, path):
        with closing(self.connect()) as db:
            parent = os.path.dirname(path)
            while parent:
                row = db.execute("SELECT directory FROM entries WHERE volume_id=? AND path=?",
                                 (volume_id, parent)).fetchone()
                if row and row[0] == 2:
                    return False
                parent = os.path.dirname(parent)
        return True

    def properties(self, volume_id, path):
        with closing(self.connect()) as db:
            return db.execute("""
                SELECT coalesce(collection,''), coalesce(borrower,''), coalesce(custom,''),
                       coalesce(content,''), picture FROM (SELECT ? volume_id, ? path)
                LEFT JOIN organization USING(volume_id,path)
                LEFT JOIN previews USING(volume_id,path)
            """, (volume_id, path)).fetchone()

    @staticmethod
    def store_preview(db, volume_id, path, content, picture):
        if content or picture:
            db.execute("INSERT INTO previews VALUES (?,?,?,?)", (volume_id, path, content, picture))

    def thumbnails(self, rows):
        keys = [(row["volume_id"], row["path"]) for row in rows if not row["directory"]]
        if not keys:
            return {}
        values = ",".join("(?,?)" for _ in keys)
        with closing(self.connect()) as db:
            pictures = db.execute(f"""
                WITH page(volume_id,path) AS (VALUES {values})
                SELECT volume_id, path, picture FROM page JOIN previews USING(volume_id,path)
                WHERE picture IS NOT NULL
            """, [value for key in keys for value in key])
            return {(volume_id, path): picture for volume_id, path, picture in pictures}

    def collections(self):
        with closing(self.connect()) as db:
            return [r[0] for r in db.execute(
                "SELECT DISTINCT collection FROM organization WHERE collection != '' ORDER BY 1"
            )]

    def entries(self, volume_id, parent, query, offset, limit, tag=None, kind=None,
                collection="", duplicates=False, sort=0, all_rows=False):
        sql = """
            SELECT entries.*, volumes.label AS volume_label, org.collection, org.custom,
                   coalesce(nullif(org.borrower,''), media.borrower,'') AS lent,
                   coalesce(nullif(note.location,''), disk.location,'') AS physical,
                   note.description AS notes
            FROM entries JOIN volumes ON entries.volume_id = volumes.id
            LEFT JOIN organization org USING(volume_id,path)
            LEFT JOIN annotations note USING(volume_id,path)
            LEFT JOIN organization media ON media.volume_id=entries.volume_id AND media.path=x''
            LEFT JOIN annotations disk ON disk.volume_id=entries.volume_id AND disk.path=x''
            WHERE 1 = 1
        """
        params = []
        if volume_id is not None:
            sql += " AND entries.volume_id = ?"
            params.append(volume_id)
        if not (query or tag or kind is not None or collection or duplicates or all_rows):
            sql += " AND parent = ?"
            params.append(parent)
        if collection:
            sql += " AND (org.collection = ? OR media.collection = ?)"
            params.extend([collection, collection])
        if duplicates:
            sql += """ AND entries.directory!=1 AND entries.size IS NOT NULL AND EXISTS (
                SELECT 1 FROM entries other WHERE other.directory!=1 AND other.size=entries.size
                AND other.name_folded=entries.name_folded AND other.rowid != entries.rowid)"""
        if tag:
            sql += """
                AND EXISTS (
                    SELECT 1 FROM item_tags
                    WHERE item_tags.volume_id = entries.volume_id
                        AND item_tags.path IN (entries.path, x'') AND item_tags.name_folded = ?
                )
            """
            params.append(tag)
        if kind is not None:
            sql += " AND (directory = 1) = ?"
            params.append(kind)
        if query:
            sql = """
                SELECT * FROM (
                    SELECT base.*, fold(printf('%s %s %s %s %s %s %s %s %s %s %s',
                        path_folded, volume_label, physical, notes, collection, custom, lent,
                        (SELECT content FROM previews p WHERE p.volume_id=base.volume_id AND p.path=base.path),
                        (SELECT group_concat(name,' ') FROM item_tags t WHERE t.volume_id=base.volume_id
                            AND t.path IN (base.path,x'')),
                        (SELECT custom FROM organization o WHERE o.volume_id=base.volume_id AND o.path=x''),
                        (SELECT description FROM annotations a WHERE a.volume_id=base.volume_id AND a.path=x'')
                    )) AS haystack FROM (""" + sql + """) base
                ) WHERE """ + search_expression(query, params)
        else:
            sql = "SELECT * FROM (" + sql + ")"
        orders = ["volume_id, directory DESC, name_folded", "name_folded", "size DESC", "modified DESC"]
        sql += " ORDER BY " + ("name_folded, size" if duplicates else orders[sort])
        sql += ", volume_id, path"
        params.extend([limit, offset])
        if all_rows:
            return self.report_rows(sql, params)
        with closing(self.connect()) as db:
            return db.execute(sql + " LIMIT ? OFFSET ?", params).fetchall()

    def report_rows(self, sql, params):
        with closing(self.connect()) as db:
            yield from db.execute(sql + " LIMIT ? OFFSET ?", params)

    def tags(self):
        with closing(self.connect()) as db:
            return db.execute("""
                SELECT name_folded, min(name) AS name FROM item_tags
                WHERE path = x'' OR EXISTS (
                    SELECT 1 FROM entries
                    WHERE entries.volume_id = item_tags.volume_id AND entries.path = item_tags.path
                )
                GROUP BY name_folded ORDER BY name_folded
            """).fetchall()

    def metadata(self, volume_id, path):
        with closing(self.connect()) as db:
            row = db.execute(
                "SELECT description, location FROM annotations WHERE volume_id = ? AND path = ?",
                (volume_id, path),
            ).fetchone()
            tags = db.execute(
                "SELECT name FROM item_tags WHERE volume_id = ? AND path = ? ORDER BY name_folded",
                (volume_id, path),
            ).fetchall()
        description, location = tuple(row) if row else ("", "")
        return description, location, [tag["name"] for tag in tags]

    def save_metadata(self, volume_id, path, description, location, tags, organization=None):
        with closing(self.connect()) as db, db:
            if organization is not None:
                db.execute("INSERT OR REPLACE INTO organization VALUES (?,?,?,?,?)",
                           (volume_id, path, *organization))
            db.execute("DELETE FROM item_tags WHERE volume_id = ? AND path = ?", (volume_id, path))
            self.write_metadata(db, volume_id, path, description, location, tags)

    @staticmethod
    def write_metadata(db, volume_id, path, description, location, tags):
        if description or location:
            db.execute("""
                INSERT INTO annotations VALUES (?, ?, ?, ?)
                ON CONFLICT(volume_id, path) DO UPDATE
                SET description = excluded.description, location = excluded.location
            """, (volume_id, path, description, location))
        else:
            db.execute("DELETE FROM annotations WHERE volume_id = ? AND path = ?", (volume_id, path))
        db.executemany(
            "INSERT OR IGNORE INTO item_tags VALUES (?, ?, ?, ?)",
            ((volume_id, path, name.casefold(), name) for name in tags),
        )

    def link_volume(self, volume_id, directory):
        root = Path(directory).resolve(strict=True)
        if not root.is_dir():
            raise NotADirectoryError(root)
        signature = mount_signature(root)
        with closing(self.connect()) as db, db:
            db.execute("UPDATE volumes SET root = ?, signature = ? WHERE id = ?",
                       (str(root), signature, volume_id))

    @staticmethod
    def local_path(volume, path):
        if not volume["root"]:
            raise OSError("Hubungkan media ini ke folder lokal terlebih dahulu.")
        root = Path(volume["root"]).resolve(strict=True)
        if str(root) != volume["root"] or mount_signature(root) != volume["signature"]:
            raise OSError("Pasang kembali media yang sesuai di lokasi yang terhubung.")
        target = (root / os.fsdecode(path)).resolve(strict=True)
        if not target.is_relative_to(root):
            raise OSError("Lokasi berkas berada di luar folder media yang terhubung.")
        return target

    def import_report(self, path, cancel, progress):
        def check_cancel():
            if cancel.is_set():
                raise ScanCancelled

        reader = whereisit.ReportReader()
        imported_ids = []
        known_disks = {}
        locations = {}
        current = None
        source = ""
        files = folders = 0
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")

            @lru_cache(maxsize=4096)
            def ensure_parent(volume_id, parent):
                prefix = b""
                for part in parent.split(b"/") if parent else ():
                    prefix = os.path.join(prefix, part)
                    db.execute(
                        f"INSERT OR IGNORE INTO entries ({ENTRY_COLUMNS}) VALUES ({ENTRY_VALUES})",
                        entry_values(volume_id, prefix, True, None, None),
                    )

            for kind, fields in reader.read(path, check_cancel):
                check_cancel()
                if kind == "catalog":
                    source = field(fields, "NAME") or reader.title
                    known_disks.clear()
                    current = None
                    continue
                if kind not in ("disk", "file", "folder"):
                    continue
                number = field(fields, "DISK_NUM")
                disk_name = field(fields, "DISK_NAME")
                header_name = field(fields, "NAME") if kind == "disk" else ""
                name = disk_name or header_name
                key = ("number", number) if number else ("name", name)
                volume_id = known_disks.get(key) if number or name else current
                if kind == "disk" and not number:
                    volume_id = None
                if volume_id is None:
                    if not (number or name):
                        raise whereisit.ReportError("Identitas disk tidak ditemukan. Sertakan Disk Headers.")
                    label = header_name or name or f"Disk {number}"
                    volume_id = db.execute(
                        "INSERT INTO volumes(label, root, signature, source, disk_number) VALUES (?, '', '', ?, ?)",
                        (label, source or reader.title or Path(path).name, number),
                    ).lastrowid
                    known_disks[key] = volume_id
                    imported_ids.append(volume_id)
                if name:
                    known_disks["name", name] = volume_id
                if header_name:
                    known_disks["name", header_name] = volume_id
                if kind == "disk":
                    current = volume_id
                    if header_name:
                        db.execute("UPDATE volumes SET label = ? WHERE id = ?", (header_name, volume_id))
                description = field(fields, "DESCRIPTION", "DESC")
                disk_location = field(fields, "DISK_LOCATION")
                location = field(fields, "LOCATION")
                tags = whereisit.tags(fields)
                if kind == "disk":
                    previous_location = locations.get(volume_id, ("", "", []))[1]
                    locations[volume_id] = (description, disk_location or location or previous_location, tags)
                    continue
                if disk_location:
                    details = locations.get(volume_id, ("", "", []))
                    if not details[1]:
                        locations[volume_id] = (details[0], disk_location, details[2])

                directory = kind == "folder"
                entry = whereisit.entry_path(fields, directory)
                ensure_parent(volume_id, os.path.dirname(entry))
                db.execute(f"""
                    INSERT INTO entries ({ENTRY_COLUMNS}) VALUES ({ENTRY_VALUES})
                    ON CONFLICT(volume_id, path) DO UPDATE SET directory = excluded.directory,
                        size = excluded.size, modified = excluded.modified, date_known = excluded.date_known
                """, entry_values(
                    volume_id, entry, directory, None if directory else whereisit.file_size(fields),
                    whereisit.modified_time(fields),
                ))
                if description or location or tags:
                    self.write_metadata(db, volume_id, entry, description, location, tags)
                folders += directory
                files += not directory
                if (files + folders) % 1000 == 0:
                    progress(files, folders)

            if not imported_ids:
                raise whereisit.ReportError("Tidak ada disk dalam laporan XML.")
            for volume_id in imported_ids:
                check_cancel()
                self.index_folder_sizes(db, volume_id, check_cancel)
                if volume_id in locations:
                    self.write_metadata(db, volume_id, b"", *locations[volume_id])
                db.execute("""
                    UPDATE volumes SET (files, folders) = (
                        SELECT count(*) FILTER (WHERE directory = 0),
                               count(*) FILTER (WHERE directory = 1)
                        FROM entries WHERE volume_id = ?
                    ) WHERE id = ?
                """, (volume_id, volume_id))
            check_cancel()
        return imported_ids

    def existing_media(self, root):
        root = Path(root).resolve(strict=True)
        mount, device = json.loads(mount_signature(root))
        relative = root.relative_to(mount)
        matches = []
        for volume in self.volumes():
            if not volume["root"] or not volume["signature"]:
                continue
            previous_mount, previous_device = json.loads(volume["signature"])
            previous = Path(volume["root"])
            if previous == root or (device == previous_device and previous.is_relative_to(previous_mount)
                                    and previous.relative_to(previous_mount) == relative):
                matches.append(volume)
        return matches

    def sync(self, volume, cancel, progress):
        """Reconcile changed directories in a single transaction per volume."""
        key = volume["id"]
        root = Path(volume["root"]).resolve(strict=True)
        signature = mount_signature(root)
        if str(root) != volume["root"] or signature != volume["signature"]:
            raise OSError("Lokasi media berubah.")
        root_info = root.stat()
        root_bytes = os.fsencode(root)
        excluded = set(other_mounts(root_bytes))
        database = os.fsencode(self.database.resolve())
        excluded.update(database + suffix for suffix in (b"", b"-wal", b"-shm"))
        # Only retain the watcher after commit. A failed sync must not lose drained events.
        log = self.changes.pop(key, None)
        dirty = None
        if log and (log.root, log.signature, log.excluded) == (root_bytes, signature, excluded):
            dirty = log.changes()
        if dirty is None:
            log = ChangeLog(root_bytes, signature, excluded)
        pending = [b""] if dirty is None else sorted(dirty, key=len, reverse=True)
        visited = set()
        affected = set()
        added = modified = removed = 0
        media_indexer = MediaIndexer()

        def check():
            if cancel.is_set():
                raise ScanCancelled

        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            current = db.execute("SELECT * FROM volumes WHERE id=?", (key,)).fetchone()
            if not current or current["root"] != str(root) or current["signature"] != signature:
                raise OSError("Katalog berubah saat sinkronisasi.")
            files, folders = current["files"], current["folders"]
            while pending:
                check()
                parent = pending.pop()
                if parent in visited:
                    continue
                visited.add(parent)
                if parent:
                    directory = db.execute(
                        "SELECT modified FROM entries WHERE volume_id=? AND path=? AND directory=1",
                        (key, parent),
                    ).fetchone()
                    if not directory:
                        continue
                    absolute = os.path.join(root_bytes, parent)
                    metadata = os.lstat(absolute)
                    if not stat.S_ISDIR(metadata.st_mode) or os.path.realpath(absolute) != absolute:
                        raise OSError("Lokasi folder berubah selama sinkronisasi.")
                    if directory["modified"] != metadata.st_mtime:
                        db.execute("UPDATE entries SET modified=? WHERE volume_id=? AND path=?",
                                   (metadata.st_mtime, key, parent))
                        modified += 1
                log.watch(parent)
                previous = {row["path"]: row for row in db.execute(
                    "SELECT path,size,modified,directory FROM entries WHERE volume_id=? AND parent=?",
                    (key, parent),
                )}
                with os.scandir(os.path.join(root_bytes, parent)) as children:
                    for child in children:
                        check()
                        if child.path in excluded:
                            continue
                        info = child.stat(follow_symlinks=False)
                        folder = stat.S_ISDIR(info.st_mode)
                        if info.st_dev != root_info.st_dev or not (folder or stat.S_ISREG(info.st_mode)):
                            continue
                        path = os.path.join(parent, child.name)
                        old = previous.pop(path, None)
                        if old and old["directory"] != folder:
                            rows = self.indexed_tree(db, key, path)
                            self.remove_rows(db, key, rows)
                            removed += len(rows)
                            files -= sum(row["directory"] != 1 for row in rows)
                            folders -= sum(row["directory"] == 1 for row in rows)
                            old = None
                        if folder and (dirty is None or not old or old["modified"] != info.st_mtime):
                            pending.append(path)
                        if old:
                            if old["modified"] == info.st_mtime and (folder or old["size"] == info.st_size):
                                continue
                            db.execute("""UPDATE entries SET modified=?, date_known=1, size=?
                                          WHERE volume_id=? AND path=?""",
                                       (info.st_mtime, old["size"] if folder else info.st_size, key, path))
                            db.execute("DELETE FROM previews WHERE volume_id=? AND path=?", (key, path))
                            modified += 1
                        else:
                            self.store_entries(db, [entry_values(key, path, folder,
                                                0 if folder else info.st_size, info.st_mtime)])
                            files += not folder
                            folders += folder
                            added += 1
                        if not folder:
                            self.store_preview(db, key, path, *media_indexer.inspect(child.path, check))
                        affected.add(path)
                missing = []
                for path, old in previous.items():
                    check()
                    if old["directory"]:
                        missing.extend(self.indexed_tree(db, key, path))
                    else:
                        missing.append(old)
                if missing:
                    self.remove_rows(db, key, missing)
                    removed += len(missing)
                    files -= sum(row["directory"] != 1 for row in missing)
                    folders -= sum(row["directory"] == 1 for row in missing)
                if len(visited) % 100 == 0:
                    progress(added, modified, removed)
            self.refresh_ancestors(db, key, affected)
            usage = shutil.disk_usage(root)
            if not os.path.samestat(root_info, root.stat()) or mount_signature(root) != signature:
                raise OSError("Media berubah saat sinkronisasi.")
            check()
            db.execute("""UPDATE volumes SET scanned_at=CURRENT_TIMESTAMP, files=?, folders=?,
                          unreadable=0, capacity=?, free_space=? WHERE id=?""",
                       (files, folders, usage.total, usage.free, key))
        self.changes[key] = log
        return added, modified, removed

    def scan(self, root, label, volume_id, cancel, progress, deep=False, model="", category=None):
        root = Path(root).resolve(strict=True)
        root_stat = root.stat()
        if not stat.S_ISDIR(root_stat.st_mode):
            raise NotADirectoryError(root)
        signature = mount_signature(root)
        root_bytes = os.fsencode(root)
        excluded = set(other_mounts(root_bytes))
        database_files = {os.fsencode(self.database.resolve()) + suffix
                          for suffix in (b"", b"-wal", b"-shm")}
        replacing = volume_id is not None
        files, folders, unreadable = 0, 0, 0
        media_indexer = MediaIndexer()

        def check_cancel():
            if cancel.is_set():
                raise ScanCancelled

        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if volume_id is None:
                volume_id = db.execute(
                    "INSERT INTO volumes(label, root, signature, category) VALUES (?, ?, ?, ?)",
                    (label, str(root), signature, category),
                ).lastrowid
            else:
                previous = db.execute(
                    "SELECT root, signature FROM volumes WHERE id = ?", (volume_id,)
                ).fetchone()
                if previous is None or str(root) != previous["root"] or signature != previous["signature"]:
                    raise OSError("Pasang kembali media asal di lokasi semula sebelum memindai ulang.")
                db.execute("DELETE FROM entries WHERE volume_id = ?", (volume_id,))

            db.execute("DELETE FROM previews WHERE volume_id=?", (volume_id,))
            db.execute("UPDATE volumes SET deep=?, model=? WHERE id=?", (deep, model, volume_id))
            log = ChangeLog(root_bytes, signature, excluded | database_files)
            batch = []
            pending = [b""]
            while pending:
                check_cancel()
                parent = pending.pop()
                log.watch(parent)
                try:
                    with os.scandir(os.path.join(root_bytes, parent)) as children:
                        for child in children:
                            check_cancel()
                            if child.path in excluded or child.path in database_files:
                                continue
                            try:
                                metadata = child.stat(follow_symlinks=False)
                            except OSError:
                                unreadable += 1
                                continue
                            if metadata.st_dev != root_stat.st_dev:
                                continue
                            directory = stat.S_ISDIR(metadata.st_mode)
                            if not directory and not stat.S_ISREG(metadata.st_mode):
                                continue
                            path = os.path.join(parent, child.name)
                            if directory:
                                pending.append(path)
                                folders += 1
                            else:
                                files += 1
                            content, picture = "", None
                            if not directory:
                                content, picture = media_indexer.inspect(child.path, check_cancel)
                            if deep and not directory:
                                try:
                                    extra, legacy_picture, members = inspect_file(
                                        os.fsdecode(child.path), model, check_cancel
                                    )
                                except ScanCancelled:
                                    raise
                                except Exception as error:
                                    extra, legacy_picture, members = f"Pratinjau gagal: {error}", None, {}
                                if extra:
                                    content = "\n".join(part for part in (content, extra) if part)
                                picture = picture or legacy_picture
                                if members:
                                    directory = 2
                                    for member, (folder, size) in members.items():
                                        check_cancel()
                                        batch.append(entry_values(
                                            volume_id, path + b"/" + member.encode(), folder, size, None
                                        ))
                                        if len(batch) >= 1000:
                                            self.store_entries(db, batch)
                                            batch.clear()
                            self.store_preview(db, volume_id, path, content, picture)
                            batch.append(entry_values(
                                volume_id, path, directory,
                                None if directory == 1 else metadata.st_size, metadata.st_mtime,
                            ))
                            if len(batch) >= 1000:
                                self.store_entries(db, batch)
                                batch.clear()
                                progress(files, folders)
                except OSError:
                    if not parent:
                        raise
                    unreadable += 1
            self.store_entries(db, batch)

            self.index_folder_sizes(db, volume_id, check_cancel)
            usage = shutil.disk_usage(root)
            latest = root.stat()
            if (latest.st_dev, latest.st_ino) != (root_stat.st_dev, root_stat.st_ino) or (
                mount_signature(root) != signature
            ):
                raise OSError("Media berubah saat pemindaian berlangsung.")
            if unreadable and replacing:
                raise OSError(
                    f"{unreadable:,} entri tidak terbaca. "
                    "Katalog lama tetap tersimpan. Periksa akses sumber lalu coba lagi."
                )
            check_cancel()
            db.execute(
                """UPDATE volumes SET scanned_at = CURRENT_TIMESTAMP, files = ?, folders = ?,
                   unreadable = ?, capacity = ?, free_space = ? WHERE id = ?""",
                (files, folders, unreadable, usage.total, usage.free, volume_id),
            )
        self.changes.pop(volume_id, None)
        if not unreadable and not deep:
            self.changes[volume_id] = log
        return volume_id, unreadable

    @staticmethod
    def store_entries(db, batch):
        db.executemany(
            f"INSERT INTO entries ({ENTRY_COLUMNS}) VALUES ({ENTRY_VALUES})",
            batch,
        )

    def categories(self):
        with closing(self.connect()) as db:
            return db.execute("SELECT * FROM categories ORDER BY casefold(name)").fetchall()

    def create_category(self, name, parent=None):
        with closing(self.connect()) as db, db:
            return db.execute("INSERT INTO categories(name,parent) VALUES (?,?)",
                              (name.strip(), parent)).lastrowid

    def rename(self, kind, identifier, name):
        statement = {"category": "UPDATE categories SET name=? WHERE id=?",
                     "volume": "UPDATE volumes SET label=? WHERE id=?"}
        with closing(self.connect()) as db, db:
            db.execute(statement[kind], (name.strip(), identifier))

    def move_volume(self, volume_id, category):
        with closing(self.connect()) as db, db:
            db.execute("UPDATE volumes SET category=? WHERE id=?", (category, volume_id))

    def remove_volume(self, identifier):
        self.changes.pop(identifier, None)
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            # Older catalogs may lack cascading foreign keys.
            for table in ("entries", "previews", "organization", "annotations", "item_tags"):
                db.execute(f"DELETE FROM {table} WHERE volume_id=?", (identifier,))
            db.execute("DELETE FROM volumes WHERE id=?", (identifier,))

    def remove_category(self, identifier):
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            parent = db.execute("SELECT parent FROM categories WHERE id=?", (identifier,)).fetchone()
            if parent:
                db.execute("UPDATE categories SET parent=? WHERE parent=?", (parent[0], identifier))
                db.execute("UPDATE volumes SET category=? WHERE category=?", (parent[0], identifier))
                db.execute("DELETE FROM categories WHERE id=?", (identifier,))

    def browse(self, scope, parent, query, kind, offset, limit, sort_by=None, descending=False):
        group, identifier = scope
        sql = """SELECT e.*, v.label AS media FROM entries e
                 JOIN volumes v ON v.id=e.volume_id WHERE 1=1"""
        params = []
        if group == "category":
            sql += """ AND v.category IN (
                WITH RECURSIVE branch(id) AS (
                    SELECT ? UNION ALL SELECT c.id FROM categories c JOIN branch ON c.parent=branch.id
                ) SELECT id FROM branch)"""
            params.append(identifier)
        elif group == "volume":
            sql += " AND e.volume_id=?"
            params.append(identifier)
        elif group == "loose":
            sql += " AND v.category IS NULL"
        if kind is not None:
            sql += " AND (e.directory != 0)=?"
            params.append(kind)
        if query:
            sql += " AND instr(fold(e.path_folded), ?) > 0"
            params.append(fold(query))
        elif kind is None:
            sql += " AND e.parent=?"
            params.append(parent)
        direction = "DESC" if descending else "ASC"
        order = {
            None: "e.name_folded",
            "name": f"e.name_folded {direction}",
            "size": f"e.size {direction} NULLS LAST",
            "modified": f"e.date_known DESC, e.modified {direction}",
        }[sort_by]
        sql += f" ORDER BY (e.directory != 0) DESC, {order}, e.name_folded, e.volume_id, e.path LIMIT ? OFFSET ?"
        with closing(self.connect()) as db:
            return db.execute(sql, [*params, limit, offset]).fetchall()

    @staticmethod
    def refresh_space(db, root, signature):
        # A physical change has already happened. Keep the index even if the disk disconnects.
        try:
            usage = shutil.disk_usage(root)
            if mount_signature(root) != signature:
                return
        except (OSError, ValueError):
            return
        db.execute("UPDATE volumes SET capacity=?, free_space=? WHERE signature=?",
                   (usage.total, usage.free, signature))

    @staticmethod
    def indexed_tree(db, volume_id, path):
        return db.execute("""
            WITH RECURSIVE tree(path) AS (
                SELECT path FROM entries WHERE volume_id=? AND path=? UNION ALL SELECT e.path FROM entries e JOIN tree t ON e.parent=t.path
                WHERE e.volume_id=?
            )
            SELECT e.path,e.directory,e.size,e.modified,e.date_known
            FROM tree JOIN entries e USING(path) WHERE volume_id=? ORDER BY length(e.path)
        """, (volume_id, path, volume_id, volume_id)).fetchall()

    def index_destination(self, db, target, copied):
        destination = target.parent
        signature = mount_signature(destination)
        if not db.in_transaction:
            db.execute("BEGIN IMMEDIATE")
        volumes = db.execute("SELECT id, root FROM volumes WHERE signature=?", (signature,)).fetchall()
        media_indexer = MediaIndexer()
        previews = {}
        for volume in volumes:
            root = Path(volume["root"])
            if not destination.is_relative_to(root):
                continue
            key = volume["id"]
            parent = os.fsencode(destination.relative_to(root)) if destination != root else b""
            additions = []
            # Include newly created destination parents without traversing unrelated folders.
            while parent:
                existing = db.execute("SELECT directory FROM entries WHERE volume_id=? AND path=?",
                                      (key, parent)).fetchone()
                if existing:
                    if existing["directory"] != 1:
                        raise OSError("Lokasi tujuan berbeda dari indeks. Periksa katalog tujuan.")
                    break
                info = (root / os.fsdecode(parent)).stat()
                additions.append(entry_values(key, parent, True, None, info.st_mtime))
                parent = os.path.dirname(parent)
            # Exclusive creation guarantees that any previous snapshot at this path is stale.
            previous = self.indexed_tree(db, key, os.fsencode(target.relative_to(root)))
            if previous:
                self.remove_rows(db, key, previous)
            for output, info in copied.items():
                path = os.fsencode(output.relative_to(root))
                folder = stat.S_ISDIR(info.st_mode)
                additions.append(entry_values(key, path, folder, 0 if folder else info.st_size, info.st_mtime))
                if not folder:
                    if output not in previews:
                        previews[output] = media_indexer.inspect(output)
                    self.store_preview(db, key, path, *previews[output])
            self.store_entries(db, additions)
            if key in self.changes:
                for entry in additions:
                    if entry[6]:
                        self.changes[key].watch(entry[2])
            self.refresh_ancestors(db, key, (entry[2] for entry in additions))
            folders = sum(entry[6] for entry in additions)
            db.execute("UPDATE volumes SET files=files+?, folders=folders+? WHERE id=?",
                       (len(additions) - folders, folders, key))
        return signature

    def file_action(self, volume, path, action, destination=None, progress=lambda fraction: None):
        if action not in ("copy", "move", "delete", "forget"):
            raise ValueError("Operasi tidak dikenal.")
        if action == "forget" and volume["id"] in self.changes:
            self.changes[volume["id"]].pending.add(os.path.dirname(path))
        key = (volume["id"], path)
        with closing(self.connect()) as db, db:
            if action != "copy":
                db.execute("BEGIN IMMEDIATE")
            entry = db.execute("""
                SELECT e.size, e.modified, e.date_known, e.directory, v.root, v.signature
                FROM entries e JOIN volumes v ON v.id=e.volume_id
                WHERE e.volume_id=? AND e.path=?
            """, key).fetchone()
            if entry is None or entry["root"] != volume["root"] or entry["signature"] != volume["signature"]:
                raise OSError("Indeks berubah. Buka kembali katalog.")
            if entry["directory"]:
                self.folder_action(db, volume, path, action, destination, progress)
                return
            if action != "forget":
                source = self.local_path(volume, path)
                if source != Path(volume["root"]) / os.fsdecode(path) or not self.is_local_entry(*key):
                    raise OSError("Pilih berkas biasa di media asal.")
                original = source.lstat()
                if not stat.S_ISREG(original.st_mode) or mount_signature(source) != volume["signature"]:
                    raise OSError("Berkas berada di luar media asal.")
                if entry["size"] != original.st_size or not entry["date_known"] or entry["modified"] != original.st_mtime:
                    raise OSError("Berkas berbeda dari indeks. Pindai ulang media terlebih dahulu.")
                if source in (self.database.resolve(), Path(str(self.database.resolve()) + "-wal"),
                              Path(str(self.database.resolve()) + "-shm")):
                    raise OSError("Database katalog sedang digunakan.")
                if action in ("move", "delete") and not os.access(source.parent, os.W_OK):
                    raise PermissionError("Media atau folder asal tidak dapat ditulis.")
                if action in ("copy", "move"):
                    target = Path(destination).resolve(strict=True) / source.name
                    with source.open("rb") as reader, target.open("xb") as writer:
                        try:
                            def report_chunk(count):
                                progress(writer.tell() / max(1, original.st_size))

                            copy_stream(reader, writer, report_chunk)
                            writer.flush()
                            os.fsync(writer.fileno())
                            latest = os.fstat(reader.fileno())
                            copied = os.fstat(writer.fileno())
                            if (not os.path.samestat(original, latest)
                                    or latest.st_ctime_ns != original.st_ctime_ns
                                    or copied.st_size != original.st_size):
                                raise OSError("Berkas berubah saat disalin.")
                        except Exception:
                            if os.path.samestat(target.lstat(), os.fstat(writer.fileno())):
                                target.unlink()
                            raise
                    destination_signature = self.index_destination(db, target, {target: copied})
                    if action == "copy":
                        self.refresh_space(db, target.parent, destination_signature)
                        return

            for table in ("entries", "previews", "organization", "annotations", "item_tags"):
                db.execute(f"DELETE FROM {table} WHERE volume_id=? AND path=?", key)
            self.refresh_ancestors(db, volume["id"], [path])
            db.execute("UPDATE volumes SET files=max(0, files-1) WHERE id=?", (volume["id"],))
            if action in ("move", "delete"):
                latest = source.lstat()
                if not os.path.samestat(original, latest) or original.st_ctime_ns != latest.st_ctime_ns:
                    raise OSError("Berkas asal berubah. Penghapusan dibatalkan.")
                if action == "move":
                    current = target.lstat()
                    if not os.path.samestat(current, copied) or current.st_ctime_ns != copied.st_ctime_ns:
                        raise OSError("Berkas tujuan berubah. Penghapusan dibatalkan.")
                source.unlink()
                self.refresh_space(db, volume["root"], volume["signature"])
                if action == "move" and destination_signature != volume["signature"]:
                    self.refresh_space(db, target.parent, destination_signature)

    def folder_action(self, db, volume, path, action, destination, progress):
        volume_id = volume["id"]
        rows = self.indexed_tree(db, volume_id, path)
        if action == "forget":
            self.remove_rows(db, volume_id, rows, progress)
            return

        source = self.local_path(volume, path)
        if (source != Path(volume["root"]) / os.fsdecode(path)
                or not self.is_local_entry(volume_id, path)
                or mount_signature(source) != volume["signature"]):
            raise OSError("Lokasi folder tidak sesuai dengan media asal.")
        if self.database.resolve().is_relative_to(source):
            raise OSError("Folder memuat database katalog aktif.")
        if action in ("copy", "move"):
            target = Path(destination).resolve(strict=True) / source.name
            if target.is_relative_to(source):
                raise OSError("Pilih tujuan di luar folder asal.")

        # Reject stale trees before touching any file, including unindexed additions.
        mounts = set(other_mounts(os.fsencode(source)))
        originals = {}
        expected = {row["path"] for row in rows}
        for row in rows:
            name = row["path"]
            item = Path(volume["root"]) / os.fsdecode(name)
            if not item.is_relative_to(source) or ".." in item.parts or os.fsencode(item) in mounts:
                raise OSError("Folder berisi lokasi di luar media.")
            info = item.lstat()
            if row["directory"] == 1 and stat.S_ISDIR(info.st_mode):
                with os.scandir(os.fsencode(item)) as children:
                    if any(os.path.join(name, child.name) not in expected for child in children):
                        raise OSError("Ada isi folder di luar indeks. Periksa folder dan pindai ulang.")
            elif (row["directory"] or not stat.S_ISREG(info.st_mode) or not row["date_known"]
                  or (row["size"], row["modified"]) != (info.st_size, info.st_mtime)):
                raise OSError(f"Isi berubah atau tidak didukung: {item}")
            if action != "copy" and not os.access(item.parent, os.W_OK):
                raise PermissionError(f"Folder tidak dapat ditulis: {item.parent}")
            originals[item] = info

        copied = {}
        copy_share = 0.9 if action == "move" else 1.0
        if action in ("copy", "move"):
            total = sum(row["size"] or 0 for row in rows if not row["directory"]) + len(rows)
            transferred = 0

            def advance(count):
                nonlocal transferred
                transferred += count
                progress(copy_share * transferred / total)

            try:
                for item, info in originals.items():
                    output = target / item.relative_to(source)
                    if stat.S_ISDIR(info.st_mode):
                        output.mkdir()
                        copied[output] = output.lstat()
                    else:
                        with item.open("rb") as reader, output.open("xb") as writer:
                            copied[output] = os.fstat(writer.fileno())
                            copy_stream(reader, writer, advance)
                            writer.flush()
                            os.fsync(writer.fileno())
                            copied[output] = os.fstat(writer.fileno())
                            if copied[output].st_size != info.st_size or item.lstat().st_ctime_ns != info.st_ctime_ns:
                                raise OSError(f"Berkas berubah saat disalin: {item}")
                    advance(1)
            except Exception:
                for output, info in reversed(copied.items()):
                    try:
                        if os.path.samestat(output.lstat(), info):
                            output.rmdir() if stat.S_ISDIR(info.st_mode) else output.unlink()
                    except OSError:
                        pass
                raise
            destination_signature = self.index_destination(db, target, copied)
            if action == "copy" or destination_signature != volume["signature"]:
                self.refresh_space(db, target.parent, destination_signature)
            if action == "copy":
                return
        removed = []
        try:
            for row in reversed(rows):
                item = Path(volume["root"]) / os.fsdecode(row["path"])
                original = originals[item]
                latest = item.lstat()
                if not os.path.samestat(original, latest) or item.resolve() != item:
                    raise OSError(f"Lokasi berubah: {item}")
                if row["directory"]:
                    item.rmdir()
                else:
                    if latest.st_ctime_ns != original.st_ctime_ns:
                        raise OSError(f"Berkas asal berubah: {item}")
                    if action == "move":
                        output = target / item.relative_to(source)
                        current = output.lstat()
                        if not os.path.samestat(current, copied[output]) or current.st_ctime_ns != copied[output].st_ctime_ns:
                            raise OSError(f"Salinan berubah: {output}")
                    item.unlink()
                removed.append(row)
                fraction = len(removed) / len(rows)
                progress(copy_share + (1 - copy_share) * fraction if action == "move" else fraction)
        except OSError:
            # Files already removed cannot be restored by SQLite rollback.
            self.remove_rows(db, volume_id, removed)
            self.refresh_space(db, volume["root"], volume["signature"])
            db.commit()
            raise
        self.remove_rows(db, volume_id, removed)
        self.refresh_space(db, volume["root"], volume["signature"])

    def remove_rows(self, db, volume_id, rows, progress=None):
        tables = ("entries", "previews", "organization", "annotations", "item_tags")
        for index, table in enumerate(tables, 1):
            db.executemany(f"DELETE FROM {table} WHERE volume_id=? AND path=?",
                           ((volume_id, row["path"]) for row in rows))
            if progress:
                progress(index / len(tables))
        deleted = {row["path"] for row in rows}
        roots = (path for path in deleted if os.path.dirname(path) not in deleted)
        self.refresh_ancestors(db, volume_id, roots)
        folders = sum(row["directory"] == 1 for row in rows)
        db.execute("UPDATE volumes SET files=max(0,files-?), folders=max(0,folders-?) WHERE id=?",
                   (len(rows) - folders, folders, volume_id))

    def _check_backup_path(self, path):
        active = self.database.resolve()
        for suffix in ("", "-wal", "-shm", "-journal"):
            protected = Path(str(active) + suffix)
            if path.resolve() == protected or (path.exists() and protected.exists() and path.samefile(protected)):
                raise ValueError("Pilih lokasi terpisah dari database aktif dan berkas pendukungnya.")

    @staticmethod
    def _copy_database(source, target):
        last_progress = time.monotonic()

        def check_busy(status, remaining, total):
            nonlocal last_progress
            if status not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                last_progress = time.monotonic()
            elif time.monotonic() - last_progress > 10:
                raise sqlite3.OperationalError("Database sedang digunakan. Coba lagi nanti.")

        source.backup(target, pages=512, progress=check_busy)

    @staticmethod
    def _validate_backup(db):
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")}
        if not {"volumes", "entries"} <= tables or db.execute("PRAGMA user_version").fetchone()[0] > 1:
            raise ValueError("Format atau versi katalog tidak didukung.")
        if db.execute("SELECT 1 FROM sqlite_schema WHERE type IN ('trigger','view')").fetchone():
            raise ValueError("Struktur database tidak sesuai dengan Kantin's Catalogue.")
        if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise ValueError("Database rusak.")
        if db.execute("PRAGMA foreign_key_check").fetchone():
            raise ValueError("Relasi data katalog tidak lengkap.")

    def backup(self, filename):
        path = Path(filename)
        self._check_backup_path(path)
        if any(Path(str(path) + suffix).exists() for suffix in ("-wal", "-shm", "-journal")):
            raise ValueError("Tujuan memiliki jurnal SQLite. Pilih nama berkas lain.")
        with tempfile.TemporaryDirectory(dir=path.parent) as folder:
            staged = Path(folder) / "backup.sqlite3"
            with closing(self.connect()) as source, closing(sqlite3.connect(staged)) as target:
                self._copy_database(source, target)
                target.execute("PRAGMA journal_mode=DELETE")
                self._validate_backup(target)
            os.replace(staged, path)

    def restore(self, filename):
        self.changes.clear()
        path = Path(filename).resolve(strict=True)
        self._check_backup_path(path)
        with tempfile.TemporaryDirectory(dir=self.database.parent) as folder:
            staged = Path(folder) / "restore.sqlite3"
            with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as source:
                with closing(sqlite3.connect(staged)) as target:
                    self._copy_database(source, target)
                    self._validate_backup(target)
            # Upgrade only the temporary copy, keeping the selected backup intact.
            candidate = Catalog(staged)
            with closing(candidate.connect()) as source, closing(self.connect()) as active:
                for table in ("volumes", "entries", "categories", "organization", "annotations",
                              "item_tags", "previews"):
                    columns = f"PRAGMA table_info({table})"
                    expected = {row["name"] for row in active.execute(columns)}
                    actual = {row["name"] for row in source.execute(columns)}
                    if not expected <= actual:
                        raise ValueError(f"Kolom tabel {table} tidak lengkap.")
                self._validate_backup(source)
                self._copy_database(source, active)
