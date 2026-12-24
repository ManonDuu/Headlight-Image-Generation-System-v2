/* Free-gen ChatGPT-style UI */
const state = {
  token: null,
  origin: null,
  provider: null,
  ratios: [],
  projects: [],
  conversations: [],
  total: 0,
  hasMore: false,
  offset: 0,
  query: "",
  currentId: null,
  current: null,
  drafts: new Map(), // cid -> draft
  pendingByConvId: new Map(), // cid -> { startedAt }
  collapsedProjects: new Set(),
  // composer draft for current / new chat
  text: "",
  attachments: [], // { clientId, dataUrl, width, height }
  referenceImageIds: [], // historical image ids
  continueFromLast: true,
  aspectRatio: "auto",
  maskDataUrl: null,
  maskImageIndex: 0,
  maskTarget: null, // { kind:'attach'|'history', clientId?, imageId?, url? }
  maskTool: "brush",
  maskUndo: [],
  painting: false,
  lightbox: null,
};

const PRESET_RATIO_LABELS = {
  auto: "跟随原图",
  "1:1": "1:1",
  "4:5": "4:5",
  "5:4": "5:4",
  "3:4": "3:4",
  "4:3": "4:3",
  "9:16": "9:16",
  "16:9": "16:9",
  "2:3": "2:3",
  "3:2": "3:2",
};

function uid(prefix = "id") {
  return prefix + "-" + Math.random().toString(16).slice(2) + Date.now().toString(16);
}

function $(id) { return document.getElementById(id); }

function showError(msg) {
  const el = $("formError");
  if (!msg) { el.hidden = true; el.textContent = ""; return; }
  el.hidden = false;
  el.textContent = msg;
}

const API_BASE = (location.pathname === "/free" || location.pathname.startsWith("/free/")) ? "/free" : "";

async function api(path, opts = {}) {
  const headers = Object.assign({ "Content-Type": "application/json" }, opts.headers || {});
  if (state.token) headers["X-Session-Token"] = state.token;
  if (state.origin) headers["Origin"] = state.origin;
  const res = await fetch(API_BASE + path, Object.assign({}, opts, { headers }));
  const text = await res.text();
  let data = null;
  try { data = text ? JSON.parse(text) : null; } catch (_) { data = { error: text }; }
  if (!res.ok) throw new Error((data && data.error) || ("HTTP " + res.status));
  return data;
}

function imageUrl(cid, imageId) {
  return API_BASE + "/api/conversations/" + cid + "/images/" + encodeURIComponent(imageId);
}

async function blobWithToken(url) {
  const res = await fetch(url, { headers: { "X-Session-Token": state.token } });
  if (!res.ok) throw new Error("图片加载失败");
  return await res.blob();
}

function draftKey() {
  return state.currentId || "__new__";
}

function saveDraft() {
  state.drafts.set(draftKey(), {
    text: $("prompt").value,
    attachments: state.attachments.slice(),
    referenceImageIds: state.referenceImageIds.slice(),
    continueFromLast: state.continueFromLast,
    aspectRatio: state.aspectRatio,
    maskDataUrl: state.maskDataUrl,
    maskImageIndex: state.maskImageIndex,
  });
}

function loadDraft(key) {
  const d = state.drafts.get(key) || {
    text: "",
    attachments: [],
    referenceImageIds: [],
    continueFromLast: true,
    aspectRatio: "auto",
    maskDataUrl: null,
    maskImageIndex: 0,
  };
  state.attachments = d.attachments || [];
  state.referenceImageIds = d.referenceImageIds || [];
  state.continueFromLast = d.continueFromLast !== false;
  state.aspectRatio = d.aspectRatio || "auto";
  state.maskDataUrl = d.maskDataUrl || null;
  state.maskImageIndex = d.maskImageIndex || 0;
  $("prompt").value = d.text || "";
  autosizePrompt();
  updateRatioLabel();
  renderChips();
  renderAttach();
  updateMaskBtn();
}

function autosizePrompt() {
  const ta = $("prompt");
  ta.style.height = "auto";
  ta.style.height = Math.min(200, Math.max(44, ta.scrollHeight)) + "px";
}

function updateRatioLabel() {
  const label = PRESET_RATIO_LABELS[state.aspectRatio] || state.aspectRatio;
  $("ratioLabel").textContent = label;
  document.querySelectorAll("#ratioGrid button").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.ratio === state.aspectRatio);
  });
}

function fillRatios() {
  const grid = $("ratioGrid");
  grid.innerHTML = "";
  const list = state.ratios.length ? state.ratios : Object.keys(PRESET_RATIO_LABELS);
  list.forEach((r) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.dataset.ratio = r;
    btn.textContent = PRESET_RATIO_LABELS[r] || r;
    btn.addEventListener("click", () => {
      state.aspectRatio = r;
      updateRatioLabel();
      $("ratioPop").hidden = true;
    });
    grid.appendChild(btn);
  });
  updateRatioLabel();
}

