import unittest
from evolution_lab.snapshot import identify, SnapshotError


class SnapshotTests(unittest.TestCase):
    def test_order_independent(self):
        a=[('agent/tools/a.py',b'pass\n'),('agent/skills/readme.md',b'text')]
        self.assertEqual(identify(a),identify(reversed(a)))

    def test_exact_bytes_and_paths_matter(self):
        a=identify([('agent/a.py',b'pass\n')]);
        self.assertNotEqual(a.sha256,identify([('agent/a.py',b'pass\r\n')]).sha256)
        self.assertNotEqual(a.sha256,identify([('agent/b.py',b'pass\n')]).sha256)
        self.assertEqual(a.schema_version,1)

    def test_capability_addition_changes_identity(self):
        a=[('agent/prompts.py',b'prompt')]
        self.assertNotEqual(identify(a).sha256,identify(a+[('agent/skills/foo/SKILL.md',b'skill')]).sha256)

    def test_nonportable_paths(self):
        for path in ('/agent/a.py','agent/../a.py','agent/a/../../x.py','agent//a.py','agent/a\\b.py',
                     'C:/agent/a.py','agent/a.py:stream','agent/./a.py','agent/a./b.py','agent/ä.py',
                     'agent/.git/config.py','agent/.env','agent/COM1.py','agent/con/b.py','agent/a.py ',
                     'agent/__pycache__/x.py','agent/credentials/key.txt','agent/a.exe','kernel/a.py'):
            with self.subTest(path=path),self.assertRaises(SnapshotError): identify([(path,b'x')])

    def test_collisions(self):
        cases=[('agent/a.py','agent/A.py'),('agent/a.py','agent/a.py'),
               ('agent/a.py','agent/a.py/b.py'),('agent/a.py/b.py','agent/a.py'),
               ('agent/Tools/a.py','agent/tools/b.py')]
        for a,b in cases:
            with self.subTest(a=a,b=b),self.assertRaises(SnapshotError): identify([(a,b'x'),(b,b'y')])

    def test_size_limits(self):
        with self.assertRaises(SnapshotError): identify([('agent/a.py',b'12')],max_file_bytes=1)
        with self.assertRaises(SnapshotError): identify([('agent/a.py',b'12'),('agent/b.py',b'34')],max_total_bytes=3)
        with self.assertRaises(SnapshotError): identify([('agent/a.py',b''),('agent/b.py',b'')],max_files=1)
        with self.assertRaises(SnapshotError): identify([('agent/a.py',b'')],max_files=0)
        many=[(f'agent/m{i}.py',bytes(2048)) for i in range(1200)]
        self.assertEqual(len(identify(many).files),1200)

    def test_empty_or_mutable_input_rejected(self):
        with self.assertRaises(SnapshotError): identify([])
        with self.assertRaises(SnapshotError): identify([('agent/a.py',bytearray(b'x'))])
        self.assertEqual(identify([('agent/a.py',b'')]).files[0].size,0)


if __name__ == '__main__': unittest.main()
