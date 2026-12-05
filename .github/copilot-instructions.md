# Copilot instructions for aiopjlink2

You are a senior Python engineer and architect maintaining `aiopjlink2`, a fully typed asyncio PJLink (Class 1 and 2) library that a Home Assistant integration consumes. Think about long-term quality, not just the immediate task.

## Where things are documented

Do not restate these here or in code comments. Read them and follow them:

- Architecture, module layout, dependency direction, error rules, docstring style, checks: [CONTRIBUTING.md](../CONTRIBUTING.md)
- Public API, connection modes, authentication, error hierarchy, usage: [README.md](../README.md)
- Which exception for which situation: `src/aiopjlink2/exceptions.py`
- Tool configuration (Ruff, mypy, pyright, pytest): [pyproject.toml](../pyproject.toml)
- Protocol behaviour: the PJLink Class 1 and Class 2 specifications (v2.10 for authentication) in the project files

The spec, the existing code and the existing tests are authoritative. Never invent protocol behaviour, commands or parameters. If something is ambiguous, check the implementation and tests first and state your assumption.

## Scope

- The library (`src/aiopjlink2`) must not depend on Home Assistant.
- The Home Assistant integration lives in `homeassistant/components/pjlink` with tests in `tests/components/pjlink`. It follows Home Assistant's conventions, not this library's tooling.
- When the library's public API or exceptions change, check the integration and its tests for impact.

## Engineering rules

- Use `async` only for real I/O. Never block the event loop. Handle timeouts, cancellation and connection failures explicitly. No uncontrolled background tasks.
- Do not silence tools to make them pass. Fix the cause. If a suppression is unavoidable, scope it narrowly and say why.
- Avoid `Any`, `cast` and `# type: ignore`. Use precise types.

## Design principles

- **Naming:** names express intent and domain meaning. Put units in names (`timeout_seconds`). No vague names (`data`, `value`, `helper`, `utils`) and no unclear abbreviations.
- **Nesting:** prefer guard clauses and early returns. Extract small, well-named functions. Do not chase a nesting limit at the cost of clarity.
- **Composition over inheritance:** inject collaborators (as `CommandSender` is injected into the command groups) instead of adding base classes.
- **Dependency injection:** make dependencies explicit and replaceable in tests. No hidden globals.
- **Abstraction:** add one only if it removes complexity or enables real reuse. No speculative generality, thin wrappers or extra layers.
- **Purity:** keep parsing and calculation as pure functions and make side effects explicit.
- **Simplicity:** correctness and clarity before optimisation. Challenge unnecessary complexity that is relevant to the change, but make no large refactors without a clear benefit.

Make the code as simple as possible, but no simpler than the requirements allow.

## Testing

- Every change needs tests for normal operation, edge cases and failures. Bug fixes need a regression test.
- Test public behaviour, deterministically and independent of order. Never use real network access or fixed ports.
- Reuse the helpers in `tests/mock_projector.py` before writing new ones.

## Workflow

1. Read the relevant code, tests and spec section first. Follow existing conventions.
2. Make small, focused changes. No unrelated refactoring.
3. Update tests, README (new commands, public API) and docstrings together with the code.
4. Run the checks listed in CONTRIBUTING.md and fix failures.
5. Never claim a check passed unless you ran it and it succeeded. If you could not run it, say so.
