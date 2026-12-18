"""Tool Result Schema Compressor for high-density agent tool outputs."""
from .core import (
    CompressionError,
    CompressionPolicy,
    CompressionReport,
    compress_tool_result,
    deduplicate_traceback,
    decompress_tool_result,
)

__version__ = "0.1.0"
__all__ = [
    "CompressionError",
    "CompressionPolicy",
    "CompressionReport",
    "compress_tool_result",
    "deduplicate_traceback",
    "decompress_tool_result",
]
