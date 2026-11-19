import tempfile
import unittest
from pathlib import Path

from orchestrator.utils import calculate_file_hash


class TestCalculateFileHash(unittest.TestCase):
    def test_known_content(self):
        with tempfile.NamedTemporaryFile(mode="w", delete=False, suffix=".txt") as f:
            f.write("hello world")
            tmp = f.name
        try:
            result = calculate_file_hash(Path(tmp))
            import hashlib
            expected = hashlib.sha256(b"hello world").hexdigest()
            self.assertEqual(result, expected)
        finally:
            Path(tmp).unlink()

    def test_empty_file(self):
        with tempfile.NamedTemporaryFile(mode="w", delete=False, suffix=".txt") as f:
            tmp = f.name
        try:
            result = calculate_file_hash(Path(tmp))
            import hashlib
            expected = hashlib.sha256(b"").hexdigest()
            self.assertEqual(result, expected)
        finally:
            Path(tmp).unlink()

    def test_binary_file(self):
        with tempfile.NamedTemporaryFile(mode="wb", delete=False, suffix=".bin") as f:
            f.write(bytes(range(256)))
            tmp = f.name
        try:
            result = calculate_file_hash(Path(tmp))
            import hashlib
            expected = hashlib.sha256(bytes(range(256))).hexdigest()
            self.assertEqual(result, expected)
        finally:
            Path(tmp).unlink()

    def test_large_file(self):
        with tempfile.NamedTemporaryFile(mode="wb", delete=False, suffix=".bin") as f:
            data = b"A" * (1024 * 1024)  # 1 MB
            f.write(data)
            tmp = f.name
        try:
            result = calculate_file_hash(Path(tmp))
            import hashlib
            expected = hashlib.sha256(data).hexdigest()
            self.assertEqual(result, expected)
        finally:
            Path(tmp).unlink()

    def test_different_content_different_hash(self):
        with tempfile.NamedTemporaryFile(mode="w", delete=False, suffix=".txt") as f:
            f.write("aaa")
            tmp1 = f.name
        with tempfile.NamedTemporaryFile(mode="w", delete=False, suffix=".txt") as f:
            f.write("bbb")
            tmp2 = f.name
        try:
            h1 = calculate_file_hash(Path(tmp1))
            h2 = calculate_file_hash(Path(tmp2))
            self.assertNotEqual(h1, h2)
        finally:
            Path(tmp1).unlink()
            Path(tmp2).unlink()

    def test_same_content_same_hash(self):
        with tempfile.NamedTemporaryFile(mode="w", delete=False, suffix=".txt") as f:
            f.write("same")
            tmp1 = f.name
        with tempfile.NamedTemporaryFile(mode="w", delete=False, suffix=".txt") as f:
            f.write("same")
            tmp2 = f.name
        try:
            h1 = calculate_file_hash(Path(tmp1))
            h2 = calculate_file_hash(Path(tmp2))
            self.assertEqual(h1, h2)
        finally:
            Path(tmp1).unlink()
            Path(tmp2).unlink()

    def test_returns_hex_string(self):
        with tempfile.NamedTemporaryFile(mode="w", delete=False, suffix=".txt") as f:
            f.write("test")
            tmp = f.name
        try:
            result = calculate_file_hash(Path(tmp))
            self.assertEqual(len(result), 64)
            int(result, 16)  # should not raise
        finally:
            Path(tmp).unlink()
