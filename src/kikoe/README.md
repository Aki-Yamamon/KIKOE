# kikoe（プロトタイプ）

wavを読み込み、後続処理が使いやすい `.npy`（波形）と `meta.json`（情報）に変換し、
さらに文字起こし（`transcript.json` / `transcript.txt`）を作ります。

処理はすべてローカルで完結します（初回のモデルのダウンロードを除く）。GPUは不要です。

## 使い方

[uv](https://docs.astral.sh/uv/) が必要です。**コマンドはプロジェクトのルートで実行してください。**

```bash
uv sync
uv run kikoe run   # 初回は data/input と data/output が作られる
```

`data/input/` にwavを置いて、もう一度 `uv run kikoe run` を実行します（wav → 波形）。
続けて `uv run kikoe transcribe` を実行すると、文字起こしができます（波形 → テキスト）。

```bash
uv run kikoe run
uv run kikoe transcribe
```

特定のファイルだけ処理する場合は、ファイル名を指定します（複数可）。

```bash
uv run kikoe run a.wav b.wav
uv run kikoe transcribe a.wav b.wav
```

### transcribe のオプション

| オプション | 内容 | 既定値 |
|---|---|---|
| `--lang ja\|en` | 認識する言語（自動判定はしない） | `ja` |
| `--model <名前>` | 認識モデル（`small` / `medium` など） | `small` |
| `--no-timestamps` | `transcript.txt` から時刻を除く | 時刻あり |
| `--no-vad` | 無音除去(VAD)を使わない。歌や伴奏つきの音声向け | VADあり |

```bash
uv run kikoe transcribe a.wav --lang en --no-timestamps
uv run kikoe transcribe --model medium   # 精度を上げたいとき（遅くなる）
```

- 文字起こしは `data/output/` に変換済みのものが対象です。先に `kikoe run` を実行してください。
- 初回はモデルをダウンロードするため、ネットワーク接続と時間が必要です。2回目以降はオフラインで動きます。
- モデルは大きいほど精度が上がり、遅くなります。性能の低いPCでは `small` のままが無難です。
- 同じwavを `kikoe run` で変換し直すと、古い `transcript.*` は削除されます。

## 構成

```text
src/kikoe/cli.py         コマンドの入口
src/kikoe/inputwav.py    wavの読み込み
src/kikoe/transcribe.py  文字起こし（faster-whisper）
data/input/               入力（Git管理外）
data/output/<wav名>/      出力（Git管理外）
    waveform.npy
    meta.json
    transcript.json
    transcript.txt
```

`<wav名>` は拡張子を除いたファイル名です（`a.wav` → `a`）。

## 後続処理への引き継ぎ仕様

### meta.json

| meta.json のキー | 内容 |
|---|---|
| schema_version | 仕様の版（現在 1） |
| source_file | 元のファイル名 |
| source_subtype | 元の形式（PCM_16 など） |
| sample_rate_hz | サンプリング周波数 |
| num_frames / num_channels | サンプル数 / チャンネル数 |
| duration_sec | 長さ（秒） |
| waveform_file | 波形ファイル（meta.jsonからの相対パス） |
| dtype | float32 |

- 波形の形は常に `(num_frames, num_channels)`。モノラルも2次元です。
- 整数PCMはおよそ -1.0〜1.0 に変換されます。
- `kikoe run` はリサンプリングやモノラル化をしません。
- `meta.json` があるフォルダだけを処理してください。

### transcript.json

| transcript.json のキー | 内容 |
|---|---|
| schema_version | 仕様の版（現在 1） |
| source_file | 元のファイル名 |
| language | 認識に使った言語（`ja` / `en`） |
| model | 認識に使ったモデル名 |
| duration_sec | 音声の長さ（秒） |
| segments | 文ごとの認識結果（下表） |

`segments` の各要素は次のとおりです。

| キー | 内容 |
|---|---|
| start / end | 文の開始・終了時刻（秒） |
| text | 認識したテキスト |
| words | 単語ごとの `start` / `end`（秒）と `word` |

- 時刻は元のwavの先頭からの秒数です。`waveform.npy` のサンプル位置（秒 × `sample_rate_hz`）と対応します。
- 無音区間は認識されないため、`segments` の間に隙間があることがあります。
- `words` は空になることがあります。
- `transcript.json` は最後に書かれるので、あれば出力完了です。`transcript.json` があるフォルダだけを処理してください。
- 認識のために 16kHz のモノラルへ変換しますが、これは `transcribe` 内の処理です。`waveform.npy` は変更されません。

### transcript.txt

人が読むためのテキストです。既定は時刻つきで、1行が1つの文です。

```text
[00:00:01.200 --> 00:00:03.500] こんにちは。
```

`--no-timestamps` を指定すると、時刻を除いたテキストだけになります。`transcript.json` は常に時刻つきです。

### 共通の注意

- 入力を削除しても過去の出力は残ります。不要なら手動で削除してください。
- 終了コードは、成功（入力なしを含む）が 0、失敗があれば 1 です（`run` / `transcribe` とも）。

## 読み込み例

```python
import json
from pathlib import Path
import numpy as np

for meta_path in Path("data/output").glob("*/meta.json"):
    out = meta_path.parent
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    wave = np.load(out / meta["waveform_file"])

    transcript_path = out / "transcript.json"
    if transcript_path.exists():
        transcript = json.loads(transcript_path.read_text(encoding="utf-8"))
        for seg in transcript["segments"]:
            print(seg["start"], seg["end"], seg["text"])
```

NumPy、SciPy、Matplotlibなどでそのまま扱えます。他の言語では、JSONに加えて `.npy` の読み込みライブラリが必要です。

## 今後の予定

1. wav → テキスト（日本語・英語）: 実装済み
2. 認識した文字と波形・スペクトログラムの対応表示（スライダー）
3. リアルタイム処理
4. 話者分離

## 機能の追加

`src/kikoe/` にモジュールを足し、`cli.py` の `main()` にサブコマンドを登録します。
ライブラリは `uv add <名前>` で追加します。
出力のキーや形を変える場合は、該当ファイル（`meta.json` / `transcript.json`）の `schema_version` を上げてください。
