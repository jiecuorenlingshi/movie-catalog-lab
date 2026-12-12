// Node 22+ and an installed Chrome or Edge. Run after starting the prefixed cloud service.
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { createServer, request } from "node:http";
import { mkdtemp, readFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join, dirname } from "node:path";

const [, , chromePath, python = "python", mode = "cloud"] = process.argv;
if (!chromePath) throw new Error("Usage: node agent/scripts/check_browser.mjs <chrome-exe> [python-exe]");
const pause = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
async function until(check, label, ms = 240000) {
  const deadline = Date.now() + ms;
  while (Date.now() < deadline) {
    const result = await check();
    if (result) return result;
    await pause(150);
  }
  throw new Error(`Timed out: ${label}`);
}

const fixtureMode = mode === "fixture";
const proxyPort = fixtureMode ? 8521 : 8511;
const upstreamPort = proxyPort + 1;
const faultPort = proxyPort + 2;
const origin = `http://127.0.0.1:${proxyPort}`;
const faultOrigin = `http://127.0.0.1:${faultPort}`;
const traffic = [];
const proxy = createServer((incoming, outgoing) => {
  if (!incoming.url.startsWith("/agent/") && incoming.url !== "/agent") {
    outgoing.writeHead(200).end("Site placeholder");
    return;
  }
  traffic.push({ url: incoming.url, method: incoming.method, headers: incoming.headers });
  const forward = request({ hostname: "127.0.0.1", port: upstreamPort, path: incoming.url,
    method: incoming.method, headers: incoming.headers }, (upstream) => {
    outgoing.writeHead(upstream.statusCode, upstream.headers);
    upstream.pipe(outgoing);
  });
  forward.on("error", () => outgoing.writeHead(502).end());
  incoming.pipe(forward);
});

const fakeKey = "local_fixture_server_only";
const intents = {
  "你能做什么？": { action: "chat", reply: "我能查历史评分、查相似电影和推荐电影。" },
  "我可以和你闲聊吗？": { action: "chat", reply: "当然可以，想聊些什么？" },
  "我最近心情不太好。": { action: "chat", reply: "听起来你最近有些低落。" },
  "谢谢": { action: "chat", reply: "不客气。" },
  "刚才我说心情不太好，你还记得吗？": { action: "chat", reply: "记得，你提到最近心情不太好。" },
  "查一下我的4星以上科幻片": { action: "history", min_rating: 4, genre: "科幻" },
  "只看最近评分的3部": { action: "history", continue_task: true, sort: "recent", limit: 3 },
  "推荐5部科幻电影": { action: "recommend", limit: 5, genre: "科幻" },
  "我心情不好，推荐一些电影": { action: "recommend", limit: 3 },
  "改成喜剧，排除动画，数量不变": { action: "recommend", continue_task: true, genre: "喜剧", exclude_genre: "动画" },
  "允许动画，其他条件不变": { action: "recommend", continue_task: true, remove_filters: ["exclude_genre"] },
  "找和 Star Trek 相似的电影": { action: "similar", movie_query: "Star Trek" },
};
let modelCalls = 0;
let finishThoughtProbe;
const fakeModel = createServer((incoming, outgoing) => {
  assert.equal(incoming.headers.authorization, `Bearer ${fakeKey}`);
  let body = "";
  incoming.setEncoding("utf8");
  incoming.on("data", (chunk) => { body += chunk; });
  incoming.on("end", () => {
    let content;
    if (incoming.url === "/fixture/chat/completions") {
      const requestBody = JSON.parse(body);
      const payload = JSON.parse(requestBody.messages[1].content);
      if (["中断测试", "正文中断测试"].includes(payload.utterance)) {
        cancelOpened = true;
        outgoing.once("close", () => { cancelClosed = true; });
        if (payload.utterance === "正文中断测试") {
          outgoing.writeHead(200, { "Content-Type": "text/event-stream" });
          const delta = { content: '{"action":"chat","reply":"已经开始回复' };
          outgoing.write("data: " + JSON.stringify({ choices: [{ delta }] }) + "\n\n");
        }
        return;
      }
      if (payload.utterance === "检查思考面板") {
        assert.equal(requestBody.reasoning_effort, "high");
        assert.equal(requestBody.stream, true);
        outgoing.writeHead(200, { "Content-Type": "text/event-stream" });
        const emit = (delta) => outgoing.write("data: " + JSON.stringify({ choices: [{ delta }] }) + "\n\n");
        emit({ reasoning: "第一段思考。" });
        finishThoughtProbe = () => {
          emit({ reasoning: "第二段思考。" });
          emit({ content: JSON.stringify({ action: "chat", reply: "这是正式回复。" }) });
          outgoing.end("data: [DONE]\n\n");
        };
        return;
      } else if (payload.result?.action === "explain") {
        if (payload.utterance.startsWith("第一部")) return outgoing.writeHead(503).end();
        const { title, neighbors = [] } = payload.result.item;
        const neighbor = neighbors[0];
        content = neighbor ? `《${title}》的预测参考了你给《${neighbor.title}》的评分。` : `《${title}》采用基线预测。`;
      } else if (payload.utterance === "不要惊悚的") {
        assert.match(payload.context.task_request, /心情不好/);
        assert.equal(payload.result.filters.exclude_genre, "惊悚");
        content = "### 🌿 今晚看点轻松的\n- **避开惊悚**，从喜剧里选。";
      } else {
        content = payload.result ? "查询完成，依据可在下方查看。" : JSON.stringify(intents[payload.utterance]);
      }
    } else {
      assert.equal(incoming.url, "/v1/chat/completions");
      modelCalls += 1;
      if (modelCalls === 1) return;
      if (modelCalls === 2) return outgoing.writeHead(503).end();
      content = JSON.stringify({ action: "chat", reply: "<img src=x onerror=alert(1)> 已恢复" });
    }
    outgoing.setHeader("Content-Type", "application/json");
    outgoing.end(JSON.stringify({ choices: [{ message: { content } }] }));
  });
});

