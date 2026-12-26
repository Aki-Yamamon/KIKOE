"""録音の受け口（WebSocket）。PCM音声を受け取ってwavに保存し、終わったら変換する。

マイクの種類には依存しない。ブラウザでもマイコンでも、次の形で送ればよい。

  クライアント → サーバー
    1. テキスト（JSON）: {"type": "start", "sample_rate": 48000, "channels": 1, "format": "s16le"}
    2. バイナリ: 生のPCM（16bit・リトルエンディアン・モノラル）。何バイトずつ送ってもよい
    3. テキスト（JSON）: {"type": "stop"}  ← 切断でも終了扱いになる

  サーバー → クライアント（すべてJSON）
    {"type": "started", "name": "rec_...", "sample_rate": 48000}
    {"type": "level", "peak": 0.12, "seconds": 3.4}        0.1秒ぶんごと。peak は 0〜1
    {"type": "stopped", "name": "rec_...", "seconds": 12.3, "converted": true, "message": null}
    {"type": "error", "message": "..."}

保存先は data/input/<名前>.wav。書き込み中は <名前>.wav.part で、終わったら改名する
（`kikoe run` が、書き込み中のファイルを変換しないように）。
"""
from __future__ import annotations

import asyncio
import json
import shutil
from datetime import datetime
from pathlib import Path
from typing import Callable
from urllib.parse import urlparse

import numpy as np
from fastapi import FastAPI, WebSocket

from kikoe.recorder import WavWriter

MIN_RATE, MAX_RATE = 8000, 96000
MAX_SECONDS = 4 * 3600  # 1回の録音の上限
MIN_FREE_BYTES = 200 * 1024 * 1024  # 空き容量がこれ未満なら録音しない
LEVEL_INTERVAL_SEC = 0.1


def parse_start(text: str) -> tuple[int | None, str | None]:
    """start メッセージを検査する。(サンプリング周波数, None) か (None, エラー文) を返す。"""
    try:
        msg = json.loads(text)
    except ValueError:
        return None, "最初のメッセージは JSON で送ってください"
    if not isinstance(msg, dict) or msg.get("type") != "start":
        return None, '最初のメッセージは {"type": "start", ...} にしてください'
    rate = msg.get("sample_rate")
    if isinstance(rate, bool) or not isinstance(rate, int) or not MIN_RATE <= rate <= MAX_RATE:
        return None, f"sample_rate は {MIN_RATE}〜{MAX_RATE} の整数にしてください"
    if msg.get("channels", 1) != 1:
        return None, "channels は 1（モノラル）のみ対応しています"
    if msg.get("format", "s16le") != "s16le":
        return None, "format は s16le（16bit・リトルエンディアン）のみ対応しています"
    return rate, None


def origin_ok(origin: str | None, host: str | None) -> bool:
    """ブラウザからの接続は、このサーバー自身のページからのものだけ許す。

    認証がないので、他のサイトのページが勝手に録音を始められないようにする。
    Origin のない接続（マイコンなど、ブラウザ以外）は許す。
    """
    if not origin:
        return True
    return bool(host) and urlparse(origin).netloc.lower() == host.lower()


def unique_name(input_dir: Path, output_dir: Path, now: datetime | None = None) -> str:
    """rec_日時 の名前を決める。既にあれば _2, _3 ... を付ける。"""
    base = (now or datetime.now()).strftime("rec_%Y%m%d_%H%M%S")
    existing = {p.name.lower() for p in input_dir.iterdir()} if input_dir.is_dir() else set()
    n = 1
    while True:
        name = base if n == 1 else f"{base}_{n}"
        taken = (
            f"{name}.wav".lower() in existing
            or f"{name}.wav.part".lower() in existing
            or (output_dir / name).exists()
        )
        if not taken:
            return name
        n += 1


async def _send(ws: WebSocket, obj: dict) -> None:
    """切断済みでも例外にしない（終了処理の途中で相手が切れていることがあるため）。"""
    try:
        await ws.send_json(obj)
    except Exception:
        pass


