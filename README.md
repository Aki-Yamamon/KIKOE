# kikoe（プロトタイプ）

wavを読み込み、後続処理が使いやすい `.npy`（波形）と `meta.json`（情報）に変換します。

## 使い方

[uv](https://docs.astral.sh/uv/) が必要です。**コマンドはプロジェクトのルートで実行してください。**

```bash
uv sync
uv run mytool run   # 初回は data/input と data/output が作られる
```

`data/input/` にwavを置いて、もう一度 `uv run mytool run` を実行します。

特定のファイルだけ変換する場合は、ファイル名を指定します（複数可）。

```bash
uv run mytool run a.wav b.wav
```

## 構成

```text
src/mytool/cli.py       コマンドの入口
src/mytool/inputwav.py  wavの読み込み
data/input/             入力（Git管理外）
data/output/<wav名>/    出力（Git管理外）
    waveform.npy
    meta.json
```

## 後続処理への引き継ぎ仕様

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
- リサンプリングやモノラル化はしません。
- `meta.json` があるフォルダだけを処理してください。
- 入力を削除しても過去の出力は残ります。不要なら手動で削除してください。
- 終了コードは、成功（入力なしを含む）が 0、失敗があれば 1 です。

## 読み込み例

```python
import json
from pathlib import Path
import numpy as np

for meta_path in Path("data/output").glob("*/meta.json"):
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    wave = np.load(meta_path.parent / meta["waveform_file"])
```

NumPy、SciPy、Matplotlibなどでそのまま扱えます。他の言語では、JSONに加えて `.npy` の読み込みライブラリが必要です。

## 機能の追加

`src/mytool/` にモジュールを足し、`cli.py` の `main()` にサブコマンドを登録します。
ライブラリは `uv add <名前>` で追加します。
出力のキーや形を変える場合は `schema_version` を上げてください。