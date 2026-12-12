"""Quadratic-inverse shrinkage of a covariance matrix's eigenvalues (Ledoit and Wolf, 2022).

A port to plain numpy of the authors' reference code, QIS.py in github.com/pald22/covShrinkage, which
carries this notice:

    Copyright (c) 2021, Olivier Ledoit and Michael Wolf. All rights reserved.
    Redistribution and use in source and binary forms, with or without modification, are permitted
    provided that the following conditions are met:
    1. Redistributions of source code must retain the above copyright notice, this list of conditions
       and the following disclaimer.
    2. Redistributions in binary form must reproduce the above copyright notice, this list of
       conditions and the following disclaimer in the documentation and/or other materials provided
       with the distribution.
    THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS" AND ANY EXPRESS OR
    IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE IMPLIED WARRANTIES OF MERCHANTABILITY AND
    FITNESS FOR A PARTICULAR PURPOSE ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT HOLDER OR
    CONTRIBUTORS BE LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL
    DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES; LOSS OF USE,
    DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER
    IN CONTRACT, STRICT LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT
    OF THE USE OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.

The sample eigenvectors are kept and each sample eigenvalue is replaced by a shrunk one. It works
whether there are more observations than variables or fewer.
"""

from __future__ import annotations

import numpy as np


def qis_from_sample(sample: np.ndarray, n: float) -> np.ndarray:
    """The shrunk matrix from a sample second-moment matrix `sample` (p x p) built from n effective
    observations."""
    p = sample.shape[0]
    n = int(round(n))
    c = p / n
    lam, u = np.linalg.eigh((sample + sample.T) / 2.0)
    lam = np.clip(lam, 0.0, None)
    lam[max(1, p - n + 1) - 1:] = np.maximum(lam[max(1, p - n + 1) - 1:], 1e-10 * lam[-1])  # never divide by zero
    h = min(c * c, 1.0 / (c * c)) ** 0.35 / p**0.35
    inv = 1.0 / lam[max(1, p - n + 1) - 1:]            # inverses of the non-null eigenvalues
    diff = inv[:, None] - inv[None, :]                 # [i, j] = 1/lam_i - 1/lam_j
    denom = diff * diff + (inv * inv)[:, None] * h * h
    theta = (inv[:, None] * diff / denom).mean(axis=0)
    htheta = ((inv * inv)[:, None] * h / denom).mean(axis=0)
    amp2 = theta * theta + htheta * htheta
    if p <= n:
        delta = 1.0 / ((1 - c) ** 2 * inv + 2 * c * (1 - c) * inv * theta + c * c * inv * amp2)
    else:
        delta0 = 1.0 / ((c - 1.0) * inv.mean())
        delta = np.concatenate([np.repeat(delta0, p - n), 1.0 / (inv * amp2)])
    delta = delta * (lam.sum() / delta.sum())          # keep the trace
    return (u * delta) @ u.T


def qis(Y: np.ndarray, demean: bool = True) -> np.ndarray:
    """The shrunk covariance of the columns of Y (observations in rows)."""
    Y = np.asarray(Y, dtype=float)
    k = 0
    if demean:
        Y = Y - Y.mean(axis=0)
        k = 1
    n = Y.shape[0] - k
    return qis_from_sample(Y.T @ Y / n, n)