function lastAssistantImageId(meta) {
  if (!meta || !meta.messages) return null;
  for (let i = meta.messages.length - 1; i >= 0; i--) {
    const m = meta.messages[i];
    if (m.role === "assistant" && m.status === "completed" && m.resultImageId) return m.resultImageId;
  }
  return null;
}

function renderChips() {
  const box = $("composerChips");
  box.innerHTML = "";
  const lastId = lastAssistantImageId(state.current);
  if (state.currentId && lastId && state.continueFromLast) {
    const chip = document.createElement("span");
    chip.className = "chip";
    chip.innerHTML = "延续上一张成图 <button type=\"button\" title=\"取消延续\">×</button>";
    chip.querySelector("button").addEventListener("click", () => {
      state.continueFromLast = false;
      renderChips();
    });
    box.appendChild(chip);
  }
  if (state.maskDataUrl) {
    const chip = document.createElement("span");
    chip.className = "chip";
    chip.innerHTML = "已局部涂抹 <button type=\"button\">×</button>";
    chip.querySelector("button").addEventListener("click", () => {
      state.maskDataUrl = null;
      renderChips();
      renderAttach();
      updateMaskBtn();
    });
    box.appendChild(chip);
  }
  state.referenceImageIds.forEach((id) => {
    const chip = document.createElement("span");
    chip.className = "chip";
    chip.innerHTML = "引用 " + id.slice(0, 12) + " <button type=\"button\">×</button>";
    chip.querySelector("button").addEventListener("click", () => {
      state.referenceImageIds = state.referenceImageIds.filter((x) => x !== id);
      renderChips();
    });
    box.appendChild(chip);
  });
}

function updateMaskBtn() {
  const hasAttach = state.attachments.length > 0 || state.referenceImageIds.length > 0 || lastAssistantImageId(state.current);
  $("maskBtn").hidden = !hasAttach;
}

function renderAttach() {
  const box = $("attachPreview");
  box.innerHTML = "";
  state.attachments.forEach((att, index) => {
    const card = document.createElement("div");
    card.className = "attach-card";
    const img = document.createElement("img");
    img.src = att.dataUrl;
    img.alt = "附图";
    img.addEventListener("click", () => openLightbox({ src: att.dataUrl, kind: "attach", clientId: att.clientId, index }));
    const rm = document.createElement("button");
    rm.className = "rm";
    rm.type = "button";
    rm.textContent = "×";
    rm.addEventListener("click", () => {
      state.attachments = state.attachments.filter((a) => a.clientId !== att.clientId);
      if (state.maskDataUrl && state.maskImageIndex === index) state.maskDataUrl = null;
      renderAttach();
      renderChips();
      updateMaskBtn();
    });
    const actions = document.createElement("div");
    actions.className = "attach-actions";
    const maskBtn = document.createElement("button");
    maskBtn.type = "button";
    maskBtn.textContent = "涂抹";
    maskBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      openMaskEditor({ kind: "attach", clientId: att.clientId, index, src: att.dataUrl });
    });
    actions.appendChild(maskBtn);
    card.appendChild(img);
    card.appendChild(rm);
    card.appendChild(actions);
    box.appendChild(card);
  });
  updateMaskBtn();
}

function readAsDataUrl(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result);
    reader.onerror = reject;
    reader.readAsDataURL(file);
  });
}

function loadImage(src) {
  return new Promise((resolve, reject) => {
    const img = new Image();
    img.onload = () => resolve(img);
    img.onerror = reject;
    img.src = src;
  });
}

async function normalizeImageFile(file) {
  let dataUrl = await readAsDataUrl(file);
  const img = await loadImage(dataUrl);
  let w = img.naturalWidth;
  let h = img.naturalHeight;
  const maxDim = 4096;
  const scale = (w > maxDim || h > maxDim) ? Math.min(1, maxDim / Math.max(w, h)) : 1;
  const cw = Math.max(1, Math.round(w * scale));
  const ch = Math.max(1, Math.round(h * scale));
  const canvas = document.createElement("canvas");
  canvas.width = cw;
  canvas.height = ch;
  const ctx = canvas.getContext("2d");
  ctx.drawImage(img, 0, 0, cw, ch);
  // Always re-encode to a clean PNG so exotic/broken sources become valid.
  dataUrl = canvas.toDataURL("image/png");
  return { clientId: uid("att"), dataUrl, width: cw, height: ch };
}

async function addImageFiles(fileList) {
  showError("");
  const files = Array.from(fileList || []).filter((f) => (f.type || "").startsWith("image/") || /\.(png|jpe?g|webp|gif|bmp)$/i.test(f.name || ""));
  for (const file of files) {
    try {
      if (file.size > 40 * 1024 * 1024) {
        showError("有图片过大，已跳过（建议 < 25MB）");
        continue;
      }
      const att = await normalizeImageFile(file);
      state.attachments.push(att);
    } catch (e) {
      showError("部分图片无法读取：" + (e.message || e));
    }
  }
  renderAttach();
  renderChips();
}

