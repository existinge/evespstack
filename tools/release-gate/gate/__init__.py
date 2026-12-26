"""The protected release gate: evidence to verdict.

A routine change merges with no human click only when tests chosen by the trusted base really ran on
that exact commit and passed. Everything else stops, and a change to the judge itself needs a person.

The gate is fail-closed by construction: every refusal is raised as a Refusal with a stable code that
names its own contract row, never as a silent pass. See ../../README.md for the contract table.
"""
