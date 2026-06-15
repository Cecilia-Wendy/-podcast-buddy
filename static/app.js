window.onerror = function(msg, src, line) {
  document.body.insertAdjacentHTML('afterbegin',
    '<div style="position:fixed;top:0;left:0;right:0;background:#dc2626;color:#fff;padding:10px;z-index:9999;font-size:13px;">' +
    'JS错误第' + line + '行: ' + msg + '</div>');
};

var sessionId = null;
var currentMode = "";
var currentFmt = "normal";
var isRecording = false;
var recognition = null;
var selectedResults = new Set();
var injectedContextList = [];

function $(s) { return document.querySelector(s); }

var MODE_HINTS = {
  explain: "💡 解释模式：AI 先解释术语和背景，再结合原文说清楚",
  probe:   "🔍 追问模式：AI 深入展开，并在末尾提出下一个值得探讨的问题",
  debate:  "⚔️ 辩论模式：AI 强制站反对立场，挑战你的观点"
};

function show(el) { if (el) el.classList.remove("hidden"); }
function hide(el) { if (el) el.classList.add("hidden"); }

function apiCall(url, body) {
  return fetch(url, {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify(body)
  }).then(function(r) {
    return r.json().then(function(d) {
      if (!r.ok) throw new Error(d.error || "请求失败");
      return d;
    });
  });
}

