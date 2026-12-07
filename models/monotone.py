"""Logistic regression whose coefficients stay at zero or above (Stage 32a).

The same fit as models/flood_v2.fit, for any number of inputs: more of an input can never lower
the chance. Inputs are standardised with the training mean and spread, an L2 penalty keeps the
coefficients small, and L-BFGS-B holds them at zero or above. Pure numpy and scipy.
"""

import numpy as np
from scipy.optimize import minimize


def fit(x: np.ndarray, y: np.ndarray, l2: float = 1.0, weight: np.ndarray | None = None) -> dict:
    """x: rows x inputs (already transformed, e.g. log1p), y: 0/1. Returns mean, std, coef,
    intercept as plain lists and floats, ready for JSON."""
    x = np.asarray(x, dtype=float)
    y = np.asarray(y, dtype=float)
    w = np.ones(len(y)) if weight is None else np.asarray(weight, dtype=float)
    mean = x.mean(axis=0)
    std = x.std(axis=0)
    std[std == 0] = 1.0
    z_x = (x - mean) / std

    def loss(theta):
        z = z_x @ theta[1:] + theta[0]
        p = 1 / (1 + np.exp(-z))
        nll = np.sum(w * (np.logaddexp(0, z) - y * z))
        r = w * (p - y)
        grad = np.concatenate([[r.sum()], z_x.T @ r + 2 * l2 * theta[1:]])
        return nll + l2 * np.sum(theta[1:] ** 2), grad

    rate = np.clip(np.average(y, weights=w), 1e-4, 1 - 1e-4)
    start = np.zeros(x.shape[1] + 1)
    start[0] = np.log(rate / (1 - rate))
    bounds = [(None, None)] + [(0.0, None)] * x.shape[1]
    res = minimize(loss, start, jac=True, method="L-BFGS-B", bounds=bounds)
    return {
        "mean": mean.tolist(),
        "std": std.tolist(),
        "coef": [float(c) for c in res.x[1:]],
        "intercept": float(res.x[0]),
    }


def predict(model: dict, x: np.ndarray) -> np.ndarray:
    """Probabilities; NaN where any input is NaN."""
    x = np.asarray(x, dtype=float)
    z = ((x - np.asarray(model["mean"])) / np.asarray(model["std"])) @ np.asarray(model["coef"])
    return 1 / (1 + np.exp(-(z + model["intercept"])))


def cut(prob: np.ndarray, label: np.ndarray, pod: float) -> float:
    """The highest probability that still catches `pod` of the positives."""
    p = np.sort(np.asarray(prob, dtype=float)[np.asarray(label) == 1])
    p = p[np.isfinite(p)][::-1]
    if len(p) == 0:
        return float("nan")
    k = int(np.ceil(pod * len(p))) - 1
    return float(p[min(max(k, 0), len(p) - 1)])


def band(p, cuts: dict) -> np.ndarray:
    """0-3 from probabilities and yellow/orange/red cuts; NaN stays NaN."""
    p = np.asarray(p, dtype=float)
    b = (p >= cuts["yellow"]).astype(float) + (p >= cuts["orange"]) + (p >= cuts["red"])
    return np.where(np.isnan(p), np.nan, b)
