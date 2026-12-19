chrome.sidePanel
  .setPanelBehavior({ openPanelOnActionClick: true })
  .catch((err) => console.error("sidePanel setup failed:", err));

chrome.tabs.onActivated.addListener(({ tabId }) => {
  chrome.tabs.get(tabId, (tab) => {
    if (chrome.runtime.lastError || !tab) return;
    chrome.runtime
      .sendMessage({ type: "TAB_STATE_RESET", tabId, url: tab.url || "" })
      .catch(() => {});
  });
});

chrome.tabs.onUpdated.addListener((tabId, changeInfo, tab) => {
  if (!tab?.active) return;
  if (changeInfo.url || changeInfo.status === "loading" || changeInfo.status === "complete") {
    chrome.runtime
      .sendMessage({
        type: "TAB_STATE_RESET",
        tabId,
        url: changeInfo.url || tab.url || "",
        status: changeInfo.status || "",
      })
      .catch(() => {});
  }
});

chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
  if (msg?.type === "EXECUTE_TRUSTED_FILL") {
    fetch("http://127.0.0.1:8765/fill-trusted", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(msg.payload || {}),
    })
      .then((r) => r.json())
      .then((data) => sendResponse(data))
      .catch((err) => sendResponse({ status: "error", message: String(err), results: [] }));
    return true;
  }
});
