#!/usr/bin/env python3
"""Look up the best prepared answer for a spoken question (standard library only).

Usage: python3 query.py "pod stuck in container creating" [-k 3] [--lang de]
As a module: from query import Bank; Bank().lookup(text, language="en") -> (decision, candidates)

Decision is 'prepared' when one entry clearly matches (use its layered answer at once), otherwise
'live' (send the question to Claude, with the candidates as context).

Matching: the question is tokenised, stop words (including spoken filler) are dropped, German and Italian
common nouns are mapped to their English technical terms (GLOSSARY), and a few spoken DevOps synonyms are
added as alternatives (SYNONYMS). Tokens are reduced with a light suffix stemmer on both sides. BM25 over the
FTS5 index ranks the candidates; coverage is the share of question words that also appear in the entry's
question, aliases and keywords. The thresholds per language are in THRESHOLDS; measured numbers are in
kb/eval/RESULTS.md.
"""
import json
import re
import sqlite3
import sys
import time
from pathlib import Path

DB = Path(__file__).parent / "build" / "kb.sqlite"
STOP = set("""a an the and or of to in on for with is are was were be been it its this that these those do does
did how what why when where which who whom would could should can you your we our i me my about into over
under from by at as if then than so not no yes tell explain describe difference between mean means used use
using work works please give example examples things thing like any some more most
der die das den dem des ein eine einen einem einer und oder ist sind war waren wie was warum wann wo welche
welcher wer wird werden wurde kann können könnte würde sollte du dein deine ich mein meine wir unser mit für
von zu im am auf aus bei nach über unter als wenn dann nicht kein keine bitte erkläre beschreibe
unterschied zwischen bedeutet verwendet zuerst
il lo la gli le un uno una è sono era come cosa perché quando dove quale quali chi viene vengono può
potrebbe dovrebbe tu tuo tua io mio mia noi nostro con per di da su del della dei delle al alla nel nella
poi non nessun prego spiega spiegami descrivi differenza tra significa usato esempio""".split())
# Spoken filler and discourse words that carry no topic.
FILLER = set("""so okay ok well um uh yeah actually really just also kind sort maybe quick question wondering
walk through way ways tell told let know think going get got need want want's i'd you'd we'd
one ones something someone anyone everything anything thing happens happen happening look
dealing deal handle handling time times lot lots bit wire keep keeping make made ever""".split())
STOP |= FILLER
# Words that carry no topic in German and Italian questions. Applied only to those languages: "ci", "ad" or "es" are
# technical terms in an English question.
EXTRA_STOP = {
    "de": set("""funktioniert funktionieren braucht brauche brauchen muss soll machen mache macht geht gibt tue tun tut woran wozu wieso
welchen welches eigentlich genau mal schon einer doch auch nur noch dass damit ob sich man mir mich dir dich ihr ihre
sie es hat habe haben hatte bin bist sein seine heißt wirklich erklär erklären sagen zeig zeige ganz mehr viel viele
sehr gut besser beim vom zum zur ins ans""".split()),
    "it": set("""che cosè cos fa fanno funziona funzionano serve servono devo deve posso può fare faccio fai mi ti ci si ne più molto
sempre anche solo ancora quindi quanto quanti dimmi spiegare spieghi mostrami vorrei voglio ho ha hanno essere stato
funziona perche cosi cioè ad ed sul sulla nei nelle dal dalla dai dalle""".split()) - {"ci", "ad", "ed"},
}

