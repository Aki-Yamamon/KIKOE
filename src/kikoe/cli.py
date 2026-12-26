"""コマンドの入口。引数を受け取り、各機能を呼ぶ。"""
import argparse
import json
import sys
from pathlib import Path

import numpy as np

from kikoe.inputwav import load_wav
from kikoe.transcribe import DEFAULT_MODEL, LANGS, TRANSCRIPT_FILES, load_model, transcribe_dir

# コマンドはプロジェクトのルートで実行する
INPUT_DIR = Path("data/input")
OUTPUT_DIR = Path("data/output")


def convert(wav: Path) -> Path:
    out = OUTPUT_DIR / wav.stem
    out.mkdir(parents=True, exist_ok=True)
    meta_path = out / "meta.json"
    meta_path.unlink(missing_ok=True)  # 失敗時に古い結果を残さない
    for name in TRANSCRIPT_FILES:  # 波形が変わるので古い文字起こしも消す
        (out / name).unlink(missing_ok=True)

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


def run_transcribe(args: argparse.Namespace) -> int:
    if not Path("pyproject.toml").is_file():
        print("プロジェクトのルートで実行してください", file=sys.stderr)
        return 1

    if not _threads_ok(args):
        return 1
    if args.names:
        # run と同じく wav のファイル名で指定する（拡張子なしでも可）
        dirs = [OUTPUT_DIR / Path(n).stem for n in dict.fromkeys(args.names)]
        missing = [d.name for d in dirs if not (d / "meta.json").is_file()]
        if missing:
            print(
                f"{OUTPUT_DIR} に変換済みの出力がありません（先に kikoe run）: {', '.join(missing)}",
                file=sys.stderr,
            )
            return 1
    else:
        dirs = sorted(p.parent for p in OUTPUT_DIR.glob("*/meta.json"))
    if not dirs:
        print("変換済みの出力がありません。先に uv run kikoe run を実行してください")
        return 0

    print(f"モデル読み込み: {args.model}（初回はダウンロードに時間がかかります）")
    try:
        model = load_model(args.model, args.threads)
    except Exception as e:
        print(f"NG: モデルを読み込めません: {e}", file=sys.stderr)
        return 1

    failed = 0
    for out in dirs:
        try:
            txt = transcribe_dir(
                model, out, args.lang, args.model, not args.no_timestamps, not args.no_vad
            )
            print(f"OK: {out.name} -> {txt}")
        except Exception as e:  # 1件の失敗で全体を止めない
            failed += 1
            print(f"NG: {out.name}: {e}", file=sys.stderr)
    return 1 if failed else 0


def _threads_ok(args: argparse.Namespace) -> bool:
    if args.threads < 0:
        print("--threads は 0 以上にしてください（0 は既定）", file=sys.stderr)
        return False
    return True


def _parse_clips(text: str) -> list[float] | None:
    """"3,5,10" → [3.0, 5.0, 10.0]。空または "0" は測らない（[]）。不正なら None。"""
    items = [t.strip() for t in text.split(",") if t.strip()]
    if not items or items == ["0"]:
        return []
    try:
        values = [float(x) for x in items]
    except ValueError:
        return None
    return values if all(0 < v < float("inf") for v in values) else None


def run_bench(args: argparse.Namespace) -> int:
    if not Path("pyproject.toml").is_file():
        print("プロジェクトのルートで実行してください", file=sys.stderr)
        return 1
    if not _threads_ok(args):
        return 1
    models = [m.strip() for m in args.models.split(",") if m.strip()]
    if not models:
        print("--models にモデル名を指定してください", file=sys.stderr)
        return 1
    if not (args.seconds > 0 and args.seconds < float("inf")):
        print("--seconds は 0 より大きい数にしてください", file=sys.stderr)
        return 1

    clips = _parse_clips(args.clips)
    if clips is None:
        print("--clips は「3,5,10」のように、正の数をカンマで区切って指定してください（測らないなら 0）", file=sys.stderr)
        return 1

    if args.name:
        out = OUTPUT_DIR / Path(args.name).stem
        if not (out / "meta.json").is_file():
            print(f"{OUTPUT_DIR} に変換済みの出力がありません（先に kikoe run）: {out.name}", file=sys.stderr)
            return 1
    else:
        found = sorted(p.parent for p in OUTPUT_DIR.glob("*/meta.json"))
        if not found:
            print("変換済みの出力がありません。先に uv run kikoe run を実行してください")
            return 0
        out = found[0]

    from kikoe.bench import bench  # 測るときだけ読み込む

    print("測定中です。モデルが大きいほど時間がかかります（初回はダウンロードもあります）")
    failed = bench(out, models, args.seconds, args.lang, not args.no_vad, clips, args.threads)
    return 1 if failed else 0