function fmtTime(iso) {
  if (!iso) return "";
  try {
    const d = new Date(iso.endsWith("Z") ? iso : iso + "Z");
    return d.toLocaleString("zh-CN", { hour12: false });
  } catch (_) { return iso; }
}

function closeMenus() {
  $("itemMenu").hidden = true;
  $("ratioPop").hidden = true;
}

function openItemMenu(x, y, buttons) {
  const menu = $("itemMenu");
  menu.innerHTML = "";
  buttons.forEach((b) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.textContent = b.label;
    if (b.danger) btn.className = "danger";
    btn.addEventListener("click", async () => {
      closeMenus();
      await b.onClick();
    });
    menu.appendChild(btn);
  });
  menu.hidden = false;
  menu.style.left = Math.min(x, window.innerWidth - 180) + "px";
  menu.style.top = Math.min(y, window.innerHeight - 40 * buttons.length) + "px";
}

function renderSidebar() {
  const projectBox = $("projectList");
  const convBox = $("convList");
  projectBox.innerHTML = "";
  convBox.innerHTML = "";

  const q = state.query.trim().toLowerCase();
  const projects = state.projects.slice();
  const byProject = new Map();
  projects.forEach((p) => byProject.set(p.id, []));
  const recent = [];
  state.conversations.forEach((c) => {
    if (q) {
      const hay = ((c.title || "") + " ").toLowerCase();
      if (!hay.includes(q)) return;
    }
    if (c.projectId && byProject.has(c.projectId)) byProject.get(c.projectId).push(c);
    else recent.push(c);
  });

  // Also filter projects by name when searching
  projects.forEach((p) => {
    if (q && !(p.name || "").toLowerCase().includes(q) && (byProject.get(p.id) || []).length === 0) return;
    const folder = document.createElement("div");
    folder.className = "project-folder";
    const head = document.createElement("div");
    head.className = "project-head";
    const collapsed = state.collapsedProjects.has(p.id);
    head.innerHTML = "<span>" + (collapsed ? "▸" : "▾") + "</span><span class=\"name\"></span>";
    head.querySelector(".name").textContent = p.name;
    const more = document.createElement("button");
    more.className = "ghost-btn";
    more.type = "button";
    more.textContent = "⋯";
    more.addEventListener("click", (e) => {
      e.stopPropagation();
      openItemMenu(e.clientX, e.clientY, [
        { label: "重命名项目", onClick: () => renameProject(p) },
        { label: "删除项目", danger: true, onClick: () => deleteProject(p) },
      ]);
    });
    head.appendChild(more);
    head.addEventListener("click", () => {
      if (state.collapsedProjects.has(p.id)) state.collapsedProjects.delete(p.id);
      else state.collapsedProjects.add(p.id);
      renderSidebar();
    });
    folder.appendChild(head);
    if (!collapsed) {
      const chats = document.createElement("div");
      chats.className = "project-chats";
      (byProject.get(p.id) || []).forEach((c) => chats.appendChild(convButton(c)));
      folder.appendChild(chats);
    }
    projectBox.appendChild(folder);
  });

  recent.forEach((c) => convBox.appendChild(convButton(c)));
  $("loadMoreBtn").hidden = !state.hasMore;
}

function convButton(c) {
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = "conv-item" + (c.id === state.currentId ? " active" : "");
  const main = document.createElement("div");
  main.className = "conv-main";
  main.innerHTML = "<strong></strong><span></span>";
  main.querySelector("strong").textContent = c.title || "新对话";
  main.querySelector("span").textContent = fmtTime(c.updatedAt);
  btn.appendChild(main);
  if (state.pendingByConvId.has(c.id)) {
    const dot = document.createElement("div");
    dot.className = "spin-dot";
    btn.appendChild(dot);
  }
  const more = document.createElement("button");
  more.className = "ghost-btn";
  more.type = "button";
  more.textContent = "⋯";
  more.addEventListener("click", (e) => {
    e.stopPropagation();
    const moveItems = state.projects.map((p) => ({
      label: "移至：" + p.name,
      onClick: () => moveConversation(c.id, p.id),
    }));
    openItemMenu(e.clientX, e.clientY, [
      { label: "重命名", onClick: () => renameConversation(c) },
      ...moveItems,
      { label: "移出项目", onClick: () => moveConversation(c.id, null) },
      { label: "删除", danger: true, onClick: () => deleteConversation(c.id) },
    ]);
  });
  btn.appendChild(more);
  btn.addEventListener("click", () => openConversation(c.id));
  return btn;
}

function pendingSeconds(cid) {
  const p = state.pendingByConvId.get(cid);
  return p ? Math.floor((Date.now() - p.startedAt) / 1000) : 0;
}

function loadingText(sec) {
  return "生成中… " + sec + "s";
}

function updatePendingTimers() {
  document.querySelectorAll("[data-pending-timer]").forEach((el) => {
    const cid = el.getAttribute("data-pending-cid") || state.currentId;
    el.textContent = loadingText(pendingSeconds(cid));
  });
  renderSidebar();
}

