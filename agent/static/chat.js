"use strict";

const get = (id) => document.getElementById(id);
const input = get("message");
const turns = get("turns");
const outgoing = get("outgoing");
const modelButton = get("model");
const modelMenu = get("model-menu");
const thinkingMode = get("thinking-mode");
const thinkingTrack = get("thinking-track");
const replyStyle = get("reply-style");
let activeTurn = null;
const examples = [...document.querySelectorAll(".examples button")];
const avatarDialog = get("avatars");
const avatarOptions = [...avatarDialog.querySelectorAll("[data-avatar]")];
const avatarStorageKey = `yingdeng.avatar:${location.pathname}`;
const styleStorageKey = `yingdeng.replyStyle:${location.pathname}`;
let session = null;
let selectedModel = "";
let modelOptions = [];
let showQwenVariants = false;
let busy = false;
let retryAction = null;
let avatar = "projectionist";
const modelModes = new Map();
const thinkingPanels = new Map();

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function avatarPath(name) {
  return `./avatars/${name}.png`;
}

function applyAvatar(name) {
  if (!avatarOptions.some((button) => button.dataset.avatar === name)) return;
  avatar = name;
  for (const button of avatarOptions) {
    button.setAttribute("aria-pressed", String(button.dataset.avatar === name));
  }
  for (const image of document.querySelectorAll(".assistant-avatar")) {
    image.src = avatarPath(name);
  }
}

function assistantMessage(card) {
  const message = element("div", "assistant-message");
  const image = element("img", "avatar assistant-avatar");
  image.width = 32;
  image.height = 32;
  image.alt = "影灯";
  image.src = avatarPath(avatar);
  message.append(image, card);
  return message;
}

function userBubble(message) {
  const bubble = element("div", "user glass-surface glass-sheen");
  bubble.append(element("p", "line", message));
  return bubble;
}

function showWaiting(operation, pending) {
  const fastQwen = isQwen(pending.model) && pending.thinking_mode === "fast";
  const stages = [];
  const title = session.turns.at(-1)?.reply.items?.[operation.rank - 1]?.title;
  const message = operation.message ?? (title
    ? `选择第 ${operation.rank} 部 · ${title}`
    : `选择第 ${operation.rank} 部`);
  const row = element("article", "turn");
  const card = element("div", "assistant waiting glass-surface glass-sheen");
  const status = element("div", "waiting-status");
  const dots = element("span", "waiting-dots");
  status.setAttribute("role", "status");
  dots.setAttribute("aria-hidden", "true");
  dots.append(element("span"), element("span"), element("span"));
  status.append(document.createTextNode("正在回复"), dots);
  card.append(status);
  const details = element("details", "thinking-panel");
  const progress = element("p", "thinking-progress", "正在等待模型或查询结果…");
  const thoughtText = element("p", "thinking-text");
  const summary = element("summary", "", "处理过程");
  details.append(summary, progress, thoughtText);
  card.append(details);
  row.append(userBubble(message), assistantMessage(card));
  get("welcome").hidden = true;
  outgoing.append(row);
  card.scrollIntoView({ block: "nearest" });
  const reply = animateReply(card);
  const thinking = animateStream((text) => {
    const follow = thoughtText.scrollHeight - thoughtText.scrollTop - thoughtText.clientHeight < 28;
    thoughtText.textContent = text;
    if (follow) thoughtText.scrollTop = thoughtText.scrollHeight;
  });
  let hasThoughts = false;
  let newStage = false;
  let recovery = "";
  return {
    get started() { return reply.started; },
    append: reply.append,
    replace: reply.replace,
    progress(text) {
      if (fastQwen && stages.at(-1) !== text) stages.push(text);
      progress.textContent = fastQwen ? stages.join(" → ") : text;
      if (text.includes("Fast")) recovery = text;
      newStage = hasThoughts;
    },
    thinking() {
      progress.textContent = "模型正在分析请求…";
    },
    async finish() {
      await Promise.all([reply.finish(), thinking.finish()]);
      if (fastQwen && !hasThoughts) {
        progress.textContent = [...stages, "已完成回复"].join(" → ");
        return details;
      }
      progress.textContent = recovery || "处理完成。";
      return details;
    },
    stop() {
      reply.stop();
      thinking.stop();
    },
  };
}

