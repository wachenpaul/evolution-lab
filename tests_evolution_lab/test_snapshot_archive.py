import gzip
import io
import tarfile
import unittest
from dataclasses import FrozenInstanceError

from evolution_lab.snapshot import SnapshotError, identify
from evolution_lab.snapshot_archive import read_snapshot_archive


def archive(entries, *, format=tarfile.USTAR_FORMAT):
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w", format=format) as tar:
        for item, body in entries:
            member = tarfile.TarInfo(item) if type(item) is str else item
            member.size = len(body)
            tar.addfile(member, io.BytesIO(body))
    return buffer.getvalue()


def replace_header_field(data, start, replacement):
    header = bytearray(data[:tarfile.BLOCKSIZE])
    header[start:start + len(replacement)] = replacement
    header[148:156] = b"        "
    header[148:156] = f"{sum(header):06o}\0 ".encode("ascii")
    return bytes(header) + data[tarfile.BLOCKSIZE:]


class SnapshotArchiveTests(unittest.TestCase):
    def setUp(self):
        self.data = archive([("agent/example.py", b"abc")])

    def test_reads_canonical_immutable_files_and_an_existing_snapshot_identity(self):
        entries = [("agent/" + "a" * 110 + "/SKILL.md", b"\x00\xff\n"),
                   ("agent/prompts.py", b""), ("agent/a.py", b"pass\r\n")]
        snapshot = read_snapshot_archive(archive(entries))
        self.assertEqual(snapshot.files, tuple(sorted(entries)))
        self.assertEqual(snapshot.identity, identify(entries))
        self.assertEqual(snapshot, read_snapshot_archive(archive(reversed(entries))))
        with self.assertRaises(FrozenInstanceError):
            snapshot.files = ()

    def test_accepts_two_end_blocks_without_record_padding(self):
        short = self.data[:4 * tarfile.BLOCKSIZE]
        self.assertEqual(read_snapshot_archive(short), read_snapshot_archive(self.data))

    def test_rejects_links_special_entries_and_directories(self):
        for kind in (tarfile.SYMTYPE, tarfile.LNKTYPE, tarfile.DIRTYPE, tarfile.CHRTYPE,
                     tarfile.BLKTYPE, tarfile.FIFOTYPE, tarfile.CONTTYPE):
            with self.subTest(kind=kind), self.assertRaises(SnapshotError):
                member = tarfile.TarInfo("agent/other.py")
                member.type = kind
                if kind in (tarfile.SYMTYPE, tarfile.LNKTYPE):
                    member.linkname = "agent/example.py"
                read_snapshot_archive(archive([(member, b"")]))

    def test_rejects_extended_headers_even_if_the_final_path_is_allowed(self):
        pax = tarfile.TarInfo("agent/example.py")
        pax.pax_headers = {"path": "agent/rewritten.py"}
        for data in (
            archive([(pax, b"abc")], format=tarfile.PAX_FORMAT),
            archive([("agent/" + "a" * 101 + ".py", b"abc")], format=tarfile.GNU_FORMAT),
        ):
            with self.subTest(prefix=data[:12]), self.assertRaises(SnapshotError):
                read_snapshot_archive(data)

    def test_rejects_regular_headers_carrying_links_hidden_paths_or_device_data(self):
        for start, replacement in ((157, b"source.py"), (50, b"hidden.py"),
                                   (329, b"0000001\0"), (500, b"metadata")):
            with self.subTest(offset=start), self.assertRaises(SnapshotError):
                read_snapshot_archive(replace_header_field(self.data, start, replacement))

    def test_rejects_protected_paths_traversal_and_collisions(self):
        for entries in (
            [("agent/../escape.py", b"")], [("kernel/config.py", b"")],
            [("/agent/example.py", b"")],
            [("agent/file.py", b""), ("agent/file.py/child.py", b"")],
        ):
            with self.subTest(entries=entries), self.assertRaises(SnapshotError):
                read_snapshot_archive(archive(entries))

    def test_any_name_links_and_executables_round_trip(self):
        from evolution_lab.snapshot_archive import write_snapshot_archive
        files = (("agent/.env", b"x"), ("agent/Dockerfile", b"FROM x\n"), ("agent/ä ü/COM1", b""),
                 ("agent/run.sh", b"#!/bin/sh\n"), ("agent/" + "n" * 200, b"long"))
        links = (("agent/link", "/etc/passwd"), ("agent/rel", "run.sh"))
        data = write_snapshot_archive(files, links=links, executable=frozenset({"agent/run.sh"}))
        snapshot = read_snapshot_archive(data)
        self.assertEqual(snapshot.files, tuple(sorted(files)))
        self.assertEqual(snapshot.links, tuple(sorted(links)))
        self.assertEqual(snapshot.executable, frozenset({"agent/run.sh"}))
        kinds = {item.path: item.kind for item in snapshot.identity.files}
        self.assertEqual((kinds["agent/link"], kinds["agent/run.sh"], kinds["agent/.env"]), ("link", "executable", "file"))

    def test_rejects_bad_checksum_invalid_size_or_truncated_body(self):
        for data in (
            b"x" + self.data[1:],
            replace_header_field(self.data, 100, b"-000644\0"),
            replace_header_field(self.data, 124, b"0000000000\x002"),
            replace_header_field(self.data, 124, b"\x80" + b"\0" * 10 + b"\x03"),
            self.data[:tarfile.BLOCKSIZE],
            self.data[:-1],
        ):
            with self.subTest(length=len(data)), self.assertRaises(SnapshotError):
                read_snapshot_archive(data)

    def test_rejects_unterminated_trailing_nonzero_and_excess_zero_data(self):
        data_end = tarfile.BLOCKSIZE + 3
        nonzero_body_padding = self.data[:data_end] + b"x" + self.data[data_end + 1:]
        for data in (
            self.data[:3 * tarfile.BLOCKSIZE], self.data[:-1] + b"x", self.data + self.data,
            self.data + bytes(tarfile.BLOCKSIZE), nonzero_body_padding,
        ):
            with self.subTest(length=len(data)), self.assertRaises(SnapshotError):
                read_snapshot_archive(data)

    def test_enforces_file_byte_total_byte_and_count_limits_exactly(self):
        entries = [("agent/a.py", b"12"), ("agent/b.py", b"345")]
        data = archive(entries)
        result = read_snapshot_archive(data, max_files=2, max_file_bytes=3, max_total_bytes=5)
        self.assertEqual(result.identity, identify(entries))
        for limits in ({"max_files": 1}, {"max_file_bytes": 2}, {"max_total_bytes": 4}, {"max_files": 0}):
            with self.subTest(limits=limits), self.assertRaises(SnapshotError):
                read_snapshot_archive(data, **limits)

    def test_default_has_no_size_or_count_cap(self):
        entries = [("agent/large.py", bytes(3 * 1024 * 1024))] + [(f"agent/m{i}.py", b"x") for i in range(1100)]
        self.assertEqual(len(read_snapshot_archive(archive(entries)).files), 1101)

    def test_rejects_empty_compressed_mutable_oversize_or_non_ustar_archives(self):
        for data in (b"", archive([]), gzip.compress(self.data), bytearray(self.data),
                     bytes(18 * 1024 * 1024), archive([("agent/example.py", b"x")], format=tarfile.GNU_FORMAT)):  # zero blocks: no files
            with self.subTest(type=type(data).__name__, length=len(data)), self.assertRaises(SnapshotError):
                read_snapshot_archive(data)


if __name__ == "__main__":
    unittest.main()