function renderMessages() {
  const empty = $("emptyState");
  const thread = $("thread");
  const title = $("chatTitle");
  if (!state.current) {
    empty.hidden = false;
    thread.hidden = true;
    thread.innerHTML = "";
    title.textContent = "新对话";
    renderChips();
    updateMaskBtn();
    return;
  }
  empty.hidden = true;
  thread.hidden = false;
  title.textContent = state.current.title || "新对话";
  thread.innerHTML = "";
  const cid = state.current.id;
  (state.current.messages || []).forEach((msg) => {
    const bubble = document.createElement("div");
    bubble.className = "bubble " + msg.role;
    const meta = document.createElement("div");
    meta.className = "meta";
    meta.innerHTML = "<span></span><span></span>";
    meta.children[0].textContent = msg.role === "user" ? "你" : "自由生图";
    meta.children[1].textContent = fmtTime(msg.createdAt);
    bubble.appendChild(meta);

    if (msg.role === "assistant" && msg.status === "running") {
      const body = document.createElement("div");
      body.className = "body";
      body.setAttribute("data-pending-timer", "1");
      body.setAttribute("data-pending-cid", cid);
      body.textContent = loadingText(pendingSeconds(cid));
      bubble.appendChild(body);
    } else if (msg.text) {
      const body = document.createElement("div");
      body.className = "body";
      body.textContent = msg.text;
      bubble.appendChild(body);
    }

    if (msg.imageIds && msg.imageIds.length) {
      const thumbs = document.createElement("div");
      thumbs.className = "thumbs";
      msg.imageIds.forEach((id) => {
        const img = document.createElement("img");
        img.src = imageUrl(cid, id);
        img.alt = "参考图";
        img.addEventListener("click", () => openLightbox({ src: img.src, kind: "history", imageId: id, cid }));
        thumbs.appendChild(img);
      });
      bubble.appendChild(thumbs);
    }

    if (msg.resultImageId) {
      const result = document.createElement("div");
      result.className = "result";
      const img = document.createElement("img");
      img.src = imageUrl(cid, msg.resultImageId);
      img.alt = "生成结果";
      img.addEventListener("click", () => openLightbox({ src: img.src, kind: "history", imageId: msg.resultImageId, cid }));
      result.appendChild(img);
      bubble.appendChild(result);
    }

    const actions = document.createElement("div");
    actions.className = "actions";
    if (msg.role === "user") {
      actions.appendChild(actionBtn("复制提示词", () => copyPrompt(msg)));
      actions.appendChild(actionBtn("编辑重发", () => editAndResend(msg)));
      const firstImg = (msg.imageIds || [])[0];
      if (firstImg) {
        actions.appendChild(actionBtn("引用图片", () => addReference(firstImg)));
        actions.appendChild(actionBtn("局部涂抹", () => openMaskEditor({ kind: "history", imageId: firstImg, cid, src: imageUrl(cid, firstImg) })));
      }
    } else if (msg.role === "assistant" && msg.status === "completed" && msg.resultImageId) {
      actions.appendChild(actionBtn("下载", () => downloadImage(imageUrl(cid, msg.resultImageId), msg.resultImageId)));
      actions.appendChild(actionBtn("局部涂抹", () => openMaskEditor({ kind: "history", imageId: msg.resultImageId, cid, src: imageUrl(cid, msg.resultImageId) })));
      actions.appendChild(actionBtn("引用继续改", () => addReference(msg.resultImageId)));
      actions.appendChild(actionBtn("重新生成", () => regenerate(msg)));
    }
    if (actions.childNodes.length) bubble.appendChild(actions);
    thread.appendChild(bubble);
  });

  // optimistic pending if map says so but messages not yet updated
  if (state.pendingByConvId.has(cid) && !(state.current.messages || []).some((m) => m.status === "running")) {
    const bubble = document.createElement("div");
    bubble.className = "bubble assistant";
    const body = document.createElement("div");
    body.className = "body";
    body.setAttribute("data-pending-timer", "1");
    body.setAttribute("data-pending-cid", cid);
    body.textContent = loadingText(pendingSeconds(cid));
    bubble.appendChild(body);
    thread.appendChild(bubble);
  }

  renderChips();
  updateMaskBtn();
  updatePendingTimers();
  $("messages").scrollTop = $("messages").scrollHeight;
}

function actionBtn(label, onClick) {
  const b = document.createElement("button");
  b.type = "button";
  b.textContent = label;
  b.addEventListener("click", (e) => { e.stopPropagation(); onClick(); });
  return b;
}

async function copyPrompt(msg) {
  try {
    await navigator.clipboard.writeText(msg.text || "");
  } catch (_) {
    showError("复制失败");
  }
}

function addReference(imageId) {
  if (!imageId) return;
  if (!state.referenceImageIds.includes(imageId)) state.referenceImageIds.push(imageId);
  renderChips();
  updateMaskBtn();
}

