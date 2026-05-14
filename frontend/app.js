marked.use({ breaks: false, gfm: true });

function renderMarkdown(text) {
  return marked.parse(text)
    .replace(/<li>\s*<p>/g, "<li>")
    .replace(/<\/p>\s*<\/li>/g, "</li>")
    .replace(/<\/p>\s*<p>/g, "<br>");
}

const messagesEl = document.getElementById("messages");
const form = document.getElementById("composer");
const input = document.getElementById("input");
const sendBtn = document.getElementById("send");

let history = [];

function addBubble(role, text, opts = {}) {
  const div = document.createElement("div");
  div.className = "bubble " + role + (opts.thinking ? " thinking" : "");
  if (role === "assistant" && !opts.thinking) {
    div.innerHTML = marked.parse(text);
  } else {
    div.textContent = text;
  }
  messagesEl.appendChild(div);
  messagesEl.scrollTop = messagesEl.scrollHeight;
  return div;
}

function setBusy(busy) {
  sendBtn.disabled = busy;
  input.disabled = busy;
}

function autosize() {
  input.style.height = "auto";
  input.style.height = Math.min(input.scrollHeight, 160) + "px";
}

addBubble(
  "assistant",
  "Hi! Ask me anything about the hotel, or let me know if you'd like to book, view, or cancel a reservation."
);

input.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) {
    e.preventDefault();
    form.requestSubmit();
  }
});
input.addEventListener("input", autosize);

form.addEventListener("submit", async (e) => {
  e.preventDefault();
  const message = input.value.trim();
  if (!message) return;

  addBubble("user", message);
  input.value = "";
  autosize();
  setBusy(true);

  const bubble = document.createElement("div");
  bubble.className = "bubble assistant thinking";
  bubble.textContent = "Thinking…";
  messagesEl.appendChild(bubble);
  messagesEl.scrollTop = messagesEl.scrollHeight;

  let fullText = "";
  let started = false;

  try {
    const res = await fetch("/chat/stream", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message, history }),
    });
    if (!res.ok) throw new Error("HTTP " + res.status);

    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";

    while (true) {
      const { done, value } = await reader.read();
      if (done) break;

      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split("\n");
      buffer = lines.pop();

      for (const line of lines) {
        if (!line.startsWith("data: ")) continue;
        const data = line.slice(6);

        if (data === "[DONE]") break;

        if (data.startsWith("[HISTORY]")) {
          history = JSON.parse(data.slice(9));
        } else if (data.startsWith("[ERROR]")) {
          bubble.className = "bubble assistant";
          bubble.textContent = data.slice(7);
        } else {
          if (!started) {
            started = true;
            bubble.className = "bubble assistant";
            bubble.textContent = "";
          }
          fullText += JSON.parse(data);
          bubble.textContent = fullText;
          messagesEl.scrollTop = messagesEl.scrollHeight;
          await new Promise(r => requestAnimationFrame(r));
        }
      }
    }

    if (fullText) bubble.innerHTML = renderMarkdown(fullText);

  } catch (err) {
    bubble.className = "bubble assistant";
    bubble.textContent = "Sorry, something went wrong. Please try again.";
    console.error(err);
  } finally {
    setBusy(false);
    input.focus();
  }
});

input.focus();
