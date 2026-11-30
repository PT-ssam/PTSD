import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "ptssam_parser"))

try:
    import pdf_parser
except ImportError:  # PyMuPDF 가 없는 환경(파일 작업 extra 미설치)
    pdf_parser = None


@unittest.skipIf(pdf_parser is None, "pymupdf not installed")
class PdfWorkerCountTests(unittest.TestCase):
    def test_half_core_pod_uses_single_process(self):
        """CPU limit 500m 파드는 노드 코어 수와 관계없이 한 프로세스로 파싱한다."""
        with patch.object(pdf_parser, "available_cpus", return_value=0.5):
            self.assertEqual(pdf_parser.default_workers(), 1)

    def test_workers_follow_quota_and_cap_at_four(self):
        for cpus, expected in ((1.0, 1), (2.0, 1), (4.0, 3), (16.0, 4)):
            with self.subTest(cpus=cpus), patch.object(pdf_parser, "available_cpus", return_value=cpus):
                self.assertEqual(pdf_parser.default_workers(), expected)

    def test_env_overrides(self):
        with patch.dict("os.environ", {"PTSSAM_PDF_WORKERS": "2"}):
            self.assertEqual(pdf_parser.default_workers(), 2)

    def test_cgroup_v2_quota_is_read(self):
        def fake_read(self):
            if str(self) == "/sys/fs/cgroup/cpu.max":
                return "50000 100000\n"
            raise OSError
        with patch.object(Path, "read_text", fake_read):
            self.assertEqual(pdf_parser.available_cpus(), 0.5)


if __name__ == "__main__":
    unittest.main()