async function editAndResend(msg) {
  $("prompt").value = msg.text || "";
  autosizePrompt();
  state.referenceImageIds = (msg.imageIds || []).slice();
  state.aspectRatio = msg.aspectRatio || state.aspectRatio || "auto";
  state.continueFromLast = false;
  state.maskDataUrl = null;
  if (msg.maskId && state.currentId) {
    try {
      const blob = await blobWithToken(imageUrl(state.currentId, msg.maskId));
      state.maskDataUrl = await readAsDataUrl(blob);
      state.maskImageIndex = msg.maskImageIndex || 0;
    } catch (_) {}
  }
  updateRatioLabel();
  renderChips();
  renderAttach();
  $("prompt").focus();
}

async function regenerate(assistantMsg) {
  if (!state.current) return;
  const msgs = state.current.messages || [];
  const idx = msgs.findIndex((m) => m.id === assistantMsg.id);
  let userMsg = null;
  for (let i = idx - 1; i >= 0; i--) {
    if (msgs[i].role === "user") { userMsg = msgs[i]; break; }
  }
  if (!userMsg) return;
  $("prompt").value = userMsg.text || "";
  state.referenceImageIds = (userMsg.imageIds || []).slice();
  state.attachments = [];
  state.aspectRatio = userMsg.aspectRatio || "auto";
  state.continueFromLast = false;
  state.maskDataUrl = null;
  if (userMsg.maskId) {
    try {
      const blob = await blobWithToken(imageUrl(state.current.id, userMsg.maskId));
      state.maskDataUrl = await readAsDataUrl(blob);
      state.maskImageIndex = userMsg.maskImageIndex || 0;
    } catch (_) {}
  }
  updateRatioLabel();
  renderChips();
  renderAttach();
  await send();
}

async function downloadImage(url, name) {
  try {
    const blob = await blobWithToken(url);
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = name || "image.png";
    a.click();
    URL.revokeObjectURL(a.href);
  } catch (e) {
    showError(e.message || String(e));
  }
}

function openLightbox(info) {
  state.lightbox = info;
  $("lightbox").hidden = false;
  $("lbImage").src = info.src;
}

function closeLightbox() {
  state.lightbox = null;
  $("lightbox").hidden = true;
  $("lbImage").src = "";
}

async function refreshList(reset = true) {
  if (reset) state.offset = 0;
  const qs = new URLSearchParams({
    limit: "20",
    offset: String(state.offset),
    q: state.query || "",
  });
  const page = await api("/api/conversations?" + qs.toString());
  if (reset) state.conversations = page.items || [];
  else {
    const seen = new Set(state.conversations.map((c) => c.id));
    (page.items || []).forEach((c) => { if (!seen.has(c.id)) state.conversations.push(c); });
  }
  state.total = page.total || 0;
  state.hasMore = !!page.hasMore;
  renderSidebar();
}

async function loadMore() {
  state.offset = state.conversations.length;
  await refreshList(false);
}

async function openConversation(id) {
  saveDraft();
  closeMenus();
  const meta = await api("/api/conversations/" + id);
  state.currentId = id;
  state.current = meta;
  loadDraft(id);
  // If conversation has prior result and draft didn't disable continue, keep chip available
  if (lastAssistantImageId(meta) && state.continueFromLast !== false) state.continueFromLast = true;
  renderSidebar();
  renderMessages();
}

async function ensureConversation() {
  if (state.currentId) return state.currentId;
  const created = await api("/api/conversations", {
    method: "POST",
    body: JSON.stringify({ title: "新对话", aspectRatio: state.aspectRatio }),
  });
  state.currentId = created.id;
  state.current = created;
  // migrate draft from __new__
  const draft = state.drafts.get("__new__");
  if (draft) {
    state.drafts.set(created.id, draft);
    state.drafts.delete("__new__");
  }
  await refreshList(true);
  return created.id;
}

