// 名前や認識結果は外部由来の文字列なので、HTMLとして解釈させず textContent で入れる
const PEAK_BINS = 2000;
const REGION_COLOR = "rgba(0, 120, 255, 0.15)";
const REGION_COLOR_ACTIVE = "rgba(255, 160, 0, 0.40)";

let wavesurfer = null;
let loadToken = 0; // 連続で選んだとき、古い読み込みの結果を捨てるための番号

// 選択中の音声の状態
let segments = [];
let regionList = []; // segments と同じ順
let itemEls = []; // 一覧の li（segments と同じ順）
let bandEls = []; // スペクトログラム上の区間（segments と同じ順）
let activeIndex = -1;

const statusEl = document.getElementById("status");
const playBtn = document.getElementById("play");
const timeEl = document.getElementById("time");
const slider = document.getElementById("slider");
const currentEl = document.getElementById("current");
const segListEl = document.getElementById("segments");
const trStatusEl = document.getElementById("transcript-status");
const specBox = document.getElementById("spec-box");
const specImg = document.getElementById("spectrogram");
const specStatus = document.getElementById("spec-status");
const bandsEl = document.getElementById("bands");
const playheadEl = document.getElementById("playhead");

async function loadItems() {
  const res = await fetch("/api/items");
  const items = await res.json();
  const list = document.getElementById("items");
  list.replaceChildren(); // 録音のあとにも呼ばれるので、毎回作り直す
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

function resetView() {
  if (wavesurfer) {
    wavesurfer.destroy();
    wavesurfer = null;
  }
  segments = [];
  regionList = [];
  itemEls = [];
  bandEls = [];
  activeIndex = -1;
  specBox.hidden = true;
  specImg.removeAttribute("src");
  bandsEl.replaceChildren();
  playheadEl.style.left = "0%";
  specStatus.textContent = "";
  playBtn.disabled = true;
  slider.disabled = true;
  slider.max = "0";
  slider.value = "0";
  timeEl.textContent = "";
  currentEl.textContent = "";
  trStatusEl.textContent = "";
  segListEl.replaceChildren();
  document.getElementById("detail").textContent = "";
}

// 文 index をアクティブにする（-1 で解除）。一覧・波形上の区間・現在の文字を揃えて更新する
function setActive(index) {
  if (index === activeIndex) return;
  if (activeIndex >= 0) {
    itemEls[activeIndex]?.classList.remove("active");
    bandEls[activeIndex]?.classList.remove("active");
    regionList[activeIndex]?.setOptions({ color: REGION_COLOR });
  }
  activeIndex = index;
  if (index >= 0) {
    itemEls[index]?.classList.add("active");
    bandEls[index]?.classList.add("active");
    regionList[index]?.setOptions({ color: REGION_COLOR_ACTIVE });
    itemEls[index]?.scrollIntoView({ block: "nearest" });
    currentEl.textContent = segments[index].text;
  } else {
    currentEl.textContent = "";
  }
}

// 指定の文の先頭へ移動して再生する
function playSegment(index) {
  if (!wavesurfer || !segments[index]) return;
  wavesurfer.setTime(segments[index].start);
  setActive(index);
  wavesurfer.play().catch(() => {});
}

function renderSegments() {
  itemEls = segments.map((seg, i) => {
    const li = document.createElement("li");
    const t = document.createElement("span");
    t.className = "seg-time";
    t.textContent = formatTime(seg.start);
    li.append(t, document.createTextNode(seg.text));
    li.addEventListener("click", () => playSegment(i));
    return li;
  });
  segListEl.replaceChildren(...itemEls);
}

// スペクトログラム上に、文ごとの区間を重ねる。画像の左端=0秒、右端=音声の長さ
function renderBands(total) {
  bandEls = segments.map((seg, i) => {
    const el = document.createElement("div");
    el.className = "band";
    el.style.left = `${(seg.start / total) * 100}%`;
    el.style.width = `${((seg.end - seg.start) / total) * 100}%`;
    el.title = seg.text;
    el.addEventListener("click", () => playSegment(i));
    return el;
  });
  bandsEl.replaceChildren(...bandEls);
}

function movePlayhead(t, total) {
  playheadEl.style.left = `${Math.min(Math.max(t / total, 0), 1) * 100}%`;
}

function loadSpectrogram(enc) {
  specBox.hidden = false;
  const width = Math.max(200, Math.min(4000, Math.round(document.getElementById("waveform").clientWidth * (window.devicePixelRatio || 1))));
  specStatus.textContent = "スペクトログラムを計算中...";
  specImg.onload = () => { specStatus.textContent = ""; };
  specImg.onerror = () => { specStatus.textContent = "スペクトログラムを作れません"; };
  specImg.src = `/api/items/${enc}/spectrogram?width=${width}`;
}

async function fetchTranscript(enc) {
  const res = await fetch(`/api/items/${enc}/transcript`);
  if (!res.ok) return null;
  const data = await res.json();
  return Array.isArray(data.segments) ? data.segments : [];
}

// 必要な外部ファイルが読み込めているか。足りなければ、何が足りないかを画面に出す
function missingScripts() {
  const missing = [];
  if (typeof WaveSurfer === "undefined") missing.push("vendor/wavesurfer.min.js");
  else if (!WaveSurfer.Regions) missing.push("vendor/regions.min.js");
  if (typeof findSegmentIndex === "undefined") missing.push("segments.js");
  return missing;
}

// 例外で黙って止まらないよう、失敗したら画面に出す
async function showItem(item) {
  try {
    await loadItemView(item);
  } catch (e) {
    console.error(e);
    statusEl.textContent = `表示できません: ${e}`;
  }
}

async function loadItemView(item) {
  const token = ++loadToken;
  const enc = encodeURIComponent(item.name);
  resetView();

  const missing = missingScripts();
  if (missing.length > 0) {
    statusEl.textContent =
      `読み込めないファイルがあります: ${missing.join(", ")}` +
      "（src/kikoe/viewer/static/ 以下に置いてください）";
    return;
  }

  if (!item.has_audio) {
    statusEl.textContent = "元のwavが data/input に見つからないため、波形を表示できません";
    return;
  }
  statusEl.textContent = "読み込み中...";

  const [peaksRes, metaRes, trSegments] = await Promise.all([
    fetch(`/api/items/${enc}/peaks?bins=${PEAK_BINS}`),
    fetch(`/api/items/${enc}/meta`),
    item.has_transcript ? fetchTranscript(enc) : Promise.resolve(null),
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

  if (trSegments === null) {
    trStatusEl.textContent = item.has_transcript
      ? "文字起こしを読み込めません"
      : "文字起こしがありません（uv run kikoe transcribe で作れます）";
  } else {
    segments = trSegments;
    trStatusEl.textContent = `${segments.length} 文`;
    renderSegments();
  }

  // wavesurfer は「上側=チャンネル0、下側=チャンネル1」の絶対値の最大を描く。
  // 全チャンネルをまとめた最大値を上側、最小値の絶対値を下側として渡す。
  const top = peaks.max.map((v) => Math.max(v, 0));
  const bottom = peaks.min.map((v) => Math.max(-v, 0));

  const ws = WaveSurfer.create({
    container: "#waveform",
    height: 160,
    url: `/api/items/${enc}/audio`,
    peaks: [top, bottom],
    duration: meta.duration_sec,
  });
  wavesurfer = ws;
  const regions = ws.registerPlugin(WaveSurfer.Regions.create());
  const total = meta.duration_sec;
  renderBands(total);
  loadSpectrogram(enc);

  ws.on("ready", () => {
    statusEl.textContent = `${item.source_file}`;
    playBtn.disabled = false;
    slider.max = String(total);
    slider.disabled = false;
    timeEl.textContent = `${fmt(0)} / ${fmt(total)} 秒`;
    // 文ごとの区間を波形に重ねる
    regionList = segments.map((seg) =>
      regions.addRegion({
        start: seg.start,
        end: seg.end,
        color: REGION_COLOR,
        drag: false,
        resize: false,
      })
    );
  });
  ws.on("timeupdate", (t) => {
    timeEl.textContent = `${fmt(t)} / ${fmt(total)} 秒`;
    slider.value = String(t);
    movePlayhead(t, total);
    setActive(findSegmentIndex(segments, t));
  });
  ws.on("error", (e) => {
    statusEl.textContent = `再生できません: ${e}`;
  });
  regions.on("region-clicked", (region, e) => {
    e.stopPropagation(); // 波形全体のシーク操作と二重にならないようにする
    playSegment(regionList.indexOf(region));
  });
}

slider.addEventListener("input", () => {
  if (!wavesurfer) return;
  const t = Number(slider.value);
  wavesurfer.setTime(t);
  timeEl.textContent = `${fmt(t)} / ${fmt(Number(slider.max))} 秒`;
  movePlayhead(t, Number(slider.max));
  setActive(findSegmentIndex(segments, t));
});

playBtn.addEventListener("click", () => {
  if (wavesurfer) wavesurfer.playPause();
});

loadItems();