function listen(server, port) {
  server.listen(port, "127.0.0.1");
  return once(server, "listening");
}

let cancelOpened = false, cancelClosed = false;
const profile = await mkdtemp(join(tmpdir(), "movielens-browser-"));
let chrome, faultService, fixtureService, socket;
try {
  await Promise.all([listen(proxy, proxyPort), listen(fakeModel, 0)]);
  const faultEnv = { ...process.env, AGENT_LOCAL_API_BASE: `http://127.0.0.1:${fakeModel.address().port}/v1`,
    AGENT_LOCAL_MODEL: "fixture", AGENT_LOCAL_API_KEY: fakeKey, AGENT_REQUEST_TIMEOUT: "1",
    AGENT_CLOUD_MODEL: "", AGENT_CLOUD_API_BASE: "", AGENT_CLOUD_API_KEY: "",
    AGENT_DEEPSEEK_MODEL: "", AGENT_DEEPSEEK_API_BASE: "", AGENT_DEEPSEEK_API_KEY: "",
    AGENT_AGNES_MODEL: "", AGENT_AGNES_API_BASE: "", AGENT_AGNES_API_KEY: "",
    AGENT_QWEN_API_BASE: `http://127.0.0.1:${fakeModel.address().port}/v1`, AGENT_QWEN_API_KEY: fakeKey,
    AGENT_WEB_GATEWAY_TOKEN: "" };
  const webArgs = ["-X", "utf8", "-B", "-m", "agent.web", "--provider", "local", "--port"];
  faultService = spawn(python, [...webArgs, String(faultPort)],
    { env: faultEnv, stdio: "inherit", windowsHide: true });
  if (fixtureMode) {
    fixtureService = spawn(python, [...webArgs, String(upstreamPort), "--prefix", "/agent", "--origin", origin], {
      env: { ...faultEnv, AGENT_REQUEST_TIMEOUT: "60", AGENT_LOCAL_API_BASE: `http://127.0.0.1:${fakeModel.address().port}/fixture`,
        AGENT_QWEN_API_BASE: `http://127.0.0.1:${fakeModel.address().port}/fixture`, AGENT_QWEN_API_KEY: fakeKey },
      stdio: "inherit", windowsHide: true,
    });
  }
  chrome = spawn(chromePath, ["--headless=new", "--no-first-run", "--no-default-browser-check",
    "--disable-background-networking", "--remote-debugging-port=0", `--user-data-dir=${profile}`, "about:blank"],
    { stdio: "ignore", windowsHide: true });
  const active = await until(() => readFile(join(profile, "DevToolsActivePort"), "utf8").catch(() => ""), "Chrome", 20000);
  const [port, endpoint] = active.trim().split(/\r?\n/);
  socket = new WebSocket(`ws://127.0.0.1:${port}${endpoint}`);
  await once(socket, "open");
  const pending = new Map();
  const browserRequests = [];
  let nextId = 0;
  socket.addEventListener("message", (event) => {
    const data = JSON.parse(event.data);
    if (data.method === "Network.requestWillBeSent") browserRequests.push(data.params.request);
    if (!data.id) return;
    const { resolve, reject } = pending.get(data.id);
    pending.delete(data.id);
    if (data.error) reject(new Error(data.error.message));
    else resolve(data.result);
  });
  function command(method, params = {}, sessionId) {
    const id = ++nextId;
    return new Promise((resolve, reject) => {
      pending.set(id, { resolve, reject });
      socket.send(JSON.stringify({ id, method, params, sessionId }));
    });
  }
  async function tab(url, mobile = false) {
    const { browserContextId } = await command("Target.createBrowserContext");
    const { targetId } = await command("Target.createTarget", { url: "about:blank", browserContextId });
    const { sessionId } = await command("Target.attachToTarget", { targetId, flatten: true });
    const call = (method, params) => command(method, params, sessionId);
    await call("Network.enable");
    if (mobile) await call("Emulation.setDeviceMetricsOverride", {
      width: 375, height: 800, deviceScaleFactor: 2, mobile: true,
    });
    const evaluate = async (expression) => {
      const result = await call("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true });
      if (result.exceptionDetails) {
        throw new Error(result.exceptionDetails.exception?.description || result.exceptionDetails.text);
      }
      return result.result.value;
    };
    evaluate.cdp = call;
    await call("Page.navigate", { url });
    await until(() => evaluate('document.querySelector("#identity")?.textContent.includes("#1")')
      .catch(() => false), "page ready", 20000);
    return evaluate;
  }
  const count = (page) => page('document.querySelector("#turns").children.length');
  const reply = (page) => page('fetch("./api/session").then(r => r.json()).then(s => s.turns.at(-1)?.reply)');
  const entered = (message) => `(() => {
    const field = document.querySelector("#message");
    field.value = ${JSON.stringify(message)};
    field.dispatchEvent(new Event("input"));
    document.querySelector("#send").click();
  })()`;
  async function turn(page, message, click = entered(message)) {
    const before = await count(page);
    let retries = 0;
    await page(click);
    await until(async () => {
      const error = await page('document.querySelector("#error").textContent');
      if (error) {
        if (!error.includes("模型服务") || retries >= 2) throw new Error(`${message}: ${error}`);
        retries += 1;
        console.log(`RETRY model request (${retries})`);
        await page('document.querySelector("#retry").click()');
      }
      return await count(page) === before + 1;
    }, message, 420000);
    return reply(page);
  }
  assert.equal(await (await fetch(origin)).text(), "Site placeholder");
  await until(async () => (await fetch(origin + "/agent", { redirect: "manual" })).status === 308,
    "upstream ready", 20000);
  assert.equal((await fetch(origin + "/agent/.env")).status, 404);
  const desktop = await tab(origin + "/agent");
  const mobile = await tab(origin + "/agent/", true);
  assert.equal(await desktop("location.pathname"), "/agent/");
  assert.equal(await mobile("innerWidth"), 375);
  assert.equal(await mobile("document.documentElement.scrollWidth"), 375);
  const models = await desktop('[...document.querySelectorAll(".model-option-name")].map(option => option.textContent)');
  assert.deepEqual(models, ["gpt6.1terra", "deepseek flash", "千问（云端）", "agnes3.0flash", "Qwen3.5"]);
  if (fixtureMode) {
    assert.deepEqual(await desktop('[...document.querySelectorAll(".model-option")].map(option => option.getAttribute("aria-disabled"))'),
      ["true", "true", "true", "false"]);
    assert.equal(await desktop('document.querySelector("#model-name").textContent'), "Qwen3.5 9B（推荐）");
  }
  await until(() => desktop('getComputedStyle(document.querySelector(".composer")).backdropFilter.includes("#glass-lens-")'),
    "desktop glass refraction", 5000);
  assert.ok(await desktop('document.querySelector("feImage").getAttribute("href").startsWith("data:image/png;base64,")'));
  const pointer = await desktop('(() => { const r = document.querySelector(".composer").getBoundingClientRect(); return { x: r.left + 30, y: r.top + 14 }; })()');
  await desktop.cdp("Input.dispatchMouseEvent", { type: "mouseMoved", ...pointer });
  await until(() => desktop('document.querySelector(".composer").style.getPropertyValue("--glass-mx") === "30px"'),
    "pointer highlight", 5000);
  for (const page of [desktop, mobile]) {
    await page('document.querySelector("#model").click()');
    assert.equal(await page('document.querySelector("#model").getAttribute("aria-expanded")'), "true");
    assert.ok(await page('document.querySelector("#model-menu").matches(":popover-open")'));
    assert.equal(await page('getComputedStyle(document.querySelector("#model-menu")).animationName'), "glass-menu-open");
    assert.ok(await page('(() => { const r = document.querySelector("#model-menu").getBoundingClientRect(); return r.width > 200 && r.left >= 0 && r.right <= innerWidth; })()'));
  }
  if (fixtureMode) {
    await desktop('document.querySelector("[data-model=deepseek]").click()');
    assert.ok(await desktop('document.querySelector("#model-menu").matches(":popover-open")'));
  }
  await desktop.cdp("Input.dispatchKeyEvent", { type: "keyDown", key: "Home", code: "Home", windowsVirtualKeyCode: 36 });
  assert.equal(await desktop('document.activeElement.dataset.model'), "terra");
  await desktop.cdp("Input.dispatchKeyEvent", { type: "keyDown", key: "Escape", code: "Escape", windowsVirtualKeyCode: 27 });
  assert.ok(await desktop('!document.querySelector("#model-menu").matches(":popover-open")'));
  assert.equal(await desktop('document.activeElement.id'), "model");
  await mobile('document.querySelector("#model").click()');
  await mobile.cdp("Emulation.setEmulatedMedia", { features: [{ name: "prefers-reduced-motion", value: "reduce" }] });
  await mobile('document.querySelector("#model").click()');
  assert.equal(await mobile('getComputedStyle(document.querySelector("#model-menu")).animationName'), "none");
  assert.equal(await mobile('getComputedStyle(document.body, "::before").animationName'), "none");
  await mobile('document.querySelector("#model").click()');
  await mobile.cdp("Emulation.setEmulatedMedia", { features: [] });
  if (fixtureMode) {
    await desktop('document.querySelector("#model").click()');
    await desktop('document.querySelector("[data-model=qwen]").click()');
    assert.deepEqual(await desktop('[...document.querySelectorAll("[data-model^=qwen_] .model-option-name")].map(node => node.textContent)'),
      ["Qwen3.5 4B", "Qwen3.5 9B（推荐）"]);
    await desktop('document.querySelector("[data-model=qwen_4b]").click()');
    assert.match(await desktop('document.querySelector("#model-name").textContent'), /4B/);
    assert.equal(await desktop('document.querySelector("#thinking-mode").getAttribute("aria-valuetext")'), "Fast");
    await desktop('document.querySelector("#thinking-mode").scrollIntoView({block:"center"})');
    const bounds = await desktop('document.querySelector("#thinking-mode").getBoundingClientRect().toJSON()');
    const left = bounds.x + bounds.width / 4, right = bounds.x + bounds.width * .75, y = bounds.y + bounds.height / 2;
    await desktop.cdp("Page.bringToFront", {});
    await desktop.cdp("Input.dispatchMouseEvent", { type: "mouseMoved", x: left, y });
    await desktop.cdp("Input.dispatchMouseEvent", { type: "mousePressed", buttons: 1, x: left, y, button: "left", clickCount: 1 });
    await desktop.cdp("Input.dispatchMouseEvent", { type: "mouseMoved", x: right, y, buttons: 1 });
    await desktop.cdp("Input.dispatchMouseEvent", { type: "mouseReleased", x: right, y, button: "left", clickCount: 1 });
    assert.equal(await desktop('document.querySelector("#thinking-mode").getAttribute("aria-valuetext")'), "深度思考");
    await desktop(entered("检查思考面板"));
    const activePanel = 'document.querySelector("#outgoing .thinking-panel")';
    await desktop(`${activePanel}.querySelector("summary").click()`);
    await until(() => desktop(`${activePanel}.querySelector(".thinking-text").textContent === "第一段思考。"`),
      "first thinking chunk while waiting", 5000);
    assert.ok(await desktop(`${activePanel}.open && !document.querySelector("#outgoing .waiting-status").hidden`));
    await desktop(`${activePanel}.querySelector("summary").click()`);
    assert.equal(await desktop(`${activePanel}.open`), false);
    finishThoughtProbe();
    await until(async () => await count(desktop) === 1, "thinking probe reply", 5000);
    assert.equal(await desktop('document.querySelector("#turns .thinking-text").textContent'), "第一段思考。第二段思考。");
    assert.equal(await desktop('document.querySelector("#turns .model-prose").textContent'), "这是正式回复。");
    await desktop('document.querySelector("#thinking-mode").focus()');
    await desktop.cdp("Input.dispatchKeyEvent", { type: "keyDown", key: "ArrowLeft", windowsVirtualKeyCode: 37 });
    assert.equal(await desktop('document.querySelector("#thinking-mode").getAttribute("aria-valuetext")'), "Fast");
    await desktop(entered("中断测试"));
    await until(() => cancelOpened, "upstream processing before first byte", 4000);
    assert.equal(await desktop('document.querySelector("#send").textContent'), "中断 ■");
    await desktop('document.querySelector("#send").click()');
    await until(() => cancelClosed, "upstream disconnected on stop", 4000);
    await until(() => desktop('document.querySelector("#error").textContent.includes("已中断")'), "confirmed rollback", 4000);
    assert.equal(await count(desktop), 1);
    cancelClosed = false;
    await desktop(entered("正文中断测试"));
    await until(() => desktop('document.querySelector("#outgoing .model-prose")?.textContent.includes("已经开始回复")'),
      "visible text before stop", 4000);
    await desktop('document.querySelector("#send").click()');
    await until(() => cancelClosed, "upstream stopped mid-stream", 4000);
    await until(() => desktop('document.querySelector("#error").textContent.includes("已中断")'), "mid-stream rollback", 4000);
    assert.equal(await count(desktop), 1);
    console.log("PASS upstream cancellation before headers and during output");
    console.log("PASS model thinking mode, live thinking text, expand and collapse");
  }
  console.log("PASS animated glass, pointer sheen, responsive model menu, keyboard and reduced motion");
  async function chooseCat(page) {
    await page('document.querySelector("#avatar-picker").click()');
    assert.equal(await page('document.querySelector("#avatars").open'), true);
    await until(() => page('[...document.querySelectorAll("#avatars img")].every(img => img.naturalWidth === 160)'),
      "four avatar assets", 5000);
    await page('document.querySelector("[data-avatar=film-cat]").click()');
    assert.equal(await page('document.querySelector("#avatars").open'), false);
    assert.equal(await page('document.querySelector("[data-avatar=film-cat]").getAttribute("aria-pressed")'), "true");
  }
  await chooseCat(mobile);
  assert.ok(await mobile('document.querySelector(".brand img").src.endsWith("/film-cat.png")'));
  assert.ok(await desktop('document.querySelector(".brand img").src.endsWith("/projectionist.png")'));
  for (const message of ["你能做什么？", "我可以和你闲聊吗？", "我最近心情不太好。", "谢谢",
    "刚才我说心情不太好，你还记得吗？"]) {
    const answer = await turn(desktop, message);
    assert.equal(answer.status, "message");
    assert.ok(answer.text.length > 1);
    if (message.startsWith("刚才")) assert.match(answer.text, /心情|情绪|不太好/);
  }
  console.log(`PASS ${mode} browser chat and conversational context`);
  if (fixtureMode) {
    await turn(desktop, "我心情不好，推荐一些电影");
    const calm = await turn(desktop, "不要惊悚的");
    assert.equal(calm.filters.exclude_genre, "惊悚");
    assert.ok(calm.items.length && calm.items.every(movie => !movie.genres.includes("惊悚")));
    assert.ok(await desktop('!!document.querySelector(".turn:last-child .model-prose h3") && !!document.querySelector(".turn:last-child .model-prose li strong")'));
  }
  const history = await turn(desktop, "查一下我的4星以上科幻片");
  assert.ok(history.items.length && history.items.every(m => m.rating >= 4 && m.genres.includes("科幻")));
  const recent = await turn(desktop, "只看最近评分的3部");
  assert.equal(recent.items.length, 3);
  assert.equal(recent.filters.sort, "recent");
  assert.ok(recent.items.every(m => m.rating >= 4 && m.genres.includes("科幻")));
  const scifi = await turn(desktop, "推荐5部科幻电影");
  assert.equal(scifi.items.length, 5);
  assert.ok(scifi.items.every(m => m.genres.includes("科幻")));
  const comedy = await turn(desktop, "改成喜剧，排除动画，数量不变");
  assert.equal(comedy.items.length, 5);
  assert.ok(comedy.items.every(m => m.genres.includes("喜剧") && !m.genres.includes("动画")));
  const explained = await turn(desktop, "第二部为什么推荐？");
  assert.deepEqual(explained.item, comedy.items[1]);
  assert.ok(await desktop('document.querySelector(".turn:last-child details[open]").innerText.includes("基线")'));
  assert.ok(explained.text.length > 10 && !explained.notice);
  const firstReason = await turn(desktop, "第一部电影的推荐理由");
  assert.deepEqual(firstReason.item, comedy.items[0]);
  assert.match(firstReason.text, /相似影片|基线/);
  assert.ok(!firstReason.notice);
  const assistantLayout = await desktop(`(() => {
    const row = document.querySelector(".turn:last-child .assistant-message");
    const avatar = row.querySelector(":scope > .assistant-avatar").getBoundingClientRect();
    const card = row.querySelector(":scope > .assistant").getBoundingClientRect();
    return avatar.right < card.left;
  })()`);
  assert.ok(assistantLayout);
  for (const selector of [".user", ".assistant"]) {
    const bubble = `document.querySelector(".turn:last-child ${selector}")`;
    const point = await desktop(`(() => {
      const r = ${bubble}.getBoundingClientRect();
      return { x: r.left + 20, y: r.top + 20 };
    })()`);
    await desktop.cdp("Input.dispatchMouseEvent", { type: "mouseMoved", ...point });
    await until(() => desktop(`${bubble}.style.getPropertyValue("--glass-mx") !== "" && Number(getComputedStyle(${bubble}, "::after").opacity) > .5`),
      `${selector} glass highlight`, 5000);
  }
  const restored = await turn(desktop, "允许动画，其他条件不变");
  assert.equal(restored.items.length, 5);
  assert.equal(restored.filters.exclude_genre, undefined);
  console.log("PASS ratings, filters, and saved second-item evidence");
  const ambiguity = await turn(mobile, "找和 Star Trek 相似的电影");
  assert.equal(ambiguity.status, "ambiguous");
  assert.equal(await mobile('document.querySelectorAll(".choice").length'), ambiguity.items.length);
  const similar = await turn(mobile, "点击第二个候选", 'document.querySelectorAll(".choice")[1].click()');
  assert.equal(similar.seed.id, ambiguity.items[1].id);
  assert.ok(similar.items.every(m => Number.isFinite(m.similarity) && m.common_users > 0));
  assert.equal(await mobile("document.documentElement.scrollWidth"), 375);
  const empty = await turn(desktop, "推荐5部上映于2100年之后的科幻电影");
  assert.equal(empty.filters.year_from, 2101);
  assert.equal(empty.status, "empty");
  await turn(desktop, "推荐5部科幻电影");
  await desktop('document.querySelector("#reset").click()');
  await until(async () => await count(desktop) === 0, "reset");
  const stale = await turn(desktop, "第二部为什么推荐？");
  assert.match(stale.text, /请先获取推荐或相似片单/);
  assert.equal(await count(mobile), 2);
  assert.equal((await reply(mobile)).seed.id, similar.seed.id);
  await mobile("window.beforeTestReload = true; location.reload()");
  await until(() => mobile('!window.beforeTestReload && document.querySelector("#turns")?.children.length === 2')
    .catch(() => false), "reload");
  assert.ok(await mobile('[...document.querySelectorAll(".assistant-avatar")].every(img => img.src.endsWith("/film-cat.png"))'));
  console.log("PASS mobile candidate selection, empty result, reset, isolation and reload");

  const fault = await tab(faultOrigin);
  const waiting = await fault(`${entered("你好")};
    ({ sent: document.querySelector("#outgoing .user .line")?.textContent,
       hasSpeaker: !!document.querySelector("#outgoing .user .speaker"),
       hasOutsideAvatar: !!document.querySelector("#outgoing .assistant-avatar + .assistant"),
       status: document.querySelector("#outgoing [role=status]")?.textContent,
       animation: getComputedStyle(document.querySelector("#outgoing .waiting-dots span")).animationName,
       draft: document.querySelector("#message").value })`);
  assert.deepEqual(waiting, { sent: "你好", hasSpeaker: false, hasOutsideAvatar: true, status: "正在回复", animation: "waiting-pulse", draft: "" });
  for (let attempt = 1; attempt <= 2; attempt++) {
    await until(() => fault('document.querySelector("#error").textContent.includes("模型服务")'), "model error", 20000);
    assert.equal(await count(fault), 0);
    assert.equal(await fault('document.querySelector("#outgoing").children.length'), 0);
    assert.equal(await fault('document.querySelector("#message").value'), "你好");
    await fault('document.querySelector("#retry").click()');
  }
  await until(async () => await count(fault) === 1, "model retry succeeded", 20000);
  assert.equal(modelCalls, 3);
  assert.ok(await fault('document.querySelector(".assistant").textContent.includes("<img src=x")'));
  assert.equal(await fault('document.querySelectorAll(".assistant img:not(.assistant-avatar)").length'), 0);
  assert.equal(await fault('document.querySelector(".user").textContent'), "你好");
  assert.equal(await fault('document.querySelector("#outgoing").children.length'), 0);
  console.log("PASS avatar switching and reload, outgoing message and waiting animation, model errors and retry");

  assert.ok(traffic.some(entry => entry.url === "/agent/chat.css"));
  assert.ok(traffic.some(entry => entry.url === "/agent/glass-surface.css"));
  assert.ok(traffic.some(entry => entry.url === "/agent/liquid-glass.js"));
  assert.ok(traffic.some(entry => entry.url === "/agent/chat.js"));
  assert.ok(traffic.some(entry => entry.url === "/agent/api/turn" && entry.method === "POST"));
  for (const entry of traffic) {
    assert.equal(entry.headers.authorization, undefined);
    assert.equal(entry.headers["x-agent-gateway"], undefined);
  }
  for (const entry of browserRequests) {
    if (entry.url === "about:blank") continue;
    const url = new URL(entry.url);
    if (url.protocol === "data:") {
      assert.ok(entry.url.startsWith("data:image/png;base64,"), "only local PNG displacement maps use data URLs");
    } else {
      assert.ok([origin, faultOrigin].includes(url.origin), entry.url);
    }
    assert.doesNotMatch(JSON.stringify(entry), new RegExp(fakeKey, "i"));
    assert.ok(!Object.keys(entry.headers).some(key => key.toLowerCase() === "authorization"));
  }
  for (const file of ["", "glass-surface.css", "liquid-glass.js", "chat.css", "chat.js", "api/session"]) {
    const body = await (await fetch(faultOrigin + "/" + file)).text();
    assert.doesNotMatch(body, /local_fixture_server_only|AGENT_.*_API_KEY|CATALOG_DATABASE_URL/);
  }
  console.log("PASS loopback proxy and browser requests/resources without service credentials");
} finally {
  socket?.close();
  if (chrome?.exitCode === null) chrome.kill();
  if (faultService?.exitCode === null) faultService.kill();
  if (fixtureService?.exitCode === null) fixtureService.kill();
  proxy.close();
  fakeModel.close();
  if (dirname(profile) === tmpdir()) {
    await rm(profile, { recursive: true, force: true, maxRetries: 3, retryDelay: 250 }).catch(() => {});
  }
}
