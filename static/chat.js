// The one-on-one chat with CineBot.
const chatWindow = document.getElementById("chat-window");
const chatForm = document.getElementById("chat-form");
const userInput = document.getElementById("user-input");
const sendButton = chatForm.querySelector("button");

// The conversation lives in the server's database. The browser only remembers
// WHICH conversation is ours. localStorage survives a page refresh.
let sessionId = localStorage.getItem("cinebot-session");
let ratings = {}; // { "Arrival": true, "Cats": false }

chatForm.addEventListener("submit", async (event) => {
  event.preventDefault(); // stop the browser from reloading the page
  const message = userInput.value.trim();
  if (!message || sendButton.disabled) return;

  addBubble(message, "user");
  userInput.value = "";
  sendButton.disabled = true; // one question at a time
  const loading = addBubble("Checking what's playing…", "bot loading");

  try {
    const data = await api("POST", "/chat", { message, session_id: sessionId });
    sessionId = data.session_id;
    localStorage.setItem("cinebot-session", sessionId);
    const reply = addBubble(data.reply, "bot");
    addMovies(data.movies);
    reply.scrollIntoView({ block: "start", behavior: "smooth" });
  } catch (error) {
    addBubble(error.message, "bot error");
    userInput.value = message; // so they don't have to retype it
  } finally {
    loading.remove();
    sendButton.disabled = false;
  }
});

document.querySelectorAll("#suggestions button").forEach((button) => {
  button.addEventListener("click", () => {
    userInput.value = button.textContent;
    chatForm.requestSubmit();
  });
});

document.getElementById("new-chat").addEventListener("click", () => {
  localStorage.removeItem("cinebot-session");
  location.href = "/";
});

function addBubble(text, className) {
  const bubble = el("div", `message ${className}`);
  bubble.append(el("p", "", text));
  chatWindow.append(bubble);
  chatWindow.scrollTop = chatWindow.scrollHeight;
  return bubble;
}

function addMovies(movies) {
  if (!movies.length) return;
  const row = el("div", "movie-row");
  movies.forEach((movie) => {
    const card = movieCard(movie);
    card.querySelector(".card-body").append(rateButtons(movie));
    row.append(card);
  });
  chatWindow.append(row);
}

// "Loved it" / "Not for me". Saved ratings go into the AI's instructions, so
// the next recommendations get closer to this person's taste.
function rateButtons(movie) {
  const group = el("div", "rate");
  const options = [["Loved it", true], ["Not for me", false]];
  const buttons = options.map(([label, liked]) => {
    const button = el("button", "", label);
    button.type = "button";
    button.addEventListener("click", async () => {
      try {
        await api("PUT", `/sessions/${sessionId}/ratings`, { title: movie.title, liked });
        ratings[movie.title] = liked;
        update();
      } catch (error) {
        addBubble(error.message, "bot error");
      }
    });
    group.append(button);
    return button;
  });
  function update() {
    buttons.forEach((button, i) =>
      button.setAttribute("aria-pressed", ratings[movie.title] === options[i][1]));
  }
  update();
  return group;
}

async function restoreChat() {
  if (!sessionId) return;
  try {
    const saved = await api("GET", `/sessions/${sessionId}`);
    ratings = saved.ratings;
    saved.messages.forEach((msg) => {
      addBubble(msg.content, msg.role === "user" ? "user" : "bot");
      addMovies(msg.movies);
    });
    chatWindow.scrollTop = chatWindow.scrollHeight;
  } catch (error) {
    console.error("Could not restore the chat:", error);
  }
}
restoreChat();
