// AI-Bridge Sender: adds a "ส่งเข้า AI-Bridge" button under code blocks that look like task files.
// The page builds its UI with web components, so blocks can sit inside open shadow roots; we scan
// those too, on a timer, because MutationObserver does not see changes inside shadow roots.

(() => {
  const MARK = "data-ai-bridge";
  const TASK_HINT = /^##\s*(Goal|Acceptance criteria|Relevant files|เป้าหมาย|เกณฑ์ผ่าน)\b/im;

  const slug = (s) =>
    s.toLowerCase().replace(/^bridge-/, "").replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 60);

  // chrome.runtime.sendMessage with the two failure modes handled: the extension was reloaded or
  // updated while this tab stayed open (the old script loses its connection and the call throws or
  // never answers), and a reply that never comes. cb always runs exactly once.
  const STALE = "extension อัปเดตแล้ว กด F5 รีโหลดหน้านี้ก่อน";
  function send(msg, cb, timeoutMs = 15000) {
    let done = false;
    const finish = (res) => { if (!done) { done = true; cb(res); } };
    const timer = setTimeout(() => finish({ ok: false, error: "timeout" }), timeoutMs);
    try {
      if (!chrome.runtime || !chrome.runtime.id) throw new Error("context invalidated");
      chrome.runtime.sendMessage(msg, (res) => {
        clearTimeout(timer);
        const err = chrome.runtime.lastError;
        finish(err || !res ? { ok: false, error: err ? err.message : "no reply" } : res);
      });
    } catch (e) {
      clearTimeout(timer);
      finish({ ok: false, error: "stale", detail: String(e) });
    }
  }
  const failText = (res) =>
    res.error === "stale" || /context invalidated|Receiving end/i.test(res.error || "") ? STALE
      : res.error === "timeout" ? "ไม่มีการตอบกลับ ลองรีโหลดหน้า (F5)" : `ส่งไม่สำเร็จ: ${res.error}`;

  function* walk(root) {
    // Yield every <pre> in root and in nested open shadow roots.
    for (const pre of root.querySelectorAll("pre")) yield pre;
    for (const el of root.querySelectorAll("*")) {
      if (el.shadowRoot) yield* walk(el.shadowRoot);
    }
  }

  const FILE_LABEL = /\bbridge-([a-z0-9][a-z0-9-]*)\.md\b/i;
  const STABLE_MS = 3000; // the answer must stop changing this long before the button is enabled

  // The planner names each task on a "File: bridge-<name>.md" line just above the block. Walk back
  // from the block (crossing shadow roots) to the nearest such label, but never past another code
  // block, so a label that belongs to an earlier task is not reused.
  function labelledName(host) {
    let node = host;
    for (let depth = 0; node && depth < 8; depth++) {
      let sib = node.previousElementSibling;
      for (let n = 0; sib && n < 6; n++, sib = sib.previousElementSibling) {
        if (sib.matches("pre, code-block, .code-block") || sib.querySelector("pre")) return null;
        const m = (sib.textContent || "").match(FILE_LABEL);
        if (m) return m[1].toLowerCase();
      }
      node = node.parentElement || (node.getRootNode && node.getRootNode().host) || null;
    }
    return null;
  }

  function suggestName(text, host) {
    const fromLabel = labelledName(host);
    if (fromLabel) return slug(fromLabel);
    const inside = text.match(FILE_LABEL);
    if (inside) return slug(inside[1]);
    const heading = (text.match(/^#\s+(.+)$/m) || [])[1] || "";
    return slug(heading) || "task";
  }

  function paint(btn, text, color, disabled) {
    btn.textContent = text;
    btn.style.background = color;
    btn.style.borderColor = color;
    btn.disabled = disabled;
    btn.style.cursor = disabled ? "default" : "pointer";
  }

  function makeButton(pre, host) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.setAttribute(MARK, "button");
    btn.title = "คลิก = ส่งทันที, Shift-คลิก = ตั้งชื่องานเอง";
    btn.style.cssText = [
      "margin:6px 0 12px", "padding:6px 14px", "border-radius:16px", "border:1px solid",
      "color:#fff", "font:500 13px/1.4 system-ui,sans-serif",
    ].join(";");
    paint(btn, "รอ AiPASS พิมพ์จบ...", "#9aa0a6", true);

    btn.addEventListener("click", (event) => {
      const text = pre.innerText.trim();
      let name = suggestName(text, host);
      if (event.shiftKey) {
        const answer = window.prompt("ชื่องาน (a-z, 0-9, -)", name);
        if (answer === null) return;
        name = slug(answer) || name;
      }
      if (btn.dataset.sent && !window.confirm(`ส่งใบงานนี้ไปแล้ว (${btn.dataset.sent}) จะส่งซ้ำอีกครั้งไหม?`)) return;
      paint(btn, "กำลังส่ง...", "#1a73e8", true);
      send({ type: "ai-bridge-save", name, text }, (res) => {
        if (res.ok) btn.dataset.sent = res.file;
        paint(btn, res.ok ? `ส่งแล้ว: ${res.file}` : failText(res), res.ok ? "#188038" : "#d93025", false);
      });
    });
    return btn;
  }

  const tracked = new Map(); // pre -> {btn, text, since}

  function scan() {
    const now = Date.now();
    for (const pre of walk(document)) {
      const text = pre.innerText || "";
      if (!pre.hasAttribute(MARK)) {
        if (!TASK_HINT.test(text)) continue; // not a task (or not yet): check again next tick
        pre.setAttribute(MARK, "seen");
        // Put the button after the whole code-block widget when there is one, else after <pre>.
        const host = pre.closest("code-block, .code-block") || pre;
        const btn = makeButton(pre, host);
        host.insertAdjacentElement("afterend", btn);
        tracked.set(pre, { btn, text, since: now });
        continue;
      }
      const t = tracked.get(pre);
      if (!t) continue;
      if (text !== t.text) { // still streaming: keep the button waiting
        t.text = text;
        t.since = now;
        if (!t.btn.dataset.sent) paint(t.btn, "รอ AiPASS พิมพ์จบ...", "#9aa0a6", true);
      } else if (now - t.since >= STABLE_MS && t.btn.disabled && !t.btn.dataset.sent
                 && t.btn.textContent.startsWith("รอ")) {
        paint(t.btn, "ส่งเข้า AI-Bridge", "#1a73e8", false);
      }
    }
    for (const pre of tracked.keys()) if (!pre.isConnected) tracked.delete(pre);
  }

  // ------------------------------------------------------------ pull results back into the chat

  function* walkAll(root) {
    for (const el of root.querySelectorAll("*")) {
      yield el;
      if (el.shadowRoot) yield* walkAll(el.shadowRoot);
    }
  }

  function deepActive() {
    let el = document.activeElement;
    while (el && el.shadowRoot && el.shadowRoot.activeElement) el = el.shadowRoot.activeElement;
    return el;
  }

  const editable = (el) =>
    el && (el.tagName === "TEXTAREA" || el.isContentEditable) && !el.closest(`[${MARK}]`);

  function findChatInput() {
    // Prefer the box the user last clicked into; otherwise the lowest visible editable box.
    const active = deepActive();
    if (editable(active)) return active;
    let best = null;
    for (const el of walkAll(document)) {
      if (!editable(el) || (el.isContentEditable && el.parentElement && el.parentElement.isContentEditable)) continue;
      const r = el.getBoundingClientRect();
      if (r.width < 100 || r.height < 10) continue;
      if (!best || r.bottom > best.getBoundingClientRect().bottom) best = el;
    }
    return best;
  }

  function insertText(el, text) {
    el.focus();
    // execCommand keeps the page's own editor state in sync (it fires the input events it listens to).
    if (document.execCommand && document.execCommand("insertText", false, text)) return true;
    if (el.tagName === "TEXTAREA") {
      const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value").set;
      setter.call(el, (el.value ? el.value + "\n" : "") + text);
      el.dispatchEvent(new Event("input", { bubbles: true }));
      return true;
    }
    return false;
  }

  function makePullButton() {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.setAttribute(MARK, "pull");
    btn.title = "ดึงผลงานที่เสร็จจากเครื่องที่บ้านมาวางในช่องแชต (Shift-คลิก = ดึง 24 ชั่วโมงล่าสุดอีกครั้ง)";
    const idle = "ดึงผล AI-Bridge";
    btn.textContent = idle;
    btn.style.cssText = [
      "position:fixed", "right:20px", "bottom:96px", "z-index:2147483647",
      "padding:8px 16px", "border-radius:20px", "border:1px solid #1a73e8",
      "background:#fff", "color:#1a73e8", "font:500 13px/1.4 system-ui,sans-serif",
      "box-shadow:0 2px 6px rgba(0,0,0,.2)", "cursor:pointer",
    ].join(";");
    const say = (text, color) => {
      btn.textContent = text;
      btn.style.color = color;
      btn.style.borderColor = color;
      clearTimeout(btn._reset);
      btn._reset = setTimeout(() => say(idle, "#1a73e8"), 8000);
    };

    // Keep focus in the chat box the user was typing in, so we paste where they expect.
    btn.addEventListener("mousedown", (event) => event.preventDefault());
    btn.addEventListener("click", (event) => {
      const target = findChatInput(); // read before the click moves focus away
      btn.disabled = true;
      btn.textContent = "กำลังดึงผล...";
      send({ type: "ai-bridge-pull", again: event.shiftKey }, async (res) => {
        btn.disabled = false;
        if (!res.ok) {
          return say(res.error === "bridge-offline" ? "สะพานไม่ได้เปิด (results_port)" : failText(res), "#d93025");
        }
        if (!res.count) return say("ยังไม่มีผลใหม่", "#5f6368");
        let copied = false;
        try {
          await navigator.clipboard.writeText(res.text);
          copied = true;
        } catch (_) {}
        const pasted = target ? insertText(target, res.text) : false;
        if (pasted) say(`วางผล ${res.count} งานแล้ว ตรวจแล้วกดส่งเอง`, "#188038");
        else if (copied) say(`คัดลอกผล ${res.count} งานแล้ว คลิกช่องแชตแล้วกด ⌘V`, "#188038");
        else say("วางไม่ได้ ลอง Shift-คลิกอีกครั้ง", "#d93025");
      });
    });
    btn._say = say;
    return btn;
  }

  // Editors such as ProseMirror (AiPASS) draw the placeholder as real text inside the box, marked
  // aria-hidden / contenteditable="false"; ignore those parts when deciding whether the box is empty.
  function isEmpty(el) {
    if (el.tagName === "TEXTAREA") return !el.value.trim();
    const copy = el.cloneNode(true);
    copy.querySelectorAll('[aria-hidden="true"], [contenteditable="false"], [data-placeholder]')
      .forEach((n) => n.remove());
    return !copy.textContent.trim();
  }

  // Every 20 s while the tab is visible: look for new results without marking them pulled.
  // With results_auto_paste on, paste them into an EMPTY chat box (never over your typing) and
  // mark them pulled; otherwise just show the count on the button. It never presses send.
  function autoCheck(btn) {
    if (document.visibilityState !== "visible" || btn.disabled) return;
    send({ type: "ai-bridge-pull", peek: true }, (res) => {
      if (res.error === "stale") return btn._say(STALE, "#d93025");
      if (!res.ok || !res.count) return;
      const box = findChatInput();
      if (res.autoPaste && box && isEmpty(box) && insertText(box, res.text)) {
        send({ type: "ai-bridge-mark", now: res.now }, () => {});
        btn._say(`วางผลใหม่ ${res.count} งานให้แล้ว ตรวจแล้วกดส่งเอง`, "#188038");
      } else {
        btn._say(`มีผลใหม่ ${res.count} งาน กดเพื่อวาง`, "#e37400");
      }
    });
  }

  setInterval(scan, 1500);
  scan();
  if (!document.querySelector(`[${MARK}="pull"]`)) {
    const pull = makePullButton();
    document.body.appendChild(pull);
    setInterval(() => autoCheck(pull), 20000);
    setTimeout(() => autoCheck(pull), 3000);
  }
})();
