"""Question gate: table-driven cues per language, small talk, follow-ups, duplicates. No model."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from secondchair.gate import QuestionGate

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"

CASES = [
    # English
    ("en", "How would you design a highly available etcd cluster?", "new_question"),
    ("en", "Walk me through how a pod gets scheduled.", "new_question"),
    ("en", "Let's run through your CI/CD pipeline, from commit to production.", "new_question"),
    ("en", "Take me through how you would roll out a cluster upgrade.", "new_question"),
    ("en", "We will go through the process and the next steps together.", "ignore"),
    ("en", "Tell me about a time you resolved an outage.", "new_question"),
    ("en", "Describe the trade-offs between Helm and Kustomize.", "new_question"),
    ("en", "What happens when the kube-scheduler cannot place a pod?", "new_question"),
    ("en", "Explain the difference between TCP and UDP.", "new_question"),
    ("en", "Okay, so what is a Kubernetes Service?", "new_question"),
    ("en", "What is InfraCost?", "new_question"),
    ("en", "What is that?", "ignore"),
    ("de", "Was ist Containerisierung?", "new_question"),
    ("de", "Was ist das?", "ignore"),
    ("it", "Che cos'è Kafka?", "new_question"),
    ("en", "Thanks, that was helpful.", "ignore"),
    ("en", "Can you hear me?", "ignore"),
    ("en", "Can you hear me okay?", "ignore"),
    ("en", "Sounds good.", "ignore"),
    ("en", "Great, thanks a lot.", "ignore"),
    ("en", "Why?", "ignore"),
    ("en", "Well, I think we are done.", "ignore"),
    # German
    ("de", "Wie würden Sie eine Datenbank hochverfügbar aufbauen?", "new_question"),
    ("de", "Erklären Sie den Unterschied zwischen Deployment und StatefulSet.", "new_question"),
    ("de", "Wir konfigurieren Sie TLS 1.3 auf nginx, ohne ältere Clients zu brechen", "new_question"),
    ("de", "Wir sind heute zu dritt im Team und freuen uns auf das Gespräch", "ignore"),
    ("it", "Su cosa metti un alert, e perché è meglio allarmarsi sui sintomi?", "new_question"),
    ("it", "In che modo ripristini un database da un backup incrementale?", "new_question"),
    ("de", "Was passiert, wenn ein Pod sein Speicherlimit überschreitet?", "new_question"),
    ("de", "Beschreiben Sie, wie ein Load Balancer Anfragen verteilt.", "new_question"),
    ("de", "Warum ist das so?", "new_question"),
    ("de", "Können Sie mich hören?", "ignore"),
    ("de", "Danke, das war hilfreich.", "ignore"),
    ("de", "Ja, genau.", "ignore"),
    # Italian
    ("it", "Come funziona lo scheduler di Kubernetes?", "new_question"),
    ("it", "Puoi spiegare come funziona un load balancer?", "new_question"),
    ("it", "Mi racconti di un incidente in produzione.", "new_question"),
    ("it", "Qual è la differenza tra Terraform e Ansible?", "new_question"),
    ("it", "Cosa succede quando un nodo va offline?", "new_question"),
    ("it", "Grazie, perfetto.", "ignore"),
    ("it", "Mi senti?", "ignore"),
    # A statement that carries a tag ("ok?") or a relative clause is no question (CoreView call, 5 Nov).
    ("it", "e altri posti, ok? Non siamo microdisfatti in queste regioni, e quindi il prodotto azienda, non so se hai fatto un giro sul nostro sito", "ignore"),
    ("de", "Ob das ein Blocker ist, was ich jetzt nicht glaube, aber ich setz mal davon aus, dass ich mich Ende Woche melden kann", "ignore"),
    ("it", "Come faresti il rollout di un cluster, ok?", "new_question"),
    ("de", "Okay. Was würden Sie als erstes prüfen?", "new_question"),
    ("de", "Haben Sie Erfahrung mit Terraform, oder?", "new_question"),
]


@pytest.mark.parametrize("language, text, expected", CASES)
def test_single_utterance_classification(language, text, expected):
    decision = QuestionGate().decide(text, language, 0)
    assert decision.kind == expected
    if expected == "ignore":
        assert decision.text == ""
        assert decision.reason
    else:
        assert decision.text


def test_leading_fillers_are_stripped_from_the_question():
    gate = QuestionGate()
    d = gate.decide("Okay, so, how would you debug a CrashLoopBackOff pod?", "en", 0)
    assert d.kind == "new_question"
    assert d.text == "how would you debug a CrashLoopBackOff pod?"
    d = QuestionGate().decide("Alright, what is an Ingress controller?", "en", 0)
    assert d.text == "what is an Ingress controller?"


def test_small_talk_is_reported_as_such():
    assert QuestionGate().decide("Sounds good.", "en", 0).reason == "small_talk"


def test_english_follow_up_joins_the_previous_question():
    gate = QuestionGate()
    root = gate.decide("How would you scale etcd in production?", "en", 0)
    assert root.kind == "new_question"
    follow = gate.decide("And what about backups?", "en", 30_000)
    assert follow.kind == "follow_up"
    assert follow.text == "How would you scale etcd in production? Follow-up: And what about backups?"


def test_follow_up_expires_after_two_minutes():
    gate = QuestionGate()
    gate.decide("How would you scale etcd in production?", "en", 0)
    d = gate.decide("And what about backups?", "en", 121_000)
    assert d.kind == "new_question"
    assert d.text == "And what about backups?"


def test_german_follow_up_with_dabei():
    gate = QuestionGate()
    gate.decide("Wie würden Sie eine Datenbank hochverfügbar aufbauen?", "de", 0)
    d = gate.decide("Und was passiert dabei?", "de", 15_000)
    assert d.kind == "follow_up"
    assert d.text.startswith("Wie würden Sie")
    assert d.text.endswith("Follow-up: Und was passiert dabei?")


def test_italian_follow_up_with_e_se():
    gate = QuestionGate()
    gate.decide("Puoi spiegare come funziona un load balancer?", "it", 0)
    d = gate.decide("E se il bilanciatore fosse in un'altra zona?", "it", 20_000)
    assert d.kind == "follow_up"


def test_repeated_question_is_a_duplicate():
    gate = QuestionGate()
    assert gate.decide("How would you scale etcd in production?", "en", 0).kind == "new_question"
    d = gate.decide("How would you scale etcd in production?", "en", 1_000)
    assert (d.kind, d.reason) == ("ignore", "duplicate")


def test_near_duplicate_above_jaccard_threshold_is_a_duplicate():
    # 7 shared tokens out of 8 (Jaccard 0.875, threshold 0.8)
    gate = QuestionGate()
    gate.decide("How would you scale etcd in production?", "en", 0)
    d = gate.decide("How would you scale etcd in production today?", "en", 60_000)
    assert (d.kind, d.reason) == ("ignore", "duplicate")


def test_different_question_is_not_a_duplicate():
    gate = QuestionGate()
    gate.decide("How would you scale etcd in production?", "en", 0)
    assert gate.decide("How would you back up etcd?", "en", 1_000).kind != "ignore"


def test_duplicates_are_only_remembered_for_max_recent_questions():
    gate = QuestionGate(max_recent=2)
    first = "How would you scale etcd in production?"
    gate.decide(first, "en", 0)
    gate.decide("Explain how the Linux OOM killer chooses a victim.", "en", 1_000)
    gate.decide("What does a Kubernetes readiness probe check?", "en", 2_000)
    assert gate.decide(first, "en", 3_000).kind == "new_question"


def test_reset_forgets_recent_questions():
    gate = QuestionGate()
    gate.decide("How would you scale etcd in production?", "en", 0)
    gate.reset()
    assert gate.decide("How would you scale etcd in production?", "en", 1_000).kind == "new_question"


def test_fixture_entries_are_well_formed():
    entries = json.loads((FIXTURES / "scripts.json").read_text(encoding="utf-8"))
    assert len(entries) == 24
    assert len({e["id"] for e in entries}) == 24
    for i, entry in enumerate(entries):
        assert entry["language"] in {"en", "de", "it"}
        assert entry["expect_gate"] in {"new_question", "follow_up", "ignore"}
        assert entry["text"].strip()
        if entry["expect_gate"] == "ignore":
            assert entry["expected_kb_topic_hint"] is None
        else:
            assert entry["expected_kb_topic_hint"]
        if entry["expect_gate"] == "follow_up":
            previous = entries[i - 1]
            assert previous["expect_gate"] == "new_question"
            assert previous["language"] == entry["language"]


def test_question_after_a_scene_setting_sentence_is_found():
    text = ("Okay, switching to incidents. A deploy finishes and shortly after, error rates spike. "
            "What's your step-by-step approach in the first few minutes?")
    d = QuestionGate().decide(text, "en", 0)
    assert d.kind == "new_question"
    assert d.text.startswith("switching to incidents")


def test_statements_without_a_cue_are_still_ignored():
    d = QuestionGate().decide("We deployed on Friday. The error rate went up afterwards.", "en", 0)
    assert (d.kind, d.reason) == ("ignore", "not_a_question")


def test_sure_opener_is_stripped():
    d = QuestionGate().decide("Sure, how would you roll back a failed deployment?", "en", 0)
    assert d.text == "how would you roll back a failed deployment?"


def test_subordinate_clause_after_small_talk_is_not_a_question():
    text = "Certo, restiamo semplici ora. Quando sei a casa possiamo riprendere nel dettaglio."
    assert QuestionGate().decide(text, "it", 0).kind == "ignore"


def test_question_after_a_scene_setting_clause_and_a_comma_is_found():
    gate = QuestionGate()
    text = "Sure, if top looks normal but SSH still drops intermittently, what one network signal would you check"
    assert gate.decide(text, "en", 1000).kind == "new_question"


def test_clarification_and_refinement_stay_on_the_same_question():
    gate = QuestionGate()
    gate.decide("How would you debug a pod that keeps restarting in Kubernetes?", "en", 0)
    for said in ("What if the logs are empty?", "Can you elaborate on the probes?", "But what about the node itself?",
                 "How would you back up the pod volumes in that case?"):
        d = gate.decide(said, "en", 20_000)
        assert d.kind == "follow_up", said
        assert d.own == said


def test_a_new_subject_or_an_announced_topic_change_is_a_new_question():
    gate = QuestionGate()
    gate.decide("How would you debug a pod that keeps restarting in Kubernetes?", "en", 0)
    assert gate.decide("How do you manage Terraform state across environments?", "en", 10_000).kind == "new_question"
    gate.decide("Which backend would you pick for the Terraform state?", "en", 20_000)
    d = gate.decide("Next question: what is the difference between TCP and UDP?", "en", 30_000)
    assert d.kind == "new_question"


def test_new_topic_starts_a_fresh_thread():
    gate = QuestionGate()
    gate.decide("How would you debug a pod that keeps restarting in Kubernetes?", "en", 0)
    gate.new_topic()
    assert gate.decide("What if the logs are empty?", "en", 5_000).kind == "new_question"


@pytest.mark.parametrize("language,first,second", [
    ("de", "Wie würden Sie ein Rolling Update von einem Ceph-Cluster im Betrieb planen?",
     "Schön, dass wir uns heute sprechen. Wie würden Sie einen hängenden NFS-Mount auf einem Produktionsserver untersuchen?"),
    ("de", "Wie würden Sie ein Rolling Update von einem Ceph-Cluster im Betrieb planen?",
     "Wie würden Sie einen hängenden NFS-Mount auf einem Produktionsserver untersuchen?"),
    ("it", "Come pianificheresti un aggiornamento progressivo di un cluster Ceph in produzione?",
     "Come analizzeresti un mount NFS bloccato su un server di produzione dove gli utenti aspettano?"),
])
def test_an_unrelated_full_question_is_not_a_follow_up_because_of_function_words(language, first, second):
    """Words like einem or würden are in every German question: sharing them says nothing about the topic."""
    gate = QuestionGate()
    gate.decide(first, language, 0)
    assert gate.decide(second, language, 20_000).kind == "new_question"


def test_a_real_german_refinement_still_follows_the_question():
    gate = QuestionGate()
    gate.decide("Wie würden Sie ein Rolling Update von einem Ceph-Cluster im Betrieb planen?", "de", 0)
    for said in ("Und wie planen Sie das Rolling Update vom Ceph-Cluster im Betrieb genauer?",
                 "Und was passiert dabei mit den Clients?"):
        assert gate.decide(said, "de", 20_000).kind == "follow_up", said


def test_a_question_split_by_a_pause_is_completed_by_the_rest():
    """Heard on Dec 3: a pause after "la differenza" cut the question in two and the second half was dropped."""
    gate = QuestionGate()
    first = gate.decide("mi puoi spiegare esattamente la differenza", "it", 4_000, start_ms=1_000)
    assert first.kind == "new_question"
    rest = gate.decide("tra un componente Service in Kubernetes e un componente Load Balancer", "it", 9_000,
                       start_ms=5_200)
    assert rest.kind == "continuation"
    assert rest.own == "tra un componente Service in Kubernetes e un componente Load Balancer"
    assert rest.text == ("mi puoi spiegare esattamente la differenza "
                         "tra un componente Service in Kubernetes e un componente Load Balancer")
    follow = gate.decide("E se il Service è di tipo NodePort?", "it", 30_000, start_ms=28_000)
    assert follow.kind == "follow_up" and follow.text.startswith(rest.text)


@pytest.mark.parametrize("first, gap_ms", [
    ("Explain the difference between TCP and UDP.", 500),   # the question was finished
    ("explain the difference between TCP", 6_000),           # too long a pause: something else is being said
])
def test_words_after_a_finished_question_or_a_long_pause_are_not_a_continuation(first, gap_ms):
    gate = QuestionGate()
    gate.decide(first, "en", 3_000, start_ms=0)
    d = gate.decide("I think we can move on", "en", 3_000 + gap_ms + 2_000, start_ms=3_000 + gap_ms)
    assert d.kind == "ignore"


def test_a_new_question_after_an_unfinished_one_is_still_a_question():
    gate = QuestionGate()
    gate.decide("how would you design a cache for", "en", 3_000, start_ms=0)
    d = gate.decide("What is a Kubernetes Service?", "en", 6_000, start_ms=4_000)
    assert d.kind == "new_question" and d.text == "What is a Kubernetes Service?"


def test_without_a_start_time_nothing_is_joined():
    gate = QuestionGate()
    gate.decide("can you explain the difference", "en", 3_000)
    assert gate.decide("between a Service and a load balancer", "en", 5_000).kind == "ignore"


@pytest.mark.parametrize("language, first, rest, whole", [
    # Heard on Dec 3: Whisper ended the half question with "?", then the rest came 1.5 s later.
    ("it", "Mi puoi spiegare esattamente la differenza?", "tra un service di tipo cluster IP e un load balancer.",
     "Mi puoi spiegare esattamente la differenza tra un service di tipo cluster IP e un load balancer."),
    ("en", "Can you explain the difference?", "between a ClusterIP Service and a load balancer.",
     "Can you explain the difference between a ClusterIP Service and a load balancer."),
    ("de", "Können Sie den Unterschied erklären?", "zwischen einem Service und einem Load Balancer.",
     "Können Sie den Unterschied erklären zwischen einem Service und einem Load Balancer."),
])
def test_the_rest_joins_after_a_question_mark_when_it_carries_the_sentence_on(language, first, rest, whole):
    gate = QuestionGate()
    assert gate.decide(first, language, 3_000, start_ms=0).kind == "new_question"
    d = gate.decide(rest, language, 8_000, start_ms=4_500)
    assert d.kind == "continuation" and d.text == whole


def test_a_continuation_of_a_follow_up_stays_on_the_follow_up():
    gate = QuestionGate()
    gate.decide("Qual è la differenza tra un Deployment e uno StatefulSet?", "it", 5_000, start_ms=0)
    follow = gate.decide("Mi puoi spiegare esattamente la differenza?", "it", 20_000, start_ms=17_000)
    assert follow.kind == "follow_up"
    d = gate.decide("tra un Service e un Load Balancer", "it", 24_000, start_ms=21_500)
    assert d.kind == "continuation"
    assert d.text.endswith("Follow-up: Mi puoi spiegare esattamente la differenza tra un Service e un Load Balancer")
