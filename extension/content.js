// AI-Bridge Sender: adds a "ส่งเข้า AI-Bridge" button under code blocks that look like task files.
// The page builds its UI with web components, so blocks can sit inside open shadow roots; we scan
// those too, on a timer, because MutationObserver does not see changes inside shadow roots.

(() => {
  const MARK = "data-ai-bridge";
  const TASK_HINT = /^##\s*(Goal|Acceptance criteria|Relevant files|เป้าหมาย|เกณฑ์ผ่าน)\b/im;

  const slug = (s) =>
    s.toLowerCase().replace(/^bridge-/, "").replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 60);

  function* walk(root) {
    // Yield every <pre> in root and in nested open shadow roots.
    for (const pre of root.querySelectorAll("pre")) yield pre;
    for (const el of root.querySelectorAll("*")) {
      if (el.shadowRoot) yield* walk(el.shadowRoot);
    }
  }

  function suggestName(text) {
    const heading = (text.match(/^#\s+(.+)$/m) || [])[1] || "";
    return slug(heading) || "task";
  }

  function makeButton(pre) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.textContent = "ส่งเข้า AI-Bridge";
    btn.setAttribute(MARK, "button");
    btn.style.cssText = [
      "margin:6px 0 12px", "padding:6px 14px", "border-radius:16px",
      "border:1px solid #1a73e8", "background:#1a73e8", "color:#fff",
      "font:500 13px/1.4 system-ui,sans-serif", "cursor:pointer",
    ].join(";");

    btn.addEventListener("click", () => {
      const text = pre.innerText.trim();
      const answer = window.prompt("ชื่องาน (a-z, 0-9, -)", suggestName(text));
      if (answer === null) return;
      const name = slug(answer) || `task-${Date.now()}`;
      btn.disabled = true;
      btn.textContent = "กำลังส่ง...";
      chrome.runtime.sendMessage({ type: "ai-bridge-save", name, text }, (res) => {
        const ok = res && res.ok && !chrome.runtime.lastError;
        btn.textContent = ok ? `ส่งแล้ว: ${res.file}` : "ส่งไม่สำเร็จ ลองอีกครั้ง";
        btn.style.background = ok ? "#188038" : "#d93025";
        btn.style.borderColor = btn.style.background;
        btn.disabled = false;
      });
    });
    return btn;
  }

  function scan() {
    for (const pre of walk(document)) {
      if (pre.hasAttribute(MARK)) continue;
      const text = pre.innerText || "";
      if (!TASK_HINT.test(text)) continue; // still streaming, or not a task: check again next tick
      pre.setAttribute(MARK, "seen");
      // Put the button after the whole code-block widget when there is one, else after <pre>.
      const host = pre.closest("code-block, .code-block") || pre;
      host.insertAdjacentElement("afterend", makeButton(pre));
    }
  }

  setInterval(scan, 1500);
  scan();
})();
