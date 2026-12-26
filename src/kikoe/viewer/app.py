"""ビューアのHTTPサーバー。出力フォルダの内容をブラウザへ渡す。"""
from __future__ import annotations

import io
import json
import math
from pathlib import Path
from typing import Callable

import numpy as np
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from PIL import Image

from kikoe.viewer import ingest
from kikoe.viewer.analysis import apply_colormap, compute_peaks, compute_spectrogram_db

STATIC_DIR = Path(__file__).parent / "static"
NO_CACHE = {"Cache-Control": "no-cache"}  # 毎回サーバーに確認させる（古い画面が残らないように）


class NoCacheStaticFiles(StaticFiles):
    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "no-cache"
        return response


def create_app(
    output_dir: Path, input_dir: Path, convert: Callable[[Path], object] | None = None,
    live=None,
) -> FastAPI:
    """convert は、録音したwavを変換する関数（cli.convert）。None なら録音後に変換しない。

    live は、録音しながらの文字起こし（kikoe.live.LiveTranscriber）。None なら使わない。
    """
    app = FastAPI(title="kikoe viewer")

    def item_dir(name: str) -> Path:
        """出力フォルダ名から、meta.json のあるフォルダを返す（なければ404）。"""
        # フォルダ名そのものだけを許可する（../ などで外に出さない）
        if not name or name in (".", "..") or name != Path(name).name:
            raise HTTPException(404, "見つかりません")
        d = output_dir / name
        if not (d / "meta.json").is_file():
            raise HTTPException(404, "見つかりません")
        return d

    def read_meta(d: Path) -> dict:
        return json.loads((d / "meta.json").read_text(encoding="utf-8"))

    def load_meta(name: str) -> tuple[Path, dict]:
        d = item_dir(name)
        try:
            return d, read_meta(d)
        except (OSError, ValueError):
            raise HTTPException(422, "meta.json を読み込めません")

    def audio_path(meta: dict) -> Path | None:
        """再生用の元wav（data/input 内）。なければ None。"""
        source = meta.get("source_file")
        if not isinstance(source, str) or not source:
            return None
        p = input_dir / Path(source).name  # ディレクトリ部分は使わない
        return p if p.is_file() else None

    @app.get("/api/items")
    def list_items() -> list[dict]:
        """meta.json があるフォルダの一覧。"""
        items = []
        for meta_path in sorted(output_dir.glob("*/meta.json")):
            d = meta_path.parent
            try:
                meta = read_meta(d)
            except (OSError, ValueError):
                continue  # 壊れた出力は一覧に出さない
            items.append(
                {
                    "name": d.name,
                    "source_file": meta.get("source_file"),
                    "duration_sec": meta.get("duration_sec"),
                    "sample_rate_hz": meta.get("sample_rate_hz"),
                    "num_channels": meta.get("num_channels"),
                    "has_transcript": (d / "transcript.json").is_file(),
                    "has_audio": audio_path(meta) is not None,
                }
            )
        return items

    @app.get("/api/items/{name}/meta")
    def get_meta(name: str) -> dict:
        return load_meta(name)[1]

    @app.get("/api/items/{name}/peaks")
    def get_peaks(
        name: str,
        start: float = 0.0,
        end: float | None = None,
        bins: int = Query(2000, ge=1, le=20000),
    ) -> dict:
        """start〜end（秒）を bins 個に分けた、区間ごとの最小値・最大値。"""
        d, meta = load_meta(name)
        wf = meta.get("waveform_file")
        sr = meta.get("sample_rate_hz")
        if not isinstance(wf, str) or wf != Path(wf).name or not isinstance(sr, int) or sr <= 0:
            raise HTTPException(422, "meta.json の内容が不正です")
        if not math.isfinite(start) or (end is not None and not math.isfinite(end)):
            raise HTTPException(422, "start / end が不正です")
        try:
            wave = np.load(d / wf, mmap_mode="r")
        except (OSError, ValueError):
            raise HTTPException(404, "波形ファイルを読み込めません")
        if wave.ndim != 2:
            raise HTTPException(422, "波形の形が不正です")

        start_frame = int(round(max(start, 0.0) * sr))
        end_frame = wave.shape[0] if end is None else int(round(end * sr))
        mins, maxs = compute_peaks(wave, start_frame, end_frame, bins)
        return {
            "start_sec": start_frame / sr,
            "end_sec": min(end_frame, wave.shape[0]) / sr,
            "bins": int(len(mins)),
            "min": mins.round(4).tolist(),
            "max": maxs.round(4).tolist(),
        }

    @app.get("/api/items/{name}/spectrogram")
    def get_spectrogram(
        name: str,
        start: float = 0.0,
        end: float | None = None,
        width: int = Query(2000, ge=16, le=8000),
        height: int = Query(256, ge=16, le=1024),
        n_fft: int = Query(2048, ge=64, le=16384),
        fmax: float = Query(8000.0, ge=100.0, le=1_000_000.0),
        db_min: float = Query(-100.0, ge=-200.0, le=0.0),
        db_max: float = Query(-20.0, ge=-200.0, le=20.0),
    ) -> Response:
        """start〜end（秒）のスペクトログラムをPNGで返す。画像の左端が start、右端が end。

        width は画像の幅の上限。範囲が短くてフレーム数が少ないときは、それより狭くなる
        （表示側で幅に引き伸ばす）。
        """
        d, meta = load_meta(name)
        wf = meta.get("waveform_file")
        sr = meta.get("sample_rate_hz")
        if not isinstance(wf, str) or wf != Path(wf).name or not isinstance(sr, int) or sr <= 0:
            raise HTTPException(422, "meta.json の内容が不正です")
        if not math.isfinite(start) or (end is not None and not math.isfinite(end)):
            raise HTTPException(422, "start / end が不正です")
        if not math.isfinite(fmax) or not math.isfinite(db_min) or not math.isfinite(db_max):
            raise HTTPException(422, "fmax / db_min / db_max が不正です")
        if db_min >= db_max:
            raise HTTPException(422, "db_min は db_max より小さくしてください")
        try:
            wave = np.load(d / wf, mmap_mode="r")
        except (OSError, ValueError):
            raise HTTPException(404, "波形ファイルを読み込めません")
        if wave.ndim != 2:
            raise HTTPException(422, "波形の形が不正です")

        start_frame = int(round(max(start, 0.0) * sr))
        end_frame = wave.shape[0] if end is None else int(round(end * sr))
        db = compute_spectrogram_db(wave, sr, start_frame, end_frame, width, n_fft=n_fft, fmax=fmax)
        if db.size == 0:
            raise HTTPException(422, "範囲が空です")

        # 周波数方向は height に合わせて縮小（時間方向はそのまま。表示側で幅に合わせる）
        img = Image.fromarray(apply_colormap(db, db_min, db_max), "RGB")
        img = img.resize((img.width, height), Image.Resampling.BILINEAR)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return Response(
            buf.getvalue(),
            media_type="image/png",
            headers={
                **NO_CACHE,
                "X-Start-Sec": str(start_frame / sr),
                "X-End-Sec": str(min(end_frame, wave.shape[0]) / sr),
            },
        )

    @app.get("/api/items/{name}/transcript")
    def get_transcript(name: str) -> dict:
        """transcript.json（文ごとの時刻つき）。なければ404。"""
        p = item_dir(name) / "transcript.json"
        if not p.is_file():
            raise HTTPException(404, "文字起こしがありません")
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise HTTPException(422, "transcript.json を読み込めません")

    @app.get("/api/items/{name}/audio")
    def get_audio(name: str) -> FileResponse:
        """再生用の元wav。Range指定（シーク）に対応する。"""
        path = audio_path(load_meta(name)[1])
        if path is None:
            raise HTTPException(404, f"{input_dir} に元のwavがありません")
        return FileResponse(path, media_type="audio/wav")

    @app.get("/api/live")
    def get_live(response: Response) -> dict:
        """録音中（または直前の録音）の文字起こし。"""
        response.headers["Cache-Control"] = "no-store"
        if live is None:
            return {"status": "off", "name": None, "recording": False, "pending": 0, "lines": []}
        return live.snapshot()

    @app.get("/")
    def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html", headers=NO_CACHE)

    ingest.attach(app, output_dir, input_dir, convert)
    app.mount("/static", NoCacheStaticFiles(directory=STATIC_DIR), name="static")
    return app
