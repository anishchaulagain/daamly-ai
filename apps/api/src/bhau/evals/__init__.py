"""Evals: measuring whether a model, a prompt or a provider change made the
scans better or worse.

Three suites over saved inputs:

- **identify**: does the model name the right brand and model, and does it
  admit when a photo does not show enough?
- **extract**: is the fused product query -- the thing the search runs on --
  right field by field?
- **verdict**: does the explanation stay inside the price table it was given?

The cases live in ``apps/api/evals/``, outside the package, because they are
data the user curates. Every run is saved to ``apps/api/evals/results/`` so
two runs can be compared before switching a model or a prompt.

Evals call real models and cost real money, so nothing here runs in CI and
the CLI shows an estimate and asks before it spends anything.
"""
