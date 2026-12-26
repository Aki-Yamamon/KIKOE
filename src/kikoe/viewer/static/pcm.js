// 録音まわりの純粋な関数（DOMに依存しない。node でもテストできる）

// マイクの音（-1〜1 の小数）を、16bit整数（リトルエンディアンで送る形）にする
function floatToInt16(f32) {
  const out = new Int16Array(f32.length);
  for (let i = 0; i < f32.length; i++) {
    const s = Math.max(-1, Math.min(1, f32[i]));
    out[i] = Math.round(s < 0 ? s * 0x8000 : s * 0x7fff);
  }
  return out;
}

// 振幅（0〜1）を、メーターの値（0〜1）にする。-60 dB を 0、0 dB（満点）を 1 とする
function peakToMeter(peak) {
  if (!(peak > 0)) return 0;
  const db = 20 * Math.log10(peak);
  return Math.min(Math.max((db + 60) / 60, 0), 1);
}

// 秒を "mm:ss"（1時間以上は "h:mm:ss"）にする
function formatElapsed(sec) {
  const total = Math.floor(Math.max(sec, 0));
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  const mm = String(m).padStart(2, "0");
  const ss = String(s).padStart(2, "0");
  return h > 0 ? `${h}:${mm}:${ss}` : `${mm}:${ss}`;
}

if (typeof module !== "undefined" && module.exports) {
  module.exports = { floatToInt16, peakToMeter, formatElapsed };
}
