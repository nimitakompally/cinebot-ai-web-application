// Movie Night. The server sends the room's state over a WebSocket every time
// something changes, and render() draws the screen for that state.
const roomEl = document.getElementById("room");
const NO = 0, FINE = 1, LOVE = 2;

let me = null;          // { code, member_id }
let socket = null;
let shownMovie = null;  // which movie is on screen while voting

// ── Tabs ─────────────────────────────────────────────────────────
function showTab(name) {
  for (const tab of ["chat", "room"]) {
    document.getElementById(`${tab}-view`).hidden = tab !== name;
    document.getElementById(`tab-${tab}`).setAttribute("aria-pressed", tab === name);
  }
  document.getElementById("new-chat").hidden = name !== "chat";
}
document.getElementById("tab-chat").addEventListener("click", () => showTab("chat"));
document.getElementById("tab-room").addEventListener("click", () => showTab("room"));

// ── Small helpers ────────────────────────────────────────────────
function button(label, className, onClick) {
  const node = el("button", className, label);
  node.type = "button";
  node.addEventListener("click", onClick);
  return node;
}

function showError(message) {
  roomEl.querySelector(".form-error")?.remove();
  const error = el("p", "form-error", message);
  error.setAttribute("role", "alert");
  roomEl.append(error);
}

// Runs a request, blocking the button meanwhile so it can't be sent twice.
async function submit(control, action) {
  control.disabled = true;
  try {
    await action();
  } catch (error) {
    showError(error.message);
  } finally {
    control.disabled = false;
  }
}

function heading(title, lead) {
  return [el("h2", "", title), el("p", "lead", lead)];
}

// ── Step 1: create or join ───────────────────────────────────────
function field(labelText, control, hint) {
  const label = el("label", "", labelText);
  control.required = true;
  label.append(control);
  if (hint) label.append(el("p", "hint", hint));
  return label;
}

function renderEntry(code = "") {
  const joining = code !== "";
  const form = el("form");
  const name = el("input");
  name.maxLength = 24;
  name.autocomplete = "given-name";
  const taste = el("textarea");
  taste.maxLength = 400;
  taste.placeholder = "Something funny. Under two hours. No horror.";
  const go = el("button", "primary", joining ? "Join the room" : "Create a room");
  form.append(
    field("Your name", name),
    field("What do you want tonight, and what's a dealbreaker?", taste, "Only CineBot sees this. Your friends don't."),
    go
  );
  // Second submit button: same form, but the room comes with simulated friends.
  const demo = el("button", "outline", "Try it with demo friends");
  if (!joining) form.append(demo, el("p", "hint", "On your own? Maya and Leo are simulated, so you can see how it works."));
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const pressed = event.submitter || go;
    submit(pressed, async () => {
      let path = "/rooms";
      if (joining) path = `/rooms/${encodeURIComponent(code)}/join`;
      if (pressed === demo) path = "/rooms/demo";
      enterRoom(await api("POST", path, { name: name.value, taste: taste.value }));
    });
  });

  const intro = joining
    ? heading(`Join room ${code}`, "Say what you want, then vote on the same movies as everyone else.")
    : heading("One movie. No arguing.", "Everyone votes in private from their own phone. CineBot finds the movie that's fairest to the whole group.");
  roomEl.replaceChildren(...intro, form);

  if (joining) {
    roomEl.append(button("Create my own room instead", "quiet", leaveRoom));
  } else {
    roomEl.append(button("I have a room code", "quiet", () => {
      const typed = prompt("Enter the 5-character room code");
      if (typed && typed.trim()) renderEntry(typed.trim().toUpperCase());
    }));
  }
}

// ── Connection ───────────────────────────────────────────────────
// sessionStorage keeps your seat if you refresh, but is separate per tab. So
// you can test alone by opening the invite link in a second tab.
function enterRoom(seat) {
  me = seat;
  sessionStorage.setItem("cinebot-room", JSON.stringify(seat));
  history.replaceState(null, "", `/?room=${seat.code}`);
  connect();
}

function leaveRoom() {
  me = null;
  shownMovie = null;
  if (socket) socket.close();
  sessionStorage.removeItem("cinebot-room");
  history.replaceState(null, "", "/");
  renderEntry();
}