function animateStream(paint) {
  const reduceMotion = matchMedia("(prefers-reduced-motion: reduce)");
  let target = [];
  let visible = 0;
  let frame = 0;
  let lastFrame = 0;
  let done;

  function draw(now) {
    frame = 0;
    const remaining = target.length - visible;
    if (remaining > 0) {
      // Smooth batches over a few frames and catch up quickly when tokens arrive faster.
      const elapsed = lastFrame ? now - lastFrame : 16;
      visible += reduceMotion.matches ? remaining : Math.min(remaining, Math.max(1, Math.ceil(remaining * elapsed / 85)));
    }
    lastFrame = now;
    paint(target.slice(0, visible).join(""));
    if (visible < target.length) {
      frame = requestAnimationFrame(draw);
    } else {
      lastFrame = 0;
      done?.();
    }
  }

  return {
    append(text) {
      for (const character of text) target.push(character);
      if (!frame) frame = requestAnimationFrame(draw);
    },
    replace(text) {
      target = Array.from(text);
      visible = target.length;
      if (!frame) frame = requestAnimationFrame(draw);
    },
    finish() {
      if (!frame) return;
      if (document.hidden) {
        flush();
        return;
      }
      return new Promise((resolve) => {
        done = resolve;
        document.addEventListener("visibilitychange", flush, { once: true });
      });
    },
    stop() {
      cancelAnimationFrame(frame);
      document.removeEventListener("visibilitychange", flush);
    },
  };

  function flush() {
    cancelAnimationFrame(frame);
    visible = target.length;
    draw(performance.now());
  }
}

function animateReply(card) {
  const footer = document.querySelector("footer");
  const status = card.querySelector(".waiting-status");
  let started = false;
  const animation = animateStream((text) => {
    const follow = card.getBoundingClientRect().bottom <= footer.getBoundingClientRect().top + 40;
    card.classList.toggle("waiting", !text);
    status.hidden = Boolean(text);
    card.querySelector(".model-prose")?.remove();
    if (text) {
      started = true;
      card.append(formattedReply(text));
    }
    if (follow) {
      const overflow = card.getBoundingClientRect().bottom - footer.getBoundingClientRect().top + 16;
      if (overflow > 0) window.scrollBy(0, overflow);
    }
  });
  return { ...animation, get started() { return started; } };
}

function showControls() {
  const hasModel = session?.models.some(({ id, available }) => id === selectedModel && available);
  get("model-status").textContent = session && !hasModel ? "当前模型尚未配置，请选择已配置的模型。" : "";
  modelButton.disabled = busy || !session;
  thinkingMode.disabled = busy || thinkingTrack.hidden;
  replyStyle.disabled = busy || !session;
  if (modelButton.disabled && modelMenu.matches(":popover-open")) modelMenu.hidePopover();
  const sendButton = get("send");
  sendButton.type = activeTurn ? "button" : "submit";
  sendButton.textContent = activeTurn ? (activeTurn.stopping ? "中断中…" : "中断 ■") : "发送 ↑";
  sendButton.disabled = activeTurn ? activeTurn.stopping : busy || !session || !hasModel || !input.value.trim();
  get("reset").disabled = busy || !session || !session.turns.length;
  get("retry").disabled = busy;
  for (const button of examples) button.disabled = busy || !session || !hasModel;
  for (const button of turns.querySelectorAll(".choice")) button.disabled = busy || !hasModel;
}

function feedback(message = "", retry = null) {
  get("feedback").hidden = !message;
  get("error").textContent = message;
  get("retry").hidden = !retry;
  retryAction = retry;
}

function apiError(data) {
  const error = new Error(data?.error || "无法连接助手，请稍后重试。");
  error.code = data?.code;
  return error;
}

