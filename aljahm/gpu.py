"""Read a throttled GPU utilization and memory sample from nvidia-smi, or nothing when it is unavailable."""
import subprocess
import time
from dataclasses import dataclass

# GPU utilization is a gauge that does not change meaningfully sub-second; cache the reading so
# telemetry never spends more than one nvidia-smi call per interval on a job's critical path.
MIN_INTERVAL_SECONDS = 1.0


@dataclass(frozen=True)
class GpuSample:
    percent: int
    vram_used_mb: int
    vram_total_mb: int


_cached_at = 0.0
_cached_sample: GpuSample | None = None


def _read_gpu() -> GpuSample | None:
    query = "utilization.gpu,memory.used,memory.total"
    try:
        result = subprocess.run(
            ["nvidia-smi", f"--query-gpu={query}", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=True,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    line = result.stdout.strip().splitlines()[0] if result.stdout.strip() else ""
    parts = [piece.strip() for piece in line.split(",")]
    if len(parts) != 3 or not all(piece.isdigit() for piece in parts):
        return None
    percent, used, total = (int(piece) for piece in parts)
    return GpuSample(percent=percent, vram_used_mb=used, vram_total_mb=total)


def sample_gpu() -> GpuSample | None:
    global _cached_at, _cached_sample
    now = time.monotonic()
    if now - _cached_at < MIN_INTERVAL_SECONDS:
        return _cached_sample
    _cached_at = now
    _cached_sample = _read_gpu()
    return _cached_sample