function connect() {
  const seat = me;
  const scheme = location.protocol === "https:" ? "wss" : "ws";
  socket = new WebSocket(`${scheme}://${location.host}/rooms/${seat.code}/live`);
  socket.addEventListener("open", (event) => event.target.send(seat.member_id));
  socket.addEventListener("message", (event) => {
    if (me === seat) render(JSON.parse(event.data));
  });
  socket.addEventListener("close", (event) => {
    if (me !== seat) return;             // we left on purpose
    if (event.code === 4404) {
      leaveRoom();
      showError("That room is no longer available.");
    } else {
      setTimeout(() => me === seat && connect(), 2000); // lost signal: reconnect
    }
  });
}

// ── Drawing each step ────────────────────────────────────────────
function render(state) {
  if (state.status === "voting") return renderVoting(state);
  shownMovie = null;
  if (state.status === "lobby") renderLobby(state);
  if (state.status === "picking") {
    roomEl.replaceChildren(...heading("Finding common ground", "CineBot is reading what everyone asked for and choosing movies to vote on."));
  }
  if (state.status === "done") renderResults(state);
}

function peopleList(state, describe) {
  const list = el("ul", "people");
  state.members.forEach((person) => {
    const row = el("li");
    const name = person.is_demo ? `${person.name} (demo)` : person.name;
    const who = el("div");
    who.append(el("span", "", name));
    if (person.taste) who.append(el("p", "hint", person.taste)); // demo friends only
    row.append(who, el("span", "", describe(person)));
    list.append(row);
  });
  return list;
}

function renderLobby(state) {
  const link = el("input");
  link.readOnly = true;
  link.value = `${location.origin}/?room=${state.code}`;
  link.setAttribute("aria-label", "Invite link");
  link.addEventListener("focus", () => link.select());
  const copy = button("Copy link", "quiet", async () => {
    try {
      await navigator.clipboard.writeText(link.value);
      copy.textContent = "Copied";
    } catch {
      link.focus(); // copying is blocked on non-https pages: select it instead
    }
  });
  const invite = el("div", "invite");
  invite.append(link, copy);

  roomEl.replaceChildren(
    el("p", "lead", "Send friends this link, or read them the code."),
    el("p", "room-code", state.code), invite);
  if (["localhost", "127.0.0.1"].includes(location.hostname)) {
    roomEl.append(el("p", "hint", "CineBot is running on this computer only, so this link won't open on other devices yet."));
  }
  roomEl.append(peopleList(state, (p) => (p.is_host ? "Host" : "Ready")));
  if (state.members.some((p) => p.is_demo)) {
    roomEl.append(el("p", "hint", "Demo friends are simulated. The AI predicts their votes from their tastes, and the ranking works the same as with real people."));
  }

  if (state.is_host) {
    const start = button("Everyone's here, find movies", "primary", () =>
      submit(start, () => api("POST", `/rooms/${me.code}/start`, { member_id: me.member_id })));
    start.disabled = state.members.length < 2;
    roomEl.append(start);
    if (start.disabled) roomEl.append(el("p", "hint", "You need at least one more person."));
  } else {
    roomEl.append(el("p", "lead", "Waiting for the host to start."));
  }
  roomEl.append(button("Leave room", "quiet", leaveRoom));
}

function renderVoting(state) {
  const next = state.movies.findIndex((_, i) => !(i in state.my_votes));
  const finished = state.members.filter((p) => p.finished).length;
  const status = `${finished} of ${state.members.length} people finished`;

  if (next === -1) {
    shownMovie = null;
    roomEl.replaceChildren(
      ...heading("Your votes are in", "The result appears here when everyone has finished."),
      peopleList(state, (p) => (p.finished ? "Finished" : "Still voting")));
    if (state.is_host && finished >= 2) {
      const end = button("Show the result without them", "quiet", () =>
        submit(end, () => api("POST", `/rooms/${me.code}/finish`, { member_id: me.member_id })));
      roomEl.append(end);
    }
    return;
  }
  // Someone else's vote also triggers a render. Don't rebuild the card then,
  // or it would jump back while you're dragging it.
  if (next === shownMovie) {
    roomEl.querySelector(".others").textContent = status;
    return;
  }
  shownMovie = next;

  const card = movieCard(state.movies[next]);
  card.classList.add("swipe-card");
  const controls = el("div", "vote-buttons");
  let sending = false;
  async function cast(vote) {
    if (sending) return;
    sending = true;
    card.style.transform = { [NO]: "translateX(-120%) rotate(-12deg)", [FINE]: "translateY(-30px)", [LOVE]: "translateX(120%) rotate(12deg)" }[vote];
    card.style.opacity = 0;
    try {
      await api("POST", `/rooms/${me.code}/vote`, { member_id: me.member_id, movie: next, vote });
    } catch (error) {
      card.style.transform = card.style.opacity = "";
      sending = false;
      showError(error.message);
    }
  }
  controls.append(
    button("← No", "no", () => cast(NO)),
    button("Fine with it", "", () => cast(FINE)),
    button("Love it →", "love", () => cast(LOVE)));
  addSwipe(card, cast);

  roomEl.replaceChildren(
    el("p", "progress", `Movie ${next + 1} of ${state.movies.length}`),
    el("p", "swipe-help", "Swipe right if you'd love to watch it, left if it's a no. Or tap a button."),
    card, controls, el("p", "progress others", status));
  roomEl.scrollTop = 0;
}