async function readTurnStream(response, preview) {
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) throw new Error("回复未完整收到");
      buffer += value;
      let boundary;
      while ((boundary = buffer.indexOf("\n\n")) !== -1) {
        const line = buffer.slice(0, boundary);
        buffer = buffer.slice(boundary + 2);
        if (!line.startsWith("data: ")) continue;
        const event = JSON.parse(line.slice(6));
        if (event.type === "delta") preview.append(event.text);
        if (event.type === "replace") preview.replace(event.text);
        if (event.type === "progress") preview.progress(event.text);
        if (event.type === "thinking") preview.thinking();
        if (event.type === "error") throw apiError(event);
        if (event.type === "done") return event.snapshot;
      }
    }
  } finally {
    reader.releaseLock();
  }
}

async function api(route, payload, preview) {
  const options = { mode: "same-origin", credentials: "same-origin", cache: "no-store" };
  if (payload) {
    options.method = "POST";
    options.headers = { "Content-Type": "application/json" };
    if (preview) options.headers.Accept = "text/event-stream";
    options.body = JSON.stringify(payload);
  }
  const response = await fetch(new URL(`./api/${route}`, document.baseURI), options);
  if (response.ok && preview && response.headers.get("Content-Type")?.startsWith("text/event-stream")) {
    return readTurnStream(response, preview);
  }
  const data = await response.json().catch(() => null);
  if (!response.ok || !data) throw apiError(data);
  return data;
}

function movieMetrics(movie) {
  const fields = [];
  if (movie.rating !== undefined) fields.push(`评分 ${movie.rating} 星`);
  if (movie.predicted_rating !== undefined) fields.push(`预测 ${movie.predicted_rating.toFixed(2)} / 5`);
  if (movie.similarity !== undefined) fields.push(`相似度 ${movie.similarity.toFixed(3)}`);
  if (movie.common_users !== undefined) fields.push(`共同评分 ${movie.common_users} 人`);
  return fields.join(" · ");
}

function movieDetails(movie, expanded) {
  const info = movie.explanation;
  const details = element("details");
  details.open = expanded;
  details.append(element("summary", "", "推荐依据"));
  details.append(element("p", "meta", `基线 ${info.baseline.toFixed(3)}${info.fallback ? " · 缺少可用评分邻居，采用基线预测" : ""}`));
  if (info.top_contributions.length) {
    const list = element("ul", "contributions");
    for (const term of info.top_contributions) {
      const change = `${term.contribution >= 0 ? "+" : ""}${term.contribution.toFixed(3)}`;
      list.append(element("li", "meta", `《${term.title}》 · 训练快照评分 ${term.rating} 星 · 相似度 ${term.similarity.toFixed(3)} · 共同评分 ${term.common_users} 人 · 预测贡献 ${change}`));
    }
    details.append(list);
  }
  if (info.content_contributions?.length) {
    const list = element("ul", "contributions");
    for (const term of info.content_contributions) {
      const source = term.rating !== null && term.rating !== undefined
        ? `个人评分 ${term.rating} 星` : term.liked ? "已喜欢" : "已看记录";
      const change = `${term.contribution >= 0 ? "+" : ""}${term.contribution.toFixed(3)}`;
      list.append(element("li", "meta", `《${term.title}》 · ${source} · 类型偏好贡献 ${change}`));
    }
    details.append(list);
  }
  return details;
}

function movieContent(movie, expanded = false) {
  const content = element("div");
  content.append(element("strong", "title", movie.title));
  const metrics = movieMetrics(movie);
  if (metrics) content.append(element("p", "meta metrics", metrics));
  content.append(element("p", "meta", [`电影 ID ${movie.id}`, ...(movie.genres || [])].join(" · ")));
  if (movie.explanation) content.append(movieDetails(movie, expanded));
  return content;
}

