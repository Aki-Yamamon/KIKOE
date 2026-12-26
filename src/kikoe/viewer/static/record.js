// マイクの音声をサーバー（/ws/record）へ送って録音する。送り方は viewer/ingest.py の説明を参照。
// 録音が終わると、サーバーが data/input に保存して変換し、一覧に加わる。

// 音声の取り込みはAudioWorklet（音声専用のスレッド）で行う。
// ファイルではなく文字列から作る: サーバーのMIME設定に左右されないようにするため
const WORKLET_CODE = `
class RecorderProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    this.buf = new Float32Array(2048);
    this.n = 0;
  }
  process(inputs) {
    const ch = inputs[0] && inputs[0][0];
    if (ch) {
      for (let i = 0; i < ch.length; i++) {
        this.buf[this.n++] = ch[i];
        if (this.n === this.buf.length) {
          const out = this.buf.slice();
          this.port.postMessage(out, [out.buffer]);
          this.n = 0;
        }
      }
    }
    return true; // 出力は無音のまま（マイクの音をスピーカーに返さない）
  }
}
registerProcessor("recorder", RecorderProcessor);
`;

const STOP_TIMEOUT_MS = 30000; // 停止を送ってから、サーバーの応答を待つ上限

const recStartBtn = document.getElementById("rec-start");
const recStopBtn = document.getElementById("rec-stop");
const recTimeEl = document.getElementById("rec-time");
const recLevelEl = document.getElementById("rec-level");
const recStatusEl = document.getElementById("rec-status");

let rec = null; // 録音中の状態（なければ null）

function setRecButtons(recording) {
  recStartBtn.disabled = recording;
  recStopBtn.disabled = !recording;
}

// マイクと音声処理を止める（何度呼んでも安全）
function stopCapture(r) {
  if (r.captureStopped) return;
  r.captureStopped = true;
  r.capturing = false;
  try { r.node.disconnect(); } catch (e) { /* 既に切れている */ }
  r.stream.getTracks().forEach((t) => t.stop());
  Promise.resolve(r.ctx.close()).catch(() => {});
}

// 録音を終わらせて、表示を元に戻す
function finishRecording(r, message) {
  r.finished = true;
  clearTimeout(r.stopTimer);
  stopCapture(r);
  if (rec === r) rec = null;
  setRecButtons(false);
  recLevelEl.value = 0;
  recStatusEl.textContent = message;
  try { r.ws.close(); } catch (e) { /* 既に閉じている */ }
}

function onServerMessage(r, m) {
  if (m.type === "started") {
    recStatusEl.textContent = `録音中: ${m.name}`;
  } else if (m.type === "level") {
    recLevelEl.value = peakToMeter(m.peak);
    recTimeEl.textContent = formatElapsed(m.seconds);
  } else if (m.type === "stopped") {
    let text;
    if (!m.name) text = m.message || "保存しませんでした";
    else if (m.converted) text = `保存して変換しました: ${m.name}（${m.seconds}秒）`;
    else text = `保存しました: ${m.name}（${m.seconds}秒）。${m.message || ""}`;
    finishRecording(r, text);
    loadItems(); // 録音を一覧に加える
  } else if (m.type === "error") {
    finishRecording(r, m.message);
  }
}

async function startRecording() {
  if (rec) return;
  if (!(navigator.mediaDevices && navigator.mediaDevices.getUserMedia)) {
    recStatusEl.textContent =
      "このページではマイクを使えません。http://localhost:8000 または https で開いてください";
    return;
  }
  setRecButtons(true);
  recTimeEl.textContent = "";
  recStatusEl.textContent = "マイクを準備中...";

  // ボタンを押した直後に作る（音声を出す許可は、操作の直後でないと下りないことがあるため）
  const ctx = new AudioContext();
  let stream = null;
  try {
    // 加工をかけない生の音で録る（後から別のモデルで認識し直すときのため）
    stream = await navigator.mediaDevices.getUserMedia({
      audio: { channelCount: 1, echoCancellation: false, noiseSuppression: false, autoGainControl: false },
    });
    if (ctx.state === "suspended") await ctx.resume();
    const url = URL.createObjectURL(new Blob([WORKLET_CODE], { type: "text/javascript" }));
    try {
      await ctx.audioWorklet.addModule(url);
    } finally {
      URL.revokeObjectURL(url);
    }
  } catch (e) {
    if (stream) stream.getTracks().forEach((t) => t.stop());
    Promise.resolve(ctx.close()).catch(() => {});
    setRecButtons(false);
    recStatusEl.textContent = `マイクを使えません: ${e && e.name ? e.name : e}`;
    return;
  }

  const source = ctx.createMediaStreamSource(stream);
  const node = new AudioWorkletNode(ctx, "recorder");
  source.connect(node);
  node.connect(ctx.destination); // 出力は無音。つないでおかないと、処理が動かないブラウザがある

  const scheme = location.protocol === "https:" ? "wss" : "ws";
  const ws = new WebSocket(`${scheme}://${location.host}/ws/record`);
  ws.binaryType = "arraybuffer";
  const r = { ws, stream, ctx, node, capturing: true, sending: false, finished: false };
  rec = r;

  node.port.onmessage = (e) => {
    // start を送ったあとだけ、音声を送る（順序を守る）
    if (r.capturing && r.sending && ws.readyState === WebSocket.OPEN) {
      ws.send(floatToInt16(e.data).buffer);
    }
  };
  ws.onopen = () => {
    ws.send(JSON.stringify({ type: "start", sample_rate: ctx.sampleRate, channels: 1, format: "s16le" }));
    r.sending = true;
  };
  ws.onmessage = (ev) => {
    try {
      onServerMessage(r, JSON.parse(ev.data));
    } catch (e) {
      console.error(e);
    }
  };
  ws.onclose = () => {
    if (!r.finished) finishRecording(r, "サーバーとの接続が切れました。録音が途中で終わった可能性があります");
  };
}

function stopRecording() {
  const r = rec;
  if (!r || !r.capturing) return;
  stopCapture(r); // マイクはここで止める
  recStopBtn.disabled = true;
  if (r.ws.readyState !== WebSocket.OPEN) {
    finishRecording(r, "録音を中止しました");
    return;
  }
  recStatusEl.textContent = "保存中...";
  r.ws.send(JSON.stringify({ type: "stop" }));
  r.stopTimer = setTimeout(() => {
    if (!r.finished) finishRecording(r, "サーバーから応答がありません。data/input を確認してください");
  }, STOP_TIMEOUT_MS);
}

recStartBtn.addEventListener("click", () => { startRecording(); });
recStopBtn.addEventListener("click", stopRecording);
