"""文字起こし。waveform.npy / meta.json から transcript.json / transcript.txt を作る。

認識エンジンは faster-whisper（CPU, int8）。
16kHzモノラルへの変換は認識側の都合なので、このモジュール内だけで行い、
waveform.npy 自体は書き換えない。
"""
from __future__ import annotations

import json
from math import gcd
from pathlib import Path

import numpy as np

SCHEMA_VERSION = 1
TARGET_SR = 16000
DEFAULT_MODEL = "small"
LANGS = ("ja", "en")
TRANSCRIPT_FILES = ("transcript.json", "transcript.txt")


def load_model(name: str, threads: int = 0):
    """モデルを読み込む（重いので呼び出し側で1回だけ呼ぶ。初回はダウンロードあり）。

    threads は計算に使うCPUスレッド数。0 ならライブラリの既定に任せる。
    """
    from faster_whisper import WhisperModel

    return WhisperModel(name, device="cpu", compute_type="int8", cpu_threads=threads)


def to_model_input(wave: np.ndarray, sample_rate: int) -> np.ndarray:
    """(num_frames, num_channels) -> 16kHz モノラル float32。"""
    mono = wave.mean(axis=1) if wave.ndim == 2 else wave
    mono = mono.astype(np.float32, copy=False)
    if sample_rate != TARGET_SR:
        from scipy.signal import resample_poly

        g = gcd(sample_rate, TARGET_SR)
        mono = resample_poly(mono, TARGET_SR // g, sample_rate // g)
    return np.ascontiguousarray(mono, dtype=np.float32)


def _fmt_time(sec: float) -> str:
    ms = round(sec * 1000)
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}.{ms:03d}"


def _build_text(segments: list[dict], timestamps: bool) -> str:
    lines = []
    for seg in segments:
        if timestamps:
            lines.append(f"[{_fmt_time(seg['start'])} --> {_fmt_time(seg['end'])}] {seg['text']}")
        else:
            lines.append(seg["text"])
    return "\n".join(lines) + "\n"


def _write_atomic(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def recognize(
    model, audio: np.ndarray, lang: str, vad: bool = True, words: bool = True
) -> list[dict]:
    """16kHzモノラルの音声を認識して、文のリスト（時刻つき）を返す。

    返す各要素: {"start", "end", "text", "words": [{"start", "end", "word"}]}。
    時刻は audio の先頭からの秒数。文字起こし・bench・リアルタイム認識で共通に使う。
    words=False にすると単語ごとの時刻を求めない（速くなる。その場合 words は空になる）。
    """
    # segments は遅延評価のジェネレータ。ここで回すと実際の認識が進む
    raw_segments, _info = model.transcribe(
        audio,
        language=lang,
        word_timestamps=words,
        vad_filter=vad,  # 歌や伴奏つきの音声では False の方が拾えることがある
        condition_on_previous_text=False,  # 途中で止まる・同じ文の繰り返しを防ぐ
        beam_size=5,
    )

    segments = []
    for seg in raw_segments:
        text = seg.text.strip()
        if not text:
            continue
        segments.append(
            {
                "start": round(seg.start, 3),
                "end": round(seg.end, 3),
                "text": text,
                "words": [
                    {"start": round(w.start, 3), "end": round(w.end, 3), "word": w.word}
                    for w in (seg.words or [])
                ],
            }
        )
    return segments


def transcribe_dir(
    model, out: Path, lang: str, model_name: str, timestamps: bool, vad: bool = True
) -> Path:
    """data/output/<wav名>/ を文字起こしする。meta.json が必要。"""
    for name in TRANSCRIPT_FILES:  # 失敗時に古い結果を残さない
        (out / name).unlink(missing_ok=True)

    meta = json.loads((out / "meta.json").read_text(encoding="utf-8"))
    wave = np.load(out / meta["waveform_file"])
    audio = to_model_input(wave, meta["sample_rate_hz"])

    segments = recognize(model, audio, lang, vad)

    transcript = {
        "schema_version": SCHEMA_VERSION,
        "source_file": meta["source_file"],
        "language": lang,
        "model": model_name,
        "duration_sec": meta["duration_sec"],
        "segments": segments,
    }
    # transcript.json は最後に書く（存在すれば出力完了）
    _write_atomic(out / "transcript.txt", _build_text(segments, timestamps))
    _write_atomic(out / "transcript.json", json.dumps(transcript, ensure_ascii=False, indent=2))
    return out / "transcript.txt"