function appendFormattedText(node, text) {
  const inline = /\*\*([^*]+)\*\*|\*([^*]+)\*|`([^`]+)`/g;
  let from = 0;
  for (const match of text.matchAll(inline)) {
    node.append(document.createTextNode(text.slice(from, match.index)));
    node.append(element(match[1] ? "strong" : match[2] ? "em" : "code", "", match[1] || match[2] || match[3]));
    from = match.index + match[0].length;
  }
  node.append(document.createTextNode(text.slice(from)));
}

function formattedReply(text, allowQuote = true) {
  const content = element("div", "model-prose");
  let list = null;
  let paragraph = null;
  const lines = text.split(/\r?\n/);
  for (let index = 0; index < lines.length; index++) {
    const line = lines[index];
    if (allowQuote && /^>\s?/.test(line)) {
      const quoted = [line.replace(/^>\s?/, "")];
      while (/^>\s?/.test(lines[index + 1] || "")) {
        quoted.push(lines[++index].replace(/^>\s?/, ""));
      }
      const quote = element("blockquote");
      quote.append(formattedReply(quoted.join("\n"), false));
      content.append(quote);
      paragraph = list = null;
      continue;
    }
    if (/^\s*(?:-{3,}|\*{3,})\s*$/.test(line)) {
      content.append(element("hr"));
      paragraph = list = null;
      continue;
    }
    const heading = /^#{1,6}\s+(.+)$/.exec(line);
    const item = /^\s*(?:[-*+]\s+|(\d{1,3})[.、)]\s+)(.+)$/.exec(line);
    if (item) {
      paragraph = null;
      const tag = item[1] ? "ol" : "ul";
      if (list?.localName !== tag) {
        list = element(tag);
        content.append(list);
      }
      const row = element("li");
      if (item[1]) row.value = Number(item[1]);
      appendFormattedText(row, item[2]);
      list.append(row);
    } else {
      list = null;
      if (heading) {
        paragraph = null;
        const title = element("h3");
        appendFormattedText(title, heading[1]);
        content.append(title);
      } else if (line.trim()) {
        if (!paragraph) {
          paragraph = element("p");
          content.append(paragraph);
        } else {
          paragraph.append(element("br"));
        }
        appendFormattedText(paragraph, line);
      } else {
        paragraph = null;
      }
    }
  }
  return content;
}

function replyContent(reply, latest, thinking) {
  const card = element("div", "assistant glass-surface glass-sheen");
  if (thinking) card.append(thinking);
  if (reply.text) card.append(formattedReply(reply.text));
  if (reply.seed?.explanation) {
    card.append(element("p", "meta", "参考影片"), movieContent(reply.seed, true));
  }
  if (reply.item) card.append(movieContent(reply.item, true));
  if (reply.items?.length) {
    const names = { history: "评分历史", recommend: "未评分影片推荐", similar: "相似电影" };
    const list = element("ol", "movies");
    list.setAttribute("aria-label", reply.status === "ambiguous" ? "片名候选" : names[reply.action]);
    reply.items.forEach((movie, index) => {
      const rank = index + 1;
      const row = element("li", "movie");
      if (reply.status === "ambiguous" && latest) {
        const choice = element("button", "quiet choice", `${movie.title} · ID ${movie.id}`);
        choice.type = "button";
        choice.setAttribute("aria-label", `选择第 ${rank} 部，${movie.title}`);
        choice.addEventListener("click", () => send({ op: "pick", rank }));
        row.append(choice);
      } else {
        row.append(movieContent(movie));
      }
      list.append(row);
    });
    if (!reply.text) {
      const title = reply.action === "similar" && reply.seed
        ? `与《${reply.seed.title}》相似的电影` : names[reply.action];
      card.append(element("p", "line", title));
    }
    card.append(list);
    if (reply.filters?.limit > reply.items.length && reply.status === "ok") {
      card.append(element("p", "notice", "符合条件的结果少于所请求的数量。"));
    }
  }
  if (reply.notice) card.append(element("p", "notice", reply.notice));
  return assistantMessage(card);
}

function render(snapshot, scroll = false) {
  if (!session) {
    modelOptions = snapshot.models;
    setModel(snapshot.model);
    renderModelMenu();
  }
  session = snapshot;
  get("identity").textContent = snapshot.identity || `MovieLens 演示用户 #${snapshot.user_id}`;
  get("welcome").hidden = snapshot.turns.length > 0;
  const firstRevision = snapshot.revision - snapshot.turns.length + 1;
  for (const revision of thinkingPanels.keys()) {
    if (revision < firstRevision || revision > snapshot.revision) thinkingPanels.delete(revision);
  }
  const messages = snapshot.turns.map((turn, index) => {
    const row = element("article", "turn");
    row.append(userBubble(turn.input),
      replyContent(turn.reply, index === snapshot.turns.length - 1, thinkingPanels.get(firstRevision + index)));
    return row;
  });
  turns.replaceChildren(...messages);
  if (scroll) {
    if (turns.lastElementChild) turns.lastElementChild.scrollIntoView({ block: "start" });
    else window.scrollTo(0, 0);
  }
}

