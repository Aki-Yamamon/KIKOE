"""処理時間の測定。このPCで、リアルタイムの文字起こしができそうかの目安を出す。

指標は RTF（Real Time Factor）= 認識にかかった時間 / 音声の長さ。
RTF が小さいほど速い。1.0 なら、音声と同じ長さの時間がかかる。
"""
from __future__ import annotations

import json
import os
import platform
import time
from importlib import metadata
from pathlib import Path

import numpy as np

from kikoe.transcribe import TARGET_SR, load_model, recognize, to_model_input

WARMUP_SEC = 5.0  # 最初の1回は初期化で遅くなるので、先に短い音声で慣らす


def load_audio(out: Path, seconds: float) -> tuple[np.ndarray, float]:
    """出力フォルダの先頭 seconds 秒を、認識用（16kHzモノラル）にして返す。長さ（秒）も返す。"""
    meta = json.loads((out / "meta.json").read_text(encoding="utf-8"))
    wave = np.load(out / meta["waveform_file"], mmap_mode="r")
    sr = meta["sample_rate_hz"]
    n = min(wave.shape[0], max(1, int(seconds * sr)))
    audio = to_model_input(np.asarray(wave[:n]), sr)
    return audio, len(audio) / TARGET_SR


def measure(model, audio: np.ndarray, lang: str, vad: bool) -> dict:
    """慣らし運転のあと、audio 全体の認識にかかった時間を測る。"""
    recognize(model, audio[: int(WARMUP_SEC * TARGET_SR)], lang, vad)
    t0 = time.perf_counter()
    segments = recognize(model, audio, lang, vad)
    elapsed = time.perf_counter() - t0
    audio_sec = len(audio) / TARGET_SR
    return {
        "run_sec": elapsed,
        "rtf": elapsed / audio_sec,
        "segments": len(segments),
        "chars": sum(len(s["text"]) for s in segments),
        "first_start": segments[0]["start"] if segments else 0.0,  # 最初の文の位置（秒）
    }


def measure_clips(
    model, audio: np.ndarray, offset_sec: float, lengths: list[float], lang: str, vad: bool
) -> list[dict]:
    """短い音声（話し終えた1区間を想定）を1回認識するのにかかる時間を測る。

    Whisper は短い音声でも30秒分の窓に埋めて処理するので、長い音声の RTF からは
    見積もれない。「話し終えてから文字が出るまで」の目安になる。
    単語ごとの時刻なし／ありの両方を測る（リアルタイムでは、なしにすると速くできる）。
    offset_sec から切り出す（話し声のある位置を渡す）。足りないときは手前にずらす。
    """
    results = []
    for length in lengths:
        n = int(length * TARGET_SR)
        if len(audio) < n:
            continue  # 測る音声が、その長さに満たない
        start = max(0, min(int(offset_sec * TARGET_SR), len(audio) - n))
        clip = audio[start : start + n]
        row = {"length": length}
        for key, words in (("plain_sec", False), ("words_sec", True)):
            t0 = time.perf_counter()
            recognize(model, clip, lang, vad, words=words)
            row[key] = time.perf_counter() - t0
        results.append(row)
    return results


def verdict(rtf: float) -> str:
    """RTF の目安（経験則。話し続けたときに遅れが溜まるかどうかの見当）。"""
    if rtf <= 0.5:
        return "区間ごとのリアルタイム認識が見込めます"
    if rtf <= 1.0:
        return "ぎりぎりです（話し続けると遅れが溜まる可能性があります）"
    return "リアルタイムには追いつきません（小さいモデルへ変える、など）"


def environment(threads: int = 0) -> list[str]:
    """結果を他のPCと比べるための、環境の情報。"""
    try:
        fw = metadata.version("faster-whisper")
    except metadata.PackageNotFoundError:
        fw = "不明"
    return [
        f"OS: {platform.system()} {platform.release()} / Python {platform.python_version()}",
        f"CPU: {platform.processor() or platform.machine()}（論理コア数 {os.cpu_count()}）",
        f"faster-whisper: {fw} / スレッド数: {threads if threads > 0 else '既定'}",
    ]


def format_result(model_name: str, load_sec: float, r: dict) -> str:
    speed = 1.0 / r["rtf"] if r["rtf"] > 0 else float("inf")
    return (
        f"  {model_name:<10} 読み込み {load_sec:6.1f} 秒 / 認識 {r['run_sec']:7.1f} 秒 / "
        f"RTF {r['rtf']:.2f}（実時間の {speed:.1f} 倍速）/ {r['segments']} 文・{r['chars']} 字\n"
        f"             → {verdict(r['rtf'])}"
    )


def format_clip(row: dict) -> str:
    return (
        f"             {row['length']:g} 秒の音声を1回認識: "
        f"単語の時刻なし {row['plain_sec']:.1f} 秒 / あり {row['words_sec']:.1f} 秒"
    )


def bench(
    out: Path,
    models: list[str],
    seconds: float,
    lang: str,
    vad: bool,
    clips: list[float],
    threads: int = 0,
) -> int:
    """models を順に測って結果を表示する。失敗したモデルの数を返す。"""
    audio, audio_sec = load_audio(out, seconds)
    for line in environment(threads):
        print(line)
    print(f"音声: {out.name}（先頭 {audio_sec:.1f} 秒）/ 言語 {lang} / VAD {'あり' if vad else 'なし'}")
    print("モデルごとの結果:")

    failed = 0
    low_speech = False
    for name in models:
        try:
            t0 = time.perf_counter()
            model = load_model(name, threads)
            load_sec = time.perf_counter() - t0
            r = measure(model, audio, lang, vad)
            print(format_result(name, load_sec, r), flush=True)
            low_speech = low_speech or r["chars"] < audio_sec  # 1秒に1字未満なら、ほぼ話し声がない
            if clips:
                for row in measure_clips(model, audio, r["first_start"], clips, lang, vad):
                    print(format_clip(row), flush=True)
        except Exception as e:  # 1つのモデルの失敗で全体を止めない
            failed += 1
            print(f"  {name:<10} NG: {e}")
    if clips:
        print("※ 短い音声1回の時間が、話し終えてから文字が出るまでの遅れの目安です。")
    print("※ RTF は音声の内容で変わります（無音が多いと速く出ます）。話し声を含む音声で測ってください。")
    if low_speech:
        print(
            "※ 認識された文字がとても少ないです。話し声がほとんどない音声かもしれません。"
            "`kikoe bench 名前.wav` で、話し声のある音声を指定してください。"
        )
    return failed
