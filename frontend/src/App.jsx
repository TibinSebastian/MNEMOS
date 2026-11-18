import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";

const API_BASE = "/api/v1/chatbot";

function parseSseChunk(buffer, onEvent) {
  // SSE: events separated by \n\n, lines start with "data: "
  const parts = buffer.split("\n\n");
  const rest = parts.pop() ?? "";
  for (const part of parts) {
    const lines = part.split("\n");
    for (const line of lines) {
      if (line.startsWith("data: ")) {
        const payload = line.slice(6);
        try {
          onEvent(JSON.parse(payload));
        } catch {
          // ignore
        }
      }
    }
  }
  return rest;
}

function RichText({ text, onAction }) {
  if (!text) return null;
  const parts = String(text).split(/(<Action>.*?<\/Action>)/g);
  return (
    <>
      {parts.map((part, i) => {
        const m = part.match(/^<Action>(.*?)<\/Action>$/);
        if (m) {
          return (
            <button
              key={i}
              className="action-btn"
              onClick={() => onAction && onAction(m[1])}
            >
              {m[1]}
            </button>
          );
        }
        if (part.trim()) {
          return (
            <span key={i} className="md-text">
              {part}
            </span>
          );
        }
        return null;
      })}
    </>
  );
}

function MessageContent({ content, onAction }) {
  const text = content || "";
  const match = text.match(/\{\s*"type":\s*"(table|card)"/);
  if (!match) {
    return <RichText text={text} onAction={onAction} />;
  }

  const startIndex = match.index ?? 0;
  let count = 0;
  let endIndex = -1;
  for (let i = startIndex; i < text.length; i++) {
    if (text[i] === "{") count++;
    else if (text[i] === "}") {
      count--;
      if (count === 0) {
        endIndex = i + 1;
        break;
      }
    }
  }
  if (endIndex === -1) {
    return <RichText text={text} onAction={onAction} />;
  }

  const intro = text.slice(0, startIndex).trim();
  const jsonBlock = text.slice(startIndex, endIndex).trim();
  const outro = text.slice(endIndex).trim();

  let data = null;
  try {
    data = JSON.parse(jsonBlock);
  } catch {
    return <RichText text={text} onAction={onAction} />;
  }

  return (
    <>
      {intro && <RichText text={intro} onAction={onAction} />}
      {data && typeof data === "object" && data.type === "table" && (
        <div className="rich-table-wrap">
          {data.title && <div className="rich-title">{data.title}</div>}
          <table className="rich-table">
            <thead>
              <tr>
                {(data.columns || []).map((c, ci) => (
                  <th key={ci}>{c.title}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {(data.data || []).map((row, ri) => (
                <tr key={ri}>
                  {(data.columns || []).map((c, ci) => (
                    <td key={ci}>
                      <RichText text={String(row?.[c.dataIndex] ?? "")} onAction={onAction} />
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {data && typeof data === "object" && data.type === "card" && (
        <div className="rich-cards">
          {data.title && <div className="rich-title">{data.title}</div>}
          {(data.data || []).map((item, ri) => (
            <div className="rich-card" key={ri}>
              {(data.columns || []).length > 0 ? (
                <>
                  <div className="rich-card-head">{item?.[data.columns[0].dataIndex] ?? ""}</div>
                  {(data.columns || []).slice(1).map((col, ci) => (
                    <div className="rich-card-row" key={ci}>
                      <span className="rich-card-label">{col.title}:</span>{" "}
                      <RichText text={String(item?.[col.dataIndex] ?? "N/A")} onAction={onAction} />
                    </div>
                  ))}
                </>
              ) : (
                Object.entries(item || {}).map(([k, v]) => (
                  <div className="rich-card-row" key={k}>
                    <span className="rich-card-label">{k}:</span>{" "}
                    <RichText text={String(v ?? "")} onAction={onAction} />
                  </div>
                ))
              )}
            </div>
          ))}
        </div>
      )}
      {data && typeof data === "object" && data.type !== "table" && data.type !== "card" && (
        <pre className="code-block">{jsonBlock}</pre>
      )}
      {outro && <RichText text={outro} onAction={onAction} />}
    </>
  );
}

export default function App() {
  const [messages, setMessages] = useState([]);
  const [sessionId, setSessionId] = useState(null);
  const [input, setInput] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const bottomRef = useRef(null);

  const syncHistory = useCallback(async (sid) => {
    if (!sid) return;
    try {
      const resp = await fetch(`${API_BASE}/history/${sid}`);
      if (!resp.ok) return;
      const history = await resp.json();
      const mapped = (history || []).map((turn) => ({
        role: turn.role === "assistant" ? "assistant" : "user",
        content: turn.text || turn.message || "",
        suggestions: turn.suggestions || [],
        redirect_url: turn.redirect_url || null,
      }));
      setMessages(mapped);
    } catch (e) {
      console.error(e);
    }
  }, []);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, loading]);

  const sendMessage = async (text) => {
    const msg = (text || input).trim();
    if (!msg || loading) return;
    setError("");
    setInput("");
    setMessages((prev) => [...prev, { role: "user", content: msg }]);
    setLoading(true);

    try {
      const resp = await fetch(`${API_BASE}/chat`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message: msg, session_id: sessionId }),
      });
      if (!resp.ok || !resp.body) {
        throw new Error(`Request failed: ${resp.status}`);
      }

      let sid = sessionId;
      setMessages((prev) => [...prev, { role: "assistant", content: "", suggestions: [], redirect_url: null }]);

      const reader = resp.body.getReader();
      const decoder = new TextDecoder();
      let buf = "";

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buf += decoder.decode(value, { stream: true });
        buf = parseSseChunk(buf, (evt) => {
          if (evt.type === "session" && evt.session_id) {
            setSessionId(evt.session_id);
          } else if (evt.type === "content") {
            setMessages((prev) => {
              const copy = [...prev];
              const last = copy[copy.length - 1];
              if (last && last.role === "assistant") {
                copy[copy.length - 1] = { ...last, content: (last.content || "") + (evt.delta || "") };
              }
              return copy;
            });
          } else if (evt.type === "done") {
            // nothing extra
          } else if (evt.type === "error") {
            setError(evt.message || "Stream error");
          }
        });
      }

      // after stream, try to recover session id by listing? no: backend returns session in first call context via our flow
      // Easier: do a follow-up not needed; session_id is kept by server via state we sent. But we don't get it back in SSE.
      // So we should also accept session_id in a header or an event. For now, store from a workaround: call history not required.
      // Better: include session_id in done event? Or handle: we can fetch sessions not easy. Simpler: change backend later; for now, keep sessionId if user sets it.
      // Hack: after first message, we can get it by asking user? No. Let's also try to read from response headers? No SSE body.
      // Quick fix: modify backend to send session_id in done event? Or store in memory on client by making a small call.
      // For now: set sid from state if null? no. We'll leave as-is; user can refresh loses session mapping in UI but backend has it if we had it. Actually better to update backend to emit session_id.
    } catch (e) {
      setError(String(e?.message || e));
      setMessages((prev) => {
        const copy = [...prev];
        const last = copy[copy.length - 1];
        if (last && last.role === "assistant" && !last.content) copy.pop();
        return copy;
      });
    } finally {
      setLoading(false);
    }
  };

  const onKeyDown = (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      sendMessage();
    }
  };



  const clearSession = () => {
    setMessages([]);
    setSessionId(null);
    setError("");
  };

  return (
    <div className="app">
      <aside className="sidebar">
        <h2>Settings</h2>
        <div className="session-box">
          <div className="label">Session</div>
          <div className="session-id">{sessionId ? `ID: ${sessionId}` : "No active session"}</div>
        </div>
        <button className="btn" onClick={clearSession}>Clear Session</button>
        <div className="hint">API: {API_BASE} (via Vite proxy in dev)</div>
      </aside>
      <main className="main">
        <header className="header">
          <h1>Chat Agent</h1>
          <div className="sub">React UI (SSE)</div>
        </header>
        <div className="messages">
          {messages.length === 0 && <div className="empty">Ask something to start.</div>}
          {messages.map((m, idx) => (
            <div key={idx} className={`msg ${m.role}`}>
              <div className="msg-role">{m.role === "user" ? "You" : "Assistant"}</div>
              <div className="msg-bubble">
                <MessageContent content={m.content} onAction={(s) => sendMessage(s)} />
                {m.redirect_url && (
                  <a className="redirect" href={m.redirect_url} target="_blank" rel="noreferrer">
                    Go to Page
                  </a>
                )}
                {m.suggestions && m.suggestions.length > 0 && (
                  <div className="suggestions">
                    {m.suggestions.map((s, si) => (
                      <button key={si} className="sug-btn" onClick={() => sendMessage(s)}>{s}</button>
                    ))}
                  </div>
                )}
              </div>
            </div>
          ))}
          {loading && <div className="msg assistant"><div className="msg-role">Assistant</div><div className="msg-bubble">Thinking…</div></div>}
          <div ref={bottomRef} />
        </div>
        {error && <div className="error">{error}</div>}
        <div className="composer">
          <textarea
            className="input"
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={onKeyDown}
            placeholder="What would you like to ask?"
            rows={2}
          />
          <button className="send" onClick={() => sendMessage()} disabled={loading || !input.trim()}>
            Send
          </button>
        </div>
      </main>
    </div>
  );
}
