"""Group voice embeddings into speakers. Numbers only: no model and no audio here, so every rule is unit tested.

The method is deliberately simple and linear in the number of windows, so a one-hour meeting (about 4800 windows)
clusters in well under a second:
1. a leader pass: each window joins the most similar speaker or starts a new one;
2. merge: the two most similar speakers merge while they are closer than the threshold;
3. refine: every window is assigned again to the nearest speaker, twice (k-means steps);
4. tiny speakers (a cough, a door) are folded into the nearest one or marked unclear.
A window that is not clearly closer to one speaker than to the next (overlapping or distant speech) is unclear
(label -1): it is never guessed.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from secondchair.speakers.turns import UNCLEAR


@dataclass(frozen=True)
class Params:
    threshold: float = 0.55      # cosine similarity above which two windows or speakers count as the same voice
    min_windows: int = 3         # a speaker needs this many windows (about 2 s of speech) to stand on its own
    min_sim: float = 0.35        # a window less similar than this to its speaker is unclear
    margin: float = 0.05         # ... and so is one nearly as close to a second speaker (overlap)
    max_speakers: int = 12
    user_threshold: float = 0.5  # the enrolled voice must be at least this similar to a speaker to name it


def normalize(x: np.ndarray) -> np.ndarray:
    x = np.asarray(x, dtype=np.float32)
    if x.ndim == 1:
        x = x[None, :]
    norm = np.linalg.norm(x, axis=1, keepdims=True)
    return x / np.maximum(norm, 1e-9)


def _centroids(x: np.ndarray, labels: np.ndarray, k: int) -> np.ndarray:
    out = np.zeros((k, x.shape[1]), dtype=np.float32)
    for i in range(k):
        members = x[labels == i]
        if len(members):
            out[i] = members.mean(axis=0)
    return normalize(out)


def _leader(x: np.ndarray, threshold: float, max_speakers: int) -> np.ndarray:
    labels = np.zeros(len(x), dtype=np.int64)
    sums: list[np.ndarray] = []
    for i, v in enumerate(x):
        if sums:
            cents = normalize(np.stack(sums))
            sims = cents @ v
            best = int(np.argmax(sims))
            if sims[best] >= threshold or len(sums) >= max_speakers * 3:
                labels[i] = best
                sums[best] = sums[best] + v
                continue
        sums.append(v.copy())
        labels[i] = len(sums) - 1
    return labels


def _merge(x: np.ndarray, labels: np.ndarray, threshold: float) -> np.ndarray:
    """Merge the closest pair of speakers while it is above the threshold (average of the members, not the leader)."""
    labels = labels.copy()
    while True:
        k = int(labels.max()) + 1
        if k < 2:
            return labels
        cents = _centroids(x, labels, k)
        sims = cents @ cents.T
        np.fill_diagonal(sims, -1.0)
        a, b = np.unravel_index(int(np.argmax(sims)), sims.shape)
        if sims[a, b] < threshold:
            return labels
        lo, hi = min(a, b), max(a, b)
        labels[labels == hi] = lo
        labels[labels > hi] -= 1


def _relabel_dense(labels: np.ndarray) -> np.ndarray:
    """Speakers numbered 0..k-1 in the order they first speak; unclear stays -1."""
    out = np.full(len(labels), UNCLEAR, dtype=np.int64)
    order: dict[int, int] = {}
    for i, lab in enumerate(labels):
        if lab == UNCLEAR:
            continue
        out[i] = order.setdefault(int(lab), len(order))
    return out


def cluster(embeddings: np.ndarray, params: Params = Params()) -> tuple[np.ndarray, np.ndarray]:
    """Labels per window (0.., or UNCLEAR) and one unit centroid per speaker, speakers in order of first speech."""
    x = normalize(embeddings)
    if len(x) == 0:
        return np.zeros(0, dtype=np.int64), np.zeros((0, x.shape[1]), dtype=np.float32)
    labels = _merge(x, _leader(x, params.threshold, params.max_speakers), params.threshold)
    for _ in range(2):
        k = int(labels.max()) + 1
        labels = np.argmax(x @ _centroids(x, labels, k).T, axis=1)
        labels = _relabel_dense(labels)
    counts = np.bincount(labels, minlength=int(labels.max()) + 1)
    keep = [i for i, c in enumerate(counts) if c >= params.min_windows] or [int(np.argmax(counts))]
    cents = _centroids(x, labels, int(labels.max()) + 1)[keep]
    while len(keep) > params.max_speakers:      # too many voices: fold the closest pair
        sims = cents @ cents.T
        np.fill_diagonal(sims, -1.0)
        a, b = np.unravel_index(int(np.argmax(sims)), sims.shape)
        del keep[max(a, b)]
        cents = np.delete(cents, max(a, b), axis=0)
    sims = x @ cents.T
    labels = np.argmax(sims, axis=1)
    labels[unclear_mask(sims, params)] = UNCLEAR
    labels = _relabel_dense(labels)
    k = int(labels.max()) + 1 if (labels >= 0).any() else 0
    return labels, _centroids(x, labels, k) if k else np.zeros((0, x.shape[1]), dtype=np.float32)


MIN_NEIGHBOURS = 4       # short meetings: every window keeps at least this many neighbours in the affinity
SPECTRAL_MAX = 3000      # above this many windows, neighbours are averaged in pairs first (memory and time)


def _kmeans(x: np.ndarray, k: int, seed: int = 0, rounds: int = 30) -> np.ndarray:
    """Plain k-means with k-means++ seeding, a fixed seed so a meeting always gets the same labels."""
    rng = np.random.default_rng(seed)
    cents = [x[rng.integers(len(x))]]
    for _ in range(1, k):
        dist = np.min(((x[:, None, :] - np.stack(cents)[None]) ** 2).sum(-1), axis=1)
        cents.append(x[rng.choice(len(x), p=dist / dist.sum())] if dist.sum() > 0 else x[rng.integers(len(x))])
    c = np.stack(cents)
    labels = np.zeros(len(x), dtype=np.int64)
    for _ in range(rounds):
        new = np.argmin(((x[:, None, :] - c[None]) ** 2).sum(-1), axis=1)
        if (new == labels).all() and _ > 0:
            break
        labels = new
        c = np.stack([x[labels == i].mean(0) if (labels == i).any() else c[i] for i in range(k)])
    return labels


def _affinity(x: np.ndarray, keep: float) -> np.ndarray:
    """Cosine similarity, each row pruned to its strongest `keep` share of neighbours, made symmetric. The pruning
    is what lets the eigengap show the number of speakers (NME-SC, Park et al. 2019)."""
    sims = np.clip(x @ x.T, 0.0, 1.0)
    n = len(sims)
    top = min(n, max(MIN_NEIGHBOURS, int(keep * n)))
    cut = np.partition(sims, n - top, axis=1)[:, n - top][:, None]
    pruned = np.where(sims >= cut, sims, 0.0)
    return (pruned + pruned.T) / 2


def spectral(embeddings: np.ndarray, k_min: int, k_max: int, keep: float = 0.15) -> np.ndarray:
    """Spectral clustering where the number of speakers is read from the eigengap, between k_min and k_max. The
    roster typed before Start gives k_min (people announced), k_max leaves room for voices nobody announced."""
    x = normalize(embeddings)
    n = len(x)
    k_max = max(1, min(k_max, n - 1))
    k_min = max(1, min(k_min, k_max))
    a = _affinity(x, keep)
    d = a.sum(axis=1)
    inv = 1.0 / np.sqrt(np.maximum(d, 1e-9))
    lap = np.eye(n) - inv[:, None] * a * inv[None, :]
    values, vectors = np.linalg.eigh(lap)
    gaps = np.diff(values[: k_max + 1])
    k = k_min + int(np.argmax(gaps[k_min - 1:k_max])) if k_max > k_min else k_min
    rows = vectors[:, :k]
    rows = rows / np.maximum(np.linalg.norm(rows, axis=1, keepdims=True), 1e-9)
    return _kmeans(rows, k)


def cluster_count(embeddings: np.ndarray, k_min: int, k_max: int, params: Params = Params()) -> tuple[np.ndarray, np.ndarray]:
    """Like `cluster`, but with the number of speakers bounded by the roster: spectral clustering, then the same
    folding of tiny speakers and unclear marking. Long meetings average neighbouring windows in pairs first."""
    x = normalize(embeddings)
    if len(x) < max(4, 2 * k_min):
        return cluster(embeddings, params)
    step = 1
    while len(x) // step > SPECTRAL_MAX:
        step += 1
    pooled = normalize(np.stack([x[i:i + step].mean(0) for i in range(0, len(x), step)])) if step > 1 else x
    coarse = spectral(pooled, k_min, k_max)
    labels = np.repeat(coarse, step)[: len(x)]
    k = int(labels.max()) + 1
    counts = np.bincount(labels, minlength=k)
    keep = [i for i in range(k) if counts[i] >= params.min_windows] or [int(np.argmax(counts))]
    cents = _centroids(x, labels, k)[keep]
    sims = x @ cents.T
    labels = np.argmax(sims, axis=1)
    labels[unclear_mask(sims, params)] = UNCLEAR
    labels = _relabel_dense(labels)
    k = int(labels.max()) + 1 if (labels >= 0).any() else 0
    return labels, _centroids(x, labels, k) if k else np.zeros((0, x.shape[1]), dtype=np.float32)


def unclear_mask(sims: np.ndarray, params: Params) -> np.ndarray:
    """Windows that are far from every speaker or almost as close to the second-best speaker as to the best."""
    if sims.shape[1] == 0:
        return np.ones(sims.shape[0], dtype=bool)
    best = sims.max(axis=1)
    if sims.shape[1] == 1:
        return best < params.min_sim
    second = np.sort(sims, axis=1)[:, -2]
    return (best < params.min_sim) | (best - second < params.margin)


def match_user(centroids: np.ndarray, voice: np.ndarray | None, params: Params = Params()) -> int | None:
    """The speaker whose voice is the enrolled one, or None when no speaker is close enough (the user was quiet)."""
    if voice is None or len(centroids) == 0:
        return None
    sims = normalize(centroids) @ normalize(voice)[0]
    best = int(np.argmax(sims))
    return best if sims[best] >= params.user_threshold else None


def names(k: int, user: int | None, user_name: str) -> list[str]:
    """Display names per speaker: the user's own name for the recognised voice, "Speaker 2", "Speaker 3" ... for the
    others in the order they first spoke (the user is speaker 1 even when not recognised)."""
    out = []
    n = 2
    for i in range(k):
        if i == user:
            out.append(user_name)
        else:
            out.append(f"Speaker {n}")
            n += 1
    return out