# German and Italian nouns and verbs that recur in DevOps questions, mapped to the English terms used in
# the entries. Technical terms (pod, docker, kubectl ...) already match and are not listed.
GLOSSARY = {
    "de": {
        "replikate": ["replica"], "replika": ["replica"], "container": ["container"], "speicher": ["memory", "storage"],
        "speicherplatz": ["disk"], "festplatte": ["disk"], "netzwerk": ["network"], "protokoll": ["log"],
        "protokolle": ["log"], "fehler": ["error"], "datei": ["file"], "dateien": ["file"],
        "bereitstellung": ["deployment", "deploy"], "ausfall": ["outage"], "zertifikat": ["certificate"],
        "zertifikate": ["certificate"], "schlüssel": ["key"], "geheimnis": ["secret"], "geheimnisse": ["secret"],
        "kosten": ["cost"], "dienst": ["service"], "dienste": ["service"], "abhängigkeiten": ["dependency"],
        "freigabe": ["approval"], "neustart": ["restart"], "namensauflösung": ["dns"], "anfrage": ["request"],
        "anfragen": ["request"], "überwachung": ["monitoring"], "grafikkarte": ["gpu"], "grafikkarten": ["gpu"],
        "knoten": ["node"], "rechenzentrum": ["datacenter"], "speicherleck": ["leak", "memory"],
        "lastverteilung": ["load", "balancer"], "tests": ["test"], "prüfen": ["check"], "backup": ["backup"],
        "sicherung": ["backup"], "logs": ["log"], "metriken": ["metric"], "alarm": ["alert"], "alarme": ["alert"],
    },
    "it": {
        "errore": ["error"], "errori": ["error"], "file": ["file"], "disco": ["disk"], "spazio": ["space"],
        "registro": ["log"], "log": ["log"], "richiesta": ["request"], "richieste": ["request"],
        "repliche": ["replica"], "replica": ["replica"], "certificato": ["certificate"], "certificati": ["certificate"],
        "segreti": ["secret"], "segreto": ["secret"], "costi": ["cost"], "costo": ["cost"],
        "distribuzione": ["deployment", "deploy"], "interruzione": ["outage"], "rete": ["network"],
        "chiave": ["key"], "dipendenze": ["dependency"], "approvazione": ["approval"], "riavvio": ["restart"],
        "scalare": ["scale"], "memoria": ["memory"], "archiviazione": ["storage"], "risorsa": ["resource"],
        "risorse": ["resource"], "monitoraggio": ["monitoring"], "bilanciatore": ["load", "balancer"],
        "servizio": ["service"], "servizi": ["service"], "dati": ["data"], "immagine": ["image"],
        "immagini": ["image"], "nodo": ["node"], "nodi": ["node"], "test": ["test"], "allarme": ["alert"],
        "allarmi": ["alert"], "metriche": ["metric"], "backup": ["backup"],
    },
}

# Spoken DevOps synonyms: a question word also matches the listed entry-vocabulary terms.
SYNONYMS = {
    "k8s": ["kubernetes"], "cpu": ["cpu"], "ram": ["memory"], "disk": ["storage", "filesystem"],
    "storage": ["disk", "volume"], "logs": ["logging"], "log": ["logging"], "logging": ["log"],
    "tests": ["testing"], "test": ["testing"], "testing": ["test"], "secrets": ["credentials", "secret"],
    "credentials": ["secret"], "tokens": ["token", "credential"], "cert": ["certificate", "tls"],
    "certificate": ["cert", "tls"], "https": ["tls"], "ssl": ["tls"], "tls": ["ssl"], "dns": ["resolution"],
    "pipeline": ["ci", "cd"], "rollback": ["revert", "rollback"], "rollout": ["deploy", "deployment"],
    "deploy": ["deployment", "release"], "deployment": ["deploy"], "release": ["deploy"],
    "autoscale": ["autoscaling", "hpa"], "autoscaling": ["autoscale", "scale"], "scale": ["scaling", "autoscaling"],
    "scaling": ["scale"], "bill": ["cost", "spend"], "cost": ["spend", "bill"], "spend": ["cost"],
    "expensive": ["cost"], "vcs": ["version", "git"], "version": ["git"], "git": ["version"],
    "replicas": ["replica", "standby"], "replica": ["standby"], "standby": ["replica"],
    "alerts": ["alert", "alertmanager"], "alert": ["alerting", "alertmanager"], "paged": ["alert", "oncall"],
    "oncall": ["on-call"], "on-call": ["oncall"], "container": ["docker"], "containers": ["docker", "container"],
    "image": ["container"], "images": ["container", "docker"], "traces": ["trace", "tracing"],
    "tracing": ["trace"], "metrics": ["metric"], "metric": ["metrics"], "fix": ["remediation"],
    "gpus": ["gpu"], "remote": ["ssh"], "ssh": ["remote"], "dependencies": ["dependency", "pin"],
    "pin": ["pinning"], "pinned": ["pin"], "drift": ["drift", "change"], "hostname": ["dns"],
}

# Lower bounds per language: (min coverage, min score margin). Coverage is the share of question words found
# in the entry; the margin is how far the best BM25 score must lead the runner-up.
THRESHOLDS = {"en": (0.5, 0.25), "de": (0.5, 0.25), "it": (0.5, 0.25)}
WEIGHTS = "0.0, 10.0, 8.0, 4.0, 2.0, 1.0, 1.0, 0.5, 0.5, 6.0, 6.0"  # id, question, aliases, keywords, headline, bullets, approach, detail, followups, aliases_de, aliases_it
ENGLISH_COLUMNS = "question aliases keywords headline bullets approach detail followups"


