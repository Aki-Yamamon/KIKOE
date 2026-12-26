"""録音中の data/input/rec_*.wav.part を追いかけて、話の切れ目ごとに文字起こしする。

`kikoe serve` の中で別スレッドとして動く。録音側（ingest.py）には手を入れない。
結果はブラウザに表示し、data/live/<録音名>.txt にも追記する。
"""

import logging
import os
import queue
import struct
import sys
import threading
import time
from pathlib import Path

import numpy as np
from faster_whisper.vad import VadOptions, get_speech_timestamps
from scipy.signal import resample_poly

from kikoe.transcribe import load_model, recognize

RATE = 16000            # 認識に使う周波数
HEADER = 44             # recorder.py が書く wav ヘッダーの長さ
POLL_SEC = 0.2
END_SILENCE_SEC = 0.3   # VAD の区間の後ろに、これだけ余白があれば話し終わり
MAX_UTTERANCE_SEC = 20  # 話し続けていても、ここで区切る
MAX_BATCH_SEC = 28      # 認識待ちをまとめる上限（Whisper の窓は30秒）
STALL_SEC = 10          # 増えなくなった .part は終了とみなす

VAD = VadOptions(min_silence_duration_ms=600, speech_pad_ms=200)


def open_shared(path):
    """読んでいる間も、録音側が改名できるように開く（Windows 対策）。"""
    if os.name != "nt":
        return open(path, "rb")

    import ctypes
    import msvcrt
    from ctypes import wintypes

    create = ctypes.WinDLL("kernel32", use_last_error=True).CreateFileW
    create.restype = wintypes.HANDLE
    create.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                       wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    # GENERIC_READ、共有は read | write | delete、OPEN_EXISTING
    handle = create(str(path), 0x80000000, 0x7, None, 3, 0x80, None)
    if handle == wintypes.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    return os.fdopen(msvcrt.open_osfhandle(handle, os.O_RDONLY), "rb")


def read_from(path, offset):
    """offset バイト目以降を読む。ファイルがなければ None。"""
    try:
        with open_shared(path) as f:
            f.seek(offset)
            return f.read()
    except FileNotFoundError:
        return None


def file_size(path):
    try:
        with open_shared(path) as f:
            return f.seek(0, os.SEEK_END)
    except OSError:
        return 0