async function connect(note = "") {
  if (busy) return;
  busy = true;
  showControls();
  feedback();
  get("status").textContent = "正在连接对话…";
  try {
    render(await api("session"));
    if (note) feedback(note);
  } catch (error) {
    feedback(error.code ? error.message : "无法连接助手，请检查服务后重试。", () => connect(note));
  } finally {
    busy = false;
    get("status").textContent = "";
    showControls();
  }
}

async function send(operation, saved = null) {
  if (busy || !session) return;
  const thinking = thinkingTrack.hidden ? "" : modelModes.get(selectedModel);
  const pending = saved || {
    ...operation,
    ...(operation.op === "reset" ? {} : { model: selectedModel }),
    ...(operation.op !== "reset" && thinking ? { thinking_mode: thinking } : {}),
    ...(operation.op === "reset" ? {} : { reply_style: replyStyle.value }),
    revision: session.revision,
    id: crypto.randomUUID(),
  };
  busy = true;
  feedback();
  let preview;
  if (operation.op === "reset") {
    get("status").textContent = "正在重新开始…";
  } else {
    if (operation.message === input.value.trim()) input.value = "";
    activeTurn = { id: pending.id, revision: pending.revision, stopping: false };
    preview = showWaiting(operation, pending);
  }
  showControls();
  let sync = "";
  try {
    const snapshot = await api("turn", pending, preview);
    activeTurn = null;
    showControls();
    if (preview) thinkingPanels.set(snapshot.revision, await preview.finish());
    if (pending.model) {
      if (pending.thinking_mode) modelModes.set(snapshot.model, pending.thinking_mode);
      setModel(snapshot.model);
    }
    render(snapshot, !preview?.started);
    if (operation.op === "reset") input.value = "";
  } catch (error) {
    if (operation.message && !input.value.trim()) input.value = operation.message;
    if (error.code === "cancelled") {
      feedback("本轮已中断。可以修改问题后重新发送。");
    } else if (error.code === "expired" || error.code === "stale") {
      sync = error.message;
      session = null;
      thinkingPanels.clear();
    } else {
      feedback(error.code ? error.message : "连接中断。你可以重试这条请求。", () => send(operation, pending));
    }
  } finally {
    activeTurn = null;
    preview?.stop();
    outgoing.replaceChildren();
    get("welcome").hidden = turns.children.length > 0;
    busy = false;
    get("status").textContent = "";
    showControls();
  }
  if (sync) await connect(sync);
}

get("avatar-picker").addEventListener("click", () => avatarDialog.showModal());
get("close-avatars").addEventListener("click", () => avatarDialog.close());
for (const button of avatarOptions) {
  button.addEventListener("click", () => {
    applyAvatar(button.dataset.avatar);
    try {
      localStorage.setItem(avatarStorageKey, avatar);
    } catch {
      // The current page can still display the selection.
    }
    avatarDialog.close();
  });
}
try {
  applyAvatar(localStorage.getItem(avatarStorageKey));
} catch {
  // Storage can be disabled in a browser profile.
}

get("form").addEventListener("submit", (event) => {
  event.preventDefault();
  const message = input.value.trim();
  if (message) send({ op: "chat", message });
});
input.addEventListener("input", showControls);
// Only the two local Ollama variants belong in the parameter-size submenu.
// The cloud Qwen API is an independent top-level model option.
const isQwen = (id) => id === "qwen_4b" || id === "qwen_9b";

get("send").addEventListener("click", async (event) => {
  const turn = activeTurn;
  if (!turn || turn.stopping) return;
  event.preventDefault();
  turn.stopping = true;
  showControls();
  try {
    await api("cancel", { id: turn.id, revision: turn.revision });
    // The original turn confirms rollback or delivers a reply that already finished.
  } catch {
    if (turn !== activeTurn) return;
    turn.stopping = false;
    feedback("中断请求未确认，可以再点一次。");
    showControls();
  }
});

