// 録音中の文字起こしを、1秒ごとに取りに行って表示する
(() => {
  const statusEl = document.getElementById("live-status");
  const listEl = document.getElementById("live-lines");
  let shownName = null;

  function message(d) {
    if (d.status === "off") return "（録音中の文字起こしは無効です）";
    if (d.status === "error") return "開始できませんでした。サーバーの画面を確認してください。";
    if (d.status === "loading") return "モデルを読み込んでいます...";
    if (!d.name) return "録音を始めると、ここに文字が出ます。";
    if (d.recording) return d.pending ? `${d.name}: 認識中...` : `${d.name}: 聞いています`;
    return d.pending ? `${d.name}: 残りを認識中...` : `${d.name}: 完了`;
  }

  async function poll() {
    try {
      const res = await fetch("/api/live", { cache: "no-store" });
      if (!res.ok) throw new Error(res.status);
      const d = await res.json();
      statusEl.textContent = message(d);
      if (d.name !== shownName) {
        shownName = d.name;
        listEl.replaceChildren();
      }
      const added = d.lines.slice(listEl.children.length);
      for (const line of added) {
        const li = document.createElement("li");
        li.textContent = line;
        listEl.appendChild(li);
      }
      if (added.length) listEl.scrollTop = listEl.scrollHeight;
    } catch {
      statusEl.textContent = "サーバーに接続できません";
    }
    setTimeout(poll, 1000);
  }

  poll();
})();
