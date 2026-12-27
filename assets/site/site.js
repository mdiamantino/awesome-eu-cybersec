// Search on the home page and filtering on the others. Every page works without it.
const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];
const fold = (text) => text.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase();
const words = (text) => fold(text).split(/\s+/).filter(Boolean);
const plural = (n) => `${n} ${n === 1 ? "resource" : "resources"}`;

/** Light the lines whose resources match; null puts the whole figure back. */
function light(lines, matches) {
  lines[0]?.parentNode.classList.toggle("sorted", matches !== null);
  lines.forEach((line, i) => line.classList.toggle("on", matches?.has(i) ?? false));
}

function node(tag, className, text) {
  const el = document.createElement(tag);
  if (className) el.className = className;
  if (text !== undefined) el.textContent = text;
  return el;
}

function home(form) {
  const FIRST = 6;
  const input = $("input", form);
  const status = $(".status", form);
  const results = $(".results");
  const lines = $$(".hero .rosette use");
  let index;

  const load = () => (index ??= fetch("search.json")
    .then((r) => (r.ok ? r.json() : Promise.reject(new Error(r.status))))
    .then(({ pages, entries }) => ({
      pages: pages.map((p) => ({ nav: p[0], path: p[1], n: p[2], hue: p[3], text: fold(`${p[0]} ${p[4]}`) })),
      entries: entries.map((e, line) => ({
        line, name: e[0], url: e[1], desc: e[2], maker: e[3], kind: e[4], hue: e[6],
        head: fold(e[0]), text: fold(e.slice(0, 6).join(" ")),
      })),
    }))
    .catch((error) => { index = undefined; throw error; }));

  function item(hue, href, title, by, desc) {
    const li = node("li");
    li.style.setProperty("--hue", hue);
    const a = node("a");
    a.href = href;
    a.append(node("span", "title", title), node("span", "by", by));
    if (desc) a.append(node("span", "desc", desc));
    li.append(a);
    return li;
  }

  async function search() {
    const query = input.value.trim();
    const terms = words(query);
    history.replaceState(null, "", query ? `?q=${encodeURIComponent(query)}` : location.pathname + location.hash);
    if (!terms.length) {
      status.textContent = "";
      results.hidden = true;
      return light(lines, null);
    }
    let data;
    try {
      data = await load();
    } catch {
      status.textContent = "The index did not load. Check your connection and type again, or browse the topics below.";
      return;
    }
    if (input.value.trim() !== query) return; // a newer keystroke owns the results
    const has = (text) => terms.every((t) => text.includes(t));
    const pages = data.pages.filter((p) => has(p.text)).slice(0, 3);
    const rank = (e) => (e.head.startsWith(terms[0]) ? 0 : has(e.head) ? 1 : 2);
    const found = data.entries.filter((e) => has(e.text)).sort((a, b) => rank(a) - rank(b));
    light(lines, new Set(found.map((e) => e.line)));
    status.textContent = found.length || pages.length
      ? `${plural(found.length)} found`
      : `Nothing matches "${query}". Try one word, or a regulation such as NIS2.`;

    const list = node("ul");
    const add = (entries) => list.append(...entries.map((e) => item(e.hue, e.url, e.name, `${e.maker}, ${e.kind.toLowerCase()}`, e.desc)));
    list.append(...pages.map((p) => item(p.hue, p.path, p.nav, `Go to the page, ${plural(p.n)}`)));
    add(found.slice(0, FIRST));
    results.replaceChildren(list);
    if (found.length > FIRST) {
      const more = node("button", "", `Show all ${found.length}`);
      more.type = "button";
      more.onclick = () => {
        add(found.slice(FIRST));
        more.remove();
        list.children[pages.length + FIRST].firstChild.focus();
      };
      results.append(more);
    }
    results.hidden = false;
  }

  form.hidden = false;
  form.addEventListener("submit", (event) => event.preventDefault());
  input.addEventListener("focus", () => load().catch(() => {}), { once: true });
  input.addEventListener("input", search);
  input.value = new URLSearchParams(location.search).get("q") ?? "";
  if (input.value) search();
}

function listing(form) {
  const input = $("input", form);
  const kind = $("select", form);
  const status = $(".status", form);
  const none = $(".none");
  const lines = $$(".masthead .rosette use");
  const links = new Map($$(".toc a").map((a) => [a.hash.slice(1), a.parentNode]));
  const groups = $$(".group").map((el) => ({
    el,
    row: links.get($("h2", el).id),
    entries: $$(".entry", el).map((li) => ({
      li, line: Number(li.dataset.line), kind: li.dataset.kind, text: fold(li.textContent),
    })),
  }));
  let kept = null;

  function apply() {
    const terms = words(input.value);
    kept = terms.length || kind.value ? new Set() : null;
    let n = 0;
    for (const { el, row, entries } of groups) {
      let shown = 0;
      for (const e of entries) {
        const match = (!kind.value || e.kind === kind.value) && terms.every((t) => e.text.includes(t));
        e.li.hidden = !match;
        if (match) { shown++; kept?.add(e.line); }
      }
      el.hidden = !shown;
      if (row) {
        row.hidden = !shown;
        $(".count", row).textContent = shown;
      }
      n += shown;
    }
    none.hidden = n > 0;
    status.textContent = plural(n);
    light(lines, kept);
  }

  for (const { entries } of groups) {
    for (const { li, line } of entries) {
      li.addEventListener("pointerenter", () => light(lines, new Set([line])));
      li.addEventListener("pointerleave", () => light(lines, kept));
    }
  }
  $("button", none).addEventListener("click", () => {
    input.value = kind.value = "";
    apply();
    input.focus();
  });
  form.hidden = false;
  form.addEventListener("submit", (event) => event.preventDefault());
  input.addEventListener("input", apply);
  kind.addEventListener("change", apply);
}

const search = $(".search");
const filter = $(".filter");
if (search) home(search);
if (filter) listing(filter);
if (matchMedia("(max-width:48rem)").matches) $(".toc details")?.removeAttribute("open");
