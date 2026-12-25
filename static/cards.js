// Shared by the chat and Movie Night: small helpers and the movie card.

// Creates an element. Text is set with textContent, never innerHTML, so
// nothing the AI or a friend types can run as code on the page (XSS safety).
function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

// Calls our backend and returns the JSON answer. Errors carry the server's message.
async function api(method, path, body) {
  const response = await fetch(path, {
    method,
    headers: { "Content-Type": "application/json" },
    body: body ? JSON.stringify(body) : undefined,
  });
  if (response.status === 204) return null;
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(typeof data.detail === "string" ? data.detail : "Something went wrong. Please try again.");
  }
  return data;
}

// The real poster, or a drawn one if there's no image.
function posterFor(movie) {
  const poster = el("div", "poster");
  // Turn the title into a number so each movie always gets the same color.
  const hue = [...movie.title].reduce((sum, ch) => (sum * 31 + ch.charCodeAt(0)) % 360, 0);
  poster.style.setProperty("--hue", hue);
  poster.append(el("span", "poster-title", movie.title));
  if (movie.poster) {
    const img = el("img");
    img.src = movie.poster;
    img.alt = `Poster for ${movie.title}`;
    img.draggable = false;
    img.onerror = () => img.remove(); // broken image: the drawn poster shows instead
    poster.append(img);
  }
  return poster;
}

// "Where to watch": each service's logo and name, or a note if there are none.
function whereToWatch(watch) {
  const section = el("div", "watch");
  section.append(el("p", "watch-title", watch.how ? `Where to watch: ${watch.how.toLowerCase()}` : "Where to watch"));
  if (!watch.services.length) {
    section.append(el("p", "facts", `Not on any service in the ${watch.region} right now`));
    return section;
  }
  const list = el("ul");
  watch.services.forEach((service) => {
    const item = el("li");
    if (service.logo) {
      const logo = el("img");
      logo.src = service.logo;
      logo.alt = ""; // the name is right next to it
      logo.onerror = () => logo.remove();
      item.append(logo);
    }
    item.append(service.name);
    list.append(item);
  });
  section.append(list);
  return section;
}

function movieCard(movie) {
  const card = el("article", "movie-card");
  const body = el("div", "card-body");

  const title = el("h3", "", movie.title);
  if (movie.year) title.append(" ", el("span", "year", movie.year));
  body.append(title);

  const facts = [movie.genre];
  if (movie.runtime) facts.push(`${Math.floor(movie.runtime / 60)}h ${movie.runtime % 60}m`);
  if (movie.rating) facts.push(`★ ${movie.rating}`);
  body.append(el("p", "facts", facts.filter(Boolean).join("  ·  ")));

  if (movie.reason) body.append(el("p", "reason", movie.reason));
  if (movie.watch) body.append(whereToWatch(movie.watch));
  if (movie.trailer) {
    const link = el("a", "trailer", "Watch trailer");
    link.href = movie.trailer;
    link.target = "_blank";
    link.rel = "noopener";
    body.append(link);
  }
  card.append(posterFor(movie), body);
  return card;
}
