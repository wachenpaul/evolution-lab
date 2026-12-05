from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from evolution_lab.coding_image import prepare_coding_context
from evolution_lab.coding_job import training_coding_job
from evolution_lab.sandbox import PinnedSandboxImage, SandboxError, prepare_fixture, CODING_SOURCE_LABEL
from test_sandbox import IMAGE_ID, image_inspect


class CodingJobTests(unittest.TestCase):
    def test_coding_image_source_must_match_the_reviewed_candidate(self):
        job = training_coding_job('normalize-tags')
        image = PinnedSandboxImage(IMAGE_ID)
        inspection = image_inspect()
        with self.assertRaisesRegex(SandboxError, 'coding image source digest'):
            prepare_fixture(image, job.request, inspection)
        inspection['Config']['Labels'] = {CODING_SOURCE_LABEL: job.candidate_sha256}
        admitted = prepare_fixture(image, job.request, inspection)
        self.assertNotIn(job.candidate_sha256.encode(), admitted.stdin)
        self.assertNotIn(job.case.sha256.encode(), admitted.stdin)
        with self.assertRaisesRegex(SandboxError, 'coding image source digest'):
            prepare_fixture(image, replace(job, candidate_sha256='0' * 64).request, inspection)

    def test_candidate_packaging_rejects_an_unreviewed_or_altered_source(self):
        with TemporaryDirectory() as work:
            root = Path(work)
            source = root / 'candidate.py'
            source.write_text('def tags(values):\n    return []\n', encoding='ascii')
            for expected in (None, '0' * 64):
                with self.subTest(expected=expected), self.assertRaises(ValueError):
                    prepare_coding_context(root / 'build', source=source, expected_sha256=expected)
                self.assertFalse((root / 'build').exists())


if __name__ == '__main__':
    unittest.main()
