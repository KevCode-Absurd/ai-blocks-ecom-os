"""A small gradient-boosted tree learner in plain numpy (the app ships without scikit-learn or LightGBM).

It learns the structural forecast's mistakes: target y = log((actual + a) / (structural + a)). Histogram splits on
up to 32 quantile bins per feature, missing values get their own bin, squared loss with Newton leaves and an L2 penalty,
row and column subsampling. Small and fast enough to retrain every week inside the app.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

NB = 32


@dataclass
class GBMParams:
    n_trees: int = 200
    lr: float = 0.05
    depth: int = 3
    min_leaf: float = 30.0      # minimum total weight in a leaf (in rows when weights average 1)
    lam: float = 10.0
    subsample: float = 0.8
    colsample: float = 0.8
    seed: int = 7


@dataclass
class GBM:
    params: GBMParams = field(default_factory=GBMParams)
    edges: list[np.ndarray] = field(default_factory=list)
    trees: list[dict[str, Any]] = field(default_factory=list)
    base: float = 0.0
    gain: np.ndarray = field(default_factory=lambda: np.zeros(0))

    # ------------------------------------------------------------- binning
    def _fit_bins(self, X: np.ndarray) -> None:
        self.edges = []
        for j in range(X.shape[1]):
            v = X[:, j]
            v = v[~np.isnan(v)]
            if not len(v):
                self.edges.append(np.zeros(0))
                continue
            qs = np.unique(np.quantile(v, np.linspace(0, 1, NB))[1:-1])
            self.edges.append(qs)

    def _bin(self, X: np.ndarray) -> np.ndarray:
        B = np.zeros(X.shape, dtype=np.int16)
        for j, e in enumerate(self.edges):
            v = X[:, j]
            b = np.searchsorted(e, v, side="right") + 1          # 1..len(e)+1
            b[np.isnan(v)] = 0                                   # missing: its own bin, always goes left
            B[:, j] = b
        return B

    # ------------------------------------------------------------- fit / predict
    def fit(self, X: np.ndarray, y: np.ndarray, w: np.ndarray | None = None) -> GBM:
        p = self.params
        rng = np.random.default_rng(p.seed)
        n, f = X.shape
        w = np.ones(n) if w is None else w / max(float(np.mean(w)), 1e-12)
        self._fit_bins(X)
        B = self._bin(X)
        self.base = float(np.sum(w * y) / np.sum(w))
        F = np.full(n, self.base)
        self.trees = []
        self.gain = np.zeros(f)
        for _ in range(p.n_trees):
            rows = rng.random(n) < p.subsample
            colmask = rng.random(f) < p.colsample
            if not colmask.any():
                colmask[rng.integers(f)] = True
            tree = self._grow(B[rows], (y - F)[rows], w[rows], np.flatnonzero(colmask))
            self.trees.append(tree)
            F += p.lr * self._apply(tree, B)
        return self

    def _grow(self, B: np.ndarray, r: np.ndarray, w: np.ndarray, cols: np.ndarray) -> dict[str, Any]:
        p = self.params
        node = np.zeros(len(r), dtype=np.int64)
        feats: list[int] = []
        thr: list[int] = []
        for d in range(p.depth):
            n_nodes = 2 ** d
            best_gain = np.full(n_nodes, 0.0)
            best_f = np.full(n_nodes, -1)
            best_t = np.zeros(n_nodes, dtype=np.int64)
            G_all = np.bincount(node, weights=w * r, minlength=n_nodes)
            H_all = np.bincount(node, weights=w, minlength=n_nodes)
            parent_score = G_all**2 / (H_all + p.lam)
            for j in cols:
                key = node * NB + B[:, j]
                G = np.bincount(key, weights=w * r, minlength=n_nodes * NB).reshape(n_nodes, NB)
                H = np.bincount(key, weights=w, minlength=n_nodes * NB).reshape(n_nodes, NB)
                GL, HL = np.cumsum(G, axis=1)[:, :-1], np.cumsum(H, axis=1)[:, :-1]
                GR, HR = G_all[:, None] - GL, H_all[:, None] - HL
                ok = (HL >= p.min_leaf) & (HR >= p.min_leaf)
                gain = np.where(ok, GL**2 / (HL + p.lam) + GR**2 / (HR + p.lam) - parent_score[:, None], 0.0)
                k = np.argmax(gain, axis=1)
                g = gain[np.arange(n_nodes), k]
                better = g > best_gain
                best_gain[better], best_f[better], best_t[better] = g[better], j, k[better]
            for i in range(n_nodes):
                feats.append(int(best_f[i]))
                thr.append(int(best_t[i]))
                if best_f[i] >= 0:
                    self.gain[best_f[i]] += best_gain[i]
            go_right = np.zeros(len(r), dtype=bool)
            for i in range(n_nodes):
                if best_f[i] < 0:
                    continue
                m = node == i
                go_right[m] = B[m, best_f[i]] > best_t[i]
            node = node * 2 + go_right
        n_leaves = 2 ** p.depth
        G = np.bincount(node, weights=w * r, minlength=n_leaves)
        H = np.bincount(node, weights=w, minlength=n_leaves)
        leaf = G / (H + p.lam)
        return {"f": feats, "t": thr, "leaf": leaf.tolist()}

    def _apply(self, tree: dict[str, Any], B: np.ndarray) -> np.ndarray:
        node = np.zeros(B.shape[0], dtype=np.int64)
        f, t = tree["f"], tree["t"]
        off = 0
        for d in range(self.params.depth):
            n_nodes = 2 ** d
            ff = np.array(f[off : off + n_nodes])[node]
            tt = np.array(t[off : off + n_nodes])[node]
            valid = ff >= 0
            right = np.zeros(B.shape[0], dtype=bool)
            right[valid] = B[np.flatnonzero(valid), ff[valid]] > tt[valid]
            node = node * 2 + right
            off += n_nodes
        return np.asarray(tree["leaf"])[node]

    def predict(self, X: np.ndarray) -> np.ndarray:
        if not self.trees:
            return np.full(X.shape[0], self.base)
        B = self._bin(X)
        out = np.full(X.shape[0], self.base)
        for tr in self.trees:
            out += self.params.lr * self._apply(tr, B)
        return out

    # ------------------------------------------------------------- save / load
    def to_dict(self) -> dict[str, Any]:
        return {"params": self.params.__dict__, "edges": [e.tolist() for e in self.edges], "trees": self.trees,
                "base": self.base, "gain": self.gain.tolist()}

    @staticmethod
    def from_dict(d: dict[str, Any]) -> GBM:
        m = GBM(params=GBMParams(**d["params"]))
        m.edges = [np.asarray(e, dtype=float) for e in d["edges"]]
        m.trees = d["trees"]
        m.base = float(d["base"])
        m.gain = np.asarray(d.get("gain") or [], dtype=float)
        return m