// Drag right to love, left to say no. Pointer events cover mouse and touch.
function addSwipe(card, cast) {
  let startX = null;
  // A label that fades in while dragging, so you see the vote before letting go.
  const stamp = el("span", "stamp");
  card.append(stamp);
  card.addEventListener("pointerdown", (event) => {
    if (event.target.closest("a")) return; // let the trailer link work
    startX = event.clientX;
    card.setPointerCapture(event.pointerId);
    card.classList.add("dragging");
  });
  card.addEventListener("pointermove", (event) => {
    if (startX === null) return;
    const moved = event.clientX - startX;
    card.style.transform = `translateX(${moved}px) rotate(${moved / 25}deg)`;
    stamp.textContent = moved > 0 ? "Love it" : "No";
    stamp.className = `stamp ${moved > 0 ? "love" : "no"}`;
    stamp.style.opacity = Math.min(Math.abs(moved) / 90, 1); // solid = far enough to count
  });
  function release(moved) {
    if (startX === null) return;
    startX = null;
    card.classList.remove("dragging");
    if (moved > 90) cast(LOVE);
    else if (moved < -90) cast(NO);
    else {
      card.style.transform = "";
      stamp.style.opacity = 0;
    }
  }
  card.addEventListener("pointerup", (event) => release(event.clientX - startX));
  card.addEventListener("pointercancel", () => release(0));
}

function describeVotes(result) {
  const parts = [];
  if (result.loves) parts.push(`${result.loves} ${result.loves === 1 ? "loves" : "love"} it`);
  if (result.fine) parts.push(`${result.fine} fine with it`);
  if (result.noes) parts.push(`${result.noes} said no`);
  return parts.join(", ");
}

// Shows what the demo friends like and how they voted on the winner.
function demoReasons(state, movie) {
  const friends = state.members.filter((p) => p.votes);
  if (!friends.length) return [];
  const labels = { [NO]: "Said no", [FINE]: "Fine with it", [LOVE]: "Loves it" };
  const list = peopleList({ members: friends }, (p) => labels[p.votes[movie]]);
  return [el("h3", "", "How your demo friends voted"), list];
}

function renderResults(state) {
  const [winner, ...others] = state.results;
  const card = movieCard(state.movies[winner.movie]);
  card.classList.add("winner");
  const verdict = winner.noes
    ? "No movie got past everyone, so this is the closest you'll get tonight."
    : "Nobody said no to this one.";
  const list = el("ol", "runners");
  others.forEach((result) => {
    const row = el("li");
    const top = el("div", "row");
    top.append(el("span", "", state.movies[result.movie].title), el("span", "", `${result.score}% fit`));
    const bar = el("div", "bar");
    const fill = el("i");
    fill.style.width = `${result.score}%`;
    bar.append(fill);
    row.append(top, bar, el("p", "hint", describeVotes(result)));
    list.append(row);
  });
  roomEl.replaceChildren(
    ...heading("Tonight you're watching", `${winner.score}% group fit: ${describeVotes(winner)}. ${verdict}`),
    card, ...demoReasons(state, winner.movie), list, button("Start a new room", "quiet", leaveRoom));
  roomEl.scrollTop = 0;
}

// ── On page load: return to your seat, or open the invite ────────
const invited = new URLSearchParams(location.search).get("room")?.toUpperCase();
const savedSeat = JSON.parse(sessionStorage.getItem("cinebot-room") || "null");
if (savedSeat && (!invited || invited === savedSeat.code)) {
  showTab("room");
  enterRoom(savedSeat);
} else {
  renderEntry(invited || "");
  if (invited) showTab("room");
}
