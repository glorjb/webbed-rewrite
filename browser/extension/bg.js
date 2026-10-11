// Desktop Playground bridge: service worker. Relays geometry from content scripts to the local native host
// (com.desktopplayground.bridge), which forwards it to the Desktop Playground app on 127.0.0.1 only.
'use strict';
const HOST = 'com.desktopplayground.bridge';
let port = null;

function ensurePort() {
  if (port) return port;
  port = chrome.runtime.connectNative(HOST);
  port.onDisconnect.addListener(() => {
    // host not installed, or it exited; retried on the next message
    void chrome.runtime.lastError;
    port = null;
  });
  return port;
}

function post(msg) {
  try { ensurePort().postMessage(msg); } catch (e) { port = null; }
}

chrome.runtime.onMessage.addListener((msg, sender) => {
  if (!sender.tab || !msg || msg.type !== 'geom') return;
  // tab / window ids only (no URL or title: the extension has no "tabs" permission)
  post(Object.assign({}, msg, { tab: sender.tab.id, win: sender.tab.windowId, active: sender.tab.active }));
});

chrome.tabs.onRemoved.addListener((tabId) => post({ type: 'gone', tab: tabId }));
