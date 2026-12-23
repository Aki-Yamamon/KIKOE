"""ビューアのHTTPサーバー。出力フォルダの内容をブラウザへ渡す。"""
from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from kikoe.viewer.analysis import compute_peaks

STATIC_DIR = Path(__file__).parent / "static"


def create_app(output_dir: Path, input_dir: Path) -> FastAPI:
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

    @app.get("/api/items/{name}/audio")
    def get_audio(name: str) -> FileResponse:
        """再生用の元wav。Range指定（シーク）に対応する。"""
        path = audio_path(load_meta(name)[1])
        if path is None:
            raise HTTPException(404, f"{input_dir} に元のwavがありません")
        return FileResponse(path, media_type="audio/wav")

    @app.get("/")
    def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    return app
