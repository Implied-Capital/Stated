"""The statistical layer on simulated data, where the truth is known."""
import numpy as np


def simulate(T=700, N=400, K=8, seed=0, noise_cols=0):
    rng = np.random.default_rng(seed)
    X = np.column_stack([np.ones(N), rng.normal(size=(N, K - 1))])
    if noise_cols:  # columns with no factor behind them
        X = np.column_stack([X, rng.normal(size=(N, noise_cols))])
    vol = np.concatenate([[0.010], rng.uniform(0.002, 0.006, K - 1)])
    A = rng.normal(size=(K, K))
    C = A @ A.T + 4 * np.eye(K)
    C = C / np.sqrt(np.outer(np.diag(C), np.diag(C)))
    F = C * np.outer(vol, vol)
    spec = rng.uniform(0.01, 0.03, N)
    f = rng.multivariate_normal(np.zeros(K), F, size=T)
    R = f @ X[:, :K].T + rng.normal(size=(T, N)) * spec
    return X, F, spec, R
