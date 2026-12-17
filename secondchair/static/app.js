"use strict";

// secondchair dashboard. Vanilla JS, no framework, no external assets.
// Events arrive over /ws (snapshot first, then live). Server text is never put in innerHTML.
(function () {
  const STAGES = ["stt_done", "gate_done", "lookup_done", "first_token", "headline_shown", "answer_done"];
  const TARGET_MS = { headline_shown: 2000, answer_done: 4000 };
  const HISTORY_MAX = 50;
  const EARLIER_MAX = 3;

  const $ = (id) => document.getElementById(id);

  // The rating bar is for practice runs; off by default so it stays out of the way in real interviews (Settings).
  function ratingEnabled() {
    try { return JSON.parse(localStorage.getItem("sc.rating") || "null") === "on"; } catch (_) { return false; }
  }

  const els = {
    language: $("language"),
    purpose: $("purpose"),
    connection: $("connection"),
    listening: $("listening"),
    cost: $("cost"),
    shots: $("shots"),
    callBadge: $("call-badge"),
    uploadBadge: $("upload-badge"),
    start: $("start-button"),
    stop: $("stop-button"),
    historyToggle: $("history-toggle"),
    drawer: $("history-drawer"),
    drawerClose: $("history-close"),
    historyList: $("history-list"),
    earlier: $("earlier"),
    question: $("question-text"),
    meta: $("answer-meta"),
    follow: $("follow"),
    followQuestion: $("follow-question"),
    followMeta: $("follow-meta"),
    followHeadline: $("follow-headline"),
    followBullets: Array.from(document.querySelectorAll("#follow-bullets li")),
    followDetach: $("follow-detach"),
    threadBar: $("thread-bar"),
    holdBar: $("hold-bar"),
    holdLabel: $("hold-label"),
    holdRelease: $("hold-release"),
    pending: $("pending"),
    pendingList: $("pending-list"),
    pendingLatest: $("pending-answer-latest"),
    pendingDismiss: $("pending-dismiss"),
    screenText: $("screen-text"),
    screenTitle: $("screen-title"),
    screenRead: $("screen-read"),
    screenClear: $("screen-clear"),
    screenStatus: $("screen-status"),
    screenWindow: $("screen-window"),
    screenRefresh: $("screen-refresh"),
    screenWatch: $("screen-watch"),
    screenReadNow: $("screen-readnow"),
    screenPicture: $("screen-picture"),
    screenUnwatch: $("screen-unwatch"),
    newTopic: $("new-topic"),
    headline: $("headline"),
    bullets: Array.from(document.querySelectorAll("#bullets li")),
    detail: $("detail"),
    commands: $("commands"),
    askForm: $("ask-form"),
    askInput: $("ask-input"),
    askMode: $("ask-mode"),
    askNote: $("ask-note"),
    askAttach: $("ask-attach"),
    askFile: $("ask-file"),
    askImages: $("ask-images"),
    correct: $("question-correct"),
    askSubmit: $("ask-submit"),
    followups: $("followups"),
    transcript: $("transcript"),
    timing: $("timing-strip"),
    error: $("error"),
    consent: $("consent"),
    consentCheck: $("consent-check"),
    consentAccept: $("consent-accept"),
  };

  const model = {
    questions: new Map(),
    order: [],
    currentId: null,
    watch: null,           // the window being read, from the "screen_watch" event
    screen: null,          // what is being read from the shared screen (no text), from the "screen" event
    followOf: new Map(),   // question id -> the latest follow-up shown with it
    newTopicArmed: false,
    heldId: null,          // the question kept on screen ("hold" event)
    pending: [],           // questions heard while holding ("pending" event)
    backlog: 0,            // utterances being transcribed or waiting ("backlog" event)
    skipped: 0,
    transcript: [],
    listening: false,
    consent: false,
    historyDirty: true,
    mode: "interview",
    ratedShownFor: null,
  };

  // ------------------------------------------------------------------ helpers


  async function api(method, path, body) {
    const opts = { method: method, cache: "no-store", headers: {} };
    if (body !== undefined) {
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(body);
    }
    const res = await fetch(path, opts);
    let data = null;
    try {
      data = await res.json();
    } catch (_) {
      data = null;
    }
    if (!res.ok) {
      const detail = data && data.detail !== undefined ? data.detail : res.statusText;
      throw new Error(typeof detail === "string" ? detail : "request failed (" + res.status + ")");
    }
    return data;
  }

  function plain(text) {
    return String(text || "").replace(/\*\*/g, "");
  }

  // "**Key term** rest of line" -> bold key term, then the rest. Built with DOM nodes only.
  function setRich(el, text) {
    const raw = String(text || "");
    if (el.dataset.raw === raw) return;
    el.dataset.raw = raw;
    el.replaceChildren();
    const match = /^\*\*(.+?)\*\*\s*(.*)$/s.exec(raw);
    if (match) {
      const strong = document.createElement("strong");
      strong.textContent = match[1];
      el.append(strong);
      if (match[2]) el.append(document.createTextNode(" " + match[2]));
    } else if (raw) {
      el.append(document.createTextNode(raw));
    }
  }

  function setPlain(el, text) {
    const value = String(text || "");
    if (el.textContent !== value) el.textContent = value;
  }

  function newQuestion(ev) {
    return {
      id: ev.id,
      text: ev.text || "",
      kind: ev.kind || "",
      unsure: Boolean(ev.unsure),          // the speech model was not sure of these words
      repaired: Boolean(ev.repaired),      // a larger model listened again
      parent: ev.parent || null,
      headline: "",
      bullets: [],
      approach: [],
      detail: "",
      commands: [],
      followups: [],
      source: null,
      topics: [],
      steeredTo: null,
      status: "pending",
      timings: null,
    };
  }

  function currentQuestion() {
    return model.questions.get(model.currentId) || null;
  }

  function rootOf(q) {
    while (q && q.parent && model.questions.has(q.parent)) q = model.questions.get(q.parent);
    return q;
  }

  function followQuestion() {
    return model.questions.get(model.followOf.get(model.currentId)) || null;
  }

  function clearAnswer(q) {
    Object.assign(q, { headline: "", bullets: [], approach: [], detail: "", commands: [], followups: [],
                       source: null, status: "pending", timings: null, topics: [] });
  }

  // ------------------------------------------------------------------ events

  function applyEvent(ev, live) {
    switch (ev.type) {
      case "screenshot":
        model.shotsTaken = ev.ok ? ev.n : model.shotsTaken;
        model.shotsOf = ev.of;
        break;
      case "listening":
        model.listening = !!ev.on;
        quietSince = 0;
        if (!ev.on) showLevel(0);
        break;
      case "transcript":
        model.transcript.push(typeof ev.stt_ms === "number" && model.mode !== "transcribe" ? ev.text + "  [" + (ev.stt_ms / 1000).toFixed(1) + " s]" : ev.text);
        const keep = model.mode === "transcribe" ? 500 : 3;
        if (model.transcript.length > keep) model.transcript.splice(0, model.transcript.length - keep);
        break;
      case "question": {
        const q = newQuestion(ev);
        if (q.parent && !model.questions.has(q.parent)) q.parent = null;
        if (model.questions.has(ev.id)) model.order = model.order.filter((id) => id !== ev.id);   // a repeated id (new session, replay) must not leave two slots for one question: trimming the old slot deleted the new question
        model.questions.set(ev.id, q);
        model.order.push(ev.id);
        while (model.order.length > HISTORY_MAX) model.questions.delete(model.order.shift());
        model.newTopicArmed = false;
        if (q.parent) {   // a clarification: stay on the question it refines and show it next to that answer
          const root = rootOf(q);
          model.followOf.set(root.id, ev.id);
          model.currentId = root.id;
          if (root.status === "pending" || root.status === "answering") root.status = "done";
        } else {
          model.currentId = ev.id;
        }
        model.historyDirty = true;
        if (live) showError("");
        break;
      }
      case "detach": {   // the follow-up was really a new question
        const q = model.questions.get(ev.id);
        if (q) {
          for (const [root, follow] of model.followOf) if (follow === ev.id) model.followOf.delete(root);
          Object.assign(q, { parent: null, text: ev.text || q.text, kind: "new_question", steeredTo: null });
          clearAnswer(q);
          model.currentId = ev.id;
          model.historyDirty = true;
        }
        break;
      }
      case "upload":
        showUpload(ev);
        break;
      case "hold":
        model.heldId = ev.on ? ev.id : null;
        break;
      case "pending":
        model.pending = Array.isArray(ev.items) ? ev.items.slice(0, 8) : [];
        break;
      case "skipped":
        model.skipped = ev.count || 0;
        if (live) showError("Transcription fell behind: " + model.skipped + " earlier segment(s) skipped. The log has them.");
        break;
      case "screen_watch":
        model.watch = ev.on ? ev : null;
        if (live && !ev.on && ev.message) showError(ev.message);
        break;
      case "screen":
        model.screen = ev.problem || ev.code || ev.output ? ev : null;
        break;
      case "topics": {
        const q = model.questions.get(ev.id);
        if (q) q.topics = Array.isArray(ev.topics) ? ev.topics.slice(0, 4) : [];
        break;
      }
      case "reset": {   // the same question is answered again with a confirmed topic
        const q = model.questions.get(ev.id);
        if (q) {
          clearAnswer(q);
          q.steeredTo = ev.topic || null;
          if (ev.text) q.text = ev.text;   // a corrected question
          model.historyDirty = true;
        }
        break;
      }
      case "answer": {
        const q = model.questions.get(ev.id);
        if (!q) break;
        storePart(q, ev);
        if (q.status === "pending") q.status = "answering";
        break;
      }
      case "done": {
        const q = model.questions.get(ev.id);
        if (q) {
          q.status = "done";
          q.source = ev.source;
          q.timings = ev.timings || q.timings;
        }
        break;
      }
      case "timings": {
        const q = model.questions.get(ev.id);
        if (q) q.timings = ev;
        break;
      }
      case "error": {
        const q = model.questions.get(ev.id);
        if (q) q.status = "error";
        if (live) showError(ev.message || "error");
        break;
      }
      default:
        break;
    }
  }

  function storePart(q, ev) {
    switch (ev.part) {
      case "headline":
        q.headline = ev.value || "";
        break;
      case "bullet":
        q.bullets[ev.index] = ev.value;
        break;
      case "approach":
        q.approach[ev.index] = ev.value;
        break;
      case "detail":
        q.detail = ev.value || "";
        break;
      case "commands":
        q.commands[ev.index] = ev.value;
        break;
      case "followups":
        q.followups[ev.index] = ev.value;
        break;
      default:
        break;
    }
  }

  function applyState(s) {
    if (!s) return;
    if (s.build) {
      const foot = document.getElementById("foot");
      foot.textContent = "secondchair " + s.build.version + " \u00b7 " + s.build.commit;
      foot.dataset.label = s.build.label;
    }
    model.listening = !!s.listening;
    model.screenshots = !!s.screenshots;
    model.call = s.interview || null;
    model.consent = !!s.consent;
    model.audio = s.audio === "mic" ? "mic" : "system";
    model.language = String(s.language || "en").toLowerCase();
    els.language.textContent = model.language.toUpperCase();
    model.mode = s.mode || "interview";
    document.body.dataset.mode = model.mode;
    model.purpose = s.purpose || "live";
    document.body.dataset.purpose = model.purpose;
    els.purpose.dataset.purpose = model.purpose;
    els.purpose.textContent = model.mode === "transcribe" ? "Transcribe" : model.purpose === "training" ? "Training" : "Call";
    els.purpose.disabled = model.mode === "transcribe" || model.listening;
    if (model.mode === "transcribe") $("layer3").open = true;
    setCost(s.cost);
    showUpload(s.transcript_upload);
  }

  // The transcript of a finished call goes to the pipeline system when that is switched on in Settings: say so.
  function showUpload(u) {
    const text = !u ? "" : u.state === "sending" ? "Sending transcript\u2026" : u.state === "sent" ? "Transcript sent" : "Transcript not sent (kept here)";
    els.uploadBadge.hidden = !text;
    setPlain(els.uploadBadge, text);
    els.uploadBadge.title = u && u.detail ? u.detail : "";
  }

  function resetModel() {
    model.questions.clear();
    model.order = [];
    model.currentId = null;
    model.followOf.clear();
    model.screen = null;
    model.watch = null;
    model.newTopicArmed = false;
    model.heldId = null;
    model.pending = [];
    model.backlog = 0;
    model.skipped = 0;
    model.transcript = [];
    model.historyDirty = true;
  }

  // The level meter: seven bars that follow the sound coming in. It does not go through the model or renderAll.
  const meterBars = Array.from(document.querySelectorAll("#meter i"));
  let quietSince = 0;

  function showLevel(level) {
    const lit = Math.round(level * meterBars.length);
    meterBars.forEach((bar, i) => {
      bar.style.height = (3 + (i < lit ? (i + 1) * 2 : 0)) + "px";
      bar.classList.toggle("on", i < lit);
    });
    const now = Date.now();
    if (level > 0.15) quietSince = 0;
    else if (!quietSince) quietSince = now;
    const silent = model.listening && quietSince && now - quietSince > 8000;
    // After 15 s of silence say what to do: listening to the call audio is the usual mistake in a room meeting.
    const note = document.getElementById("silence-note");
    const longSilence = model.listening && quietSince && now - quietSince > 15000;
    note.hidden = !longSilence;
    if (longSilence) {
      note.textContent = model.audio === "mic"
        ? "No sound from the microphone. Check that it is not muted and that it is the default input."
        : "No sound from the call on this computer. For a meeting in the room, press Stop, choose \u201cRoom microphone\u201d and press Start again.";
    }
    els.listening.dataset.heard = String(level > 0.3);
    els.listening.querySelector(".listening-text").textContent = !model.listening ? "Idle" : silent ? "Listening, no sound" : "Listening";
  }

  function onMessage(ev) {
    if (ev.type === "level") {
      showLevel(ev.level);
      return;
    }
    if (ev.type === "backlog") {
      model.backlog = (ev.waiting || 0) + (ev.busy ? 1 : 0);
      renderControls();
      return;
    }
    if (ev.type === "session") {      // a new call began: nothing of the previous one stays on the page
      resetModel();
    } else if (ev.type === "snapshot") {
      resetModel();
      (ev.events || []).forEach((item) => applyEvent(item, false));
      applyState(ev.state);
    } else {
      applyEvent(ev, true);
      if (ev.type === "done") refreshState();
    }
    renderAll();
  }

  // ------------------------------------------------------------------ rendering

  function renderAll() {
    renderControls();
    renderCard();
    renderTiming();
    renderTranscript();
    if (model.historyDirty) {
      renderHistory();
      model.historyDirty = false;
    }
  }

  function renderControls() {
    els.listening.dataset.on = String(model.listening);
    if (!model.listening) els.listening.querySelector(".listening-text").textContent = "Idle";
    else if (els.listening.querySelector(".listening-text").textContent === "Idle") els.listening.querySelector(".listening-text").textContent = "Listening";
    if (model.listening && model.backlog > 1) els.listening.querySelector(".listening-text").textContent = "Transcribing, " + (model.backlog - 1) + " waiting";
    else if (model.listening && els.listening.querySelector(".listening-text").textContent.startsWith("Transcribing")) els.listening.querySelector(".listening-text").textContent = "Listening";
    renderHold();
    els.callBadge.hidden = !model.call;
    if (model.call) {
      els.callBadge.textContent = "Linked: " + (model.call.title || "pipeline call");
      els.callBadge.title = "Everything of this session (answers, transcript) is kept with this pipeline call";
    }
    els.shots.hidden = !(model.listening && model.screenshots);
    els.shots.textContent = "Screenshots on" + (model.shotsOf ? " \u00b7 " + (model.shotsTaken || 0) + "/" + model.shotsOf : "");
    els.start.disabled = model.listening;
    els.stop.disabled = !model.listening;
  }

  function renderHold() {
    const held = model.heldId !== null && model.questions.get(model.heldId);
    els.holdBar.hidden = model.heldId === null;
    els.holdLabel.textContent = held ? "Holding: " + (held.headline || held.text) : model.heldId !== null ? "Holding" : "";
    els.pending.hidden = model.pending.length === 0;
    const items = model.pending.map((item) => {
      const li = document.createElement("li");
      const button = document.createElement("button");
      button.type = "button";
      button.className = "btn ghost chip";
      button.textContent = item.text;
      button.title = "Answer this one";
      button.addEventListener("click", () => api("POST", "/api/pending/answer", { pid: item.pid }).catch((err) => showError(err.message)));
      li.append(button);
      return li;
    });
    els.pendingList.replaceChildren(...items);
  }

  async function toggleHold() {
    try {
      await api("POST", "/api/hold", { on: model.heldId === null });
    } catch (err) {
      showError(err.message);
    }
  }

  els.holdRelease.addEventListener("click", toggleHold);
  els.pendingLatest.addEventListener("click", () => {
    const last = model.pending[model.pending.length - 1];
    if (last) api("POST", "/api/pending/answer", { pid: last.pid }).catch((err) => showError(err.message));
  });
  els.pendingDismiss.addEventListener("click", () => api("POST", "/api/pending/dismiss", {}).catch((err) => showError(err.message)));

  // While the answer is on its way the line says so and counts the seconds, instead of grey placeholder bars.
  const waiting = { id: null, since: 0 };

  function renderMeta(q) {
    const busy = !!q && (q.status === "pending" || q.status === "answering");
    if (busy && waiting.id !== q.id) { waiting.id = q.id; waiting.since = Date.now(); }
    const seconds = busy && !q.headline ? " " + Math.floor((Date.now() - waiting.since) / 1000) + " s" : "";
    setPlain(els.meta, q ? metaText(q) + seconds : "");
    els.meta.dataset.wait = busy && !q.headline ? "true" : "false";
  }

  setInterval(() => renderMeta(currentQuestion()), 500);

  function metaText(q) {
    const topic = (q.steeredTo ? ", topic " + q.steeredTo : "") + (q.unsure ? ", not sure I heard it right" : "");
    const kind = (q.kind === "manual" ? "typed" : q.kind === "screen" ? "from the screen" : q.kind === "follow_up" ? "follow-up" : "heard") + topic;
    if (q.status === "pending") return "Thinking... (" + kind + ")";
    if (q.status === "answering") return "Answering... (" + kind + ")";
    if (q.status === "error") return "Error (" + kind + ")";
    const source = q.source === "prepared" ? "Prepared answer" : q.source === "live" ? "Live answer" : "Answer";
    return source + " (" + kind + ")";
  }

  // Shown only when the lookup was unsure what the question is about; one click answers it again with that topic.
  function renderTopics(q) {
    const box = $("topics");
    const topics = q && model.mode !== "transcribe" ? q.topics : [];
    box.hidden = !topics.length;
    if (!topics.length) {
      box.replaceChildren();
      return;
    }
    const label = document.createElement("span");
    label.className = "topics-label";
    label.textContent = "About:";
    const buttons = topics.map((topic) => {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "btn";
      b.dataset.topic = topic;
      b.textContent = topic;
      return b;
    });
    box.replaceChildren(label, ...buttons);
  }

  // A clarification or refinement of the question on screen: shown above it, the earlier answer stays where it was.
  function renderFollow(main) {
    const f = followQuestion();
    const interview = model.mode !== "transcribe";
    els.follow.hidden = !f;
    els.threadBar.hidden = !(main && interview);
    els.newTopic.textContent = model.newTopicArmed ? "Next is a new topic: ready" : "Next is a new topic (N)";
    els.newTopic.setAttribute("aria-pressed", String(model.newTopicArmed));
    if (!f) return;
    setPlain(els.followQuestion, f.text);
    setPlain(els.followMeta, metaText(f));
    setPlain(els.followHeadline, plain(f.headline));
    els.followBullets.forEach((li, i) => setRich(li, f.bullets[i] || ""));
  }

  // A new question must not wipe an answer that was still being read: the last EARLIER_MAX answers stay below the
  // current one, newest first, with their bullets and detail (an interviewer often goes on after a first answer).
  function renderEarlier() {
    const box = els.earlier;
    const ids = model.mode === "transcribe" ? [] : model.order.slice().reverse().filter((id) => {
      const q = model.questions.get(id);
      return q && id !== model.currentId && !q.parent && plain(q.headline);
    }).slice(0, EARLIER_MAX);
    box.hidden = !ids.length;
    box.replaceChildren(
      ...ids.map((id) => {
        const q = model.questions.get(id);
        const card = document.createElement("article");
        card.className = "card earlier-card";
        const question = document.createElement("p");
        question.className = "earlier-q";
        question.textContent = q.text;
        const headline = document.createElement("h2");
        headline.className = "earlier-headline";
        headline.textContent = plain(q.headline);
        const bullets = document.createElement("ul");
        bullets.className = "earlier-bullets";
        q.bullets.filter(Boolean).forEach((b) => {
          const li = document.createElement("li");
          setRich(li, b);
          bullets.append(li);
        });
        card.append(question, headline, bullets);
        if (plain(q.detail)) {
          const detail = document.createElement("p");
          detail.className = "earlier-detail";
          detail.textContent = plain(q.detail);
          card.append(detail);
        }
        return card;
      })
    );
  }

  function renderScreen() {
    const s = model.screen;
    const what = s ? [s.problem && "problem", s.code && "code" + (s.language ? " (" + s.language + ")" : ""), s.output && "output"].filter(Boolean).join(", ") : "";
    const w = model.watch;
    els.screenReadNow.hidden = els.screenPicture.hidden = els.screenUnwatch.hidden = !w;
    els.screenWatch.hidden = !!w;
    const head = w ? (w.paused ? "Paused (not readable): " : "Watching: ") + (w.window || "") : s ? "Reading" + (s.tool ? ": " + s.tool : "") : "";
    setPlain(els.screenStatus, head && what ? head + " - " + what : head || (s ? "Reading - " + what : ""));
  }

  function renderCard() {
    renderScreen();
    const q = currentQuestion();
    $("rate").hidden = !(q && model.mode !== "transcribe" && q.headline && ratingEnabled());
    if (model.ratedShownFor !== model.currentId) {
      document.querySelectorAll("#rate [aria-pressed]").forEach((b) => b.removeAttribute("aria-pressed"));
      model.ratedShownFor = model.currentId;
    }
    renderTopics(q);
    renderFollow(q);
    renderEarlier();
    els.correct.hidden = !(q && model.mode !== "transcribe");
    setPlain(els.question, q ? q.text : "");
    renderMeta(q);
    setPlain(els.headline, q ? plain(q.headline) : "");
    els.bullets.forEach((li, i) => setRich(li, q && q.bullets[i] ? q.bullets[i] : ""));

    setPlain(els.detail, q ? plain(q.detail) : "");
    const commands = q ? q.commands.filter(Boolean).join("\n") : "";
    setPlain(els.commands, commands);
    $("detail-head").hidden = !(q && plain(q.detail));
    $("commands-head").hidden = !commands;
    els.commands.hidden = !commands;
    $("layer2").hidden = !((q && plain(q.detail)) || commands);     // nothing to show yet: no empty box

    const follow = q ? q.followups.filter(Boolean) : [];
    els.followups.replaceChildren(
      ...follow.map((item) => {
        const li = document.createElement("li");
        setRich(li, item);
        return li;
      })
    );
  }

  function renderTiming() {
    const q = currentQuestion();
    const timings = q && q.timings ? q.timings : null;
    els.timing.querySelectorAll(".stage").forEach((cell) => {
      const stage = cell.dataset.stage;
      const value = timings ? timings[stage] : undefined;
      const shown = value === undefined || value === null ? "–" : Math.round(value) + " ms";
      setPlain(cell.querySelector(".value"), shown);
      const over = value !== undefined && value !== null && TARGET_MS[stage] !== undefined && value > TARGET_MS[stage];
      cell.classList.toggle("over", over);
    });
  }

  function renderTranscript() {
    const box = els.transcript;
    const atEnd = box.scrollHeight - box.scrollTop - box.clientHeight < 80;     // follow the newest line unless the reader scrolled up
    els.transcript.replaceChildren(
      ...model.transcript.slice(model.mode === "transcribe" ? -500 : -3).map((line) => {
        const li = document.createElement("li");
        li.textContent = line;
        return li;
      })
    );
    if (atEnd) box.scrollTop = box.scrollHeight;
  }

  function renderHistory() {
    const items = model.order.slice().reverse().filter((id) => model.questions.has(id)).map((id) => {
      const q = model.questions.get(id);
      const li = document.createElement("li");
      const button = document.createElement("button");
      button.type = "button";
      button.dataset.testid = "history-entry";
      if (id === model.currentId) button.setAttribute("aria-current", "true");
      const question = document.createElement("span");
      question.className = "h-q";
      question.textContent = (q.parent ? "↳ " : "") + q.text;
      const answer = document.createElement("span");
      answer.className = "h-a";
      answer.textContent = plain(q.headline) || "(no answer)";
      button.append(question, answer);
      button.addEventListener("click", () => {
        const root = rootOf(q);
        model.currentId = root.id;
        if (q.parent) model.followOf.set(root.id, id);
        renderAll();
        closeDrawer();
      });
      li.append(button);
      return li;
    });
    els.historyList.replaceChildren(...items);
  }

  function setCost(cost) {
    const usd = cost ? (typeof cost.usd === "number" ? cost.usd : cost.total_usd) : undefined;
    els.cost.textContent = typeof usd === "number" ? "cost $" + usd.toFixed(4) : "cost –";
  }

  function showError(message) {
    if (!message) {
      els.error.hidden = true;
      els.error.textContent = "";
      return;
    }
    els.error.textContent = message;
    els.error.hidden = false;
  }

  // ------------------------------------------------------------------ state and controls

  els.purpose.addEventListener("click", async function () {
    try {
      applyState(await api("POST", "/api/purpose", { purpose: model.purpose === "training" ? "live" : "training" }));
      renderAll();
    } catch (err) {
      showError(err.message);
    }
  });

  els.language.addEventListener("click", async function () {
    const order = ["en", "de", "it"];
    const next = order[(order.indexOf(String(model.language || "en").toLowerCase()) + 1) % order.length];
    try {
      applyState(await api("POST", "/api/language", { language: next }));
      renderAll();
    } catch (err) {
      showError(err.message);
    }
  });

  async function refreshState() {
    try {
      applyState(await api("GET", "/api/state"));
      loadCalls();
      if (!model.consent && !els.consent.open) openConsent();
      renderAll();
    } catch (err) {
      showError(err.message);
    }
  }

  $("topics").addEventListener("click", async (event) => {
    const button = event.target.closest("button");
    const q = currentQuestion();
    if (!button || !q) return;
    try {
      await api("POST", "/api/steer", { id: q.id, topic: button.dataset.topic });
    } catch (error) {
      showError(error.message || "could not steer the answer");
    }
  });

  $("rate").addEventListener("click", async (event) => {
    const button = event.target.closest("button");
    if (!button || model.currentId === null) return;
    const body = { id: model.currentId };
    if (button.dataset.score) body.score = Number(button.dataset.score);
    if (button.dataset.tag) body.tag = button.dataset.tag;
    try {
      await api("POST", "/api/rating", body);
      button.setAttribute("aria-pressed", "true");
    } catch (err) {
      showError(err.message);
    }
  });

  async function loadCalls() {
    try {
      const calls = await api("GET", "/api/calls");
      const now = Date.now();
      const items = calls.filter((c) => Date.parse(c.start) > now - 3600e3).map((c) => {
        const li = document.createElement("li");
        const when = new Date(c.start);
        li.textContent = when.toLocaleString([], { weekday: "short", hour: "2-digit", minute: "2-digit", day: "numeric", month: "short" }) + "  " + c.title + " (" + String(c.language).toUpperCase() + ")";
        if (c.url) {
          const a = document.createElement("a");
          a.textContent = " join";
          a.href = c.url;
          a.target = "_blank";
          a.rel = "noopener noreferrer";
          li.appendChild(a);
        }
        return li;
      });
      $("calls").replaceChildren(...items);
      $("calls-box").hidden = items.length === 0;
    } catch (err) {
      /* the list is optional */
    }
  }

  function openConsent() {
    if (typeof els.consent.showModal === "function") {
      if (!els.consent.open) els.consent.showModal();
    } else {
      els.consent.setAttribute("open", "");
    }
  }

  els.consentCheck.addEventListener("change", () => {
    els.consentAccept.disabled = !els.consentCheck.checked;
  });

  els.consentAccept.addEventListener("click", async () => {
    try {
      const res = await api("POST", "/api/consent", { accepted: true });
      model.consent = !!res.consent;
      els.consent.close();
      showError("");
      renderAll();
    } catch (err) {
      showError(err.message);
    }
  });

  els.start.addEventListener("click", async () => {
    if (!model.consent) {
      openConsent();
      return;
    }
    try {
      const res = await api("POST", "/api/start");
      model.listening = !!res.listening;
      renderAll();
    } catch (err) {
      showError(err.message);
    }
  });

  els.stop.addEventListener("click", async () => {
    try {
      const res = await api("POST", "/api/stop");
      model.listening = !!res.listening;
      renderAll();
      // The server answers once the run has ended; if it still says listening (a slow stop), ask again until it does not,
      // so the page never keeps showing "Listening" for a session that has stopped.
      for (let i = 0; model.listening && i < 20; i++) {
        await new Promise((resolve) => setTimeout(resolve, 500));
        model.listening = !!(await api("GET", "/api/state")).listening;
        renderAll();
      }
    } catch (err) {
      showError(err.message);
    }
  });

  // Typing a question: new spoken ones wait as chips meanwhile; Enter sends, Shift+Enter adds a line.
  let correcting = null;
  let composing = false;

  function sizeAsk() {
    els.askInput.style.height = "auto";
    els.askInput.style.height = Math.min(els.askInput.scrollHeight, 120) + "px";
  }

  function setComposing(on) {
    if (on === composing) return;
    composing = on;
    api("POST", "/api/compose", { on: on }).catch(() => {});
  }

  // Pictures for a typed question: shown as thumbnails, downscaled in the page, sent only when Ask is pressed.
  const ASK_IMAGES_MAX = 3;
  const attached = [];   // { data: base64 JPEG, url: object URL for the thumbnail }

  function renderNote() {
    const parts = [];
    if (correcting !== null) parts.push("Correcting the heard question. Enter replaces it and answers again (Esc cancels).");
    if (attached.length) parts.push("The picture goes to the Anthropic API when you press Ask. Names or chat in it are included.");
    els.askNote.hidden = parts.length === 0;
    els.askNote.textContent = parts.join(" ");
  }

  function renderAttached() {
    els.askImages.hidden = attached.length === 0;
    els.askImages.replaceChildren(...attached.map((item, i) => {
      const li = document.createElement("li");
      const img = document.createElement("img");
      img.src = item.url;
      img.alt = "Attached picture " + (i + 1);
      const remove = document.createElement("button");
      remove.type = "button";
      remove.className = "btn ghost";
      remove.textContent = "Remove";
      remove.addEventListener("click", () => {
        URL.revokeObjectURL(item.url);
        attached.splice(attached.indexOf(item), 1);
        renderAttached();
      });
      li.append(img, remove);
      return li;
    }));
    renderNote();
  }

  function clearAttached() {
    attached.forEach((item) => URL.revokeObjectURL(item.url));
    attached.length = 0;
    renderAttached();
  }

  async function addPicture(file) {
    if (!file || !file.type.startsWith("image/")) return;
    if (attached.length >= ASK_IMAGES_MAX) {
      showError("At most " + ASK_IMAGES_MAX + " pictures per question.");
      return;
    }
    try {
      const bitmap = await createImageBitmap(file);
      const scale = Math.min(1, 1568 / Math.max(bitmap.width, bitmap.height));
      const canvas = document.createElement("canvas");
      canvas.width = Math.max(1, Math.round(bitmap.width * scale));
      canvas.height = Math.max(1, Math.round(bitmap.height * scale));
      canvas.getContext("2d").drawImage(bitmap, 0, 0, canvas.width, canvas.height);
      bitmap.close();
      const blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", 0.7));
      if (!blob || blob.size > 2_000_000) {
        showError("That picture is too large even after shrinking it.");
        return;
      }
      const data = await new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(String(reader.result).split(",")[1]);
        reader.onerror = reject;
        reader.readAsDataURL(blob);
      });
      attached.push({ data: data, url: URL.createObjectURL(blob) });
      renderAttached();
      showError("");
    } catch (err) {
      showError("The picture could not be read.");
    }
  }

  els.askAttach.addEventListener("click", () => els.askFile.click());
  els.askFile.addEventListener("change", async () => {
    for (const file of Array.from(els.askFile.files)) await addPicture(file);
    els.askFile.value = "";
  });
  els.askInput.addEventListener("paste", (event) => {
    const files = Array.from((event.clipboardData && event.clipboardData.files) || []).filter((f) => f.type.startsWith("image/"));
    if (!files.length) return;   // plain text pastes as usual
    event.preventDefault();
    files.forEach(addPicture);
  });
  els.askForm.addEventListener("dragover", (event) => event.preventDefault());
  els.askForm.addEventListener("drop", (event) => {
    event.preventDefault();
    Array.from(event.dataTransfer.files).forEach(addPicture);
  });

  function setCorrecting(qid) {
    correcting = qid;
    renderNote();
  }

  els.askInput.addEventListener("input", () => {
    sizeAsk();
    setComposing(els.askInput.value.trim() !== "");
  });
  els.askInput.addEventListener("blur", () => setComposing(false));
  els.askInput.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      els.askForm.requestSubmit();
    } else if (event.key === "Escape") {
      if (correcting !== null) {
        setCorrecting(null);
        els.askInput.value = "";
        sizeAsk();
      }
      els.askInput.blur();
    }
  });
  els.correct.addEventListener("click", () => {
    const q = currentQuestion();
    if (!q) return;
    setCorrecting(q.id);
    els.askInput.value = q.text;
    sizeAsk();
    els.askInput.focus();
    els.askInput.select();
    setComposing(true);
  });

  els.askForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    const text = els.askInput.value.trim() || (attached.length ? "What is on this picture, and what should I say?" : "");
    if (!text) return;
    if (!model.consent) {
      openConsent();
      return;
    }
    els.askSubmit.disabled = true;
    try {
      const body = { text: text, mode: els.askMode.value };
      if (correcting !== null) body.replace = correcting;
      if (attached.length) body.images = attached.map((item) => item.data);
      await api("POST", "/api/ask", body);
      clearAttached();
      els.askInput.value = "";
      setCorrecting(null);
      sizeAsk();
      setComposing(false);
      showError("");
    } catch (err) {
      showError(err.message);
    } finally {
      els.askSubmit.disabled = false;
    }
  });

  els.error.addEventListener("click", () => showError(""));

  async function armNewTopic() {
    try {
      await api("POST", "/api/new-topic");
      model.newTopicArmed = true;
      renderAll();
    } catch (err) {
      showError(err.message);
    }
  }

  els.newTopic.addEventListener("click", armNewTopic);

  els.screenRead.addEventListener("click", async () => {
    const text = els.screenText.value.trim();
    if (!text) return;
    if (!model.consent) {
      openConsent();
      return;
    }
    els.screenRead.disabled = true;
    try {
      await api("POST", "/api/screen", { text: text, window_title: els.screenTitle.value.trim() });
      els.screenText.value = "";
      showError("");
    } catch (err) {
      showError(err.message);
    } finally {
      els.screenRead.disabled = false;
    }
  });

  async function loadWindows() {
    const res = await api("GET", "/api/screen/windows");
    const keep = els.screenWindow.value;
    els.screenWindow.replaceChildren(new Option("Pick the window automatically", ""),
      ...res.windows.map((w) => new Option((w.tool ? w.tool + " · " : "") + (w.title || w.app) + " (" + w.app + ")", String(w.id))));
    els.screenWindow.value = keep;
    return res.windows;
  }

  els.screenRefresh.addEventListener("click", () => loadWindows().catch((err) => showError(err.message)));
  els.screenWatch.addEventListener("click", async () => {
    if (!model.consent) {
      openConsent();
      return;
    }
    try {
      const id = els.screenWindow.value;
      const res = await api("POST", "/api/screen/watch", id ? { window_id: Number(id) } : {});
      if (!res.started) {
        await loadWindows();
        showError(res.windows.length ? "Pick the window to read from the list, then press Watch window." : "No readable window found.");
      } else {
        showError("");
      }
    } catch (err) {
      showError(err.message);
    }
  });
  els.screenReadNow.addEventListener("click", () => api("POST", "/api/screen/read-now").catch((err) => showError(err.message)));
  els.screenPicture.addEventListener("click", () => {
    showError("");
    api("POST", "/api/screen/read-now", { image: true }).catch((err) => showError(err.message));
  });
  els.screenUnwatch.addEventListener("click", () => api("POST", "/api/screen/watch/stop").catch((err) => showError(err.message)));

  els.screenClear.addEventListener("click", async () => {
    try {
      await api("POST", "/api/screen/clear");
    } catch (err) {
      showError(err.message);
    }
  });
  els.followDetach.addEventListener("click", async () => {
    const f = followQuestion();
    if (!f) return;
    try {
      await api("POST", "/api/detach", { id: f.id });
    } catch (err) {
      showError(err.message);
    }
  });


  function openDrawer() {
    els.drawer.hidden = false;
    els.historyToggle.setAttribute("aria-expanded", "true");
    els.drawerClose.focus();
  }

  function closeDrawer() {
    if (els.drawer.hidden) return;
    els.drawer.hidden = true;
    els.historyToggle.setAttribute("aria-expanded", "false");
    els.historyToggle.focus();
  }

  els.historyToggle.addEventListener("click", () => (els.drawer.hidden ? openDrawer() : closeDrawer()));
  els.drawerClose.addEventListener("click", closeDrawer);

  document.addEventListener("keydown", (event) => {
    if ((event.ctrlKey || event.metaKey) && (event.key === "k" || event.key === "K")) {
      event.preventDefault();
      els.askInput.focus();
      return;
    }
    if (event.key === "Escape" && !els.drawer.hidden) {
      closeDrawer();
      return;
    }
    if (event.key === "n" && !event.altKey && !event.ctrlKey && !event.metaKey && !els.consent.open
        && !(event.target instanceof Element && event.target.closest("input, textarea, select, [contenteditable='true']"))) {
      armNewTopic();
      return;
    }
    if (event.key === "/" && !event.altKey && !event.ctrlKey && !event.metaKey && !els.consent.open
        && !(event.target instanceof Element && event.target.closest("input, textarea, select, [contenteditable='true']"))) {
      event.preventDefault();
      els.askInput.focus();
      return;
    }
    if (event.key === "p" && !event.altKey && !event.ctrlKey && !event.metaKey && !els.consent.open
        && !(event.target instanceof Element && event.target.closest("input, textarea, select, [contenteditable='true']"))) {
      toggleHold();
      return;
    }
    if (event.key === "r" && model.watch && !event.altKey && !event.ctrlKey && !event.metaKey && !els.consent.open
        && !(event.target instanceof Element && event.target.closest("input, textarea, select, [contenteditable='true']"))) {
      api("POST", "/api/screen/read-now").catch((err) => showError(err.message));   // "read screen" now
      return;
    }
  });

  // ------------------------------------------------------------------ live connection

  let socket = null;
  let attempts = 0;
  let retryTimer = null;

  function setConnection(state, label) {
    els.connection.dataset.state = state;
    els.connection.textContent = label;
  }

  function scheduleReconnect() {
    clearTimeout(retryTimer);
    const delay = Math.min(5000, 500 * Math.pow(2, attempts));
    attempts += 1;
    if (attempts > 6) setConnection("offline", "Offline");
    retryTimer = setTimeout(connect, delay);
  }

  function connect() {
    const scheme = location.protocol === "https:" ? "wss:" : "ws:";
    socket = new WebSocket(scheme + "//" + location.host + "/ws");
    setConnection("reconnecting", attempts > 0 ? "Retrying…" : "Connecting…");
    socket.onopen = () => {
      attempts = 0;
      setConnection("connected", "Live");
    };
    socket.onmessage = (message) => {
      let event = null;
      try {
        event = JSON.parse(message.data);
      } catch (_) {
        return;
      }
      onMessage(event);
    };
    socket.onclose = () => {
      setConnection("reconnecting", "Retrying…");
      scheduleReconnect();
    };
  }

  // ------------------------------------------------------------------ boot

  window.secondchair = { refreshState: refreshState };   // used by home.js after it starts a session

  renderAll();
  connect();
  refreshState();
})();
