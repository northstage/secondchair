"""Question gate: decides whether a transcribed utterance is a new question, a follow-up or nothing.

Heuristics only. Cues, stop words and small talk are per language; the model check for
ambiguous segments comes later.
"""
from __future__ import annotations

import re
from collections import deque

from secondchair.types import GateDecision, Language

FOLLOW_UP_WINDOW_MS = 120_000
FOLLOW_UP_MAX_WORDS = 10
OVERLAP_LONG_WORDS = 12          # above this many words, sharing 1 or 2 words with the last question is not enough
FOLLOW_UP_LONG_WORDS = 20      # a refinement that names the same thing as the question may be longer
MIN_QUESTION_WORDS = 4
# "What is Terraform?" has three words but is a whole question; "What is that?" is not (nothing is named).
_DEFINITION = re.compile(r"^(?:what is|what are|what s|was ist|was sind|che cos è|cos è|che cosa è|che cosa sono|cosa sono) (\w+)(?: (\w+))?$")
_NOTHING_NAMED = frozenset("that this it these those there here das dies es dieses questo quello questa".split())
DUPLICATE_JACCARD = 0.8
CONTINUATION_GAP_MS = 2_500     # a pause this short after an unfinished question: the next words still belong to it
CONTINUATION_MAX_WORDS = 30
_FINISHED = re.compile(r"[.?!]\s*$")
# Words that carry a sentence on. Whisper often ends a half question with "?" ("spiegami la differenza?"), so after
# punctuation the rest still joins when it starts with one of these ("tra un Service e un Load Balancer").
_CARRIES_ON = {
    "en": frozenset("between of and or for with in on to from about versus vs than when if".split()),
    "de": frozenset("zwischen von und oder für mit in auf zu aus über gegenüber als wenn bei im".split()),
    "it": frozenset("tra fra di del della dei degli delle e o per con in su da rispetto quando se nel nella".split()),
}

_WORD = re.compile(r"\w+")
# Fillers at the start of a segment, only when followed by punctuation or a space ("so, ", "okay. ").
_LEADING_FILLER = re.compile(
    r"^(?:(?:so|okay|ok|alright|all right|well|right|also|sure|now|allora|ecco|bene|dunque|quindi|ja|gut|nun)"
    r"(?:[,.!]+\s*|\s+))+",
    re.IGNORECASE,
)

_START_CUES: dict[str, frozenset[str]] = {
    "en": frozenset("what how why when where which who is are does do did would could should can will have has".split()),
    "de": frozenset("wie wieso weshalb warum was wann wo wer welche welcher welches ist sind kann können würden hat haben".split()),
    "it": frozenset("come cosa perché perche quando dove chi quale quali quanto quanta puoi potresti può sei".split()),
}

_PHRASE_CUES: dict[str, tuple[str, ...]] = {
    "en": ("can you", "could you", "would you", "how would you", "walk me through", "talk me through",
           "walk us through", "talk us through", "take me through", "run me through", "run us through",
           "let s run through", "let s go through", "let s walk through", "tell me about", "what happens when", "explain", "describe", "difference between"),
    "de": ("erklären", "beschreiben", "erzählen sie", "können sie", "könnten sie", "wie würden sie",
           "was ist der unterschied", "unterschied zwischen"),
    "it": ("puoi spiegare", "potresti spiegare", "spiegami", "mi racconti", "qual è la differenza",
           "qual e la differenza", "differenza tra", "descrivi", "cosa succede quando", "come faresti", "su cosa", "in che modo", "come mai"),
}
_PHRASE_RE = {
    lang: re.compile(r"(?<!\w)(?:" + "|".join(re.escape(p) for p in phrases) + r")(?!\w)")
    for lang, phrases in _PHRASE_CUES.items()
}