async def record_session(
    ws: WebSocket,
    rate: int,
    input_dir: Path,
    output_dir: Path,
    convert: Callable[[Path], object] | None,
) -> None:
    """start を受け付けたあとの録音の本体。終わるまで（切断・停止・上限まで）続く。"""
    name = unique_name(input_dir, output_dir)
    part = input_dir / f"{name}.wav.part"
    wav = input_dir / f"{name}.wav"
    writer = WavWriter(part, rate)
    buf = bytearray()
    level_peak = 0  # 次に送る level までの最大振幅（整数）
    level_frames = 0
    level_every = max(1, int(rate * LEVEL_INTERVAL_SEC))
    reason = None
    try:
        await _send(ws, {"type": "started", "name": name, "sample_rate": rate})
        while True:
            msg = await ws.receive()
            if msg["type"] == "websocket.disconnect":
                break
            data = msg.get("bytes")
            if data is not None:
                buf += data
                usable = len(buf) - len(buf) % 2
                if not usable:
                    continue
                chunk = bytes(buf[:usable])
                del buf[:usable]
                writer.write(chunk)
                samples = np.frombuffer(chunk, dtype="<i2").astype(np.int32)
                level_peak = max(level_peak, int(np.abs(samples).max()))
                level_frames += len(samples)
                if level_frames >= level_every:
                    await _send(ws, {
                        "type": "level",
                        "peak": round(min(level_peak / 32768, 1.0), 4),
                        "seconds": round(writer.frames / rate, 2),
                    })
                    level_peak, level_frames = 0, 0
                if writer.frames >= rate * MAX_SECONDS:
                    reason = f"録音の上限（{MAX_SECONDS // 3600}時間）に達したため、停止しました"
                    break
                continue
            text = msg.get("text")
            if text is not None:
                try:
                    if json.loads(text).get("type") == "stop":
                        break
                except (ValueError, AttributeError):
                    pass  # 解釈できないテキスト（keep-alive など）は無視する
    finally:
        # ファイルの確定は、await を挟まずに先に済ませる（途中で止められても、wavを残すため）
        seconds = writer.frames / rate
        writer.close()
        if writer.frames == 0:
            part.unlink(missing_ok=True)
            saved = False
        else:
            part.replace(wav)
            saved = True

    converted, message = False, reason
    if not saved:
        message = "音声が届かなかったため、保存しませんでした"
    elif convert is None:
        message = message or "変換は行っていません（kikoe run で変換してください）"
    else:
        try:
            await asyncio.to_thread(convert, wav)
            converted = True
        except Exception as e:  # 変換に失敗しても、wav は残してある
            message = f"変換に失敗しました（wav は保存済み。kikoe run で再試行できます）: {e}"
    await _send(ws, {
        "type": "stopped",
        "name": name if saved else None,
        "seconds": round(seconds, 2),
        "converted": converted,
        "message": message,
    })
    try:
        await ws.close()
    except Exception:
        pass


def attach(
    app: FastAPI, output_dir: Path, input_dir: Path, convert: Callable[[Path], object] | None
) -> None:
    """app に /ws/record を足す。convert は、録音後にwavを変換する関数（cli.convert）。"""
    state = {"busy": False}

    @app.websocket("/ws/record")
    async def ws_record(ws: WebSocket) -> None:
        if not origin_ok(ws.headers.get("origin"), ws.headers.get("host")):
            await ws.close(code=1008)
            return
        await ws.accept()

        first = await ws.receive()
        if first["type"] == "websocket.disconnect":
            return
        if first.get("text") is None:
            rate, err = None, "最初のメッセージは JSON で送ってください"
        else:
            rate, err = parse_start(first["text"])
        if err is None and state["busy"]:
            err = "別の録音が進行中です"
        if err is None:
            input_dir.mkdir(parents=True, exist_ok=True)
            if shutil.disk_usage(input_dir).free < MIN_FREE_BYTES:
                err = "ディスクの空き容量が足りません"
        if err is not None:
            await _send(ws, {"type": "error", "message": err})
            await ws.close()
            return

        state["busy"] = True
        try:
            await record_session(ws, rate, input_dir, output_dir, convert)
        finally:
            state["busy"] = False  # 例外で終わっても、次の録音を受け付けられるようにする
