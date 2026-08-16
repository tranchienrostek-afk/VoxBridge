chrome.action.onClicked.addListener((tab) => {
  if (!tab.id) return;

  chrome.scripting.executeScript({
    target: { tabId: tab.id },
    files: ["sync-controller.js", "content.js"]
  }).catch((err) => {
    console.error("Script injection failed:", err);
  });

  chrome.scripting.insertCSS({
    target: { tabId: tab.id },
    files: ["panel.css"]
  }).catch((err) => {
    console.error("CSS injection failed:", err);
  });
});

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  if (message.type === "get_cookies") {
    chrome.cookies.getAll({ url: message.url }, (cookies) => {
      sendResponse({ cookies: cookies || [] });
    });
    return true; // Keep message channel open for async sendResponse
  }
});