_FOLLOW_UP_STARTS: dict[str, tuple[str, ...]] = {
    "en": ("and", "but", "then", "what about", "how about", "why", "what if", "in that case", "suppose", "assuming",
           "let s say", "say ", "specifically", "more specifically", "how exactly", "what exactly", "which one",
           "for example", "for instance", "even if", "if "),
    "de": ("und", "aber", "dann", "warum", "was ist wenn", "was wenn", "und wenn", "angenommen", "konkret", "genauer"),
    "it": ("e se", "e quindi", "ma", "poi", "perché", "perche", "supponi", "ipotizza", "in che senso", "in particolare",
           "per esempio"),
}
_ASKS_AGAIN: dict[str, tuple[str, ...]] = {
    "en": ("what do you mean", "can you elaborate", "could you elaborate", "can you clarify", "could you clarify",
           "can you be more specific", "could you be more specific", "can you give an example", "give me an example"),
    "de": ("was meinen sie", "können sie das genauer", "könnten sie das genauer", "ein beispiel"),
    "it": ("cosa intendi", "cosa intende", "puoi essere più preciso", "puoi fare un esempio", "un esempio"),
}
# The interviewer says outright that the topic changes: never a follow-up.
_NEW_TOPIC: dict[str, tuple[str, ...]] = {
    "en": ("next question", "let s move on", "moving on", "switching to", "different topic", "another topic",
           "new topic", "let s talk about", "let s switch"),
    "de": ("nächste frage", "weiter zu", "anderes thema", "wechseln wir"),
    "it": ("prossima domanda", "passiamo a", "altro argomento", "cambiamo"),
}
_STOP = frozenset("""the a an and or of to in on for with is are was were be been it its this that these those you your
we our they their what how why when where which who do does did can could would should will have has had not any some
about from into than then there here also just like very more most much many other same such only over under
und oder der die das ein eine einen ist sind war wie was wer wo wann warum mit von zu für auf bei nicht auch noch
einem einer eines dem den des vom zum zur ihre ihren ihrem ihnen euch würden würde wurde wurden werden wird sollte
sollten könnte könnten können kann muss müssen haben hatte habe sein sich dass aber denn weil wenn dann doch schon
mehr sehr gibt geben machen macht heute gerne einmal bitte welche welcher welches welchen wofür wozu womit woran
darauf dabei dafür damit
il lo la le gli un una e o di da in con per su come cosa che chi dove quando perché non anche più
sulla sullo sui nel nella nei nelle degli delle dello della dei alla allo agli alle sono siamo siete hanno abbiamo
può possono potrebbe potresti vorrei vuoi quale quali""".split())
_REFERENCES: dict[str, frozenset[str]] = {
    "en": frozenset({"that", "this"}),
    "de": frozenset({"dabei"}),
    "it": frozenset({"quello", "quella"}),
}

# Whole-utterance matches, or a phrase followed by at most four words with no question cue.
_SMALL_TALK: dict[str, tuple[str, ...]] = {
    "en": ("thanks", "thank you", "great", "sounds good", "good", "perfect", "cool", "nice", "yes",
           "yeah", "right", "got it", "that makes sense", "interesting", "ok", "okay", "hello", "hi",
           "can you hear me", "can you see my screen", "can you see me"),
    "de": ("danke", "vielen dank", "danke schön", "gut", "super", "genau", "ja", "prima",
           "alles klar", "verstanden", "hallo", "ok", "okay", "können sie mich hören",
           "hören sie mich", "sehen sie meinen bildschirm"),
    "it": ("grazie", "grazie mille", "perfetto", "bene", "va bene", "ok", "okay", "sì", "si",
           "mi senti", "mi sente", "mi vedi", "ci sei"),
}


def _has_cue(core: str, language: Language) -> bool:
    words = core.split()
    if words and words[0] in _START_CUES[language]:
        return True
    if language == "de" and words[:1] == ["wir"] and "sie" in words[1:]:
        return True      # "Wie konfigurieren Sie ..." heard as "Wir konfigurieren Sie ...": a statement never addresses Sie
    return _PHRASE_RE[language].search(core) is not None


_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")


# Words that open a subordinate clause as often as a question ("When you are home we can resume ...").
_CLAUSE_END = re.compile(r"[.!?;:,]+\s*")      # also commas: "Sure, if X still drops, what would you check?"
_CLAUSE_OPENERS = frozenset("when where if quando dove wann wo".split())