function selectMode(modes, index) {
  const selected = modes[index];
  thinkingMode.value = String(index);
  thinkingMode.setAttribute("aria-valuetext", selected.label);
  thinkingTrack.style.setProperty("--index", index);
  modelModes.set(selectedModel, selected.id);
  [...get("thinking-labels").children].forEach((label, i) => label.classList.toggle("selected", i === index));
}

function setThinkingModes(modes) {
  thinkingTrack.hidden = !modes.length;
  get("thinking-label").hidden = !modes.length;
  if (!modes.length) return;
  thinkingMode.max = String(modes.length - 1);
  thinkingTrack.style.setProperty("--count", modes.length);
  get("thinking-labels").replaceChildren(...modes.map(({label}) => element("span", "", label)));
  selectMode(modes, Math.max(0, modes.findIndex(({id}) => id === modelModes.get(selectedModel))));
  thinkingMode.oninput = () => selectMode(modes, thinkingMode.valueAsNumber);
}

// Map the full labeled segments to values, including presses near either edge.
function modeAtPointer(event) {
  const rect = thinkingMode.getBoundingClientRect();
  const count = Number(thinkingMode.max) + 1;
  const index = Math.floor((event.clientX - rect.left) * count / rect.width);
  thinkingMode.value = Math.max(0, Math.min(count - 1, index));
  thinkingMode.dispatchEvent(new Event("input", { bubbles: true }));
}
let draggingMode = null;
thinkingTrack.addEventListener("pointerdown", event => {
  if (thinkingMode.disabled || !event.isPrimary || event.button !== 0) return;
  event.preventDefault();
  thinkingMode.focus();
  draggingMode = event.pointerId;
  thinkingTrack.setPointerCapture(event.pointerId);
  modeAtPointer(event);
});
thinkingTrack.addEventListener("pointermove", event => {
  if (draggingMode === event.pointerId) modeAtPointer(event);
});
thinkingTrack.addEventListener("pointerup", event => {
  if (draggingMode === event.pointerId) {
    modeAtPointer(event);
    draggingMode = null;
  }
});

thinkingTrack.addEventListener("pointercancel", () => { draggingMode = null; });

function renderModelMenu() {
  const variants = modelOptions.filter(({ id }) => isQwen(id));
  const group = { id: "qwen", label: "Qwen3.5", available: variants.some(({ available }) => available) };
  const back = { id: "back", label: "返回模型列表", available: true };
  const models = showQwenVariants ? [back, ...variants] : modelOptions.flatMap((option) => {
    if (!isQwen(option.id)) return [option];
    return option === variants[0] ? [group] : [];
  });
  modelMenu.replaceChildren(...models.map(({ id, label, available }) => {
    const navigation = id === "qwen" || id === "back";
    const option = element("button", "model-option");
    option.type = "button";
    option.tabIndex = -1;
    option.dataset.model = id;
    option.setAttribute("role", navigation ? "menuitem" : "menuitemradio");
    option.setAttribute("aria-disabled", String(!available));
    if (id === "qwen") option.setAttribute("aria-haspopup", "menu");
    const check = element("span", navigation ? "model-nav" : "model-check", id === "back" ? "‹" : "");
    check.setAttribute("aria-hidden", "true");
    option.append(check, element("span", "model-option-name", label));
    if (!available) option.append(element("span", "model-unavailable", "未配置"));
    if (id === "qwen" && available) {
      const active = variants.find(({ id }) => id === selectedModel);
      option.append(element("span", "model-variant", active ? active.label.split(" ").at(-1) : "选择参数量"),
                    element("span", "model-nav", "›"));
    }
    option.addEventListener("click", () => {
      if (!available || busy) return;
      if (navigation) {
        showQwenVariants = id === "qwen";
        renderModelMenu();
        const target = showQwenVariants
          ? modelMenu.querySelector('[aria-checked="true"], [role="menuitemradio"]:not([aria-disabled="true"])')
          : modelMenu.querySelector('[data-model="qwen"]');
        target?.focus();
        return;
      }
      setModel(id);
      modelMenu.hidePopover();
      modelButton.focus();
      feedback();
      showControls();
    });
    return option;
  }));
  updateModelSelection();
}