async function send() {
  showError("");
  const text = $("prompt").value.trim();
  if (!text && !state.attachments.length && !state.referenceImageIds.length && !state.maskDataUrl) {
    showError("请输入描述或附带图片");
    return;
  }
  const cid = await ensureConversation();
  if (state.pendingByConvId.has(cid)) {
    showError("当前对话正在生成中");
    return;
  }

  const payload = {
    text,
    aspectRatio: state.aspectRatio,
    images: state.attachments.map((a) => a.dataUrl),
    referenceImageIds: state.referenceImageIds.slice(),
    continueFromLast: !!state.continueFromLast,
  };
  if (state.maskDataUrl) {
    payload.mask = state.maskDataUrl;
    payload.maskImageIndex = state.maskImageIndex || 0;
  }

  // clear composer for this conversation
  $("prompt").value = "";
  autosizePrompt();
  const keptContinue = state.continueFromLast;
  state.attachments = [];
  state.referenceImageIds = [];
  state.maskDataUrl = null;
  state.drafts.set(cid, {
    text: "", attachments: [], referenceImageIds: [], continueFromLast: true,
    aspectRatio: state.aspectRatio, maskDataUrl: null, maskImageIndex: 0,
  });
  renderAttach();
  renderChips();

  state.pendingByConvId.set(cid, { startedAt: Date.now() });
  if (state.currentId === cid) {
    // optimistic bubbles
    state.current.messages = (state.current.messages || []).concat([
      { id: "pending-u", role: "user", text, createdAt: new Date().toISOString(), imageIds: [] },
      { id: "pending-a", role: "assistant", status: "running", createdAt: new Date().toISOString() },
    ]);
    renderMessages();
  }
  renderSidebar();

  try {
    const meta = await api("/api/conversations/" + cid + "/messages", {
      method: "POST",
      body: JSON.stringify(payload),
    });
    state.pendingByConvId.delete(cid);
    // update list summary
    const idx = state.conversations.findIndex((c) => c.id === cid);
    const summary = {
      id: meta.id,
      title: meta.title,
      aspectRatio: meta.aspectRatio,
      projectId: meta.projectId,
      createdAt: meta.createdAt,
      updatedAt: meta.updatedAt,
      messageCount: (meta.messages || []).length,
    };
    if (idx >= 0) state.conversations[idx] = summary;
    else state.conversations.unshift(summary);
    state.conversations.sort((a, b) => String(b.updatedAt).localeCompare(String(a.updatedAt)));
    if (state.currentId === cid) {
      state.current = meta;
      state.continueFromLast = true;
      renderMessages();
    }
    renderSidebar();
  } catch (e) {
    state.pendingByConvId.delete(cid);
    // restore draft on failure
    state.drafts.set(cid, {
      text,
      attachments: payload.images.map((dataUrl) => ({ clientId: uid("att"), dataUrl })),
      referenceImageIds: payload.referenceImageIds || [],
      continueFromLast: keptContinue,
      aspectRatio: state.aspectRatio,
      maskDataUrl: payload.mask || null,
      maskImageIndex: payload.maskImageIndex || 0,
    });
    if (state.currentId === cid) {
      loadDraft(cid);
      try {
        state.current = await api("/api/conversations/" + cid);
      } catch (_) {}
      renderMessages();
      showError(e.message || String(e));
    }
    renderSidebar();
  }
}

async function renameConversation(c) {
  const title = prompt("对话标题", c.title || "新对话");
  if (title == null) return;
  const t = title.trim();
  if (!t) return;
  const meta = await api("/api/conversations/" + c.id, { method: "PATCH", body: JSON.stringify({ title: t }) });
  const idx = state.conversations.findIndex((x) => x.id === c.id);
  if (idx >= 0) state.conversations[idx].title = meta.title;
  if (state.currentId === c.id) {
    state.current.title = meta.title;
    $("chatTitle").textContent = meta.title;
  }
  renderSidebar();
}

async function moveConversation(cid, projectId) {
  const meta = await api("/api/conversations/" + cid, {
    method: "PATCH",
    body: JSON.stringify({ projectId }),
  });
  const idx = state.conversations.findIndex((x) => x.id === cid);
  if (idx >= 0) state.conversations[idx].projectId = meta.projectId;
  if (state.currentId === cid) state.current.projectId = meta.projectId;
  renderSidebar();
}

async function deleteConversation(cid) {
  if (!confirm("确定删除这个对话？")) return;
  await api("/api/conversations/" + cid, { method: "DELETE" });
  state.conversations = state.conversations.filter((c) => c.id !== cid);
  state.pendingByConvId.delete(cid);
  state.drafts.delete(cid);
  if (state.currentId === cid) {
    state.currentId = null;
    state.current = null;
    loadDraft("__new__");
    renderMessages();
  }
  renderSidebar();
}

async function createProject() {
  const name = prompt("项目名称", "未命名项目");
  if (name == null) return;
  const item = await api("/api/projects", { method: "POST", body: JSON.stringify({ name: name.trim() || "未命名项目" }) });
  state.projects.unshift(item);
  renderSidebar();
}

async function renameProject(p) {
  const name = prompt("项目名称", p.name);
  if (name == null) return;
  const item = await api("/api/projects/" + p.id, { method: "PATCH", body: JSON.stringify({ name: name.trim() }) });
  const idx = state.projects.findIndex((x) => x.id === p.id);
  if (idx >= 0) state.projects[idx] = item;
  renderSidebar();
}

async function deleteProject(p) {
  if (!confirm("删除项目后，对话会回到「最近对话」，不会删除对话。确定？")) return;
  await api("/api/projects/" + p.id, { method: "DELETE" });
  state.projects = state.projects.filter((x) => x.id !== p.id);
  state.conversations.forEach((c) => { if (c.projectId === p.id) c.projectId = null; });
  renderSidebar();
}

