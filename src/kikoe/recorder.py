"""録音したPCMをwavに書き込む（Webに依存しない）。

途中で落ちても再生できるよう、一定量ごとにヘッダーのサイズ欄を書き直す。
"""
from __future__ import annotations

import struct
from pathlib import Path

HEADER_BYTES = 44


def wav_header(sample_rate: int, channels: int, data_bytes: int) -> bytes:
    """16bit PCM の wav ヘッダー（44バイト）。data_bytes は音声データのバイト数。"""
    block = channels * 2
    return struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF", 36 + data_bytes, b"WAVE",
        b"fmt ", 16, 1, channels, sample_rate, sample_rate * block, block, 16,
        b"data", data_bytes,
    )


class WavWriter:
    """16bit PCM を追記していくwavライター。

    write() で書き足し、flush() / close() でヘッダーのサイズ欄を実際の長さに直す。
    ヘッダーを直すまでは、サイズ欄が古いので、プレーヤーによっては再生できない。
    flush_bytes ごとに自動で flush() するので、落ちても直近の flush までは再生できる。
    """

    def __init__(self, path: Path, sample_rate: int, channels: int = 1, flush_bytes: int = 0):
        self.path = path
        self.sample_rate = sample_rate
        self.channels = channels
        self.block = channels * 2
        self.flush_bytes = flush_bytes or sample_rate * self.block  # 既定: 約1秒ごと
        self.data_bytes = 0
        self._since_flush = 0
        self._f = open(path, "wb")
        self._f.write(wav_header(sample_rate, channels, 0))
        self._f.flush()

    @property
    def frames(self) -> int:
        return self.data_bytes // self.block

    def write(self, pcm: bytes) -> None:
        """pcm は 1フレーム（チャンネル数×2バイト）の整数倍であること。"""
        if len(pcm) % self.block:
            raise ValueError("PCMの長さがフレームの整数倍ではありません")
        self._f.write(pcm)
        self.data_bytes += len(pcm)
        self._since_flush += len(pcm)
        if self._since_flush >= self.flush_bytes:
            self.flush()

    def flush(self) -> None:
        end = self._f.tell()
        self._f.seek(0)
        self._f.write(wav_header(self.sample_rate, self.channels, self.data_bytes))
        self._f.seek(end)
        self._f.flush()
        self._since_flush = 0

    def close(self) -> None:
        if not self._f.closed:
            self.flush()
            self._f.close()
