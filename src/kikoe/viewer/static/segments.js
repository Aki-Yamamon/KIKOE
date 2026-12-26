// 文字起こしの区間まわりの純粋な関数（DOMに依存しない。node でもテストできる）

// 再生位置 t（秒）を含む文の番号を返す。なければ -1。
// segments は start の昇順（transcript.json はそうなっている）を前提にする。
function findSegmentIndex(segments, t) {
  let lo = 0;
  let hi = segments.length - 1;
  let ans = -1;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    if (segments[mid].start <= t) {
      ans = mid;
      lo = mid + 1;
    } else {
      hi = mid - 1;
    }
  }
  return ans >= 0 && t < segments[ans].end ? ans : -1;
}

// 秒を "m:ss.s" にする（0.1秒単位で丸めてから分解するので 60.0 秒にならない）
function formatTime(sec) {
  const tenths = Math.round(Math.max(sec, 0) * 10);
  const m = Math.floor(tenths / 600);
  const s = (tenths % 600) / 10;
  return `${m}:${s.toFixed(1).padStart(4, "0")}`;
}

if (typeof module !== "undefined" && module.exports) {
  module.exports = { findSegmentIndex, formatTime };
}