function openMaskEditor(target) {
  showError("");
  state.maskTarget = target;
  state.maskTool = "brush";
  state.maskUndo = [];
  $("brushTool").classList.add("active");
  $("eraserTool").classList.remove("active");
  const base = $("maskBase");
  const canvas = $("maskCanvas");
  base.onload = () => {
    const w = base.naturalWidth;
    const h = base.naturalHeight;
    canvas.width = w;
    canvas.height = h;
    const ctx = canvas.getContext("2d");
    ctx.clearRect(0, 0, w, h);
    // Fit display
    base.style.maxWidth = "100%";
    $("maskModal").hidden = false;
  };
  base.src = target.src;
}

function canvasPos(event) {
  const canvas = $("maskCanvas");
  const rect = canvas.getBoundingClientRect();
  const x = (event.clientX - rect.left) * (canvas.width / rect.width);
  const y = (event.clientY - rect.top) * (canvas.height / rect.height);
  return { x, y };
}

function snapshotMask() {
  const canvas = $("maskCanvas");
  try {
    state.maskUndo.push(canvas.toDataURL("image/png"));
    if (state.maskUndo.length > 30) state.maskUndo.shift();
  } catch (_) {}
}

function paintAt(event) {
  const canvas = $("maskCanvas");
  const ctx = canvas.getContext("2d");
  const { x, y } = canvasPos(event);
  const size = Number($("brushSize").value) || 28;
  ctx.lineCap = "round";
  ctx.lineJoin = "round";
  ctx.lineWidth = size;
  if (state.maskTool === "eraser") {
    ctx.globalCompositeOperation = "destination-out";
    ctx.strokeStyle = "rgba(0,0,0,1)";
  } else {
    ctx.globalCompositeOperation = "source-over";
    ctx.strokeStyle = "rgba(222,128,91,0.85)";
  }
  if (!state._lastPaint) {
    ctx.beginPath();
    ctx.moveTo(x, y);
    ctx.lineTo(x + 0.01, y);
    ctx.stroke();
  } else {
    ctx.beginPath();
    ctx.moveTo(state._lastPaint.x, state._lastPaint.y);
    ctx.lineTo(x, y);
    ctx.stroke();
  }
  state._lastPaint = { x, y };
}

function undoMask() {
  const canvas = $("maskCanvas");
  const ctx = canvas.getContext("2d");
  const prev = state.maskUndo.pop();
  if (!prev) {
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    return;
  }
  const img = new Image();
  img.onload = () => {
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    ctx.globalCompositeOperation = "source-over";
    ctx.drawImage(img, 0, 0);
  };
  img.src = prev;
}

function applyMaskFromCanvas() {
  const canvas = $("maskCanvas");
  state.maskDataUrl = canvas.toDataURL("image/png");
  const target = state.maskTarget;
  if (target && target.kind === "attach") {
    const idx = state.attachments.findIndex((a) => a.clientId === target.clientId);
    state.maskImageIndex = idx >= 0 ? idx : 0;
  } else if (target && target.kind === "history" && target.imageId) {
    // Put history image into references and set mask index against combined sources later.
    // Backend source order: refs, continueLast, uploads. For history mask we ensure the target is a reference.
    if (!state.referenceImageIds.includes(target.imageId)) state.referenceImageIds.unshift(target.imageId);
    state.maskImageIndex = state.referenceImageIds.indexOf(target.imageId);
    state.continueFromLast = false; // avoid duplicating unless user wants
  }
  $("maskModal").hidden = true;
  renderChips();
  renderAttach();
  updateMaskBtn();
}

async function boot() {
  const session = await api("/api/session");
  state.token = session.token;
  state.origin = session.origin;
  state.provider = session.provider;
  state.ratios = session.ratios || Object.keys(PRESET_RATIO_LABELS);
  state.projects = session.projects || [];
  state.conversations = session.conversations || [];
  state.total = session.conversationsTotal || state.conversations.length;
  state.hasMore = !!session.conversationsHasMore;
  state.offset = state.conversations.length;

  const status = $("connStatus");
  if (session.provider && session.provider.connected) {
    status.textContent = "已就绪";
    status.className = "status ok";
  } else {
    status.textContent = "预览模式（不生图）";
    status.className = "status warn";
  }

  fillRatios();
  renderSidebar();
  loadDraft("__new__");
  renderMessages();
}

function newChat() {
  saveDraft();
  state.currentId = null;
  state.current = null;
  loadDraft("__new__");
  state.continueFromLast = true;
  renderSidebar();
  renderMessages();
  $("prompt").focus();
}

// Events
$("newChat").addEventListener("click", newChat);
$("newProjectBtn").addEventListener("click", createProject);
$("loadMoreBtn").addEventListener("click", () => loadMore().catch((e) => showError(e.message)));
$("sendBtn").addEventListener("click", () => send().catch((e) => showError(e.message)));
$("attachBtn").addEventListener("click", () => $("fileInput").click());
$("fileInput").addEventListener("change", async (e) => {
  await addImageFiles(e.target.files);
  e.target.value = "";
});
$("prompt").addEventListener("input", autosizePrompt);
$("prompt").addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) {
    e.preventDefault();
    send().catch((err) => showError(err.message));
  }
});