function setModel(id) {
  selectedModel = id;
  const current = modelOptions.find((option) => option.id === id);
  if (current) {
    get("model-name").textContent = current.label;
    const modes = current.thinking_modes || [];
    thinkingTrack.parentElement.hidden = !current.available;
    get("thinking-label").textContent = modes.some(({ id }) => id === "thinking") ? "思考模式" : "思考强度";
    get("thinking-note").textContent = current.thinking_note || "";
    setThinkingModes(modes);
  }
  updateModelSelection();
}

function updateModelSelection() {
  for (const option of modelMenu.children) {
    if (option.getAttribute("role") === "menuitemradio") {
      option.setAttribute("aria-checked", String(option.dataset.model === selectedModel));
    }
    option.classList.toggle("model-group-current", option.dataset.model === "qwen" && isQwen(selectedModel));
  }
}

function positionModelMenu() {
  const anchor = modelButton.getBoundingClientRect();
  modelMenu.style.setProperty("--menu-right", `${Math.max(12, document.documentElement.clientWidth - anchor.right)}px`);
  modelMenu.style.setProperty("--menu-top", `${anchor.bottom + 8}px`);
}

modelMenu.addEventListener("beforetoggle", (event) => {
  modelButton.setAttribute("aria-expanded", String(event.newState === "open"));
  if (event.newState === "open") {
    showQwenVariants = false;
    renderModelMenu();
    positionModelMenu();
  }
});
modelMenu.addEventListener("toggle", (event) => {
  if (event.newState !== "open") return;
  const focused = modelMenu.querySelector("[aria-checked=true], .model-group-current") || modelMenu.firstElementChild;
  if (!modelMenu.contains(document.activeElement)) focused?.focus();
});
modelMenu.addEventListener("keydown", (event) => {
  if (event.key === "ArrowRight" && document.activeElement.dataset.model === "qwen") {
    event.preventDefault();
    document.activeElement.click();
    return;
  }
  if (showQwenVariants && (event.key === "Escape" || event.key === "ArrowLeft")) {
    event.preventDefault();
    modelMenu.querySelector('[data-model="back"]').click();
    return;
  }
});

function bindMenuKeyboard(button, menu) {
  button.addEventListener("keydown", (event) => {
    if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return;
    event.preventDefault();
    menu.showPopover({ source: button });
    const item = event.key === "ArrowUp" ? menu.lastElementChild : menu.firstElementChild;
    item?.focus();
  });
  menu.addEventListener("keydown", (event) => {
    if (event.defaultPrevented) return;
    if (event.key === "Escape") {
      event.preventDefault();
      menu.hidePopover();
      button.focus();
      return;
    }
    const items = [...menu.children];
    const index = items.indexOf(document.activeElement);
    const destination = {
      ArrowDown: (index + 1) % items.length,
      ArrowUp: (index + items.length - 1) % items.length,
      Home: 0,
      End: items.length - 1,
    }[event.key];
    if (destination !== undefined) {
      event.preventDefault();
      items[destination]?.focus();
    }
  });
  menu.addEventListener("focusout", (event) => {
    if (event.relatedTarget && event.relatedTarget !== button
        && !menu.contains(event.relatedTarget) && menu.matches(":popover-open")) menu.hidePopover();
  });
}

bindMenuKeyboard(modelButton, modelMenu);
replyStyle.value = localStorage.getItem(styleStorageKey) === "playful" ? "playful" : "objective";
replyStyle.addEventListener("change", () => {
  localStorage.setItem(styleStorageKey, replyStyle.value);
  get("reply-style-note").textContent = replyStyle.value === "playful"
    ? "语气轻松，但不编造电影事实"
    : "只使用数据库能够支持的事实";
});
replyStyle.dispatchEvent(new Event("change"));
window.addEventListener("resize", () => {
  if (modelMenu.matches(":popover-open")) positionModelMenu();
});
input.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing && event.keyCode !== 229) {
    event.preventDefault();
    if (!busy && !get("send").disabled) get("form").requestSubmit();
  }
});
for (const button of examples) {
  button.addEventListener("click", () => {
    input.value = button.textContent;
    get("form").requestSubmit();
  });
}
get("reset").addEventListener("click", () => send({ op: "reset" }));
get("retry").addEventListener("click", () => retryAction?.());
connect();