# A German comma opens a subordinate or relative clause: "..., was ich nicht glaube, ..." is no question.
_GERMAN_WH = frozenset("wie wieso weshalb warum was wann wo wer welche welcher welches".split())
_CLAUSE_SPLIT = re.compile(r"([.!?;:,]+)\s*")
# Tag questions ("..., ok?", "..., vero?") ask for agreement; they are not a question to answer.
_TAG_WORDS = frozenset("ok okay right no vero giusto eh ja oder wahr".split())


def _has_question_mark(text: str) -> bool:
    """A "?" that ends something other than a tag: Whisper writes "ok?" at the end of a statement the speaker confirms."""
    for part in re.findall(r"([^?]*)\?", text):
        words = _WORD.findall(part.lower())
        if not words or words[-1] not in _TAG_WORDS:
            return True
    return False


def _has_sentence_cue(text: str, language: Language) -> bool:
    """A question cue at the start of a later sentence, so a question after a scene-setting sentence still counts."""
    parts = _CLAUSE_SPLIT.split(text)       # clause, separator, clause, ...
    for i in range(0, len(parts), 2):
        core = " ".join(_WORD.findall(parts[i].lower()))
        words = core.split()
        after_comma = i > 0 and parts[i - 1].startswith(",")
        if language == "de" and after_comma and words[:1] and words[0] in _GERMAN_WH:
            continue
        if len(words) >= 4 and words[0] not in _CLAUSE_OPENERS and _has_cue(core, language):
            return True
    return False


def _is_small_talk(core: str, language: Language) -> bool:
    for phrase in _SMALL_TALK[language]:
        if core == phrase:
            return True
        if core.startswith(phrase + " "):
            rest = core[len(phrase) + 1:]
            if len(rest.split()) <= 4 and not _has_cue(rest, language):
                return True
    return False


def _content(text: str) -> frozenset[str]:
    return frozenset(w for w in _WORD.findall(text.lower()) if len(w) >= 4 and w not in _STOP)


def _is_follow_up(core: str, language: Language, previous: str = "", by_overlap: bool = True) -> bool:
    """Most follow-ups clarify or refine the question just asked: short, an opener like "what if", a reference
    ("that"), a request to elaborate, or the same subject words as the earlier question."""
    if any(core.startswith(p) for p in _NEW_TOPIC[language]):
        return False
    if any(core.startswith(p) for p in _ASKS_AGAIN[language]):
        return True
    words = core.split()
    if len(words) > FOLLOW_UP_LONG_WORDS:
        return False
    starts = any(core == s.strip() or core.startswith(s if s.endswith(" ") else s + " ") for s in _FOLLOW_UP_STARTS[language])
    if len(words) <= FOLLOW_UP_MAX_WORDS and (starts or _REFERENCES[language] & set(words)):
        return True
    if " in that case" in f" {core}":
        return True
    if not by_overlap:
        return False
    shared = len(_content(core) & _content(previous))
    if len(words) > OVERLAP_LONG_WORDS:        # a long, self-contained question needs a real overlap, not one or two words
        return shared >= 3
    return shared >= 2 or (shared >= 1 and len(words) <= 6) or (starts and shared >= 1)


def _jaccard(a: frozenset[str], b: frozenset[str]) -> float:
    return len(a & b) / len(a | b)


