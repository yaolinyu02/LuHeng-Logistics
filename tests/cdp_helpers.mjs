// Minimal Chrome DevTools Protocol helpers used by desktop verification scripts.
// Uses Node 24 built-ins (fetch + WebSocket); no Playwright/Puppeteer dependency.
export const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));

export async function findTarget(cdpUrl, predicate = () => true, timeoutMs = 15000) {
  const until = Date.now() + timeoutMs;
  let lastErr;
  while (Date.now() < until) {
    try {
      const list = await (await fetch(`${cdpUrl}/json/list`)).json();
      const target = list.find(item => item.type === "page" && predicate(item));
      if (target) return target;
    } catch (err) { lastErr = err; }
    await sleep(180);
  }
  throw new Error(`No matching CDP page target: ${lastErr ? lastErr.message : "not found"}`);
}

export async function connectPage(cdpUrl, predicate = () => true, timeoutMs = 15000) {
  const target = await findTarget(cdpUrl, predicate, timeoutMs);
  const ws = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((resolve, reject) => {
    ws.addEventListener("open", resolve, { once: true });
    ws.addEventListener("error", reject, { once: true });
  });
  let seq = 0;
  const pending = new Map();
  const errors = [];
  ws.addEventListener("message", event => {
    const message = JSON.parse(event.data);
    if (message.id && pending.has(message.id)) {
      const p = pending.get(message.id);
      pending.delete(message.id);
      if (message.error) p.reject(new Error(message.error.message)); else p.resolve(message.result);
    } else if (message.method === "Runtime.exceptionThrown") {
      errors.push("EXCEPTION: " + (message.params.exceptionDetails.exception?.description || message.params.exceptionDetails.text));
    } else if (message.method === "Runtime.consoleAPICalled" && message.params.type === "error") {
      errors.push("CONSOLE.ERROR: " + message.params.args.map(arg => arg.value || arg.description || "").join(" "));
    }
  });
  const send = (method, params = {}) => new Promise((resolve, reject) => {
    const id = ++seq;
    pending.set(id, { resolve, reject });
    ws.send(JSON.stringify({ id, method, params }));
  });
  const evaluate = async expression => {
    const result = await send("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true, userGesture: true });
    if (result.exceptionDetails) throw new Error(result.exceptionDetails.exception?.description || result.exceptionDetails.text);
    return result.result.value;
  };
  const waitFor = async (expression, timeout = 15000, label = expression) => {
    const start = Date.now();
    let lastErr = null;
    while (Date.now() - start < timeout) {
      try { if (await evaluate(expression)) return true; } catch (err) { lastErr = err; }
      await sleep(140);
    }
    throw new Error(`Timeout waiting for ${label}${lastErr ? " (" + lastErr.message + ")" : ""}`);
  };
  const setBySelector = async (selector, value) => {
    const result = await evaluate(`(() => {
      const el = document.querySelector(${JSON.stringify(selector)});
      if (!el) return 'missing';
      const proto = el.tagName === 'SELECT' ? HTMLSelectElement.prototype : (el.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype);
      const descriptor = Object.getOwnPropertyDescriptor(proto, 'value');
      if (descriptor && descriptor.set) descriptor.set.call(el, ${JSON.stringify(String(value))});
      else el.value = ${JSON.stringify(String(value))};
      el.dispatchEvent(new Event('input', { bubbles: true }));
      el.dispatchEvent(new Event('change', { bubbles: true }));
      return 'ok';
    })()`);
    if (result !== "ok") throw new Error(`Field not found: ${selector}`);
  };
  const screenshot = async (filePath, fullPage = false) => {
    const params = { format: "png", fromSurface: true, captureBeyondViewport: fullPage };
    if (fullPage) {
      const metrics = await send("Page.getLayoutMetrics");
      params.clip = { x: 0, y: 0, width: Math.ceil(metrics.cssContentSize.width), height: Math.min(Math.ceil(metrics.cssContentSize.height), 12000), scale: 1 };
    }
    const result = await send("Page.captureScreenshot", params);
    const fs = await import("node:fs");
    fs.writeFileSync(filePath, Buffer.from(result.data, "base64"));
    return filePath;
  };
  const close = () => { try { ws.close(); } catch (_) { /* ignore */ } };
  return { target, send, evaluate, waitFor, setBySelector, screenshot, close, errors };
}
