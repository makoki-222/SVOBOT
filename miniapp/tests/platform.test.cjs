"use strict";
const { test } = require("node:test");
const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const { join } = require("node:path");
const vm = require("node:vm");
const source = readFileSync(join(__dirname, "../static/platform.js"), "utf8");

function harness(webApp, handler = async () => ({ ok: true, json: async () => ({ session_token: "test-session" }) })) {
  const calls = [];
  const context = {
    window: { WebApp: webApp, addEventListener() {} },
    fetch: (...args) => { calls.push(args); return handler(...args); },
    history: { replaceState(...args) { calls.push(["history", ...args]); } },
    location: { pathname: "/" },
  };
  vm.runInNewContext(source, context);
  return { platform: context.window.VeteranPlatform, calls };
}

test("local mode works without MAX or external network", async () => {
  const { platform, calls } = harness(null);
  await platform.connect({ mode: "local", request_token: "local-only-nonce" }, () => {});
  assert.equal(platform.headers()["X-Local-Token"], "local-only-nonce");
  platform.cancel();
  assert.equal(calls.length, 0);
});

test("MAX launch exchanges only signed initData for an in-memory session", async () => {
  const { platform, calls } = harness({ initData: "signed-launch-data", initDataUnsafe: { id: "untrusted" } });
  await platform.connect({ mode: "max" }, () => {});
  assert.equal(calls[0][0], "/api/auth");
  assert.deepEqual(JSON.parse(calls[0][1].body), { init_data: "signed-launch-data" });
  assert.equal(calls[0][1].credentials, "omit");
  assert.equal(platform.headers().Authorization, "Bearer test-session");
  assert.equal(platform.headers()["X-Local-Token"], undefined);
});

test("a browser without signed MAX launch is rejected even with initDataUnsafe", async () => {
  const { platform, calls } = harness({ initDataUnsafe: { user: { id: 123 } } });
  await assert.rejects(platform.connect({ mode: "max" }, () => {}), /Откройте тестовое мини-приложение/);
  assert.equal(calls.length, 0);
});

test("server authentication failures stop initialization", async () => {
  const { platform } = harness({ initData: "invalid" }, async () => ({
    ok: false, json: async () => ({ error: "Подпись MAX не прошла проверку." }),
  }));
  await assert.rejects(platform.connect({ mode: "max" }, () => {}), /Подпись MAX/);
});

test("MAX navigation and native download are invoked directly", async () => {
  const events = [];
  const webApp = {
    initData: "signed-launch-data",
    BackButton: {
      onClick(callback) { events.push(["onClick", callback]); },
      show() { events.push(["show"]); }, hide() { events.push(["hide"]); },
    },
    downloadFile(url, name) { events.push(["download", url, name]); return Promise.resolve({ status: "downloading" }); },
  };
  const { platform, calls } = harness(webApp);
  const back = () => {};
  await platform.connect({ mode: "max" }, back);
  platform.updateBack(true);
  platform.updateBack(false);
  const result = platform.download({ url: "https://app.test/api/download/secret", filename: "test.docx" });
  // Invocation is synchronous: the caller's native user gesture is preserved.
  assert.equal(events.at(-1)[0], "download");
  assert.equal((await result).status, "downloading");
  assert.equal(events[0][1], back);
  assert.equal(calls.filter(([path]) => path === "/api/auth").length, 1);
  platform.cancel();
  const [path, request] = calls.at(-1);
  assert.equal(path, "/api/cancel");
  assert.equal(request.headers.Authorization, "Bearer test-session");
  assert.equal(request.keepalive, true);
});

test("unsupported native download produces an actionable error", async () => {
  const { platform } = harness({ initData: "signed-launch-data" });
  await platform.connect({ mode: "max" }, () => {});
  assert.throws(() => platform.download({}), /Обновите MAX/);
});
