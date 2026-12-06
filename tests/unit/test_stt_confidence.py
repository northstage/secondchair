import asyncio

from secondchair.stt.base import Heard, MlxWhisperSTT, UNSURE_BELOW, confidence_of
from secondchair.types import Utterance


def test_confidence_is_the_duration_weighted_probability():
    assert confidence_of([]) is None
    sure = confidence_of([{"avg_logprob": -0.05, "start": 0, "end": 2}])
    guess = confidence_of([{"avg_logprob": -1.2, "start": 0, "end": 2}])
    assert sure > 0.9 and guess < UNSURE_BELOW
    long_bad = confidence_of([{"avg_logprob": -0.1, "start": 0, "end": 1}, {"avg_logprob": -1.5, "start": 1, "end": 5}])
    assert long_bad < 0.4        # the long unsure stretch counts more than the short sure one


def test_heard_text_behaves_as_a_string():
    heard = Heard("what is a pod", 0.4)
    assert heard.upper() == "WHAT IS A POD" and heard.confidence == 0.4


def _utterance() -> Utterance:
    return Utterance(pcm=bytes(3200), start_ms=0, end_ms=100)


def test_an_unsure_first_pass_is_heard_again_by_the_larger_model():
    calls = []

    def fake_run(self, pcm, language, repo=None):
        calls.append(repo)
        return Heard("what is a kubelet", 0.9) if repo == "big" else Heard("what is a cube led", 0.3)

    stt = MlxWhisperSTT(model="small", retry_model="big")
    stt._run = fake_run.__get__(stt)
    result = asyncio.run(stt.transcribe(_utterance(), "en"))
    assert result.text == "what is a kubelet" and result.repaired and calls == [None, "big"]


def test_a_sure_first_pass_is_not_repeated_and_a_worse_second_pass_is_dropped():
    calls = []

    def sure(self, pcm, language, repo=None):
        calls.append(repo)
        return Heard("what is a pod", 0.9)

    stt = MlxWhisperSTT(model="small", retry_model="big")
    stt._run = sure.__get__(stt)
    assert not asyncio.run(stt.transcribe(_utterance(), "en")).repaired and calls == [None]

    def worse(self, pcm, language, repo=None):
        return Heard("garbage", 0.1) if repo == "big" else Heard("what is a pod", 0.4)

    stt._run = worse.__get__(stt)
    result = asyncio.run(stt.transcribe(_utterance(), "en"))
    assert result.text == "what is a pod" and not result.repaired
