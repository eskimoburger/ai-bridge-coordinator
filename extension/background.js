// AI-Bridge Sender: saves task text as ~/Downloads/ai-bridge/bridge-<name>.md.
// The coordinator picks the file up when ~/Downloads/ai-bridge is listed in extra_inbox.

const SUBFOLDER = "ai-bridge";
const MENU_ID = "ai-bridge-send-selection";

function saveTask(name, text) {
  const body = text.endsWith("\n") ? text : text + "\n";
  // Service workers have no URL.createObjectURL, so use a data: URL (UTF-8 safe via encodeURIComponent).
  const url = "data:text/markdown;charset=utf-8," + encodeURIComponent(body);
  return chrome.downloads.download({
    url,
    filename: `${SUBFOLDER}/bridge-${name}.md`,
    conflictAction: "uniquify",
    saveAs: false,
  });
}

chrome.runtime.onInstalled.addListener(() => {
  chrome.contextMenus.create({
    id: MENU_ID,
    title: "ส่งเข้า AI-Bridge",
    contexts: ["selection"],
  });
});

// Runs inside the page: read the selection with its line breaks (info.selectionText drops them),
// then ask for the task name. Returns {name, text}, {cancelled: true}, or {empty: true}.
function grabSelectionInPage() {
  const text = String(window.getSelection() || "").trim();
  if (!text) return { empty: true };
  const heading = (text.match(/^#\s+(.+)$/m) || [null, text.split("\n")[0]])[1];
  const slug = (s) =>
    s.toLowerCase().replace(/^bridge-/, "").replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 60);
  const answer = window.prompt("ชื่องาน (a-z, 0-9, -)", slug(heading) || "task");
  if (answer === null) return { cancelled: true };
  return { name: slug(answer) || `task-${Date.now()}`, text };
}

async function handleMenuClick(info, tab) {
  if (info.menuItemId !== MENU_ID || !tab || tab.id === undefined) return;
  let picked = null;
  try {
    const [result] = await chrome.scripting.executeScript({
      target: { tabId: tab.id, frameIds: [info.frameId ?? 0] },
      func: grabSelectionInPage,
    });
    picked = result && result.result;
  } catch (err) {
    // Some pages (chrome://, the Web Store) block scripting.
    console.warn("AI-Bridge Sender:", err);
  }
  if (picked && picked.cancelled) return;
  if (picked && picked.text) return saveTask(picked.name, picked.text);
  // Selection not readable from the page (empty, other frame, blocked): use Chrome's flattened copy.
  if (info.selectionText) return saveTask(`task-${Date.now()}`, info.selectionText);
}

chrome.contextMenus.onClicked.addListener(handleMenuClick);

chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
  if (!msg || msg.type !== "ai-bridge-save") return false;
  saveTask(msg.name, msg.text)
    .then((id) => sendResponse({ ok: id !== undefined, file: `bridge-${msg.name}.md` }))
    .catch((err) => sendResponse({ ok: false, error: String(err) }));
  return true; // keep the channel open for the async response
});