def to_16k(pcm, rate):
    audio = pcm.astype(np.float32) / 32768.0
    if rate == RATE or len(audio) == 0:
        return audio
    g = int(np.gcd(RATE, rate))
    return resample_poly(audio, RATE // g, rate // g).astype(np.float32)


def quietest_point(audio):
    """末尾5秒の中で、いちばん静かな 0.1 秒の中央を返す（長い発話を区切る位置）。"""
    step = RATE // 10
    start = max(0, len(audio) - 5 * RATE)
    positions = range(start, len(audio) - step + 1, step)
    best = min(positions, key=lambda i: float(np.mean(audio[i:i + step] ** 2)))
    return best + step // 2


class Splitter:
    """PCM を受け取り、話し終わりごとに (開始秒, 16kHz音声) を取り出す。"""

    def __init__(self, rate):
        self.rate = rate
        self.pcm = np.empty(0, dtype=np.int16)
        self.offset = 0  # self.pcm の先頭が、録音の何サンプル目か

    def add(self, pcm):
        self.pcm = np.concatenate([self.pcm, pcm])

    def _drop(self, n):
        self.pcm = self.pcm[n:]
        self.offset += n

    def take(self, final=False):
        """区切れた発話があれば返す。なければ None。"""
        audio = to_16k(self.pcm, self.rate)
        if len(audio) < RATE // 2 and not final:
            return None
        speech = get_speech_timestamps(audio, VAD) if len(audio) else []
        if not speech:
            # 無音が溜まらないように、直近の0.5秒だけ残す
            self._drop(max(0, len(self.pcm) - self.rate // 2))
            return None

        first, last = speech[0]["start"], speech[-1]["end"]
        if final or len(audio) - last >= END_SILENCE_SEC * RATE:
            end = last
        elif len(audio) - first >= MAX_UTTERANCE_SEC * RATE:
            end = quietest_point(audio)
        else:
            return None

        start_sec = self.offset / self.rate + first / RATE
        chunk = audio[first:end]
        self._drop(min(len(self.pcm), int(end * self.rate / RATE)))
        return start_sec, chunk


def field(segment, key):
    return segment[key] if isinstance(segment, dict) else getattr(segment, key)


def clock(sec):
    m, s = divmod(int(sec), 60)
    h, m = divmod(m, 60)
    return f"{h:02}:{m:02}:{s:02}"


def recognize_batch(model, batch, lang):
    """待っている発話をまとめて認識し、(開始秒, 文) のリストを返す。"""
    gap = np.zeros(int(0.3 * RATE), dtype=np.float32)
    parts, marks, length = [], [], 0
    for start_sec, audio in batch:
        marks.append((length / RATE, start_sec))
        parts += [audio, gap]
        length += len(audio) + len(gap)

    lines = []
    for seg in recognize(model, np.concatenate(parts), lang=lang, vad=True, words=False):
        text = field(seg, "text").strip()
        if not text:
            continue
        t = field(seg, "start")
        at, real = [m for m in marks if m[0] <= t + 0.1][-1]
        lines.append((real + max(0.0, t - at), text))
    return lines


def wait_for_recording(input_dir):
    """サイズが増えている .part を待つ（落ちて残った古い .part は選ばない）。"""
    sizes = {}
    while True:
        for part in input_dir.glob("rec_*.wav.part"):
            size = file_size(part)
            if part in sizes and size > sizes[part] and size > HEADER:
                return part
            sizes[part] = size
        time.sleep(POLL_SEC)


class LiveTranscriber:
    """追いかける側と認識する側の2スレッド。画面には snapshot() の内容を渡す。"""

    def __init__(self, input_dir, lang, model_name, threads=0):
        self.input_dir = Path(input_dir)
        self.live_dir = self.input_dir.parent / "live"
        self.lang, self.model_name, self.threads = lang, model_name, threads
        self.jobs = queue.Queue()
        self.lock = threading.Lock()
        self.status, self.name, self.recording = "loading", None, False
        self.lines, self.pending = [], 0

    def start(self):
        threading.Thread(target=self._run, daemon=True).start()

    def snapshot(self):
        with self.lock:
            return {"status": self.status, "name": self.name, "recording": self.recording,
                    "pending": self.pending, "lines": list(self.lines)}

    def _run(self):
        # 画面が毎秒取りに来るので、そのアクセスログは出さない
        logging.getLogger("uvicorn.access").addFilter(lambda r: "/api/live" not in r.getMessage())
        try:
            self.live_dir.mkdir(parents=True, exist_ok=True)
            model = load_model(self.model_name, self.threads)
        except Exception as e:
            print(f"NG: 録音中の文字起こしを始められません: {e}", file=sys.stderr, flush=True)
            self.status = "error"
            return
        self.status = "ready"
        threading.Thread(target=self._recognize_loop, args=(model,), daemon=True).start()
        while True:
            try:
                self._follow(wait_for_recording(self.input_dir))
            except Exception as e:  # 1回の失敗で止めない
                print(f"NG: 録音の読み取り: {e}", file=sys.stderr, flush=True)
                time.sleep(POLL_SEC)
            finally:
                self.recording = False

    def _recognize_loop(self, model):
        """認識中に溜まった発話は、次の1回にまとめる。"""
        held = None
        while True:
            job = held or self.jobs.get()
            held = None
            name, start_sec, audio = job
            batch, total = [(start_sec, audio)], len(audio)
            while True:
                try:
                    nxt = self.jobs.get_nowait()
                except queue.Empty:
                    break
                if nxt[0] != name or total + len(nxt[2]) > MAX_BATCH_SEC * RATE:
                    held = nxt
                    break
                batch.append((nxt[1], nxt[2]))
                total += len(nxt[2])

            try:
                for sec, text in recognize_batch(model, batch, self.lang):
                    line = f"[{clock(sec)}] {text}"
                    with self.lock:
                        if name == self.name:
                            self.lines.append(line)
                    with (self.live_dir / f"{name}.txt").open("a", encoding="utf-8") as f:
                        f.write(line + "\n")
            except Exception as e:
                print(f"NG: {name}: {e}", file=sys.stderr, flush=True)
            finally:
                with self.lock:
                    if name == self.name:
                        self.pending -= len(batch)

    def _follow(self, part):
        """1回の録音を最後まで追いかける。"""
        wav = part.with_suffix("")  # rec_x.wav.part -> rec_x.wav
        head = read_from(part, 0) or read_from(wav, 0)
        if head is None or len(head) < HEADER:
            return
        rate = struct.unpack_from("<I", head, 24)[0]
        name = wav.stem
        with self.lock:
            self.name, self.lines, self.pending, self.recording = name, [], 0, True
        splitter = Splitter(rate)
        offset, last_growth = HEADER, time.monotonic()

        final = False
        while not final:
            data = read_from(part, offset)
            if data is None:  # 停止して改名された。残りを .wav から読む
                data, final = read_from(wav, offset) or b"", True
            data = data[:len(data) // 2 * 2]
            if data:
                offset += len(data)
                last_growth = time.monotonic()
                splitter.add(np.frombuffer(data, dtype="<i2"))
            elif time.monotonic() - last_growth > STALL_SEC:
                final = True

            utterance = splitter.take(final)
            if utterance:
                with self.lock:
                    self.pending += 1
                self.jobs.put((name, *utterance))
            if not final:
                time.sleep(POLL_SEC)