class QuestionGate:
    def __init__(self, max_recent: int = 5):
        self._recent: deque[frozenset[str]] = deque(maxlen=max_recent)
        self._last: tuple[str, int] | None = None   # (text, now_ms) of the last accepted question
        self._open: tuple[int, bool] | None = None   # (end ms, ended with . ? or !) of the last spoken question

    def decide(self, text: str, language: Language, now_ms: int = 0, hold: bool = False,
               start_ms: int | None = None) -> GateDecision:
        """`hold`: a new question does not become the thread that follow-ups attach to (the held one stays).
        `start_ms`: when this speech began; a pause longer than the endpointer's 700 ms can split one question in
        two, and the second half, which is no question on its own, then completes the first."""
        clean = " ".join(text.split())
        opened, self._open = self._open, None
        words = _WORD.findall(clean.lower())
        if (opened is not None and start_ms is not None and 0 <= start_ms - opened[0] <= CONTINUATION_GAP_MS
                and self._last is not None and 0 < len(words) <= CONTINUATION_MAX_WORDS
                and (not opened[1] or words[0] in _CARRIES_ON[language])):
            core = " ".join(words)
            question = _has_question_mark(clean) or _has_cue(core, language) or _has_sentence_cue(clean, language)
            if not question and not _is_small_talk(core, language):
                merged = join_rest(self._last[0], clean)
                self._last = (merged, now_ms)
                self._open = (now_ms, bool(_FINISHED.search(clean)))
                return GateDecision(kind="continuation", text=merged, own=clean)
        clean = _LEADING_FILLER.sub("", clean, count=1).strip()
        core = " ".join(_WORD.findall(clean.lower()))
        if not core:
            return _ignore("empty")
        if _is_small_talk(core, language):
            return _ignore("small_talk")

        question = _has_question_mark(clean) or _has_cue(core, language) or _has_sentence_cue(clean, language)
        if (question and self._last is not None and now_ms - self._last[1] <= FOLLOW_UP_WINDOW_MS
                and _is_follow_up(core, language, self._last[0])):
            kind = "follow_up"
            candidate = f"{self._last[0]} Follow-up: {clean}"
        elif not question:
            return _ignore("not_a_question")
        elif len(core.split()) < MIN_QUESTION_WORDS and not _names_a_subject(core):
            return _ignore("too_short")
        else:
            kind = "new_question"
            candidate = clean

        tokens = frozenset(_WORD.findall((clean if kind == "follow_up" else candidate).lower()))
        if any(_jaccard(tokens, seen) >= DUPLICATE_JACCARD for seen in self._recent):
            return _ignore("duplicate")
        self._recent.append(tokens)
        if kind == "follow_up" or not hold:
            self._last = (candidate, now_ms)
            self._open = (now_ms, bool(_FINISHED.search(clean)))
        return GateDecision(kind=kind, text=candidate, own=clean if kind == "follow_up" else "")

    def would_follow(self, text: str, language: Language) -> bool:
        """Whether typed `text` reads as a refinement of the last question (no state is changed). Only explicit cues
        count ("what if", "and", "that"); sharing a few words with the last question does not, since a typed question
        is far more often a new one."""
        if self._last is None:
            return False
        clean = _LEADING_FILLER.sub("", " ".join(text.split()), count=1).strip()
        core = " ".join(_WORD.findall(clean.lower()))
        return bool(core) and _is_follow_up(core, language, self._last[0], by_overlap=False)

    def attach(self, text: str, now_ms: int = 0) -> GateDecision:
        """`text` is a follow-up of the last question because the user said so (a typed follow-up)."""
        if self._last is None:
            raise ValueError("there is no question to follow up on")
        clean = " ".join(text.split())
        candidate = f"{self._last[0]} Follow-up: {clean}"
        self._last = (candidate, now_ms)
        self._open = None
        return GateDecision(kind="follow_up", text=candidate, own=clean)

    def new_topic(self) -> None:
        """The next question starts a fresh thread, whatever it sounds like."""
        self._last = None
        self._open = None

    def adopt(self, text: str, now_ms: int | None = None) -> None:
        """Make `text` the question the next follow-up attaches to (a follow-up that was really a new question,
        or a problem that appeared on the shared screen)."""
        self._last = (text, now_ms if now_ms is not None else (self._last[1] if self._last else 0))
        self._open = None

    def reset(self) -> None:
        self._recent.clear()
        self._last = None
        self._open = None


def join_rest(question: str, rest: str) -> str:
    """A question cut by a pause, completed: the "?" Whisper put at the cut goes, the rest follows."""
    return f"{_FINISHED.sub('', question).rstrip()} {rest}"


def _names_a_subject(core: str) -> bool:
    found = _DEFINITION.match(core)
    return bool(found) and found.group(1) not in _NOTHING_NAMED


def _ignore(reason: str) -> GateDecision:
    return GateDecision(kind="ignore", text="", reason=reason)
