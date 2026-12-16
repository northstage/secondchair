"use strict";

// Home, call, past-session and settings pages around the live view (app.js). Vanilla JS; server text goes
// into the page with textContent only, never innerHTML.
(function () {
  const $ = (id) => document.getElementById(id);
  const token = new URLSearchParams(location.search).get("token");
  const VIEWS = ["live", "home", "call", "past", "session", "settings"];
  const LANGS = [["en", "English"], ["de", "Deutsch"], ["it", "Italiano"]];
  const MODES = [["interview", "Interview"], ["transcribe", "Transcribe"]];

  const data = { upcoming: [], errors: [], sessions: [], settings: null, state: null, loaded: false };

  // ------------------------------------------------------------------ helpers

  function withToken(path) {
    if (!token) return path;
    return path + (path.indexOf("?") >= 0 ? "&" : "?") + "token=" + encodeURIComponent(token);
  }

  async function api(method, path, body) {
    const opts = { method: method, cache: "no-store", headers: {} };
    if (body !== undefined) {
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(body);
    }
    const res = await fetch(withToken(path), opts);
    let payload = null;
    try {
      payload = await res.json();
    } catch (_) {
      payload = null;
    }
    if (!res.ok) {
      const detail = payload && payload.detail !== undefined ? payload.detail : res.statusText;
      const error = new Error(typeof detail === "string" ? detail : "request failed (" + res.status + ")");
      error.status = res.status;
      throw error;
    }
    return payload;
  }

  function h(tag, props, ...kids) {
    const el = document.createElement(tag);
    for (const key of Object.keys(props || {})) {
      const value = props[key];
      if (key === "class") el.className = value;
      else if (key === "text") el.textContent = value;
      else if (key.startsWith("on")) el.addEventListener(key.slice(2), value);
      else if (value !== false && value !== null && value !== undefined) el.setAttribute(key, value === true ? "" : value);
    }
    for (const kid of kids.flat()) {
      if (kid === null || kid === undefined || kid === false) continue;
      el.append(kid.nodeType ? kid : document.createTextNode(String(kid)));
    }
    return el;
  }

  // Prep notes and descriptions are Markdown (## sections, bullets, - [ ] checks, **bold**, https links). Built from DOM
  // nodes only: the text is never parsed as HTML.
  function inline(text) {
    const out = [];
    const pattern = /\*\*(.+?)\*\*|(https:\/\/[^\s)]+)/g;
    let last = 0;
    for (let match; (match = pattern.exec(text)); ) {
      if (match.index > last) out.push(text.slice(last, match.index));
      out.push(match[1] ? h("strong", { text: match[1] }) : h("a", { href: match[2], target: "_blank", rel: "noopener noreferrer", text: match[2] }));
      last = pattern.lastIndex;
    }
    if (last < text.length) out.push(text.slice(last));
    return out;
  }

  function markdown(text) {
    const root = h("div", { class: "md" });
    let list = null;
    for (const raw of String(text || "").split(/\r?\n/)) {
      const line = raw.trimEnd();
      const heading = /^#{1,6}\s+(.*)$/.exec(line);
      const item = /^\s*(?:[-*]|\d+[.)])\s+(?:\[([ xX])\]\s+)?(.*)$/.exec(line);
      if (heading) {
        list = null;
        root.append(h("h3", { class: "md-head" }, inline(heading[1])));
      } else if (item) {
        if (!list) root.append((list = h("ul", { class: "md-list" })));
        const check = item[1] === undefined ? null : h("span", { class: "md-check", "aria-hidden": "true", text: item[1] === " " ? "☐" : "☑" });
        list.append(h("li", {}, check, inline(item[2])));
      } else if (line.trim()) {
        list = null;
        root.append(h("p", {}, inline(line)));
      } else {
        list = null;
      }
    }
    return root;
  }

  function store(key, value) {
    try {
      if (value === undefined) return JSON.parse(localStorage.getItem(key) || "null");
      localStorage.setItem(key, JSON.stringify(value));
    } catch (_) { /* per-viewer convenience only */ }
    return null;
  }

  function clock(iso) {
    return new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  }

  function dayLabel(iso) {
    const d = new Date(iso);
    const today = new Date();
    const tomorrow = new Date(today.getTime() + 864e5);
    if (d.toDateString() === today.toDateString()) return "Today";
    if (d.toDateString() === tomorrow.toDateString()) return "Tomorrow";
    return d.toLocaleDateString([], { weekday: "short", day: "numeric", month: "short" });
  }

  function relative(iso, endIso) {
    const ms = Date.parse(iso) - Date.now();
    const endMs = endIso ? Date.parse(endIso) - Date.now() : ms + 36e5;
    if (endMs < 0) return "ended";
    if (ms <= 0) return "now";
    const mins = Math.round(ms / 60000);
    if (mins < 60) return "in " + mins + " min";
    const hours = Math.floor(mins / 60);
    if (hours < 24) return "in " + hours + " h " + (mins % 60) + " min";
    return "in " + Math.floor(hours / 24) + " d";
  }

  function minutesBetween(a, b) {
    return b ? Math.round((Date.parse(b) - Date.parse(a)) / 60000) : null;
  }

  function badge(text, kind) {
    return h("span", { class: "chip" + (kind ? " " + kind : ""), text: text });
  }

  function select(options, value, onchange, label) {
    const el = h("select", { "aria-label": label, onchange: (e) => onchange(e.target.value) },
      options.map(([v, name]) => h("option", { value: v, text: name })));
    el.value = value;
    return el;
  }

  function pageNav() {
    return h("nav", { class: "pagenav", "aria-label": "Pages" },
      h("a", { href: "#home", text: "Home" }), h("a", { href: "#live", text: "Live" }),
      h("a", { href: "#past", text: "Past sessions" }), h("a", { href: "#settings", text: "Settings" }));
  }

  function fail(view, error) {
    view.append(h("p", { class: "notice warn", role: "alert", text: error.message || String(error) }));
  }

  // ------------------------------------------------------------------ data

  async function loadUpcoming(refresh) {
    try {
      const result = await api("GET", "/api/upcoming" + (refresh ? "?refresh=true" : ""));
      data.upcoming = result.events.filter((e) => relative(e.start, e.end) !== "ended");
      data.errors = result.errors;
    } catch (_) { /* the list is optional */ }
    data.loaded = true;
    renderSide();
  }

  async function loadState() {
    try {
      data.state = await api("GET", "/api/state");
      $("nav-dot").hidden = !data.state.listening;
    } catch (_) { /* offline */ }
  }

  // An interview-mode call writes an answers log and a whole-call transcript under one start time: one session in the list.
  function mergeSessions(list) {
    const transcripts = new Map(list.filter((s) => s.kind === "transcript").map((s) => [s.name, s]));
    const hasAnswers = (name) => list.some((s) => s.kind === "interview" && s.name === name);
    return list.filter((s) => s.kind !== "transcript" || !hasAnswers(s.name)).map((s) => {
      const t = s.kind === "interview" ? transcripts.get(s.name) : null;
      return t ? { ...s, lines: t.count, title: s.title || t.title, interview_id: s.interview_id || t.interview_id } : s;
    });
  }

  async function loadSessions() {
    try {
      data.sessions = mergeSessions(await api("GET", "/api/sessions"));
    } catch (_) { /* optional */ }
  }

  async function loadSettings() {
    data.settings = await api("GET", "/api/settings");
  }

  // ------------------------------------------------------------------ starting a session

  async function startSession(options) {
    try {
      await api("POST", "/api/start", options);
    } catch (error) {
      if (error.status === 409 && /consent/i.test(error.message)) {   // let the live view ask for consent
        location.hash = "#live";
        $("start-button").click();
        return;
      }
      throw error;
    }
    if (window.secondchair) await window.secondchair.refreshState();
    location.hash = "#live";
  }

  function startControls(initial, onChange, rosterHint) {
    const choice = { ...initial };
    const modeButtons = MODES.map(([value, name]) => h("button", {
      type: "button", class: "seg" + (choice.mode === value ? " on" : ""), "aria-pressed": choice.mode === value,
      text: name,
      onclick: () => {
        choice.mode = value;
        modeButtons.forEach((b, i) => {
          b.classList.toggle("on", MODES[i][0] === value);
          b.setAttribute("aria-pressed", MODES[i][0] === value);
        });
        onChange(choice);
      },
    }));
    const language = select(LANGS, choice.language, (v) => { choice.language = v; onChange(choice); }, "Language");
    choice.audio = choice.audio || "system";
    const labels = !!(data.settings && data.settings.speaker_labels);
    const room = h("p", { class: "notice", "data-testid": "room-note",
      text: "Room microphone: this computer's microphone records everyone in the room. Tell them before you start, and keep the microphone close. " +
        (labels ? "Speaker names are added when you press Stop." : "The transcript has no speaker names (Settings: Speaker labels).") });
    choice.roster = choice.roster || "";
    const roster = h("textarea", { rows: "2", "data-testid": "roster", "aria-label": "People in the room",
      placeholder: "People in the room, separated by commas (you are always included)",
      oninput: (e) => { choice.roster = e.target.value; onChange(choice); } });
    roster.value = choice.roster;
    const hint = rosterHint ? h("p", { class: "muted small", "data-testid": "roster-hint", text: rosterHint }) : null;
    const audio = select([["system", "Audio: the call on this computer"], ["mic", "Audio: room microphone (in person)"]], choice.audio,
      (v) => { choice.audio = v; room.hidden = v !== "mic"; roster.hidden = v !== "mic"; if (hint) hint.hidden = v !== "mic"; onChange(choice); }, "Audio source");
    audio.setAttribute("data-testid", "audio-source");
    room.hidden = choice.audio !== "mic";
    roster.hidden = choice.audio !== "mic";
    if (hint) hint.hidden = choice.audio !== "mic";
    return { choice, node: h("div", { class: "controls" }, h("div", { class: "segmented", role: "group", "aria-label": "Mode" }, modeButtons), language, audio, room, roster, hint) };
  }

  // Where the names in "People in the room" on a call page came from, or why the box is empty.
  function roomHint(room) {
    if (!room || !room.count) return null;
    if (!room.names.length) return "Invite has " + room.count + " people; type who is in the room.";
    return (room.source === "calendar" ? "From the calendar invite" : "From the people named for this call") +
      ": edit if someone is missing or not in the room.";
  }

  // The names typed before a room meeting: they go to the speech model and become the roster for speaker labels.
  function rosterNames(text) {
    return String(text || "").split(/[,;\n]/).map((t) => t.trim()).filter(Boolean).slice(0, 20);
  }

  // ------------------------------------------------------------------ pages

  function renderHome() {
    const view = $("view-home");
    view.replaceChildren(pageNav());
    const now = new Date();
    const greeting = now.getHours() < 12 ? "Good morning" : now.getHours() < 18 ? "Good afternoon" : "Good evening";
    const todays = data.upcoming.filter((e) => new Date(e.start).toDateString() === now.toDateString());
    const next = data.upcoming.find((e) => Date.parse(e.start) > Date.now());
    view.append(
      h("h1", { class: "greeting", text: greeting }),
      h("p", { class: "date", text: now.toLocaleDateString([], { weekday: "long", month: "long", day: "numeric" }) }),
      h("p", { class: "chips" },
        badge(todays.length === 1 ? "1 call today" : todays.length + " calls today"),
        next ? badge("Next " + relative(next.start, next.end), "ok") : null),
    );

    const language = (data.settings && data.settings.default_language) || "en";
    // the choice survives the page drawing itself again (every minute, and when the calendar arrives)
    data.quick = data.quick || { mode: "interview", language: language };
    const start = startControls(data.quick, (c) => { data.quick = { ...c }; });
    const go = h("button", { type: "button", class: "btn primary", text: "Start listening" });
    const message = h("p", { class: "notice warn", role: "alert", hidden: true });
    go.addEventListener("click", async () => {
      go.disabled = true;
      message.hidden = true;
      try {
        await startSession({ mode: start.choice.mode, language: start.choice.language, vocabulary: [], audio: start.choice.audio,
          roster: start.choice.audio === "mic" ? rosterNames(start.choice.roster) : [] });
      } catch (error) {
        message.textContent = error.message;
        message.hidden = false;
      } finally {
        go.disabled = false;
      }
    });
    view.append(h("section", { class: "panel" }, h("h2", { class: "sub", text: "Quick start" }), start.node, go, message));

    view.append(h("h2", { class: "sub", text: "Upcoming" }));
    if (data.upcoming.length === 0) {
      view.append(h("p", { class: "muted" }, "Nothing scheduled. ", h("a", { href: "#settings", text: "Add a calendar link" }), " to see your calls here."));
    } else {
      view.append(h("ul", { class: "cards" }, data.upcoming.slice(0, 8).map(callRow)));
    }
    data.errors.forEach((e) => view.append(h("p", { class: "notice warn", text: "Calendar " + e.name + ": " + e.error })));
    view.append(h("button", { type: "button", class: "btn ghost", text: "Refresh calendar", onclick: async () => { await loadUpcoming(true); renderHome(); } }));
    view.append(addCallPanel(language));

    view.append(h("h2", { class: "sub", text: "Past sessions" }));
    if (data.sessions.length === 0) view.append(h("p", { class: "muted", text: "No sessions yet." }));
    else {
      view.append(h("ul", { class: "cards" }, data.sessions.filter((it) => it.count >= 5 || it.title).slice(0, 4).map(sessionRow)));
      view.append(h("a", { class: "more", href: "#past", text: "See all (" + data.sessions.length + ")" }));
    }
  }

  // A call without a calendar: works for everyone, with or without a pipeline system.
  function addCallPanel(defaultLanguage) {
    const field = { title: "", start: "", language: defaultLanguage, interviewers: "", technical: "", note: "" };
    const text = (key, label, props) => h("input", { type: "text", maxlength: "300", "aria-label": label, placeholder: label,
      oninput: (e) => { field[key] = e.target.value; }, ...props });
    const when = h("input", { type: "datetime-local", "aria-label": "Start", oninput: (e) => { field.start = e.target.value; } });
    const technical = select([["", "Technical? Not said"], ["true", "Technical"], ["false", "Not technical"]], "", (v) => { field.technical = v; }, "Technical");
    const language = select(LANGS, field.language, (v) => { field.language = v; }, "Language");
    const message = h("p", { class: "notice warn", role: "alert", hidden: true });
    const save = h("button", { type: "button", class: "btn", text: "Add call", onclick: async () => {
      message.hidden = true;
      try {
        if (!field.title.trim() || !field.start) throw new Error("A title and a start time are needed.");
        await api("POST", "/api/calls", {
          title: field.title.trim(), start: field.start, language: field.language, url: field.url || null,
          interviewers: field.interviewers.trim() || null, note: field.note.trim() || null,
          technical: field.technical === "" ? null : field.technical === "true" });
        await loadUpcoming(true);
        renderHome();
      } catch (error) {
        message.textContent = error.message;
        message.hidden = false;
      }
    } });
    return h("details", { class: "panel" }, h("summary", { text: "Add a call" }),
      text("title", "Title, for example Call with Acme"), when,
      text("url", "Meeting link (optional)", { maxlength: "600" }),
      text("interviewers", "Who is on the call (names help the speech model)"),
      h("div", { class: "controls" }, language, technical),
      text("note", "Notes (optional)"),
      save, message);
  }

  // The icon of a call: the company's logo when the server found one (setting "Company logos"), else coloured initials
  // of the company drawn here. The company comes from the server (the pipeline's field, else the title before the colon).
  function avatar(event) {
    const name = event.company || null;
    const words = (name || "").replace(/[^\p{L}\p{N} ]/gu, " ").split(/\s+/).filter(Boolean);
    const initials = words.length > 1 ? words[0][0] + words[1][0] : (words[0] || "").slice(0, 2);
    let hue = 0;
    for (const ch of name || "") hue = (hue * 31 + ch.charCodeAt(0)) % 360;
    const badge = h("span", { class: "row-avatar" + (name ? "" : " plain"), "aria-hidden": "true", "data-testid": "call-avatar",
      text: name ? initials.toUpperCase() : "•" });
    if (name) badge.style.setProperty("--h", String(hue));      // set through the CSSOM: the page's CSP has no inline style attributes
    if (event.logo) {
      const img = h("img", { src: event.logo, alt: "", "data-testid": "call-logo" });
      img.addEventListener("load", () => { badge.textContent = ""; badge.classList.add("logo"); badge.append(img); });
      // nothing is added on an error: the initials stay
    }
    return badge;
  }

  function callRow(event) {
    const minutes = minutesBetween(event.start, event.end);
    return h("li", {}, h("a", { class: "row-card has-avatar", href: "#call/" + encodeURIComponent(event.id) },
      avatar(event),
      h("span", { class: "row-body" },
      h("span", { class: "row-title", text: event.title }),
      h("span", { class: "row-meta" },
        dayLabel(event.start) + " " + clock(event.start) + (minutes ? " · " + minutes + " min" : "") + " · " + relative(event.start, event.end)),
      event.detail ? h("span", { class: "row-meta", text: event.detail }) : null,
      h("span", { class: "row-chips" }, event.source === "pipeline" ? badge("Pipeline") : null, event.source === "manual" ? badge("This device only") : null, event.source === "shared" ? badge(event.namespace ? "Shared · " + event.namespace : "Shared") : null, event.platform ? badge(event.platform) : null, event.technical === false ? badge("Not technical") : null, event.process ? badge(event.process) : null, badge(event.suggested_mode === "interview" ? "Interview" : "Transcribe")))));
  }

  const LANG_NAMES = { en: "English", de: "German", it: "Italian" };

  // One past session: which call it was (the linked one, or the one it probably was), the company's icon, how long,
  // in which language. The name you gave it wins over the call's.
  function sessionRow(item) {
    const when = new Date(item.started);
    const stamp = when.toLocaleDateString([], { day: "numeric", month: "short" }) + " " + clock(item.started);
    const kindLabel = item.kind === "interview" ? "Interview" : "Transcript";
    const facts = [stamp, item.minutes ? item.minutes + " min" : null, (item.languages || []).map((l) => LANG_NAMES[l] || l).join(", ") || null,
      item.kind === "interview" ? item.count + " answers" + (item.average !== null ? " · avg " + item.average : "") + (item.lines ? " · " + item.lines + " lines" : "") : item.count + " lines"]
      .filter(Boolean).join(" · ");
    const chip = item.interview_id ? badge("Linked to a pipeline call")
      : item.suggested && item.call_title ? badge("Probably this call") : null;
    return h("li", {}, h("a", { class: "row-card has-avatar", href: "#session/" + item.kind + "/" + item.name },
      avatar({ company: item.company || null, logo: item.logo || null }),
      h("span", { class: "row-body" },
        h("span", { class: "row-title", text: item.title || item.call_title || kindLabel + " · " + stamp }),
        item.title && item.call_title ? h("span", { class: "row-meta", text: item.call_title }) : null,
        h("span", { class: "row-meta", text: facts }),
        chip ? h("span", { class: "row-chips" }, chip) : null)));
  }

  function renderCall(id) {
    const view = $("view-call");
    view.replaceChildren(pageNav());
    const event = data.upcoming.find((e) => e.id === id);
    if (!event) {
      view.append(h("p", { class: "muted", text: data.loaded ? "This call is no longer in the list." : "Loading…" }), h("a", { href: "#home", text: "Back to Home" }));
      return;
    }
    const saved = store("sc.call." + id) || {};
    const choice = {
      mode: saved.mode || event.suggested_mode || "interview",
      language: saved.language || event.language || "en",
      vocabulary: saved.vocabulary !== undefined ? saved.vocabulary : (event.vocabulary || []).join(", "),
      notes: saved.notes || "",
      audio: saved.audio || "system",        // kept like the Home choice, so a redraw does not switch back to the call audio
      // who is in the room: the invite's names until the user types or removes any (then their text is kept)
      roster: saved.roster !== undefined ? saved.roster : ((event.room && event.room.names) || []).join(", "),
    };
    let screenshots = false;       // never remembered: it is chosen again for every call
    const remember = () => store("sc.call." + id, choice);
    const minutes = minutesBetween(event.start, event.end);
    const controls = startControls(choice, (c) => { choice.mode = c.mode; choice.language = c.language; choice.audio = c.audio; choice.roster = c.roster; remember(); }, roomHint(event.room));
    const vocabulary = h("textarea", { rows: "2", placeholder: "Names and terms to help the speech model, separated by commas", "aria-label": "Vocabulary",
      oninput: (e) => { choice.vocabulary = e.target.value; remember(); } });
    vocabulary.value = choice.vocabulary;
    const notes = h("textarea", { rows: "3", placeholder: "What do you want from this call?", "aria-label": "Notes",
      oninput: (e) => { choice.notes = e.target.value; remember(); } });
    notes.value = choice.notes;
    const shots = h("input", { type: "checkbox", "data-testid": "call-screenshots", onchange: (e) => { screenshots = e.target.checked; } });
    const shotsLabel = h("label", { class: "check" }, shots,
      " Take 5 screenshots of my whole screen during this call (kept on this computer; they show the other person and anything shared, so tell them)");
    const message = h("p", { class: "notice warn", role: "alert", hidden: true });

    const begin = async (join) => {
      message.hidden = true;
      if (join && event.url) window.open(event.url, "_blank", "noopener,noreferrer");
      const terms = choice.vocabulary.split(/[,\n]/).map((t) => t.trim()).filter(Boolean);
      try {
        await startSession({ mode: choice.mode, language: choice.language, audio: controls.choice.audio, vocabulary: terms, interview_id: event.interview_id || null, interview_title: event.interview_id ? event.title : null, call_title: event.interview_id ? null : event.title,
          screenshots, planned_minutes: minutes || null, roster: controls.choice.audio === "mic" ? rosterNames(controls.choice.roster) : [] });
      } catch (error) {
        message.textContent = error.message;
        message.hidden = false;
      }
    };

    const copy = h("button", { type: "button", class: "btn ghost", text: "Copy link", onclick: async () => {
      try {
        await navigator.clipboard.writeText(event.url);
        copy.textContent = "Copied";
      } catch (_) {
        copy.textContent = "Select the link below";
      }
    } });

    view.append(...[
      h("h1", { class: "greeting", text: event.title }),
      h("p", { class: "chips" }, badge(relative(event.start, event.end), "ok"), minutes ? badge(minutes + " min") : null, event.platform ? badge(event.platform) : null),
      h("div", { class: "actions" },
        event.url ? h("button", { type: "button", class: "btn primary", text: "Join & start", onclick: () => begin(true) }) : null,
        h("button", { type: "button", class: event.url ? "btn" : "btn primary", text: "Start without joining", onclick: () => begin(false) }),
        event.url ? copy : null),
      message,
      event.technical === false ? h("p", { class: "notice", text: "This is not a technical call. Answers appear for anything that sounds like a question; use the ask box to type your own." }) : null,
      h("section", { class: "panel" }, h("h2", { class: "sub", text: "How to listen" }), controls.node, vocabulary, notes, shotsLabel),
      h("section", { class: "panel facts" },
        h("dl", {},
          h("dt", { text: "When" }), h("dd", { text: dayLabel(event.start) + " · " + clock(event.start) + (event.end ? " – " + clock(event.end) : "") }),
          event.url ? [h("dt", { text: "Where" }), h("dd", {}, h("a", { href: event.url, target: "_blank", rel: "noopener noreferrer", text: event.url }))] : null,
          event.attendees && event.attendees.length ? [h("dt", { text: "Attendees" }), h("dd", { text: event.attendees.join(", ") })] : null,
          event.interviewers && event.interviewers.length ? [h("dt", { text: "Interviewers" }), h("dd", { text: event.interviewers.join(", ") })] : null,
          event.description ? [h("dt", { text: "Description" }), h("dd", {}, markdown(event.description))] : null)),
      event.source === "manual" || event.source === "shared" ? h("button", { type: "button", class: "btn ghost", text: "Remove this call", onclick: async () => {
        await api("DELETE", "/api/calls/" + encodeURIComponent(event.id));
        await loadUpcoming(true);
        location.hash = "#home";
      } }) : null,
      h("p", { class: "muted small", text: "Use secondchair only where recording, transcription and AI assistance are permitted for everyone on the call." }),
    ].filter(Boolean));
  }

  function renderPast() {
    const view = $("view-past");
    view.replaceChildren(pageNav(), h("h1", { class: "greeting", text: "Past sessions" }));
    if (data.sessions.length === 0) view.append(h("p", { class: "muted", text: "Sessions you run are listed here." }));
    else view.append(h("ul", { class: "cards" }, data.sessions.map(sessionRow)));
  }

  // Only when a pipeline system is defined (the server answers 404 otherwise and nothing is shown).
  async function renderInterviewLink(panel, kind, name) {
    const base = "/api/sessions/" + encodeURIComponent(kind) + "/" + encodeURIComponent(name);
    let info;
    try {
      info = await api("GET", base + "/interview");
    } catch (error) {
      if (!/no pipeline system/.test(error.message)) {   // defined but not answering: say so; not defined: show nothing
        panel.hidden = false;
        panel.replaceChildren(h("h2", { class: "sub", text: "Pipeline" }), h("p", { class: "muted", text: error.message }));
      }
      return;
    }
    panel.hidden = false;
    const refresh = () => renderInterviewLink(panel, kind, name);
    const link = async (id) => {
      try {
        await api("PUT", base + "/interview", { interview_id: id });
        refresh();
      } catch (error) {
        panel.append(h("p", { class: "error", text: error.message }));
      }
    };
    const head = h("h2", { class: "sub", text: "Interview in the pipeline" });
    if (!info.linked) {
      panel.replaceChildren(head, info.candidates.length
        ? h("ul", { class: "cards" }, info.candidates.map((c) => h("li", {}, h("span", { class: "row-card" },
            h("span", { class: "row-title", text: c.title || c.id }),
            h("span", { class: "row-meta", text: [c.round ? "round " + c.round : "", c.kind, c.status].filter(Boolean).join(" · ") }),
            h("button", { type: "button", class: "btn", text: "Link", onclick: () => link(c.id) })))))
        : h("p", { class: "muted", text: "No interview in the pipeline around this time." }));
      return;
    }
    const i = info.linked;
    const well = h("textarea", { rows: "4", maxlength: "2000", "aria-label": "What went well" });
    const wrong = h("textarea", { rows: "4", maxlength: "2000", "aria-label": "What went wrong" });
    well.value = i.went_well || "";
    wrong.value = i.went_wrong || "";
    const outcome = select([["", "Outcome: leave as is"], ["next_round", "Next round"], ["pending", "Waiting for them"], ["rejected", "Rejected"], ["withdrawn_by_me", "I withdrew"]], "", () => {}, "Outcome");
    const nextStep = h("input", { type: "text", maxlength: "300", "aria-label": "Next step", placeholder: "Next step (optional)" });
    nextStep.value = i.next_step || "";
    const note = h("p", { class: "muted small", text: "Only these texts, the outcome and the next step are sent to the pipeline, never the questions or answers of the session." });
    const save = h("button", { type: "button", class: "btn", text: "Save to pipeline", onclick: async () => {
      try {
        await api("POST", base + "/debrief", { went_well: well.value, went_wrong: wrong.value,
          outcome: outcome.value || null, next_step: outcome.value || nextStep.value ? nextStep.value : null });
        note.textContent = "Saved to the pipeline.";
      } catch (error) {
        note.textContent = error.message;
      }
    } });
    const f = info.facts;
    panel.replaceChildren(head,
      h("p", {}, h("strong", { text: i.title || i.id }), " ", [i.round ? "round " + i.round : "", i.kind, i.status, i.outcome].filter(Boolean).map((t) => badge(t))),
      i.interviewers ? h("p", { class: "muted small", text: "With " + i.interviewers }) : null,
      f ? h("p", { class: "muted small", text: f.answers + " answers (" + f.live + " live, " + f.prepared + " prepared), " + f.clarifications + " clarifications, " + f.slow + " slow" + (f.minutes ? ", " + f.minutes + " min" : "") }) : null,
      h("label", { class: "small", text: "What went well" }), well,
      h("label", { class: "small", text: "What went wrong" }), wrong,
      outcome, nextStep,
      h("div", { class: "row-chips" }, save, h("button", { type: "button", class: "btn ghost", text: "Unlink", onclick: () => link(null) })), note);
  }

  // The session's name with a Rename button; saving an empty name goes back to the default one.
  function titleBar(kind, name, title, label) {
    const bar = h("div", { class: "title-bar" });
    const show = () => {
      bar.replaceChildren(
        h("h1", { class: "greeting", text: title || label }),
        h("button", { type: "button", class: "btn ghost", text: "Rename", onclick: edit }));
    };
    const edit = () => {
      const input = h("input", { type: "text", maxlength: "80", value: title || "", placeholder: label, "aria-label": "Session name" });
      const save = async () => {
        try {
          const res = await api("PUT", "/api/sessions/" + encodeURIComponent(kind) + "/" + encodeURIComponent(name) + "/title", { title: input.value });
          title = res.title;
          const known = data.sessions.find((s) => s.kind === kind && s.name === name);
          if (known) known.title = title;
          show();
        } catch (error) {
          input.setCustomValidity(error.message);
          input.reportValidity();
        }
      };
      input.addEventListener("keydown", (e) => {
        if (e.key === "Enter") save();
        if (e.key === "Escape") show();
      });
      input.addEventListener("input", () => input.setCustomValidity(""));
      bar.replaceChildren(input,
        h("button", { type: "button", class: "btn", text: "Save", onclick: save }),
        h("button", { type: "button", class: "btn ghost", text: "Cancel", onclick: show }));
      input.focus();
      input.select();
    };
    show();
    return bar;
  }

  // The whole-call transcript of an interview-mode session, opened on demand under its answers.
  function transcriptSection(name, count) {
    const body = h("ul", { class: "lines" });
    const box = h("details", { class: "panel", "data-testid": "session-transcript" }, h("summary", { text: "Transcript · " + count + " lines" }), body);
    let loaded = false;
    box.addEventListener("toggle", async () => {
      if (!box.open || loaded) return;
      loaded = true;
      try {
        const detail = await api("GET", "/api/sessions/transcript/" + encodeURIComponent(name));
        body.replaceChildren(...detail.lines.map((line) => h("li", {}, h("time", { text: line.at ? clock(line.at) : "" }), " ",
          line.speaker ? h("strong", { text: line.speaker + ": " }) : null, line.text)));
      } catch (error) {
        loaded = false;
        body.replaceChildren(h("li", { class: "muted", text: error.message }));
      }
    });
    return box;
  }

  async function renderSession(kind, name) {
    const view = $("view-session");
    view.replaceChildren(pageNav(), h("a", { class: "more", href: "#past", text: "← Past sessions" }));
    let detail;
    try {
      detail = await api("GET", "/api/sessions/" + encodeURIComponent(kind) + "/" + encodeURIComponent(name));
    } catch (error) {
      fail(view, error);
      return;
    }
    const label = (kind === "interview" ? "Interview" : "Call transcript") + " · " + new Date(detail.started).toLocaleString([], { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
    view.append(titleBar(kind, name, detail.title, label));
    if (detail.title) view.append(h("p", { class: "muted small", text: label }));
    const pipelinePanel = h("section", { class: "panel", hidden: true });
    view.append(pipelinePanel);
    renderInterviewLink(pipelinePanel, kind, name);
    if (kind === "interview") {
      if (detail.answers.length === 0) view.append(h("p", { class: "muted", text: "No answers in this session." }));
      view.append(h("ol", { class: "answers" }, detail.answers.map(answerCard)));
      const merged = data.sessions.find((s) => s.kind === "interview" && s.name === name);
      if (merged && merged.lines) view.append(transcriptSection(name, merged.lines));
    } else {
      const labelled = detail.lines.some((line) => typeof line.speaker === "string");
      const speakersPanel = h("section", { class: "panel", hidden: !labelled, "data-testid": "speakers" });
      const lines = h("ul", { class: "lines" });
      view.append(speakersPanel, lines);
      const draw = (colours) => lines.replaceChildren(...detail.lines.map((line) => h("li", {},
        h("time", { text: line.at ? clock(line.at) : "" }), " ",
        line.speaker ? h("strong", { class: "speaker" + (line.speaker in colours ? " spk-" + colours[line.speaker] : " muted"),
          text: line.speaker + ": " }) : null,
        line.text)));
      draw({});
      if (labelled) renderSpeakers(speakersPanel, name, async (colours) => {
        detail = await api("GET", "/api/sessions/transcript/" + encodeURIComponent(name));
        draw(colours);
      }, draw);
    }
  }

  // Who was there, with colours; a speaker the tool could not name shows two or three of their sentences (text, no
  // audio) and can be named from the roster. Renaming rewrites the labels in the stored transcript.
  async function renderSpeakers(panel, name, onRenamed, draw) {
    let info;
    try {
      info = await api("GET", "/api/sessions/transcript/" + encodeURIComponent(name) + "/speakers");
    } catch (_) {
      panel.hidden = true;
      return;
    }
    const colours = Object.fromEntries(info.speakers.filter((p) => p.heard).map((p) => [p.name, p.colour]));
    draw(colours);
    const heard = info.speakers.filter((p) => p.heard);
    const missing = info.speakers.filter((p) => !p.heard).map((p) => p.name);
    const rows = heard.map((p) => {
      const input = h("input", { type: "text", maxlength: "60", list: "roster-" + name, "aria-label": "New name for " + p.name, placeholder: "Name" });
      const rename = h("button", { type: "button", class: "btn ghost", text: "Rename", onclick: async () => {
        if (!input.value.trim()) return;
        await api("PUT", "/api/sessions/transcript/" + encodeURIComponent(name) + "/speakers", { old: p.name, new: input.value.trim() });
        await onRenamed(colours);
        renderSpeakers(panel, name, onRenamed, draw);
      } });
      const samples = (info.samples[p.name] || []).map((t) => h("li", { class: "muted small", text: "\u201c" + t + "\u201d" }));
      return h("li", { class: "setting-row" },
        h("span", {}, h("strong", { class: "speaker spk-" + p.colour, text: p.name }), " ", h("span", { class: "muted", text: Math.round(p.seconds / 60 * 10) / 10 + " min" }),
          /^Speaker \d+$/.test(p.name) ? h("ul", { class: "plain" }, samples) : null),
        h("span", {}, input, rename));
    });
    panel.replaceChildren(...[
      h("h2", { class: "sub", text: "Who was there" }),
      h("datalist", { id: "roster-" + name }, info.roster.map((n) => h("option", { value: n }))),
      h("ul", { class: "plain" }, rows),
      missing.length ? h("p", { class: "muted small", text: "Not heard: " + missing.join(", ") }) : null,
      info.unclear_s ? h("p", { class: "muted small", text: Math.round(info.unclear_s) + " s marked unclear (overlapping or distant speech)" }) : null,
    ].filter(Boolean));       // replaceChildren turns a null into the text "null"
    panel.hidden = false;
  }

  function answerCard(a) {
    const parts = a.answer || {};
    const bullets = parts.bullet || parts.bullets || [];
    const ms = a.timings && a.timings.headline_shown;
    const rating = a.rating;
    return h("li", { class: "answer" },
      h("p", { class: "q", text: a.question }),
      h("p", { class: "hl", text: parts.headline || "(no answer)" }),
      h("ul", {}, (Array.isArray(bullets) ? bullets : []).map((b) => h("li", { text: String(b).replace(/\*\*/g, "") }))),
      h("p", { class: "row-chips" },
        badge(a.source === "prepared" ? "KB" : "live" + (a.model ? " · " + a.model : "")),
        ms ? badge("headline " + (ms / 1000).toFixed(1) + " s") : null,
        a.language ? badge(String(a.language).toUpperCase()) : null,
        rating && rating.score ? badge("rated " + rating.score + "/5", "ok") : null,
        rating ? rating.tags.map((t) => badge(t, "warn")) : null));
  }

  async function renderSettings() {
    const view = $("view-settings");
    view.replaceChildren(pageNav(), h("h1", { class: "greeting", text: "Settings" }));
    try {
      await loadSettings();
      await loadState();
    } catch (error) {
      fail(view, error);
      return;
    }
    const url = h("input", { type: "url", autocomplete: "off", spellcheck: "false", placeholder: "https:// or webcal:// link to your calendar feed", "aria-label": "Calendar link" });
    const name = h("input", { type: "text", maxlength: "60", placeholder: "Name (optional)", "aria-label": "Calendar name" });
    const message = h("p", { class: "notice warn", role: "alert", hidden: true });
    const add = h("button", { type: "button", class: "btn", text: "Add calendar", onclick: async () => {
      message.hidden = true;
      try {
        data.settings = await api("POST", "/api/settings/calendars", { url: url.value.trim(), name: name.value.trim() || null });
        url.value = "";
        name.value = "";
        await loadUpcoming(true);
        renderSettings();
      } catch (error) {
        message.textContent = error.message;
        message.hidden = false;
      }
    } });
    const calendars = data.settings.calendars.map((c) => h("li", { class: "setting-row" },
      h("span", {}, h("strong", { text: c.name }), " ", h("span", { class: "muted", text: c.masked })),
      h("button", { type: "button", class: "btn ghost", text: "Remove", onclick: async () => {
        data.settings = await api("DELETE", "/api/settings/calendars/" + encodeURIComponent(c.id));
        await loadUpcoming(true);
        renderSettings();
      } })));
    const ratingBox = h("input", { type: "checkbox", "aria-label": "Show the rating bar", onchange: (e) => store("sc.rating", e.target.checked ? "on" : "off") });
    ratingBox.checked = store("sc.rating") === "on";
    const uploadBox = h("input", { type: "checkbox", "aria-label": "Send the call transcript to the pipeline system", "data-testid": "upload-transcripts",
      onchange: async (e) => { data.settings = await api("POST", "/api/settings", { upload_transcripts: e.target.checked }); } });
    uploadBox.checked = !!(data.settings && data.settings.upload_transcripts);
    const logoBox = h("input", { type: "checkbox", "aria-label": "Show company logos", "data-testid": "company-logos",
      onchange: async (e) => { data.settings = await api("POST", "/api/settings", { company_logos: e.target.checked }); await loadUpcoming(true); } });
    logoBox.checked = !!(data.settings && data.settings.company_logos);
    const domainRows = Object.entries((data.settings && data.settings.company_domains) || {}).map(([word, domain]) => h("li", { class: "setting-row" },
      h("span", {}, h("strong", { text: word }), " ", h("span", { class: "muted", text: domain })),
      h("button", { type: "button", class: "btn ghost", text: "Remove", onclick: async () => {
        data.settings = await api("DELETE", "/api/settings/company-domains/" + encodeURIComponent(word));
        await loadUpcoming(true);
        renderSettings();
      } })));
    const domainCompany = h("input", { type: "text", maxlength: "80", "aria-label": "Company", placeholder: "Company, for example Acme" });
    const domainSite = h("input", { type: "text", maxlength: "200", "aria-label": "Website", placeholder: "Website, for example acme.com" });
    const domainMessage = h("p", { class: "notice warn", role: "alert", hidden: true });
    const domainAdd = h("button", { type: "button", class: "btn", text: "Add website", onclick: async () => {
      domainMessage.hidden = true;
      try {
        data.settings = await api("POST", "/api/settings/company-domains", { company: domainCompany.value, domain: domainSite.value });
        await loadUpcoming(true);
        renderSettings();
      } catch (error) {
        domainMessage.textContent = error.message;
        domainMessage.hidden = false;
      }
    } });
    const preparedBox = h("input", { type: "checkbox", "aria-label": "Prepared answers only", "data-testid": "prepared-only",
      onchange: async (e) => { data.settings = await api("POST", "/api/settings", { prepared_only: e.target.checked }); renderSettings(); } });
    preparedBox.checked = !!(data.settings && data.settings.prepared_only);
    const labelsBox = h("input", { type: "checkbox", "aria-label": "Label who said what in room meetings", "data-testid": "speaker-labels",
      onchange: async (e) => { data.settings = await api("POST", "/api/settings", { speaker_labels: e.target.checked }); renderSettings(); } });
    labelsBox.checked = !!(data.settings && data.settings.speaker_labels);
    const myName = h("input", { type: "text", maxlength: "60", "aria-label": "Your name in transcripts", placeholder: "Your name (default: Me)",
      onchange: async (e) => { data.settings = await api("POST", "/api/settings", { my_name: e.target.value }); } });
    myName.value = (data.settings && data.settings.my_name) || "";
    const voicePanel = h("div", {});
    const drawVoice = async () => {
      let voice = { enrolled: false, available: false };
      try { voice = await api("GET", "/api/voice"); } catch (_) { /* optional */ }
      const note = h("p", { class: "muted small", role: "status" });
      const enrol = h("button", { type: "button", class: "btn", text: voice.enrolled ? "Enrol again" : "Enrol my voice", disabled: !voice.available, onclick: async () => {
        enrol.disabled = true;
        note.textContent = "Recording 20 seconds: read the text below aloud\u2026";
        try {
          await api("POST", "/api/voice/enroll", { seconds: 20 });
        } catch (error) {
          note.textContent = error.message;
          enrol.disabled = false;
          return;
        }
        drawVoice();
      } });
      const remove = h("button", { type: "button", class: "btn ghost", text: "Delete my voice profile", hidden: !voice.enrolled, "data-testid": "voice-delete",
        onclick: async () => { await api("DELETE", "/api/voice"); drawVoice(); } });
      voicePanel.replaceChildren(
        h("p", {}, voice.enrolled ? "Your voice is enrolled" + (voice.at ? " (" + new Date(voice.at).toLocaleDateString() + ")" : "") + "." : "Your voice is not enrolled: your own lines show as a numbered speaker until you name them."),
        voice.available ? null : h("p", { class: "notice warn", text: voice.problem || "Speaker labels are not available here." }),
        h("div", { class: "form-row" }, enrol, remove),
        h("p", { class: "muted small", text: "Text to read: \u201cThe quick brown fox jumps over the lazy dog. I am reading this short text so the tool can learn my voice. It keeps only a list of numbers, never the recording.\u201d" }),
        note);
    };
    drawVoice();
    const state = data.state || {};
    view.append(
      h("section", { class: "panel" }, h("h2", { class: "sub", text: "Calendars" }),
        calendars.length ? h("ul", { class: "plain" }, calendars) : h("p", { class: "muted", text: "No calendar added yet." }),
        h("div", { class: "form-row" }, name, url, add), message,
        h("p", { class: "muted small", text: "Paste the private iCal link: in Google Calendar it is called \"Secret address in iCal format\" (Settings of the calendar). Outlook and Teams calendars can publish an ICS link too. The link is stored only on this machine and shown masked." })),
      h("section", { class: "panel" }, h("h2", { class: "sub", text: "Defaults" }),
        h("label", { class: "form-row" }, "Language ", select(LANGS, data.settings.default_language, async (v) => {
          data.settings = await api("POST", "/api/settings", { default_language: v });
        }, "Default language"))),
      h("section", { class: "panel" }, h("h2", { class: "sub", text: "Live answers" }),
        h("label", { class: "form-row" }, preparedBox, " Prepared answers only (nothing goes to a model)"),
        h("p", { class: "muted small", text: "Off by default. Normally a question without a confident match in the built-in knowledge base goes to Claude through your own login. With this on, no question text leaves this computer: a question without a prepared answer just shows a note. Takes effect at the next Start." })),
      h("section", { class: "panel" }, h("h2", { class: "sub", text: "Call transcripts" }),
        h("label", { class: "form-row" }, uploadBox, " Send the transcript to the pipeline system when a call ends"),
        h("p", { class: "muted small", text: "Off by default. Only for a call linked to a pipeline interview, and only the transcript of the whole call (what both sides said), not the questions or answers. The pipeline keeps it for 90 days so your other Claude sessions can read it. Tell the people on the call that it is transcribed and stored. The copy on this machine stays." })),
      h("section", { class: "panel" }, h("h2", { class: "sub", text: "Speaker labels (room meetings)" }),
        h("label", { class: "form-row" }, labelsBox, " Label who said what when a room meeting stops"),
        h("p", { class: "muted small", text: "Off by default. A small speaker model (about 40 MB) is downloaded once, the first time it is used; after that nothing goes over the network and the audio never leaves this computer. Other people's voices are never stored: they are compared only during the meeting and named afterwards from the names you typed." }),
        h("label", { class: "form-row" }, "Your name ", myName),
        voicePanel,
        h("p", { class: "muted small", text: "Your voice profile is a list of numbers (no recording), kept only on this computer in ~/.config/secondchair/voiceprint.json, and only for your own voice. Delete it any time." })),
      h("section", { class: "panel" }, h("h2", { class: "sub", text: "Company logos" }),
        h("label", { class: "form-row" }, logoBox, " Show each company's logo in the call list"),
        h("p", { class: "muted small", text: "Off by default. The logo is fetched once from the company's own website and kept on this machine; no logo or favicon service is asked. That site can see a request from this connection. A company's website is never guessed: a few are built in, and you can add more below. Without a known website you see the company's initials." }),
        domainRows.length ? h("ul", { class: "plain" }, domainRows) : null,
        h("div", { class: "form-row" }, domainCompany, domainSite, domainAdd), domainMessage),
      h("section", { class: "panel" }, h("h2", { class: "sub", text: "Practice" }),
        h("label", { class: "form-row" }, ratingBox, " Show the rating bar under each answer"),
        h("p", { class: "muted small", text: "Ratings and tags go into the session log and help tune the tool. Leave this off in real interviews." })),
      h("section", { class: "panel" }, h("h2", { class: "sub", text: "This session" }),
        h("dl", {},
          h("dt", { text: "API key" }), h("dd", { text: state.api_key || "unknown" }),
          h("dt", { text: "Model" }), h("dd", { text: state.model || "unknown" }),
          h("dt", { text: "Mode" }), h("dd", { text: state.mode || "unknown" })),
        h("p", { class: "muted small", text: "The API key is used only for live interview answers. Model, key and folders are set when the server starts (see the README)." })),
    );
  }

  // ------------------------------------------------------------------ sidebar and router

  function renderSide() {
    const list = $("side-upcoming");
    list.replaceChildren(...data.upcoming.slice(0, 5).map((e) => h("li", {},
      h("a", { href: "#call/" + encodeURIComponent(e.id) },
        h("span", { class: "side-title", text: e.title }), h("span", { class: "side-meta", text: relative(e.start, e.end) })))));
    if (data.upcoming.length === 0) list.append(h("li", { class: "muted small", text: data.loaded ? "Nothing scheduled" : "Loading…" }));
  }

  function current() {
    const parts = location.hash.replace(/^#/, "").split("/").map(decodeURIComponent);
    const name = VIEWS.includes(parts[0]) ? parts[0] : "home";
    return { name: name, parts: parts };
  }

  async function route() {
    const { name, parts } = current();
    VIEWS.forEach((v) => { $("view-" + v).hidden = v !== name; });
    document.querySelectorAll("[data-nav]").forEach((a) => {
      const active = a.dataset.nav === name || (name === "session" && a.dataset.nav === "past") || (name === "call" && a.dataset.nav === "home");
      if (active) a.setAttribute("aria-current", "page");
      else a.removeAttribute("aria-current");
    });
    document.body.dataset.view = name;
    if (name === "home") { await Promise.all([loadSessions(), loadSettings().catch(() => {})]); renderHome(); }
    else if (name === "call") renderCall(parts[1]);
    else if (name === "past") { await loadSessions(); renderPast(); }
    else if (name === "session") await renderSession(parts[1], parts[2]);
    else if (name === "settings") await renderSettings();
  }

  window.addEventListener("hashchange", route);
  route();
  loadUpcoming(false).then(() => { if (["home", "call"].includes(current().name)) route(); });
  loadState();
  setInterval(loadState, 15000);
  setInterval(() => { renderSide(); if (current().name === "home") renderHome(); }, 60000);
  setInterval(() => loadUpcoming(false), 300000);
})();