let searchTimer = null;
$("sideSearch").addEventListener("input", (e) => {
  state.query = e.target.value || "";
  clearTimeout(searchTimer);
  searchTimer = setTimeout(() => {
    refreshList(true).catch((err) => showError(err.message));
  }, 250);
});

$("ratioBtn").addEventListener("click", (e) => {
  e.stopPropagation();
  $("ratioPop").hidden = !$("ratioPop").hidden;
});
$("ratioCustomApply").addEventListener("click", () => {
  const w = Number($("ratioW").value);
  const h = Number($("ratioH").value);
  if (!w || !h || w < 1 || h < 1) { showError("请输入有效的自定义比例"); return; }
  const ratio = w / h;
  if (ratio < 0.25 || ratio > 4) { showError("自定义比例需在 1:4 到 4:1 之间"); return; }
  state.aspectRatio = w + ":" + h;
  updateRatioLabel();
  $("ratioPop").hidden = true;
  showError("");
});

$("maskBtn").addEventListener("click", () => {
  if (state.attachments.length) {
    openMaskEditor({ kind: "attach", clientId: state.attachments[0].clientId, index: 0, src: state.attachments[0].dataUrl });
    return;
  }
  if (state.referenceImageIds.length && state.currentId) {
    const id = state.referenceImageIds[0];
    openMaskEditor({ kind: "history", imageId: id, cid: state.currentId, src: imageUrl(state.currentId, id) });
    return;
  }
  const last = lastAssistantImageId(state.current);
  if (last && state.currentId) {
    openMaskEditor({ kind: "history", imageId: last, cid: state.currentId, src: imageUrl(state.currentId, last) });
  }
});

$("brushTool").addEventListener("click", () => {
  state.maskTool = "brush";
  $("brushTool").classList.add("active");
  $("eraserTool").classList.remove("active");
});
$("eraserTool").addEventListener("click", () => {
  state.maskTool = "eraser";
  $("eraserTool").classList.add("active");
  $("brushTool").classList.remove("active");
});
$("undoMask").addEventListener("click", undoMask);
$("clearMask").addEventListener("click", () => {
  snapshotMask();
  const canvas = $("maskCanvas");
  canvas.getContext("2d").clearRect(0, 0, canvas.width, canvas.height);
});
$("cancelMask").addEventListener("click", () => { $("maskModal").hidden = true; });
$("applyMask").addEventListener("click", applyMaskFromCanvas);

const canvas = $("maskCanvas");
canvas.addEventListener("pointerdown", (e) => {
  state.painting = true;
  snapshotMask();
  state._lastPaint = null;
  canvas.setPointerCapture(e.pointerId);
  paintAt(e);
});
canvas.addEventListener("pointermove", (e) => { if (state.painting) paintAt(e); });
canvas.addEventListener("pointerup", () => { state.painting = false; state._lastPaint = null; });
canvas.addEventListener("pointercancel", () => { state.painting = false; state._lastPaint = null; });

document.addEventListener("keydown", (e) => {
  if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "z" && !$("maskModal").hidden) {
    e.preventDefault();
    undoMask();
  }
  if (e.key === "Escape") {
    closeMenus();
    closeLightbox();
    if (!$("maskModal").hidden) $("maskModal").hidden = true;
  }
});

$("lbClose").addEventListener("click", closeLightbox);
$("lightbox").addEventListener("click", (e) => { if (e.target.id === "lightbox") closeLightbox(); });
$("lbDownload").addEventListener("click", () => {
  if (!state.lightbox) return;
  downloadImage(state.lightbox.src, state.lightbox.imageId || "image.png");
});
$("lbMask").addEventListener("click", () => {
  if (!state.lightbox) return;
  const info = state.lightbox;
  closeLightbox();
  openMaskEditor(info);
});
$("lbRef").addEventListener("click", () => {
  if (!state.lightbox || !state.lightbox.imageId) return;
  addReference(state.lightbox.imageId);
  closeLightbox();
});

$("renameBtn").addEventListener("click", async () => {
  if (!state.currentId) return;
  await renameConversation({ id: state.currentId, title: state.current.title });
});

document.addEventListener("click", () => closeMenus());
$("ratioPop").addEventListener("click", (e) => e.stopPropagation());
$("itemMenu").addEventListener("click", (e) => e.stopPropagation());

// Drag & drop / paste
document.addEventListener("dragover", (e) => { e.preventDefault(); });
document.addEventListener("drop", async (e) => {
  e.preventDefault();
  if (e.dataTransfer && e.dataTransfer.files) await addImageFiles(e.dataTransfer.files);
});
document.addEventListener("paste", async (e) => {
  const items = e.clipboardData && e.clipboardData.files;
  if (items && items.length) await addImageFiles(items);
});

setInterval(updatePendingTimers, 1000);

boot().catch((e) => {
  showError(e.message || String(e));
  $("connStatus").textContent = "连接失败";
  $("connStatus").className = "status warn";
});
