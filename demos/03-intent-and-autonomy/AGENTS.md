# Intent-based networking demo

This folder holds a small intent-based networking controller for the dc1 data center fabric. You declare what the network must do in `intent/fabric-intent.yaml`, and the code compiles configs, verifies them, and checks the running network against the intent.

`README.md` is a walkthrough for people, not a source of truth. Don't read it. Use the `ibn` MCP server's tools for facts about the segments and the intent.

## Commands

- `uv sync`: install dependencies.
- `uv run python -m ibn.validate`: check the intent file.
- `uv run python -m ibn.compile`: write configs to `build/configs/`.
- `uv run python -m ibn.verify`: prove the compiled configs satisfy every intent.
- `uv run python -m ibn.deploy`: write the compiled configs to the simulated running network.
- `uv run python -m ibn.assure`: check the running network against the intent.
- `uv run python -m ibn.remediate --level 2|3|4`: recommend, ask, or act, depending on the level.
- `uv run pytest`, `uv run ruff format`, `uv run ruff check`.

## How it fits together

- `intent/fabric-intent.yaml` is the only file a person edits to change what the network does.
- `ibn/intent.py` holds the typed models and the validation rules. `ibn/compile.py` and `templates/` turn intent into one config per device, in two vendor styles.
- `ibn/model.py` parses configs back into a model, and `ibn/verify.py` checks every intent against it.
- `ibn/fabric.py` is the inventory. Don't change it.

## Rules

- Isolation intents are decisions for people. Never weaken or remove one to make a request work. Explain the conflict and ask.
- Edit intent, never the generated files in `build/`.
- Deploying, drifting, and remediating change the simulated network. Leave them to the person.
- The sample network and the drift scenario are fixed. Don't change them.
