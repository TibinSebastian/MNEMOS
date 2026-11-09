// mrChatAGent frontend logic.
//
// State, rendering, and streaming. The frontend sends the full conversation
// history to POST /api/chat on every turn; the backend owns state.
//
// Expected response from the backend (text/event-stream, one JSON per line,
// prefixed with "data: "):
//
//   data: {"type": "content", "delta": "..."}\n\n
//   data: {"type": "sources", "sources": [{"url": "...", "title": "..."}]}\n\n
//   data: {"type": "done"}\n\n
//   data: {"type": "error", "message": "..."}\n\n

(function () {
  "use strict";

  // ----- Config ------------------------------------------------------------

  const API_BASE_URL =
    (window.APP_CONFIG && window.APP_CONFIG.apiBaseUrl) || "";

  // ----- DOM references ----------------------------------------------------

  const messagesEl = document.getElementById("messages");
  const emptyStateEl = document.getElementById("empty-state");
  const messageListEl = document.getElementById("message-list");
  const composerEl = document.getElementById("composer");
  const inputEl = document.getElementById("composer-input");
  const sendBtn = document.getElementById("composer-send");
  const newConversationBtn = document.getElementById("new-conversation");
  const suggestionEls = document.querySelectorAll(".suggestion");

  // ----- State -------------------------------------------------------------

  // Each message: { role: "user" | "assistant", content: string,
  //                 sources?: [{url, title}], pending?: boolean,
  //                 error?: string }
  const state = {
    messages: [],
    inflight: false,
    // Track whether the user has scrolled away from the bottom so we don't
    // yank the viewport while they're reading earlier content.
    stuckToBottom: true,
    // AbortController for the in-flight fetch; null when idle.
    abort: null,
  };

  // ----- Session (persisted across reloads; cleared by the header button) --

  const SESSION_KEY = "mrchatagent:conversation:v1";

  function saveSession() {
    try {
      // Persist only finalized messages; drop pending/error placeholders.
      const clean = state.messages
        .filter((m) => !m.pending && !m.error)
        .map((m) => ({ role: m.role, content: m.content, sources: m.sources }));
      localStorage.setItem(SESSION_KEY, JSON.stringify(clean));
    } catch (e) {}
  }

  function loadSession() {
    try {
      const raw = localStorage.getItem(SESSION_KEY);
      if (!raw) return;
      const parsed = JSON.parse(raw);
      if (Array.isArray(parsed)) {
        state.messages = parsed.filter(
          (m) => m && (m.role === "user" || m.role === "assistant") && typeof m.content === "string"
        );
      }
    } catch (e) {}
  }

  // ----- Helpers -----------------------------------------------------------

  function escapeHtml(text) {
    return String(text)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function formatInlineCode(escapedText) {
    // escapedText is already HTML-escaped; backticks remain.
    return escapedText.replace(/`([^`\n]+)`/g, function (_, code) {
      return '<code class="inline-code" data-copy="' + code + '" title="Click to copy">' + code + "</code>";
    });
  }

  function formatMessageContent(text) {
    var raw = String(text == null ? "" : text);
    var parts = [];
    var fenceRe = /```([^\n`]*)\n([\s\S]*?)```/g;
    var last = 0;
    var match;
    while ((match = fenceRe.exec(raw)) !== null) {
      if (match.index > last) {
        parts.push(formatInlineCode(escapeHtml(raw.slice(last, match.index))));
      }
      var lang = (match[1] || "").trim();
      var code = match[2];
      // Trim a single trailing newline common in fenced blocks.
      if (code.endsWith("\n")) code = code.slice(0, -1);
      var escapedCode = escapeHtml(code);
      var label = lang ? escapeHtml(lang) : "command";
      parts.push(
        '<div class="code-block-wrap">' +
          '<div class="code-block-header"><span>' + label + '</span>' +
          '<button type="button" class="copy-btn" data-copy="' + escapedCode + '">Copy</button></div>' +
          '<pre class="code-block"><code>' + escapedCode + '</code></pre>' +
        '</div>'
      );
      last = fenceRe.lastIndex;
    }
    if (last < raw.length) {
      // Handle an unclosed fence during streaming as plain formatted text.
      parts.push(formatInlineCode(escapeHtml(raw.slice(last))));
    }
    return parts.join("");
  }

  function isNearBottom() {
    const threshold = 40; // px tolerance
    return (
      messagesEl.scrollHeight -
        messagesEl.scrollTop -
        messagesEl.clientHeight <=
      threshold
    );
  }

  function scrollToBottom() {
    if (!state.stuckToBottom) return;
    messagesEl.scrollTop = messagesEl.scrollHeight;
  }

  function updateSendButton() {
    const hasText = inputEl.value.trim().length > 0;
    sendBtn.disabled = state.inflight || !hasText;
  }

  function autoSizeInput() {
    inputEl.style.height = "auto";
    inputEl.style.height = Math.min(inputEl.scrollHeight, 200) + "px";
  }

  // ----- Rendering ---------------------------------------------------------

  function render() {
    if (state.messages.length === 0) {
      emptyStateEl.hidden = false;
      messageListEl.hidden = true;
      messageListEl.innerHTML = "";
      saveSession();
      updateClearButton();
      return;
    }

    emptyStateEl.hidden = true;
    messageListEl.hidden = false;

    const html = state.messages
      .map((m, idx) => renderMessage(m, idx))
      .join("");
    messageListEl.innerHTML = html;
    scrollToBottom();
    saveSession();
    updateClearButton();
  }

  function renderMessage(m, idx) {
    const roleLabel = m.role === "user" ? "You" : "Assistant";
    const roleClass =
      m.role === "user" ? "message--user" : "message--assistant";

    let body;
    if (m.error) {
      body =
        '<div class="message__bubble">' +
        escapeHtml(m.content || "") +
        '</div>' +
        '<div class="message__error">' +
        escapeHtml(m.error) +
        "</div>";
    } else if (m.pending) {
      body =
        '<div class="message__bubble message__bubble--pending">' +
        '<span class="dots" aria-label="Assistant is typing"><span>.</span><span>.</span><span>.</span></span>' +
        "</div>";
    } else {
      body = '<div class="message__bubble">' + formatMessageContent(m.content) + "</div>";

      if (m.sources && m.sources.length > 0) {
        body +=
          '<div class="message__sources">' +
          '<p class="message__sources-title">Sources</p>' +
          '<ul class="message__sources-list">' +
          m.sources
            .map((s) => {
              const title = s.title || s.url;
              return (
                '<li><a href="' +
                escapeHtml(s.url) +
                '" target="_blank" rel="noopener noreferrer">' +
                escapeHtml(title) +
                "</a></li>"
              );
            })
            .join("") +
          "</ul>" +
          "</div>";
      }
    }

    return (
      '<div class="message ' +
      roleClass +
      '" data-index="' +
      idx +
      '">' +
      '<div class="message__role">' +
      roleLabel +
      "</div>" +
      body +
      "</div>"
    );
  }

  // Update only the last assistant message in place. Used during streaming to
  // avoid rebuilding the whole list on every token.
  function updateLastMessage() {
    if (state.messages.length === 0) return;
    const last = state.messages[state.messages.length - 1];
    if (last.role !== "assistant") return;

    const lastEl = messageListEl.querySelector(
      '.message[data-index="' + (state.messages.length - 1) + '"]'
    );
    if (!lastEl) {
      render();
      return;
    }

    lastEl.outerHTML = renderMessage(last, state.messages.length - 1);
    scrollToBottom();
    saveSession();
  }

  // ----- Sending messages --------------------------------------------------

  async function sendMessage(text) {
    if (state.inflight) return;

    const trimmed = text.trim();
    if (!trimmed) return;

    state.inflight = true;
    state.stuckToBottom = true;

    state.messages.push({ role: "user", content: trimmed });
    state.messages.push({ role: "assistant", content: "", pending: true });
    render();
    updateSendButton();

    const payload = {
      messages: state.messages
        .filter((m) => m.role === "user" || (!m.pending && !m.error))
        .map((m) => ({ role: m.role, content: m.content })),
    };

    try {
      await streamChat(payload);
    } catch (err) {
      if (err && err.name === "AbortError") {
        // User cleared the chat mid-stream; nothing to show.
      } else {
        const assistantMsg = state.messages[state.messages.length - 1];
        if (assistantMsg) {
          assistantMsg.pending = false;
          assistantMsg.error = err && err.message ? err.message : String(err);
          render();
        }
      }
    } finally {
      state.inflight = false;
      state.abort = null;
      updateSendButton();
      inputEl.focus();
    }
  }

  async function streamChat(payload) {
    const url = API_BASE_URL + "/api/chat";
    state.abort = new AbortController();

    let response;
    try {
      response = await fetch(url, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Accept: "text/event-stream",
        },
        body: JSON.stringify(payload),
        signal: state.abort.signal,
      });
    } catch (networkErr) {
      if (networkErr && networkErr.name === "AbortError") throw networkErr;
      throw new Error(
        "Cannot reach backend at " +
          url +
          ". Make sure the backend is running. (" +
          (networkErr && networkErr.message ? networkErr.message : "network error") +
          ")"
      );
    }

    if (!response.ok) {
      throw new Error(
        "Backend returned " + response.status + " " + response.statusText + "."
      );
    }

    if (!response.body || typeof response.body.getReader !== "function") {
      throw new Error("Backend response is not a readable stream.");
    }

    const reader = response.body.getReader();
    const decoder = new TextDecoder("utf-8");
    let buffer = "";

    // Finalize the pending assistant message once we have content from the
    // stream, so it stops rendering the typing dots.
    let started = false;

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;

      buffer += decoder.decode(value, { stream: true });

      // SSE events are separated by a blank line.
      const events = buffer.split("\n\n");
      buffer = events.pop() || "";

      for (const eventText of events) {
        if (!eventText.trim()) continue;

        // A single event block may contain multiple "data:" lines; concatenate
        // them. We treat each non-empty "data:" line as one JSON event.
        const dataLines = eventText
          .split("\n")
          .filter((l) => l.startsWith("data:"))
          .map((l) => l.slice(5).trim());

        for (const data of dataLines) {
          if (!data) continue;
          handleStreamEvent(data, () => {
            started = true;
          });
        }
      }
    }

    // Finalize the last assistant message if the stream ended without a
    // "done" event but we received content.
    const last = state.messages[state.messages.length - 1];
    if (last && last.role === "assistant" && started) {
      last.pending = false;
      updateLastMessage();
    }
  }

  function handleStreamEvent(rawJson, onFirstContent) {
    let event;
    try {
      event = JSON.parse(rawJson);
    } catch (e) {
      console.warn("Skipping malformed SSE event:", rawJson);
      return;
    }

    const last = state.messages[state.messages.length - 1];
    if (!last || last.role !== "assistant") return;

    switch (event.type) {
      case "content": {
        if (typeof event.delta !== "string") return;
        if (last.pending) {
          last.pending = false;
          last.content = event.delta;
          onFirstContent();
        } else {
          last.content += event.delta;
        }
        updateLastMessage();
        break;
      }
      case "sources": {
        if (Array.isArray(event.sources)) {
          last.sources = event.sources.filter(
            (s) => s && typeof s.url === "string"
          );
          updateLastMessage();
        }
        break;
      }
      case "done": {
        last.pending = false;
        updateLastMessage();
        break;
      }
      case "error": {
        last.pending = false;
        last.error =
          (typeof event.message === "string" && event.message) ||
          "Unknown error from backend.";
        render();
        break;
      }
      default:
        // Ignore unknown event types so we stay forward-compatible.
        break;
    }
  }

  // ----- New conversation --------------------------------------------------

  function startNewConversation() {
    if (state.messages.length > 0 &&
        !confirm("Clear this conversation? This cannot be undone.")) {
      return;
    }
    if (state.abort) state.abort.abort();
    state.messages = [];
    try { localStorage.removeItem(SESSION_KEY); } catch (e) {}
    render();
    updateClearButton();
    inputEl.focus();
  }

  function updateClearButton() {
    newConversationBtn.disabled = state.messages.length === 0;
  }

  // ----- Copy (code/commands) -----------------------------------------------

  function copyText(text) {
    var value = String(text || "").replace(/&amp;/g, "&").replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&quot;/g, '"').replace(/&#39;/g, "'");
    if (navigator.clipboard && navigator.clipboard.writeText) {
      return navigator.clipboard.writeText(value);
    }
    return new Promise(function (resolve, reject) {
      try {
        var ta = document.createElement("textarea");
        ta.value = value;
        ta.setAttribute("readonly", "");
        ta.style.position = "fixed";
        ta.style.opacity = "0";
        document.body.appendChild(ta);
        ta.select();
        document.execCommand("copy");
        document.body.removeChild(ta);
        resolve();
      } catch (e) {
        reject(e);
      }
    });
  }

  messageListEl.addEventListener("click", function (e) {
    var target = e.target;
    if (!target) return;
    var copyEl = target.closest ? target.closest(".copy-btn, .inline-code") : null;
    if (!copyEl || !copyEl.getAttribute) return;
    var text = copyEl.getAttribute("data-copy");
    if (text == null) return;
    e.preventDefault();
    copyText(text).then(function () {
      if (copyEl.classList && copyEl.classList.contains("copy-btn")) {
        var old = copyEl.textContent;
        copyEl.textContent = "Copied";
        setTimeout(function () { copyEl.textContent = old; }, 1200);
      }
    }).catch(function () {});
  });

  // ----- Wire up -----------------------------------------------------------

  messagesEl.addEventListener("scroll", () => {
    state.stuckToBottom = isNearBottom();
  });

  inputEl.addEventListener("input", () => {
    updateSendButton();
    autoSizeInput();
  });

  inputEl.addEventListener("keydown", (e) => {
    // Enter sends, Shift+Enter inserts a newline.
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      if (!sendBtn.disabled) {
        composerEl.requestSubmit();
      }
    }
  });

  composerEl.addEventListener("submit", (e) => {
    e.preventDefault();
    const text = inputEl.value;
    inputEl.value = "";
    autoSizeInput();
    sendMessage(text).catch((err) => {
      console.error(err);
    });
  });

  newConversationBtn.addEventListener("click", startNewConversation);

  suggestionEls.forEach((btn) => {
    btn.addEventListener("click", () => {
      const prompt = btn.getAttribute("data-prompt") || "";
      inputEl.value = prompt;
      updateSendButton();
      autoSizeInput();
      inputEl.focus();
      composerEl.requestSubmit();
    });
  });

  // Initial render and focus. Session is restored from localStorage;
  // use the "New conversation" button to explicitly clear it.
  loadSession();
  render();
  updateSendButton();
  updateClearButton();
  inputEl.focus();
})();