def stem(word):
    """Light suffix stripping, applied identically to questions and entries."""
    w = word
    if len(w) > 4 and w.endswith("ies"):
        return w[:-3] + "y"
    if len(w) > 4 and w.endswith("sses"):
        return w[:-2]
    if len(w) > 3 and w.endswith("s") and not w.endswith(("ss", "us", "is")):
        w = w[:-1]
    for suffix in ("ing", "ed"):
        if len(w) > len(suffix) + 3 and w.endswith(suffix):
            w = w[: -len(suffix)]
            if len(w) > 3 and w[-1] == w[-2] and w[-1] not in "sl" and w[-1].isalpha():
                w = w[:-1]
            break
    return w


def raw_tokens(text, language="en"):
    """Question words: lower case, stop words dropped, glossary applied, not stemmed (FTS5 stems them)."""
    glossary = GLOSSARY.get(language, {})
    out = []
    for raw in re.findall(r"\w[\w.+#'-]*", text.lower()):
        word = raw.replace("'", "")
        if word in STOP or word in EXTRA_STOP.get(language, ()) or len(word) < 2:
            continue
        for mapped in glossary.get(word, [word]):
            out.extend(part for part in mapped.split() if part not in STOP)
    return out


def tokens(text, language="en"):
    """raw_tokens, stemmed with stem() for the coverage check against entry text."""
    return [stem(w) for w in raw_tokens(text, language)]


def alternatives(word):
    """The word and its spoken synonyms, as (stemmed set, raw set)."""
    raw = {word}
    for syn in SYNONYMS.get(word, []):
        raw.update(syn.split())
    return {stem(w) for w in raw}, raw


class Bank:
    def __init__(self, path=DB):
        self.db = sqlite3.connect(path)

    def candidates(self, text, k=5, language="en"):
        words = list(dict.fromkeys(raw_tokens(text, language)))
        if not words:
            return []
        alts = {w: alternatives(w) for w in words}  # word -> (stemmed alternatives, raw alternatives)
        terms = sorted({r for _, raw in alts.values() for r in raw})
        columns = ENGLISH_COLUMNS + (f" aliases_{language}" if language in ("de", "it") else "")
        query = "{%s} : (%s)" % (columns, " OR ".join('"%s"' % t.replace('"', "") for t in terms))
        rows = self.db.execute(
            f"SELECT id, bm25(fts, {WEIGHTS}) AS score FROM fts WHERE fts MATCH ? ORDER BY score LIMIT ?",
            (query, k)).fetchall()
        result = []
        for entry_id, score in rows:
            body = json.loads(self.db.execute("SELECT body FROM entries WHERE id=?", (entry_id,)).fetchone()[0])
            wording = (body.get("aliases_i18n") or {}).get(language, []) if language != "en" else []
            haystack = set(tokens(" ".join([body["question"], *body["aliases"], *body["keywords"]]), "en"))
            haystack |= set(tokens(" ".join(wording), language))
            matched = sum(1 for w in words if alts[w][0] & haystack)
            result.append({"id": entry_id, "score": -score, "coverage": matched / len(words), "entry": body})
        return result

    def lookup(self, text, k=3, min_coverage=None, min_margin=None, language="en"):
        default_cov, default_margin = THRESHOLDS.get(language, THRESHOLDS["en"])
        min_coverage = default_cov if min_coverage is None else min_coverage
        min_margin = default_margin if min_margin is None else min_margin
        found = self.candidates(text, k=max(k, 2), language=language)
        if not found:
            return "live", []
        best = found[0]
        runner_up = found[1]["score"] if len(found) > 1 else 0.0
        clear = best["score"] > 0 and (best["score"] - runner_up) / best["score"] >= min_margin
        if best["coverage"] >= min_coverage and (clear or best["coverage"] >= 0.9):
            return "prepared", found[:k]
        return "live", found[:k]


def main():
    args = sys.argv[1:]
    k, language = 3, "en"
    if "-k" in args:
        i = args.index("-k")
        k = int(args[i + 1])
        del args[i:i + 2]
    if "--lang" in args:
        i = args.index("--lang")
        language = args[i + 1]
        del args[i:i + 2]
    text = " ".join(args)
    bank = Bank()
    start = time.perf_counter()
    decision, found = bank.lookup(text, k=k, language=language)
    ms = (time.perf_counter() - start) * 1000
    print(f"{decision}  ({ms:.1f} ms)")
    for item in found:
        e = item["entry"]
        print(f"  {item['score']:6.2f}  cov {item['coverage']:.2f}  {e['id']}: {e['headline']}")


if __name__ == "__main__":
    main()
