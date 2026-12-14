"""wavの読み込みだけを担当する。"""
from pathlib import Path

import numpy as np
import soundfile as sf


def load_wav(path: Path) -> tuple[np.ndarray, int, str]:
    """(波形, サンプリング周波数, 元の形式) を返す。波形は float32 の (frames, channels)。"""
    with sf.SoundFile(path) as f:
        data = f.read(dtype="float32", always_2d=True)
        return data, f.samplerate, f.subtype