"use strict";

// MAX credentials stay in memory, outside the UI state and persistent storage.
window.VeteranPlatform = (() => {
  let config = null;
  let sessionToken = "";
  let bridge = null;
  let onBack = null;

  function headers() {
    return config?.mode === "max"
      ? { Authorization: `Bearer ${sessionToken}` }
      : { "X-Local-Token": config?.request_token || "" };
  }

  async function connect(settings, backHandler) {
    config = settings;
    if (config.mode !== "max") return;
    bridge = window.WebApp;
    if (!bridge || !bridge.initData) {
      throw new Error("Откройте тестовое мини-приложение кнопкой в чате MAX. В обычном браузере вход недоступен.");
    }
    const response = await fetch("/api/auth", {
      method: "POST", cache: "no-store", credentials: "omit",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ init_data: bridge.initData }),
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || "Не удалось проверить запуск из MAX.");
    sessionToken = result.session_token;
    // The platform's signed data is not needed in the visible address after exchange.
    try { history.replaceState(null, "", location.pathname); } catch (_) { /* Embedded client restriction. */ }
    if (bridge.BackButton?.onClick) {
      onBack = backHandler;
      bridge.BackButton.onClick(onBack);
    }
  }

  function updateBack(visible) {
    if (config?.mode !== "max" || !bridge?.BackButton) return;
    try {
      if (visible) bridge.BackButton.show();
      else bridge.BackButton.hide();
    } catch (_) { /* The page's own navigation remains available. */ }
  }

  function download(document) {
    if (!bridge?.downloadFile) throw new Error("Обновите MAX: скачивание файлов недоступно в этом клиенте.");
    // Called directly from the second click, with no preceding network await.
    return bridge.downloadFile(document.url, document.filename);
  }

  function cancel() {
    if (config?.mode !== "max" || !sessionToken) return;
    fetch("/api/cancel", {
      method: "POST", cache: "no-store", credentials: "omit", keepalive: true,
      headers: { "Content-Type": "application/json", ...headers() }, body: "{}",
    }).catch(() => { /* A lost connection still leaves the two-minute server expiry. */ });
  }

  window.addEventListener("pagehide", () => {
    if (onBack) bridge?.BackButton?.offClick?.(onBack);
  });
  return { connect, headers, updateBack, download, cancel };
})();
