let port;
let syncing = false;
let again = false;
const instance = crypto.randomUUID();
function connect() {
  if (port) return port;
  const current = chrome.runtime.connectNative("com.monitorsuite.community_live_guard");
  port = current;
  current.onMessage.addListener(message => {
    chrome.storage.local.set({status: message.ok ? "已连接本机" : "同步失败", updated: Date.now()});
  });
  current.onDisconnect.addListener(() => {
    const reason = chrome.runtime.lastError?.message || "本机连接已断开";
    if (port === current) port = null;
    chrome.storage.local.set({status: "未连接，请安装本机桥接", detail: reason});
  });
  return current;
}
async function sync() {
  if (syncing) { again = true; return; }
  syncing = true;
  try {
    do {
      again = false;
      const tabs = await chrome.tabs.query({url: ["https://live.bilibili.com/*", "http://live.bilibili.com/*"]});
      const rooms = [...new Set(tabs.flatMap(tab => {
        try {
          const match = new URL(tab.url).pathname.match(/^\/(\d+)\/?$/);
          return match ? [match[1]] : [];
        } catch { return []; }
      }))];
      connect().postMessage({instance, rooms});
      await chrome.storage.local.set({rooms});
    } while (again);
  } catch (error) {
    await chrome.storage.local.set({status: "同步失败", detail: String(error)});
  } finally { syncing = false; }
}
chrome.tabs.onCreated.addListener(sync);
chrome.tabs.onRemoved.addListener(sync);
chrome.tabs.onUpdated.addListener((_id, change) => { if (change.url || change.status === "complete") void sync(); });
chrome.tabs.onReplaced.addListener(sync);
chrome.windows.onRemoved.addListener(sync);
chrome.runtime.onStartup.addListener(sync);
chrome.runtime.onInstalled.addListener(sync);
chrome.alarms.onAlarm.addListener(sync);
chrome.runtime.onMessage.addListener(message => { if (message?.action === "sync") void sync(); });
chrome.alarms.create("refresh", {periodInMinutes: 0.5});
// Native Messaging keeps the worker alive; the alarm also recovers a suspended worker.
setInterval(sync, 15000);
void sync();
