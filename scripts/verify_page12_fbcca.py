import sys
import warnings
from pathlib import Path

import numpy as np

try:
    from sklearn.exceptions import ConvergenceWarning
    warnings.filterwarnings("ignore", category=ConvergenceWarning)
except Exception:
    pass

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from page12 import (  # noqa: E402
    AsyncSSVEPAnalyzer,
    DEFAULT_TARGET_FREQS,
    FBCCA_NUM_HARMONICS,
    SAMPLING_RATE,
    SSVEPInferenceWorker,
    WINDOW_SECONDS,
)


def synthesize_ssvep(freq, seed, noise_std=0.18):
    rng = np.random.default_rng(seed)
    n_samples = int(SAMPLING_RATE * WINDOW_SECONDS)
    t = np.arange(n_samples, dtype=np.float64) / SAMPLING_RATE
    channels = []

    for _ in range(6):
        phase = rng.uniform(0, 2 * np.pi)
        gain = rng.uniform(0.9, 1.15)
        y = np.zeros_like(t)

        for harmonic in range(1, FBCCA_NUM_HARMONICS + 1):
            y += (gain / harmonic) * np.sin(
                2 * np.pi * harmonic * freq * t + phase + harmonic * 0.17
            )

        y += rng.normal(0.0, noise_std, size=n_samples)
        channels.append(y)

    return np.asarray(channels, dtype=np.float32)


def repeated_predict(analyzer, data, repeats=8):
    result = None
    for _ in range(repeats):
        result = analyzer.predict(data)
    return result


def assert_target_hits():
    freqs = list(DEFAULT_TARGET_FREQS)
    for expected_idx, freq in enumerate(freqs):
        analyzer = AsyncSSVEPAnalyzer(freqs, SAMPLING_RATE)
        data = synthesize_ssvep(freq, seed=expected_idx)
        result = repeated_predict(analyzer, data)
        assert result.best_idx == expected_idx, (
            f"{freq} Hz classified as index {result.best_idx}; "
            f"raw={np.round(result.raw_scores, 4)}, evidence={np.round(result.evidence_scores, 4)}"
        )
        assert result.confirmed, (
            f"{freq} Hz reached best index but did not confirm; "
            f"confidence={result.confidence:.3f}, margin={result.margin:.3f}, ratio={result.ratio:.3f}"
        )


def assert_noise_rejected():
    freqs = list(DEFAULT_TARGET_FREQS)
    n_samples = int(SAMPLING_RATE * WINDOW_SECONDS)

    for seed, scale in [(100, 0.3), (101, 4.0)]:
        analyzer = AsyncSSVEPAnalyzer(freqs, SAMPLING_RATE)
        rng = np.random.default_rng(seed)
        noise = rng.normal(0.0, scale, size=(6, n_samples)).astype(np.float32)
        result = repeated_predict(analyzer, noise)
        assert not result.confirmed, (
            f"noise was confirmed as {result.best_idx}; "
            f"confidence={result.confidence:.3f}, margin={result.margin:.3f}, ratio={result.ratio:.3f}"
        )


def assert_half_window_rejected():
    worker = SSVEPInferenceWorker()
    half_window = worker.buffer_len // 2
    with worker.lock:
        worker.valid_samples_per_channel[:] = half_window
        valid_counts = worker.valid_samples_per_channel.copy()

    assert not worker._has_full_window(valid_counts), "half-window data should not be inference-ready"


def main():
    assert_target_hits()
    assert_noise_rejected()
    assert_half_window_rejected()
    print("page12 FBCCA verification passed")


if __name__ == "__main__":
    main()
