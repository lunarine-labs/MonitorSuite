async function render() {
  const data = await chrome.storage.local.get(["status", "rooms"]);
  document.getElementById("status").textContent = data.status || "等待连接";
  document.getElementById("rooms").textContent = data.rooms?.length ? `已打开：${data.rooms.join("、")}` : "没有打开的 B站直播间";
  document.getElementById("id").textContent = chrome.runtime.id;
}
document.getElementById("sync").onclick = () => chrome.runtime.sendMessage({action: "sync"});
chrome.storage.onChanged.addListener(render);
void render();