function md(text) {
  // 1. escape HTML
  var t = text
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;");

  // 2. headings (before inline formatting)
  t = t.replace(/^### (.+)$/gm, "\x00h3\x01$1\x02");
  t = t.replace(/^## (.+)$/gm,  "\x00h2\x01$1\x02");
  t = t.replace(/^# (.+)$/gm,   "\x00h1\x01$1\x02");

  // 3. blockquote
  t = t.replace(/^&gt; (.+)$/gm, "\x00bq\x01$1\x02");

  // 4. horizontal rule
  t = t.replace(/^-{3,}$/gm, "\x00hr\x02");

  // 5. inline formatting
  t = t.replace(/\*\*\*(.+?)\*\*\*/g, "<strong><em>$1</em></strong>");
  t = t.replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>");
  t = t.replace(/\*(.+?)\*/g, "<em>$1</em>");
  t = t.replace(/`([^`]+)`/g, "<code>$1</code>");

  // 6. process line by line: lists
  var lines = t.split("\n");
  var out = [], inUl = false, inOl = false;
  lines.forEach(function(line) {
    var ul = line.match(/^[-*] (.+)/);
    var ol = line.match(/^\d+\. (.+)/);
    if (ul) {
      if (inOl) { out.push("</ol>"); inOl = false; }
      if (!inUl) { out.push("<ul>"); inUl = true; }
      out.push("<li>" + ul[1] + "</li>");
    } else if (ol) {
      if (inUl) { out.push("</ul>"); inUl = false; }
      if (!inOl) { out.push("<ol>"); inOl = true; }
      out.push("<li>" + ol[1] + "</li>");
    } else {
      if (inUl) { out.push("</ul>"); inUl = false; }
      if (inOl) { out.push("</ol>"); inOl = false; }
      out.push(line);
    }
  });
  if (inUl) out.push("</ul>");
  if (inOl) out.push("</ol>");
  t = out.join("\n");

  // 7. replace placeholder tokens with real HTML
  t = t.replace(/\x00h1\x01(.+?)\x02/g, "<h1>$1</h1>");
  t = t.replace(/\x00h2\x01(.+?)\x02/g, "<h2>$1</h2>");
  t = t.replace(/\x00h3\x01(.+?)\x02/g, "<h3>$1</h3>");
  t = t.replace(/\x00bq\x01(.+?)\x02/g, "<blockquote>$1</blockquote>");
  t = t.replace(/\x00hr\x02/g, "<hr>");

  // 8. paragraphs (wrap non-block content)
  var parts = t.split(/\n{2,}/);
  t = parts.map(function(p) {
    p = p.trim();
    if (!p) return "";
    // don't wrap block-level elements
    if (/^<(h[1-3]|ul|ol|blockquote|hr|pre|div)/.test(p)) return p;
    return "<p>" + p.replace(/\n/g, "<br>") + "</p>";
  }).join("\n");

  // 9. clean up empty paragraphs
  t = t.replace(/<p>\s*<\/p>/g, "");
  return t;
}

function addMsg(role, text, origText) {
  var div = document.createElement("div");
  div.className = "msg msg-" + role;
  if (role === "ai") {
    div.innerHTML = "<p>" + md(text) + "</p>";
  } else if (role === "user") {
    div.dataset.orig = origText || text;
    var span = document.createElement("span");
    span.className = "msg-text";
    span.textContent = text;
    div.appendChild(span);
    var rwBtn = document.createElement("button");
    rwBtn.className = "msg-rewrite-btn";
    rwBtn.title = "撤回并重新编辑";
    rwBtn.textContent = "✏️ 改写";
    rwBtn.addEventListener("click", function(e) {
      e.stopPropagation();
      rewriteFrom(div);
    });
    div.appendChild(rwBtn);
  } else {
    div.textContent = text;
  }
  var c = $("#chat-messages");
  c.appendChild(div);
  c.scrollTop = c.scrollHeight;
  if (role === "ai") showQuickReplies(text);
  return div;
}

// 从某条用户消息开始"改写"：把原文填回输入框，撤销该轮及之后所有轮次
function rewriteFrom(msgDiv) {
  var origText = (msgDiv.dataset.orig || "").replace(/\n\[.+?\]$/, "").trim();
  var c = $("#chat-messages");
  var allMsgs = Array.from(c.children);
  var idx = allMsgs.indexOf(msgDiv);
  // 数从此开始要移除的用户消息轮数
  var pairsToUndo = allMsgs.slice(idx).filter(function(m) {
    return m.classList.contains("msg-user");
  }).length;
  // 移除 idx 之后的所有消息
  allMsgs.slice(idx).forEach(function(m) { m.remove(); });
  hide($("#quick-replies"));
  $("#chat-input").value = origText;
  $("#chat-input").focus();
  // 逐轮撤回
  function undoOne(n) {
    if (n <= 0 || !sessionId) return;
    apiCall("/api/undo", {session_id: sessionId, mode: "full"})
      .then(function() { undoOne(n - 1); }).catch(function() {});
  }
  undoOne(pairsToUndo);
  var remaining = c.querySelectorAll(".msg-user");
  $("#undo-btn").disabled = remaining.length === 0;
}

// ── Mobile tabs ──────────────────────────────────────────
document.querySelectorAll(".mtab").forEach(function(btn) {
  btn.addEventListener("click", function() {
    var p = btn.dataset.p;
    document.querySelectorAll(".mtab").forEach(function(b) { b.classList.remove("active"); });
    btn.classList.add("active");
    ["left","mid","right"].forEach(function(id) {
      var el = document.getElementById("panel-" + id);
      if (id === p) el.classList.add("m-show");
      else el.classList.remove("m-show");
    });
  });
});

// ── Left tabs ────────────────────────────────────────────
document.querySelectorAll(".ltab").forEach(function(btn) {
  btn.addEventListener("click", function() {
    var tab = btn.dataset.ltab;
    document.querySelectorAll(".ltab").forEach(function(b) { b.classList.remove("active"); });
    btn.classList.add("active");
    $("#ltab-content").classList.toggle("hidden", tab !== "content");
    $("#ltab-extend").classList.toggle("hidden", tab !== "extend");
    $("#ltab-injected").classList.toggle("hidden", tab !== "injected");
  });
});

// ── URL 导入 ──────────────────────────────────────────────
$("#url-import-btn").addEventListener("click", function() {
  var url = $("#url-input").value.trim();
  if (!url) { alert("请输入播客链接"); return; }
  if (!/^https?:\/\//.test(url)) url = "https://" + url;
  var btn = $("#url-import-btn");
  btn.disabled = true; btn.textContent = "抓取中...";
  $("#url-status").textContent = "正在抓取页面内容...";
  apiCall("/api/fetch-url", {url: url}).then(function(d) {
    $("#transcript").value = d.transcript;
    $("#url-status").textContent = "✅ 已提取 " + d.char_count + " 字：" + (d.title || url);
    // 自动切换到文字稿 tab
    document.querySelector('[data-input="text"]').click();
  }).catch(function(e) {
    $("#url-status").textContent = "❌ " + e.message;
  }).finally(function() {
    btn.disabled = false; btn.textContent = "导入";
  });
});

// ── 完整转写（yt-dlp + Whisper）────────────────────────────
var _transcribeEvt = null;

$("#url-transcribe-btn").addEventListener("click", function() {
  var url = $("#url-input").value.trim();
  if (!url) { alert("请输入播客链接"); return; }
  if (!/^https?:\/\//.test(url)) url = "https://" + url;

  var btn = $("#url-transcribe-btn");
  var importBtn = $("#url-import-btn");
  btn.disabled = true; importBtn.disabled = true;
  btn.textContent = "转写中...";
  show($("#transcribe-progress"));
  $("#transcribe-bar").style.width = "5%";
  $("#transcribe-msg").textContent = "正在启动...";
  $("#url-status").textContent = "";

  // 关闭旧连接
  if (_transcribeEvt) { _transcribeEvt.close(); _transcribeEvt = null; }

  apiCall("/api/transcribe", {url: url}).then(function(d) {
    var taskId = d.task_id;
    var barWidth = 10;
    _transcribeEvt = new EventSource("/api/transcribe/status/" + taskId);

    _transcribeEvt.onmessage = function(e) {
      var task = JSON.parse(e.data);
      $("#transcribe-msg").textContent = task.progress || "";

      if (task.status === "transcribing") {
        barWidth = Math.min(barWidth + 2, 90);
        $("#transcribe-bar").style.width = barWidth + "%";
      }

      if (task.status === "done") {
        _transcribeEvt.close();
        $("#transcribe-bar").style.width = "100%";
        $("#transcribe-msg").textContent = "✅ 转写完成：" + (task.title || "");
        $("#transcript").value = task.transcript || "";
        document.querySelector('[data-input="text"]').click();
        btn.disabled = false; importBtn.disabled = false;
        btn.textContent = "🎙️ 完整转写";
        hide($("#transcribe-progress"));
        $("#url-status").textContent = "✅ 已转写：" + (task.title || url);
      }

      if (task.status === "error") {
        _transcribeEvt.close();
        hide($("#transcribe-progress"));
        $("#url-status").textContent = "❌ 转写失败：" + (task.error || "未知错误");
        btn.disabled = false; importBtn.disabled = false;
        btn.textContent = "🎙️ 完整转写";
      }
    };

    _transcribeEvt.onerror = function() {
      _transcribeEvt.close();
      hide($("#transcribe-progress"));
      $("#url-status").textContent = "❌ 连接中断，请重试";
      btn.disabled = false; importBtn.disabled = false;
      btn.textContent = "🎙️ 完整转写";
    };

  }).catch(function(e) {
    hide($("#transcribe-progress"));
    $("#url-status").textContent = "❌ " + e.message;
    btn.disabled = false; importBtn.disabled = false;
    btn.textContent = "🎙️ 完整转写";
  });
});

// ── 输入方式切换 (URL / 文字稿) ───────────────────────────
document.querySelectorAll("[data-input]").forEach(function(btn) {
  btn.addEventListener("click", function() {
    document.querySelectorAll("[data-input]").forEach(function(b) { b.classList.remove("active"); });
    btn.classList.add("active");
    var mode = btn.dataset.input;
    $("#url-panel").classList.toggle("hidden", mode !== "url");
    $("#text-panel").classList.toggle("hidden", mode !== "text");
  });
});

// ── Load file ─────────────────────────────────────────────
$("#load-file-btn").addEventListener("click", function() {
  var path = $("#filepath").value.trim();
  if (!path) { alert("请输入文件路径"); return; }
  var btn = $("#load-file-btn");
  btn.disabled = true; btn.textContent = "加载中...";
  apiCall("/api/load-file", {filepath: path}).then(function(d) {
    $("#transcript").value = d.transcript;
  }).catch(function(e) { alert(e.message); }).finally(function() {
    btn.disabled = false; btn.textContent = "加载文件";
  });
});

// ── Analyze ───────────────────────────────────────────────
$("#analyze-btn").addEventListener("click", function() {
  var tr = $("#transcript").value.trim();
  if (!tr) { alert("请先粘贴播客文字稿，或通过链接导入"); return; }
  var btn = $("#analyze-btn");
  btn.disabled = true; btn.textContent = "分析中...";
  show($("#analyze-spinner"));
  apiCall("/api/analyze", {transcript: tr}).then(function(d) {
    sessionId = d.session_id;
    var tr = $("#transcript").value.trim();
    injectedContextList = [{
      title: "播客文字稿（" + tr.length + " 字）",
      url: "",
      snippet: tr.slice(0, 120),
      injected_at: new Date().toLocaleTimeString("zh-CN", {hour:"2-digit", minute:"2-digit"}),
      type: "transcript",
    }];
    var box = $("#preprocess-result");
    box.className = "preprocess-md";
    box.innerHTML = "<p>" + md(d.preprocess_result) + "</p>";
    hide($("#input-section")); show($("#chat-section"));
    $("#chat-messages").innerHTML = "";
    addMsg("system", "分析完成！可以开始讨论，或点左边「网页搜索」查找相关背景。");
    $("#reflection-btn").disabled = false;
    $("#save-btn").disabled = false;
    $("#header-status").textContent = "讨论中";
    renderInjectedList();
    extractKeywords();
    if (window.innerWidth <= 900) { document.querySelector('[data-p="mid"]').click(); }
  }).catch(function(e) {
    alert("分析失败：" + e.message);
    btn.disabled = false; btn.textContent = "🔍 开始分析";
    hide($("#analyze-spinner"));
  });
});

// ── Extract keywords + suggested topics ───────────────────
function extractKeywords() {
  if (!sessionId) return;
  apiCall("/api/extract-keywords", {session_id: sessionId}).then(function(d) {
    // 关键词 chips
    if (d.keywords && d.keywords.length) {
      var chips = $("#kw-chips");
      chips.innerHTML = "";
      d.keywords.forEach(function(kw) {
        var c = document.createElement("div");
        c.className = "kw-chip";
        c.textContent = kw;
        c.onclick = function() {
          $("#search-input").value = kw;
          document.querySelector('[data-ltab="extend"]').click();
          doSearch();
        };
        chips.appendChild(c);
      });
      $("#kw-section").style.display = "block";
    }
    // 推荐搜索话题
    if (d.suggestions && d.suggestions.length) {
      var sugg = $("#suggested-searches");
      if (!sugg) return;
      sugg.innerHTML = '<div style="font-size:.7rem;color:#9ca3af;margin-bottom:5px;font-weight:600;">💡 推荐深入探索</div>';
      d.suggestions.forEach(function(topic) {
        var btn = document.createElement("button");
        btn.className = "kw-chip";
        btn.style.cssText = "width:100%;text-align:left;white-space:normal;height:auto;padding:5px 8px;margin-bottom:4px;background:#f9fafb;border:1px solid #e5e7eb;";
        btn.textContent = "🔍 " + topic;
        btn.onclick = function() {
          $("#search-input").value = topic;
          doSearch();
        };
        sugg.appendChild(btn);
      });
      sugg.style.display = "block";
    }
  }).catch(function() {});
}

// ── New discussion ────────────────────────────────────────
function newDiscussion() {
  if (sessionId) {
    // 静默自动保存当前对话
    apiCall("/api/conversations/save", {session_id: sessionId}).catch(function(){});
  }
  sessionId = null;
  injectedContextList = [];
  $("#chat-messages").innerHTML = "";
  $("#transcript").value = "";
  hide($("#chat-section")); show($("#input-section"));
  $("#preprocess-result").innerHTML = "";
  $("#reflection-content").innerHTML = ""; hide($("#reflection-content"));
  show($("#refl-empty"));
  $("#header-status").textContent = "新建";
  var kw = $("#kw-section"); if (kw) kw.style.display = "none";
  var sg = $("#suggested-searches"); if (sg) sg.style.display = "none";
  $("#search-results").innerHTML = "";
  renderInjectedList();
}

// ── Search ────────────────────────────────────────────────
$("#search-btn").addEventListener("click", doSearch);
$("#search-input").addEventListener("keydown", function(e) { if (e.key === "Enter") doSearch(); });

function doSearch() {
  var q = $("#search-input").value.trim();
  if (!q) { alert("请输入搜索词"); return; }
  var btn = $("#search-btn");
  btn.disabled = true; btn.textContent = "AI 理解中...";
  $("#search-results").innerHTML = '<div style="color:#9ca3af;font-size:.78rem;padding:8px;">🤖 AI 正在理解意图并生成搜索词...</div>';
  apiCall("/api/search", {query: q, session_id: sessionId || ""}).then(function(d) {
    renderSearchResults(d.results, q, d.ai_queries);
  }).catch(function(e) {
    $("#search-results").innerHTML = '<div style="color:#dc2626;font-size:.8rem;padding:8px;">' + e.message + '</div>';
  }).finally(function() {
    btn.disabled = false; btn.textContent = "搜索";
  });
}

function renderSearchResults(results, query, aiQueries) {
  var container = $("#search-results");
  if (!results || !results.length) {
    container.innerHTML = '<div style="color:#9ca3af;font-size:.8rem;padding:8px;">未找到结果</div>';
    return;
  }
  // 显示 AI 生成的搜索词
  var aiHtml = "";
  if (aiQueries && aiQueries.length) {
    aiHtml = '<div style="font-size:.68rem;color:#6b7280;margin-bottom:8px;padding:6px 8px;background:#f3f4f6;border-radius:6px;">' +
      '🤖 AI 搜索词：' + aiQueries.map(function(q) {
        return '<span style="display:inline-block;background:#e0e7ff;color:#4338ca;border-radius:3px;padding:1px 5px;margin:1px;">' + q + '</span>';
      }).join(' ') + '</div>';
  }
  container.innerHTML = aiHtml + '<div style="font-size:.72rem;color:#9ca3af;margin-bottom:6px;">勾选结果后注入对话</div>';
  container.dataset.results = JSON.stringify(results);
  selectedResults.clear();
  var injectedUrls = getInjectedUrls();
  results.forEach(function(r, i) {
    var hostname = "";
    try { hostname = new URL(r.url).hostname; } catch(e) { hostname = r.url; }
    var alreadyIn = injectedUrls.has(r.url);
    var card = document.createElement("div");
    card.className = "search-result" + (alreadyIn ? " sr-injected" : "");
    card.style.opacity = alreadyIn ? "0.5" : "1";
    card.innerHTML =
      '<div class="sr-header" onclick="' + (alreadyIn ? "" : "toggleResult(" + i + ")") + '">' +
        '<div class="sr-check" id="chk-' + i + '">' + (alreadyIn ? "✓" : "") + '</div>' +
        '<div class="sr-title">' + (r.title || "") + (alreadyIn ? ' <span style="font-size:.65rem;color:#059669;margin-left:4px;">已注入</span>' : "") + '</div>' +
      '</div>' +
      '<div class="sr-snippet">' + (r.snippet || "").slice(0,120) + '…</div>' +
      '<a class="sr-url" href="' + r.url + '" target="_blank">🔗 ' + hostname + '</a>';
    container.appendChild(card);
  });
  updateInjectBtn();
}

function toggleResult(idx) {
  var chk = document.getElementById("chk-" + idx);
  if (selectedResults.has(idx)) {
    selectedResults.delete(idx);
    chk.classList.remove("checked"); chk.textContent = "";
  } else {
    selectedResults.add(idx);
    chk.classList.add("checked"); chk.textContent = "✓";
  }
  updateInjectBtn();
}

function updateInjectBtn() {
  var btn = $("#batch-inject-btn");
  var n = selectedResults.size;
  btn.textContent = n > 0 ? ("注入选中 " + n + " 条 →") : "勾选条目后注入";
  btn.disabled = n === 0;
}

var injectBtn = $("#batch-inject-btn");
if (injectBtn) {
  injectBtn.addEventListener("click", function() {
    if (!sessionId) { alert("请先分析播客"); return; }
    if (selectedResults.size === 0) { alert("请先勾选要注入的条目"); return; }
    var allResults = JSON.parse($("#search-results").dataset.results || "[]");
    var items = Array.from(selectedResults).map(function(i) { return allResults[i]; }).filter(Boolean);

    injectBtn.disabled = true; injectBtn.textContent = "注入中...";
    apiCall("/api/inject-context", {session_id: sessionId, items: items}).then(function(d) {
      // 更新本地上下文列表
      items.forEach(function(item) {
        injectedContextList.push({
          title: item.title || "",
          url: item.url || "",
          snippet: (item.snippet || "").slice(0,80),
          injected_at: new Date().toLocaleTimeString("zh-CN", {hour:"2-digit", minute:"2-digit"})
        });
      });

      // 从搜索列表移除已注入条目
      var allCards = Array.from($("#search-results").querySelectorAll(".search-result"));
      selectedResults.forEach(function(i) {
        if (allCards[i]) allCards[i].remove();
      });

      showInjectToast(d.injected || items.length);
      renderInjectedList();

      injectBtn.textContent = "✅ 已注入 " + d.total_context + " 条";
      selectedResults.clear();

      // 切换到对话
      if (window.innerWidth <= 900) { document.querySelector('[data-p="mid"]').click(); }

      setTimeout(function() { updateInjectBtn(); injectBtn.disabled = false; }, 2000);
    }).catch(function(e) {
      alert(e.message);
      injectBtn.disabled = false; updateInjectBtn();
    });
  });
}

// ── 注入动效 toast ────────────────────────────────────────
function showInjectToast(count) {
  var toast = document.createElement("div");
  toast.style.cssText = "position:fixed;bottom:80px;left:50%;transform:translateX(-50%) translateY(20px);" +
    "background:#059669;color:#fff;padding:10px 20px;border-radius:20px;font-size:.85rem;" +
    "z-index:9999;opacity:0;transition:all .3s;white-space:nowrap;box-shadow:0 4px 12px rgba(0,0,0,.2);";
  toast.textContent = "✅ 已注入 " + count + " 条资料到对话上下文";
  document.body.appendChild(toast);
  requestAnimationFrame(function() {
    toast.style.opacity = "1";
    toast.style.transform = "translateX(-50%) translateY(0)";
  });
  setTimeout(function() {
    toast.style.opacity = "0";
    toast.style.transform = "translateX(-50%) translateY(-10px)";
    setTimeout(function() { toast.remove(); }, 400);
  }, 2500);
}

// ── 已注入上下文面板 ──────────────────────────────────────
function getInjectedUrls() {
  return new Set(injectedContextList.map(function(i) { return i.url; }).filter(Boolean));
}

function renderInjectedList() {
  var container = $("#injected-list");
  if (!container) return;

  var badge = $("#injected-badge");
  if (badge) badge.textContent = injectedContextList.length > 0 ? " (" + injectedContextList.length + ")" : "";

  if (!injectedContextList.length) {
    container.innerHTML = '<div style="color:#9ca3af;font-size:.8rem;padding:16px;text-align:center;">还没有注入任何资料<br><small>在「网页搜索」中勾选条目后注入</small></div>';
    return;
  }
  container.innerHTML = "";
  injectedContextList.forEach(function(item, i) {
    var isTranscript = item.type === "transcript";
    var card = document.createElement("div");
    card.style.cssText = "border:1px solid " + (isTranscript ? "#c7d2fe" : "#e5e7eb") + ";border-radius:8px;padding:8px 10px;margin-bottom:6px;font-size:.78rem;background:" + (isTranscript ? "#eef2ff" : "#fff") + ";position:relative;";

    var typeTag = isTranscript
      ? '<span style="font-size:.65rem;background:#5046e5;color:#fff;padding:1px 5px;border-radius:3px;margin-right:5px;">📻 文字稿</span>'
      : '<span style="font-size:.65rem;background:#d1fae5;color:#065f46;padding:1px 5px;border-radius:3px;margin-right:5px;">🌐 网页</span>';

    var removeBtn = isTranscript ? "" :
      '<button onclick="removeContext(' + i + ')" title="移除" style="position:absolute;top:6px;right:6px;background:none;border:none;cursor:pointer;color:#9ca3af;font-size:.75rem;padding:2px 4px;" onmouseover="this.style.color=\'#dc2626\'" onmouseout="this.style.color=\'#9ca3af\'">✕</button>';

    var urlPart = item.url
      ? '<a href="' + item.url + '" target="_blank" style="color:#5046e5;font-size:.7rem;text-decoration:none;">🔗 ' + (function(u){ try{ return new URL(u).hostname; }catch(e){ return u; } })(item.url) + '</a>'
      : '<span style="color:#9ca3af;font-size:.7rem;">本地文字稿</span>';

    card.innerHTML =
      removeBtn +
      '<div style="font-weight:600;color:#111827;margin-bottom:3px;line-height:1.4;padding-right:20px;">' + typeTag + (item.title || "未知标题") + '</div>' +
      '<div style="color:#6b7280;line-height:1.4;margin-bottom:4px;">' + (item.snippet || "").slice(0,80) + '…</div>' +
      '<div style="display:flex;justify-content:space-between;align-items:center;">' +
        urlPart +
        '<span style="color:#9ca3af;font-size:.7rem;">' + (item.injected_at || "") + '</span>' +
      '</div>';
    container.appendChild(card);
  });
}

function removeContext(index) {
  if (!sessionId) return;
  apiCall("/api/remove-context", {session_id: sessionId, index: index}).then(function() {
    injectedContextList.splice(index, 1);
    renderInjectedList();
  }).catch(function(e) { alert(e.message); });
}

// ── Modes ─────────────────────────────────────────────────
document.querySelectorAll(".mode-btn").forEach(function(btn) {
  btn.addEventListener("click", function() {
    var m = btn.dataset.mode;
    if (currentMode === m) {
      currentMode = "";
      document.querySelectorAll(".mode-btn").forEach(function(b) { b.classList.remove("active"); });
      $("#mode-hint").textContent = "选择模式，或直接发送普通消息";
    } else {
      currentMode = m;
      document.querySelectorAll(".mode-btn").forEach(function(b) { b.classList.remove("active"); });
      btn.classList.add("active");
      $("#mode-hint").textContent = MODE_HINTS[m] || "";
    }
  });
});

// ── Voice input ───────────────────────────────────────────
var SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
if (SpeechRec) {
  recognition = new SpeechRec();
  recognition.lang = "zh-CN";
  recognition.continuous = false;
  recognition.interimResults = true;
  recognition.onresult = function(e) {
    $("#chat-input").value = Array.from(e.results).map(function(r) { return r[0].transcript; }).join("");
  };
  recognition.onend = function() { isRecording = false; $("#mic-btn").classList.remove("recording"); $("#mic-btn").textContent = "🎤"; };
  recognition.onerror = function() { isRecording = false; $("#mic-btn").classList.remove("recording"); $("#mic-btn").textContent = "🎤"; };
  $("#mic-btn").addEventListener("click", function() {
    if (isRecording) { recognition.stop(); }
    else { isRecording = true; $("#mic-btn").classList.add("recording"); $("#mic-btn").textContent = "⏹"; recognition.start(); }
  });
} else {
  $("#mic-btn").disabled = true; $("#mic-btn").title = "请用 Chrome";
}

// ── Quick replies ─────────────────────────────────────────
function showQuickReplies(text) {
  var qr = $("#quick-replies");
  qr.innerHTML = "";
  var chips = [];
  if (/你觉得|你认为|你怎么看|你有没有/.test(text)) {
    chips.push({l:"✅ 我同意", t:"我同意这个判断，因为"});
    chips.push({l:"❌ 不同意", t:"我有不同看法，我觉得"});
    chips.push({l:"🤔 说不准", t:"这个我不太确定，"});
  }
  chips.push({l:"⚡ 反驳", t:"我来挑战这个观点："});
  chips.push({l:"📖 举例", t:"能举个具体例子吗？"});
  chips.slice(0,4).forEach(function(c) {
    var btn = document.createElement("button");
    btn.className = "qr-chip";
    btn.textContent = c.l;
    btn.onclick = function() { $("#chat-input").value = c.t; $("#chat-input").focus(); hide(qr); };
    qr.appendChild(btn);
  });
  show(qr);
}

// ── Chat (streaming) ──────────────────────────────────────
var currentAbortCtrl = null;

function sendMessage() {
  var input = $("#chat-input");
  var msg = input.value.trim();
  if (!msg || !sessionId) return;
  input.value = "";
  hide($("#quick-replies"));

  var sendBtn = $("#send-btn");
  var modeLabels = {explain:"解释", probe:"追问", debate:"辩论"};
  var ml = currentMode ? " [" + (modeLabels[currentMode] || "") + "]" : "";
  addMsg("user", msg + (ml ? "\n" + ml : ""), msg);

  // 创建 AI 消息气泡（立即占位）
  var aiDiv = document.createElement("div");
  aiDiv.className = "msg msg-ai";
  aiDiv.innerHTML = '<span class="typing-dot">●</span><span class="typing-dot">●</span><span class="typing-dot">●</span>';
  $("#chat-messages").appendChild(aiDiv);
  $("#chat-messages").scrollTop = $("#chat-messages").scrollHeight;

  // 切换按钮为停止
  sendBtn.textContent = "⏹ 停止";
  sendBtn.onclick = stopGeneration;

  currentAbortCtrl = new AbortController();
  var rawText = "";

  fetch("/api/chat", {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify({session_id: sessionId, message: msg, mode: currentMode}),
    signal: currentAbortCtrl.signal,
  }).then(function(r) {
    var reader = r.body.getReader();
    var decoder = new TextDecoder();
    var buf = "";
    function pump() {
      return reader.read().then(function(ref) {
        if (ref.done) return;
        buf += decoder.decode(ref.value, {stream: true});
        var lines = buf.split("\n");
        buf = lines.pop();
        lines.forEach(function(line) {
          if (!line.startsWith("data: ")) return;
          try {
            var d = JSON.parse(line.slice(6));
            if (d.c) {
              rawText += d.c;
              aiDiv.innerHTML = "<p>" + md(rawText) + "</p>";
              $("#chat-messages").scrollTop = $("#chat-messages").scrollHeight;
            }
            if (d.done || d.error) {
              if (d.error) aiDiv.innerHTML = '<span style="color:#dc2626;">错误: ' + d.error + '</span>';
              finishGeneration();
            }
          } catch(e) {}
        });
        return pump();
      });
    }
    return pump();
  }).catch(function(e) {
    if (e.name !== "AbortError") {
      aiDiv.innerHTML = '<span style="color:#dc2626;">连接失败: ' + e.message + '</span>';
    }
    finishGeneration();
  });
}

function stopGeneration() {
  if (currentAbortCtrl) { currentAbortCtrl.abort(); currentAbortCtrl = null; }
  finishGeneration();
}

function finishGeneration() {
  currentAbortCtrl = null;
  var sendBtn = $("#send-btn");
  sendBtn.textContent = "发送";
  sendBtn.onclick = sendMessage;
  hide($("#chat-spinner"));
  $("#undo-btn").disabled = false;
  var aiDivs = $("#chat-messages").querySelectorAll(".msg-ai");
  if (aiDivs.length) showQuickReplies(aiDivs[aiDivs.length-1].textContent);
  $("#chat-input").focus();
  // 自动静默保存
  if (sessionId) {
    apiCall("/api/conversations/save", {session_id: sessionId}).then(function(d) {
      $("#save-btn").textContent = "✅ " + (d.title || "已保存");
      setTimeout(function() { $("#save-btn").textContent = "💾 保存"; }, 2000);
    }).catch(function(){});
  }
}

$("#send-btn").addEventListener("click", sendMessage);
$("#chat-input").addEventListener("keydown", function(e) { if (e.key === "Enter" && !e.shiftKey) sendMessage(); });

// ── Undo ──────────────────────────────────────────────────
// 直接撤回最后一整轮（用户提问 + AI 回答）
$("#undo-btn").addEventListener("click", function() {
  if (!sessionId) return;
  var c = $("#chat-messages");
  var userMsgs = Array.from(c.querySelectorAll(".msg-user"));
  var aiMsgs   = Array.from(c.querySelectorAll(".msg-ai"));
  if (aiMsgs.length > 0) aiMsgs[aiMsgs.length - 1].remove();
  if (userMsgs.length > 0) userMsgs[userMsgs.length - 1].remove();
  hide($("#quick-replies"));
  apiCall("/api/undo", {session_id: sessionId, mode: "full"}).catch(function(e) {
    addMsg("system", "撤回失败: " + e.message);
  });
  var remaining = c.querySelectorAll(".msg-user");
  $("#undo-btn").disabled = remaining.length === 0;
});

// ── Format ────────────────────────────────────────────────
document.querySelectorAll(".fmt-btn").forEach(function(btn) {
  btn.addEventListener("click", function() {
    currentFmt = btn.dataset.fmt;
    document.querySelectorAll(".fmt-btn").forEach(function(b) { b.classList.remove("active"); });
    btn.classList.add("active");
  });
});

// ── Reflection ────────────────────────────────────────────
var FMT_LABELS = {
  "handwritten": "🗺️ 思维导图",
  "magazine":    "📰 电子杂志",
  "normal":      "📝 普通版",
  "diagram":     "🧠 逻辑图",
  "notes":       "✏️ 速记"
};

var currentReflId = null;  // 本次生成的 refl_id

$("#reflection-btn").addEventListener("click", function() {
  if (!sessionId) return;
  var btn = $("#reflection-btn");
  btn.disabled = true; btn.textContent = "生成中...";
  apiCall("/api/reflection", {session_id: sessionId, format: currentFmt}).then(function(d) {
    currentReflId = d.refl_id || null;
    hide($("#refl-empty"));
    var content = $("#reflection-content");

    // 顶部操作栏
    var barHtml = '<div class="refl-action-bar">';
    if (currentReflId) {
      barHtml += '<button class="btn refl-preview-btn" onclick="previewReflection(\'' + currentReflId + '\')">👁 在线预览</button>';
      barHtml += '<button class="btn refl-dl-btn" onclick="downloadReflection(\'' + currentReflId + '\')">⬇ 下载</button>';
    }
    barHtml += '</div>';

    if (currentFmt === "handwritten") {
      content.innerHTML = barHtml + '<div class="refl-hint">🗺️ 思维导图已生成，点击「在线预览」查看</div><pre class="refl-pre">' + d.reflection.replace(/</g,'&lt;').replace(/>/g,'&gt;') + '</pre>';
    } else {
      content.innerHTML = barHtml + '<div class="refl-body">' + md(d.reflection) + '</div>';
    }
    show(content);

    // 更新听后感列表
    if (d.reflections) renderReflectionList(d.reflections);

    if (window.innerWidth <= 900) { document.querySelector('[data-p="right"]').click(); }
  }).catch(function(e) {
    alert("生成失败：" + e.message);
  }).finally(function() {
    btn.disabled = false; btn.textContent = "✍️ 生成听后感";
  });
});

function previewReflection(replId) {
  var modal = document.getElementById("refl-modal");
  var iframe = document.getElementById("refl-iframe");
  iframe.src = "/reflection/view/" + replId;
  modal.style.display = "flex";
}

function downloadReflection(replId) {
  var id = replId || currentReflId;
  if (!id) return;
  fetch("/api/reflection-download", {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify({refl_id: id}),
  }).then(function(r) { return r.blob(); }).then(function(blob) {
    var url = URL.createObjectURL(blob);
    var a = document.createElement("a");
    a.href = url;
    a.download = "reflection_" + new Date().toISOString().slice(0,10) + ".html";
    a.click();
    URL.revokeObjectURL(url);
  }).catch(function(e) { alert("下载失败: " + e.message); });
}

function renderReflectionList(list) {
  var el = $("#refl-list");
  if (!el || !list || !list.length) return;
  el.innerHTML = "";
  list.forEach(function(r) {
    var item = document.createElement("div");
    item.className = "refl-list-item";
    item.innerHTML = '<span class="refl-list-label">' + (FMT_LABELS[r.format] || r.label || r.format) + '</span>'
      + '<span class="refl-list-time">' + (r.created_at || "") + '</span>'
      + '<div class="refl-list-actions">'
      + '<button onclick="previewReflection(\'' + r.refl_id + '\')">👁 预览</button>'
      + '<button onclick="downloadReflection(\'' + r.refl_id + '\')">⬇</button>'
      + '</div>';
    el.appendChild(item);
  });
  show(el.parentElement);
}

function loadReflectionList() {
  if (!sessionId) return;
  apiCall("/api/reflection/list", {session_id: sessionId}).then(function(d) {
    if (d.reflections && d.reflections.length) renderReflectionList(d.reflections);
  }).catch(function(){});
}

// ── Save conversation ─────────────────────────────────────
function saveConversation() {
  if (!sessionId) return;
  var btn = $("#save-btn");
  btn.disabled = true; btn.textContent = "保存中...";
  apiCall("/api/conversations/save", {session_id: sessionId}).then(function() {
    btn.textContent = "✅ 已保存";
    setTimeout(function() { btn.textContent = "💾 保存"; btn.disabled = false; }, 2000);
  }).catch(function(e) {
    alert("保存失败：" + e.message);
    btn.disabled = false; btn.textContent = "💾 保存";
  });
}

// ── History ───────────────────────────────────────────────
function openHistory() {
  show($("#hist-modal"));
  var body = $("#hist-body");
  body.innerHTML = '<div style="text-align:center;color:#9ca3af;padding:30px;font-size:.85rem;">加载中...</div>';
  fetch("/api/conversations/list").then(function(r) { return r.json(); }).then(function(d) {
    if (!d.conversations || !d.conversations.length) {
      body.innerHTML = '<div style="text-align:center;color:#9ca3af;padding:30px;font-size:.85rem;">还没有保存的对话<br><small>聊完后点「💾 保存」</small></div>';
      return;
    }
    body.innerHTML = "";
    d.conversations.forEach(function(c) {
      var item = document.createElement("div");
      item.className = "hist-item";
      item.style.cssText = "display:flex;align-items:center;gap:8px;";
      var info = document.createElement("div");
      info.style.cssText = "flex:1;cursor:pointer;";
      info.innerHTML =
        '<div class="hist-cat">' + c.category + '</div>' +
        '<div class="hist-info">' +
          '<div class="hist-title">' + c.title + '</div>' +
          '<div class="hist-meta">' + c.created_at + ' · ' + c.message_count + ' 条消息</div>' +
        '</div>';
      info.onclick = function() { loadConversation(c.conv_id, c.title); };
      var delBtn = document.createElement("button");
      delBtn.textContent = "🗑";
      delBtn.title = "删除";
      delBtn.style.cssText = "background:none;border:none;cursor:pointer;font-size:1rem;color:#9ca3af;padding:4px;flex-shrink:0;";
      delBtn.onmouseover = function() { this.style.color = "#dc2626"; };
      delBtn.onmouseout  = function() { this.style.color = "#9ca3af"; };
      delBtn.onclick = function(e) {
        e.stopPropagation();
        if (!confirm("删除「" + c.title + "」？")) return;
        apiCall("/api/conversations/delete", {conv_id: c.conv_id}).then(function() {
          item.remove();
        }).catch(function(err) { alert(err.message); });
      };
      item.appendChild(info);
      item.appendChild(delBtn);
      body.appendChild(item);
    });
  }).catch(function(e) {
    body.innerHTML = '<div style="color:#dc2626;padding:20px;">' + e.message + '</div>';
  });
}

function closeHistory() { hide($("#hist-modal")); }
$("#hist-modal").addEventListener("click", function(e) { if (e.target === $("#hist-modal")) closeHistory(); });

function loadConversation(convId, title) {
  closeHistory();
  apiCall("/api/conversations/load", {conv_id: convId}).then(function(d) {
    sessionId = d.session_id;
    injectedContextList = d.injected_context || [];

    if (d.preprocess_result) {
      var box = $("#preprocess-result");
      box.className = "preprocess-md";
      box.innerHTML = "<p>" + md(d.preprocess_result) + "</p>";
    }
    hide($("#input-section")); show($("#chat-section"));
    var c = $("#chat-messages");
    c.innerHTML = "";
    addMsg("system", "已加载：" + title);
    (d.messages || []).forEach(function(m) {
      if (m.role === "user") addMsg("user", m.content);
      else if (m.role === "assistant") addMsg("ai", m.content);
    });
    renderInjectedList();
    $("#reflection-btn").disabled = false;
    $("#save-btn").disabled = false;
    $("#header-status").textContent = "讨论中";
    $("#undo-btn").disabled = false;
    extractKeywords();  // 加载历史时也生成推荐话题
    loadReflectionList();  // 加载历史听后感列表
  }).catch(function(e) { alert("加载失败：" + e.message); });
}

