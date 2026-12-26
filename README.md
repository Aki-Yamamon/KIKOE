# kikoe（プロトタイプ）

wavを読み込み、後続処理が使いやすい `.npy`（波形）と `meta.json`（情報）に変換し、
さらに文字起こし（`transcript.json` / `transcript.txt`）を作ります。

処理はすべてローカルで完結します（初回のモデルのダウンロードを除く）。GPUは不要です。

仕組みや改良するときの触る場所は [docs/reference.md](docs/reference.md) にまとめています。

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

### 処理時間を測る（bench）

このPCで、リアルタイムの文字起こしができそうかを調べる目安です。

```bash
uv run kikoe bench                          # 最初の1件の先頭60秒を、small と medium で測る
uv run kikoe bench a.wav --models small --seconds 30   # 音声とモデルを指定
uv run kikoe bench --clips 0                           # 短い音声の測定を省く
uv run kikoe bench femme_voices.wav --models small --threads 8   # スレッド数を変えて比べる
```

次の2つを測ります。

- **RTF**（認識にかかった時間 ÷ 音声の長さ）: 小さいほど速く、1.0 を超えると実時間に追いつきません。
- **短い音声1回の認識時間**（既定は 3・5・10秒）: 話し終えてから文字が出るまでの遅れの目安です。Whisper は短い音声も30秒分の窓に埋めて処理するため、RTF からは見積もれません。単語の時刻あり／なしの両方を測ります。

話し声を含む音声で測ってください（認識された文字が少ないと警告が出ます）。別のPC（ミニPCなど）でも同じコマンドで測れば、結果を比べられます。

### ブラウザで見る（serve）

```bash
uv run kikoe serve   # http://127.0.0.1:8000/ を開く
```

選んだ音声の波形が表示され、再生できます。文字起こし済みなら、文ごとの区間が波形に重なり、一覧と連動します。

- 一覧の文、または波形上の区間をクリックすると、その文の先頭から再生します。
- 再生位置の文が、一覧と波形上で強調されます。スライダーを動かしても同じです。
- 波形の下に、スペクトログラム（縦が周波数 0〜8kHz、横が時間、明るいほど強い）が表示されます。左右の端は波形と揃えてあり、文の区間と再生位置の線が重なります。声のある部分と文の区間がずれていないかを見られます。
- 再生には元のwavが `data/input/` に残っている必要があります（なければ波形も表示しません）。

`--host` / `--port` で待ち受けを変えられます。認証はないので、`127.0.0.1` 以外で公開するときは信頼できるネットワーク内だけで使ってください。

### 録音する（ブラウザのマイク）

```bash
uv add websockets    # 初回のみ（録音の通信に必要）
uv run kikoe serve
```

`http://localhost:8000/` を開き、「録音開始」→「録音停止」を押します。録音は `data/input/rec_日時.wav` に保存され、自動で変換されて、一覧に加わります。そのまま波形・スペクトログラムで見られ、`kikoe transcribe` で文字起こしもできます。

- ブラウザのマイクは、`localhost`（`127.0.0.1`）か https のページでしか使えません。`http://別のPCのIP:8000` では使えません。
- ノイズ除去などの加工をかけない、生の音で録ります。サンプリング周波数は、マイクの値のままです。
- 1回の録音は4時間まで。同時に録音できるのは1つです。
- 書き込み中のファイルは `rec_日時.wav.part` です。途中で落ちた場合はこれが残るので、名前を `.wav` に直して `kikoe run` を実行してください（1秒ぶんごとに保存しているので、直近1秒ほどを除いて再生できます）。
- 停止の直前の、約0.04秒は録音されないことがあります。

#### ブラウザ以外（マイコンなど）から送る

`ws://サーバー:8000/ws/record` に、WebSocket で次の順に送れば、同じように録音・保存・変換されます。

| 順 | 向き | 内容 |
|---|---|---|
| 1 | 送る（テキスト） | `{"type": "start", "sample_rate": 16000, "channels": 1, "format": "s16le"}` |
| 2 | 送る（バイナリ） | 生のPCM（16bit・リトルエンディアン・モノラル）。何バイトずつでもよい |
| 3 | 送る（テキスト） | `{"type": "stop"}`（切断でも終了扱い） |
| | 受け取る | `started` / `level`（0.1秒ぶんごと）/ `stopped` / `error`（JSON） |

`sample_rate` は 8000〜96000 です。認証はないので、信頼できるネットワーク内だけで使ってください。

### transcribe のオプション

| オプション | 内容 | 既定値 |
|---|---|---|
| `--lang ja\|en` | 認識する言語（自動判定はしない） | `ja` |
| `--model <名前>` | 認識モデル（`small` / `medium` など） | `small` |
| `--no-timestamps` | `transcript.txt` から時刻を除く | 時刻あり |
| `--no-vad` | 無音除去(VAD)を使わない。歌や伴奏つきの音声向け | VADあり |
| `--threads <数>` | 計算に使うCPUスレッド数 | `0`（ライブラリ任せ） |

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
src/kikoe/bench.py       処理時間の測定
src/kikoe/recorder.py    録音のwav書き込み
src/kikoe/viewer/        ブラウザ表示（serve）
    app.py                 HTTPサーバー（FastAPI）
    analysis.py            波形の解析（ピークの計算、スペクトログラム（STFT））
    ingest.py              録音の受け口（WebSocket）
    static/                画面（HTML / JavaScript）
    static/segments.js     文字起こしの区間を探す関数など
    static/pcm.js          録音まわりの関数（変換・メーター）
    static/record.js       マイクの録音（画面側）
    static/vendor/         同梱した外部ライブラリ（wavesurfer.js と Regions プラグイン）
docs/reference.md        仕組みと改良のためのリファレンス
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
2. 認識した文字と波形・スペクトログラムの対応表示（スライダー）: 実装済み（ズームは未対応）
3. リアルタイム処理: 作業中（処理時間の測定 → 録音 は実装済み。次は、録音しながらの文字起こし）
4. 話者分離

## 機能の追加

`src/kikoe/` にモジュールを足し、`cli.py` の `main()` にサブコマンドを登録します。
ライブラリは `uv add <名前>` で追加します。
出力のキーや形を変える場合は、該当ファイル（`meta.json` / `transcript.json`）の `schema_version` を上げてください。
