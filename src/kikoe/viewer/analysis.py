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