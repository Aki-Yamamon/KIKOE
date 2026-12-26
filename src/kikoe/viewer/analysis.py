"""波形の解析（Webに依存しない）。"""
from __future__ import annotations

import numpy as np


def compute_peaks(
    wave: np.ndarray, start_frame: int, end_frame: int, bins: int
) -> tuple[np.ndarray, np.ndarray]:
    """[start_frame, end_frame) を bins 個の区間に分け、各区間の最小値・最大値を返す。

    wave は (num_frames, num_channels)。全チャンネルをまとめた値の範囲を返す。
    np.load(..., mmap_mode="r") で開いた配列を渡せば、必要な範囲だけ読む。
    区間のフレーム数が1未満にならないよう、bins は範囲のフレーム数までに切り詰める。
    """
    n = wave.shape[0]
    start = max(0, min(start_frame, n))
    end = max(start, min(end_frame, n))
    length = end - start
    if length == 0 or bins < 1:
        return np.zeros(0, np.float32), np.zeros(0, np.float32)

    bins = min(bins, length)
    edges = np.linspace(start, end, bins + 1).astype(np.int64)
    mins = np.empty(bins, np.float32)
    maxs = np.empty(bins, np.float32)
    for i in range(bins):
        a = int(edges[i])
        b = max(int(edges[i + 1]), a + 1)  # 空の区間を作らない
        seg = wave[a:b]
        mins[i] = seg.min()
        maxs[i] = seg.max()
    return mins, maxs


# ---------------------------------------------------------------------------
# スペクトログラム（短時間フーリエ変換）
# ---------------------------------------------------------------------------


def hann_window(n: int) -> np.ndarray:
    """ハン窓（周期型）。窓の両端を0に近づけて、切り出しの不連続による漏れを抑える。"""
    return (0.5 - 0.5 * np.cos(2.0 * np.pi * np.arange(n) / n)).astype(np.float32)


def _read_mono(wave: np.ndarray, lo: int, hi: int) -> np.ndarray:
    """[lo, hi) をモノラル（全チャンネルの平均）で読む。ファイルの外側は0で埋める。"""
    n = wave.shape[0]
    out = np.zeros(hi - lo, np.float32)
    a, b = max(lo, 0), min(hi, n)
    if b > a:
        out[a - lo : b - lo] = wave[a:b].mean(axis=1)
    return out


def compute_spectrogram_db(
    wave: np.ndarray,
    sample_rate: int,
    start_frame: int,
    end_frame: int,
    width: int,
    n_fft: int = 2048,
    fmax: float = 8000.0,
    max_frames: int = 100_000,
    batch: int = 512,
) -> np.ndarray:
    """[start_frame, end_frame) のスペクトログラムを dBFS で返す。形は (周波数ビン, 時間列)。

    - 窓長 n_fft、ずらす幅 hop = n_fft // 4 でSTFTをかける（フレームの中心を等間隔に取る）。
    - 時間列が width を超えるときは、同じ列に入るフレームの最大値をとってまとめる。
      範囲が長くても、間引かずに全体を見られる。
    - 振幅は「振幅Aの正弦波が約 20*log10(A) dB になる」ように正規化している（0 dB が満点）。
    - 周波数は 0 〜 fmax（ナイキスト周波数まで）だけ返す。
    - 範囲が極端に長いときは、フレーム数が max_frames を超えないよう hop を広げる。
    """
    n = wave.shape[0]
    start = max(0, min(start_frame, n))
    end = max(start, min(end_frame, n))
    length = end - start
    if length == 0 or width < 1:
        return np.zeros((0, 0), np.float32)

    hop = max(n_fft // 4, -(-length // max_frames))
    n_frames = -(-length // hop)  # 切り上げ
    n_cols = min(width, n_frames)

    bin_hz = sample_rate / n_fft
    n_bins = min(int(min(fmax, sample_rate / 2) / bin_hz) + 1, n_fft // 2 + 1)

    win = hann_window(n_fft)
    scale = 2.0 / float(win.sum())
    half = n_fft // 2
    peak = np.zeros((n_bins, n_cols), np.float32)  # 列ごとの最大振幅

    for k0 in range(0, n_frames, batch):
        k1 = min(k0 + batch, n_frames)
        centers = start + np.arange(k0, k1, dtype=np.int64) * hop
        lo = int(centers[0]) - half
        hi = int(centers[-1]) - half + n_fft
        seg = _read_mono(wave, lo, hi)
        frames = np.lib.stride_tricks.sliding_window_view(seg, n_fft)[::hop]
        mag = np.abs(np.fft.rfft(frames * win, axis=1))[:, :n_bins].T * scale

        cols = (centers - start) * n_cols // length
        uniq, first = np.unique(cols, return_index=True)
        reduced = np.maximum.reduceat(mag, first, axis=1)
        peak[:, uniq] = np.maximum(peak[:, uniq], reduced)

    return (20.0 * np.log10(np.maximum(peak, 1e-10))).astype(np.float32)


# 暗い紫 → 赤 → 橙 → 薄い黄 の順に明るくなる配色（途中の色を線形補間する）
_COLOR_ANCHORS = [
    (0.00, (0, 0, 4)),
    (0.25, (66, 10, 104)),
    (0.50, (180, 40, 80)),
    (0.75, (250, 140, 20)),
    (1.00, (252, 255, 164)),
]


def _build_lut() -> np.ndarray:
    pos = np.array([p for p, _ in _COLOR_ANCHORS])
    cols = np.array([c for _, c in _COLOR_ANCHORS], dtype=np.float64)
    x = np.linspace(0.0, 1.0, 256)
    lut = np.stack([np.interp(x, pos, cols[:, ch]) for ch in range(3)], axis=1)
    return lut.round().astype(np.uint8)


_LUT = _build_lut()


def apply_colormap(db: np.ndarray, db_min: float, db_max: float) -> np.ndarray:
    """dB の配列を画像（高さ, 幅, 3）にする。db_min 以下は暗く、db_max 以上は明るく。

    周波数が低い行が画像の下側になるよう、上下を反転して返す。
    """
    norm = np.clip((db - db_min) / (db_max - db_min), 0.0, 1.0)
    idx = (norm * 255).astype(np.uint8)
    return _LUT[idx][::-1]
