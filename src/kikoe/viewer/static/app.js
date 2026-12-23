// 名前は元のファイル名由来なので、HTMLとして解釈させず textContent で入れる
const PEAK_BINS = 2000;

let wavesurfer = null;
let loadToken = 0; // 連続で選んだとき、古い読み込みの結果を捨てるための番号

const statusEl = document.getElementById("status");
const playBtn = document.getElementById("play");
const timeEl = document.getElementById("time");

async function loadItems() {
  const res = await fetch("/api/items");
  const items = await res.json();
  const list = document.getElementById("items");
  document.getElementById("empty").hidden = items.length > 0;
  for (const item of items) {
    const li = document.createElement("li");
    const btn = document.createElement("button");
    const sec = item.duration_sec == null ? "?" : item.duration_sec.toFixed(1);
    btn.textContent = `${item.name}（${sec}秒${item.has_transcript ? "・文字起こしあり" : ""}）`;
    btn.addEventListener("click", () => showItem(item));
    li.appendChild(btn);
    list.appendChild(li);
  }
}

function fmt(sec) {
  return sec.toFixed(2);
}

async function showItem(item) {
  const token = ++loadToken;
  const enc = encodeURIComponent(item.name);

  if (wavesurfer) {
    wavesurfer.destroy();
    wavesurfer = null;
  }
  playBtn.disabled = true;
  timeEl.textContent = "";
  document.getElementById("detail").textContent = "";

  if (!item.has_audio) {
    statusEl.textContent = "元のwavが data/input に見つからないため、波形を表示できません";
    return;
  }
  statusEl.textContent = "読み込み中...";

  const [peaksRes, metaRes] = await Promise.all([
    fetch(`/api/items/${enc}/peaks?bins=${PEAK_BINS}`),
    fetch(`/api/items/${enc}/meta`),
  ]);
  if (token !== loadToken) return; // 別の音声が選ばれた
  if (!peaksRes.ok || !metaRes.ok) {
    statusEl.textContent = "読み込めません";
    return;
  }
  const peaks = await peaksRes.json();
  const meta = await metaRes.json();
  if (token !== loadToken) return;
  document.getElementById("detail").textContent = JSON.stringify(meta, null, 2);

  // wavesurfer は「上側=チャンネル0、下側=チャンネル1」の絶対値の最大を描く。
  // 全チャンネルをまとめた最大値を上側、最小値の絶対値を下側として渡す。
  const top = peaks.max.map((v) => Math.max(v, 0));
  const bottom = peaks.min.map((v) => Math.max(-v, 0));

  wavesurfer = WaveSurfer.create({
    container: "#waveform",
    height: 160,
    url: `/api/items/${enc}/audio`,
    peaks: [top, bottom],
    duration: meta.duration_sec,
  });
  const ws = wavesurfer;
  const total = meta.duration_sec;
  ws.on("ready", () => {
    statusEl.textContent = `${item.source_file}`;
    playBtn.disabled = false;
    timeEl.textContent = `${fmt(0)} / ${fmt(total)} 秒`;
  });
  ws.on("timeupdate", (t) => {
    timeEl.textContent = `${fmt(t)} / ${fmt(total)} 秒`;
  });
  ws.on("error", (e) => {
    statusEl.textContent = `再生できません: ${e}`;
  });
}

playBtn.addEventListener("click", () => {
  if (wavesurfer) wavesurfer.playPause();
});

loadItems();