def run_serve(args: argparse.Namespace) -> int:
    if not Path("pyproject.toml").is_file():
        print("プロジェクトのルートで実行してください", file=sys.stderr)
        return 1
    INPUT_DIR.mkdir(parents=True, exist_ok=True)
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    import uvicorn  # serve を使うときだけ必要

    from kikoe.viewer.app import create_app

    if args.host not in ("127.0.0.1", "localhost", "::1"):
        print(
            "注意: 認証はありません。信頼できるネットワーク内だけで使ってください",
            file=sys.stderr,
        )
    live = None
    if not args.no_live:
        if not _threads_ok(args):
            return 1
        from kikoe.live import LiveTranscriber

        live = LiveTranscriber(INPUT_DIR, args.lang, args.model, args.threads)
        live.start()  # モデルの読み込みは裏で進む

    print(f"http://{args.host}:{args.port}/ を開いてください（Ctrl+C で終了）")
    app = create_app(OUTPUT_DIR, INPUT_DIR, convert=convert, live=live)
    uvicorn.run(app, host=args.host, port=args.port)
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(prog="kikoe")
    sub = parser.add_subparsers(dest="command", required=True)
    p_run = sub.add_parser("run", help="data/input のwavを変換する")
    p_run.add_argument("names", nargs="*", help="ファイル名（省略すると全件）")
    p_run.set_defaults(func=run)

    p_tr = sub.add_parser("transcribe", help="変換済みの波形から文字起こしを作る")
    p_tr.add_argument("names", nargs="*", help="wavのファイル名（省略すると全件）")
    p_tr.add_argument("--lang", choices=LANGS, default="ja", help="認識する言語（既定: ja）")
    p_tr.add_argument("--model", default=DEFAULT_MODEL, help=f"モデル名（既定: {DEFAULT_MODEL}）")
    p_tr.add_argument("--no-timestamps", action="store_true", help="transcript.txt を時刻なしにする")
    p_tr.add_argument(
        "--threads", type=int, default=0, help="計算に使うCPUスレッド数（既定: 0 = ライブラリ任せ）"
    )
    p_tr.add_argument("--no-vad", action="store_true", help="無音除去(VAD)を使わない（歌など向け）")
    p_tr.set_defaults(func=run_transcribe)

    p_bn = sub.add_parser("bench", help="文字起こしの処理時間を測る（リアルタイムにできるかの目安）")
    p_bn.add_argument("name", nargs="?", help="対象のwavのファイル名（省略すると変換済みの最初の1件）")
    p_bn.add_argument("--models", default="small,medium", help="カンマ区切り（既定: small,medium）")
    p_bn.add_argument("--seconds", type=float, default=60.0, help="測る音声の長さ・秒（既定: 60）")
    p_bn.add_argument(
        "--clips", default="3,5,10",
        help="短い音声1回の認識時間を測る長さ・秒（既定: 3,5,10。測らないなら 0）",
    )
    p_bn.add_argument("--lang", choices=LANGS, default="ja", help="認識する言語（既定: ja）")
    p_bn.add_argument(
        "--threads", type=int, default=0, help="計算に使うCPUスレッド数（既定: 0 = ライブラリ任せ）"
    )
    p_bn.add_argument("--no-vad", action="store_true", help="無音除去(VAD)を使わない")
    p_bn.set_defaults(func=run_bench)

    p_sv = sub.add_parser("serve", help="ブラウザで見るためのローカルサーバーを起動する")
    p_sv.add_argument("--host", default="127.0.0.1", help="待ち受けるアドレス（既定: 127.0.0.1）")
    p_sv.add_argument("--port", type=int, default=8000, help="ポート番号（既定: 8000）")
    p_sv.add_argument("--lang", choices=LANGS, default="ja", help="録音中の認識の言語（既定: ja）")
    p_sv.add_argument("--model", default=DEFAULT_MODEL, help=f"録音中の認識モデル（既定: {DEFAULT_MODEL}）")
    p_sv.add_argument("--threads", type=int, default=0, help="計算に使うCPUスレッド数（既定: 0）")
    p_sv.add_argument("--no-live", action="store_true", help="録音中の文字起こしをしない")
    p_sv.set_defaults(func=run_serve)

    args = parser.parse_args()
    sys.exit(args.func(args))
