"""コマンドの入口。引数を受け取り、各機能を呼ぶ。"""
import argparse
import json
import sys
from pathlib import Path

import numpy as np

from kikoe.inputwav import load_wav

# コマンドはプロジェクトのルートで実行する
INPUT_DIR = Path("data/input")
OUTPUT_DIR = Path("data/output")


def convert(wav: Path) -> Path:
    out = OUTPUT_DIR / wav.stem
    out.mkdir(parents=True, exist_ok=True)
    meta_path = out / "meta.json"
    meta_path.unlink(missing_ok=True)  # 失敗時に古い結果を残さない

    data, sample_rate, subtype = load_wav(wav)
    np.save(out / "waveform.npy", data)

    meta = {
        "schema_version": 1,
        "source_file": wav.name,
        "source_subtype": subtype,
        "sample_rate_hz": sample_rate,
        "num_frames": data.shape[0],
        "num_channels": data.shape[1],
        "duration_sec": data.shape[0] / sample_rate,
        "waveform_file": "waveform.npy",  # meta.json からの相対パス
        "dtype": str(data.dtype),
    }
    # meta.json は最後に書く（存在すれば出力完了）
    tmp = out / "meta.json.tmp"
    tmp.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(meta_path)
    return out


def run(args: argparse.Namespace) -> int:
    if not Path("pyproject.toml").is_file():
        print("プロジェクトのルートで実行してください", file=sys.stderr)
        return 1
    INPUT_DIR.mkdir(parents=True, exist_ok=True)
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    wavs = sorted(p for p in INPUT_DIR.iterdir() if p.is_file() and p.suffix.lower() == ".wav")
    if args.names:
        by_name = {p.name: p for p in wavs}
        missing = [n for n in args.names if n not in by_name]
        if missing:
            print(f"{INPUT_DIR} に見つかりません: {', '.join(missing)}", file=sys.stderr)
            return 1
        wavs = [by_name[n] for n in dict.fromkeys(args.names)]
    if not wavs:
        print(f"{INPUT_DIR} にwavファイルを置いて、もう一度実行してください")
        return 0

    stems = [p.stem.lower() for p in wavs]
    if len(stems) != len(set(stems)):
        print("拡張子を除くと同じ名前になるwavがあります", file=sys.stderr)
        return 1

    failed = 0
    for wav in wavs:
        try:
            print(f"OK: {wav.name} -> {convert(wav)}")
        except Exception as e:  # 1件の失敗で全体を止めない
            failed += 1
            print(f"NG: {wav.name}: {e}", file=sys.stderr)
    return 1 if failed else 0


def main() -> None:
    parser = argparse.ArgumentParser(prog="kikoe")
    sub = parser.add_subparsers(dest="command", required=True)
    p_run = sub.add_parser("run", help="data/input のwavを変換する")
    p_run.add_argument("names", nargs="*", help="ファイル名（省略すると全件）")
    p_run.set_defaults(func=run)
    args = parser.parse_args()
    sys.exit(args.func(args))