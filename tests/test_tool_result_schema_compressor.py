"""Unit tests for tool-result-schema-compressor."""
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from tool_result_schema_compressor import (
    CompressionError,
    CompressionPolicy,
    compress_tool_result,
    deduplicate_traceback,
    decompress_tool_result,
)
from tool_result_schema_compressor.cli import main as cli_main


class TestToolResultSchemaCompressor(unittest.TestCase):
    def test_columnar_table_fold_and_lossless_roundtrip(self) -> None:
        payload = {
            "items": [
                {"id": i, "service": f"svc-{i}", "healthy": True, "extra": None}
                for i in range(6)
            ]
        }
        rep = compress_tool_result(payload, CompressionPolicy(min_table_rows=3))
        self.assertIn("columnar_table_fold", rep.transforms_applied)
        self.assertIn("prune_empty", rep.transforms_applied)
        self.assertLess(rep.compressed_chars, rep.original_chars)

        restored = decompress_tool_result(rep.compressed_payload)
        expected = [{"id": i, "service": f"svc-{i}", "healthy": True} for i in range(6)]
        self.assertEqual(restored["items"], expected)

    def test_traceback_frame_loop_deduplication(self) -> None:
        frame = '  File "worker.py", line 42, in step\n    return step(x - 1)\n'
        tb = "Traceback (most recent call last):\n" + (frame * 8) + "RecursionError: depth"
        out, changed = deduplicate_traceback(tb)
        self.assertTrue(changed)
        self.assertIn("repeated frame x8", out)
        self.assertLess(len(out), len(tb))

    def test_skips_table_fold_for_heterogeneous_sparse_dicts(self) -> None:
        payload = [
            {"a": 1},
            {"b": 2},
            {"c": 3},
            {"d": 4},
        ]
        rep = compress_tool_result(payload, CompressionPolicy(min_table_rows=3, min_key_overlap_ratio=0.7))
        self.assertNotIn("columnar_table_fold", rep.transforms_applied)
        self.assertIsInstance(rep.compressed_payload, list)

    def test_truncates_oversized_strings(self) -> None:
        payload = {"blob": "A" * 5000}
        rep = compress_tool_result(payload, CompressionPolicy(max_string_chars=300))
        self.assertIn("string_truncate", rep.transforms_applied)
        self.assertLessEqual(len(rep.compressed_payload["blob"]), 300)

    def test_invalid_policy_raises_error(self) -> None:
        with self.assertRaises(CompressionError):
            CompressionPolicy(min_table_rows=1)

    def test_cli_demo_and_input(self) -> None:
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli_main(["--demo"])
        self.assertEqual(rc, 0)
        parsed = json.loads(buf.getvalue())
        self.assertTrue(parsed["demo"])
        self.assertGreater(parsed["report"]["savings_ratio"], 0.2)

        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "resp.json"
            p.write_text(
                json.dumps({"rows": [{"k": i, "v": "x", "empty": ""} for i in range(4)]}),
                encoding="utf-8",
            )
            out = io.StringIO()
            with redirect_stdout(out):
                rc2 = cli_main(["--input", str(p)])
            self.assertEqual(rc2, 0)
            res = json.loads(out.getvalue())
            self.assertIn("columnar_table_fold", res["transforms_applied"])
