# Writing a feature / plugin

A feature is one `Feature` subclass (`src/personal_claude_assistant/core/feature.py`). It declares what it
contributes; the wiring loops over the enabled, registered features and merges the contributions into the
same places the built-in features use. Override only what you need; everything defaults to a no-op.

| Method / attribute | Contributes |
|---|---|
| `name`, `config_model`, `config_section`, `after` | registry key, config validation, build order |
| `enabled(cfg)`, `build(ctx, cfg)` | on/off (default: `cfg.enabled`), the service (return `None` = unavailable) |
| `prompt()` | a system-prompt fragment |
| `mcp_servers()` | always-attached MCP servers: `name -> (server, tool names)` |
| `turn_servers(chat)` | per-turn servers for one chat (`ChatRef`), e.g. tools that post cards |
| `commands()` | direct `/commands` (no model turn) |
| `api_routes(router, deps)` | phone-API routes under `/api/v1`, guard with `Depends(deps.auth)` |
| `app_capability` | key set to `true` in the `/api/v1/status` `features` map |
| `dashboard_panels()` | dashboard panels (collected into `DashboardContext.panels`) |
| `collectors()` | briefing collectors by name (`routines/collectors.py` style) |
| `background()` | async tasks `run(stop: asyncio.Event)`; cancelled on shutdown |
| `doctor_checks()` | `/doctor` checks |
| `incoming_hooks()`, `reply_hooks()` | before routing / after a model reply was posted |
| `started(ctx)`, `close()` | the agent exists (`ctx.agent`) / shutdown (reverse build order) |
| `share_point` | name used when instances share this feature's data |

A failing method is logged and skipped; it never takes the assistant down. A clash with a built-in MCP server
or command keeps the built-in. A feature reaches another feature's service with `ctx.get("location")`
(`None` when off); list it in `after` to be built later.

## Minimal example

```python
# hello_feature.py
import asyncio
from claude_agent_sdk import create_sdk_mcp_server, tool
from personal_claude_assistant.core.feature import Feature


@tool("hello", "Greet someone", {"who": str})
async def hello(args):
    return {"content": [{"type": "text", "text": f"Hello {args['who']}!"}]}


class Hello(Feature):
    name = "hello"                      # config: plugins.hello

    def mcp_servers(self):
        return {"hello": (create_sdk_mcp_server("hello", tools=[hello]), ["mcp__hello__hello"])}

    def commands(self):
        async def hi(msg, arg):
            return f"Hello {arg or 'world'}!"
        return {"hi": hi}

    def background(self):
        async def run(stop: asyncio.Event):
            await stop.wait()           # periodic work goes here
        return [run]
```

Enable it in `config.yaml` (third-party config lives under `plugins:`; a `config_model` Pydantic class
validates it, otherwise you get the raw dict):

```yaml
plugins:
  hello:
    enabled: true
```

## Registering

- **Built-in:** add `"package.module:Class"` to `BUILTIN` in `core/features_registry.py` and give the feature
  its own package. Built-in config keeps its top-level section (`config_section = "kitchen"`).
- **Third party (installed package):** publish an entry point in the group
  `personal_claude_assistant.features`; it may point at the class or an instance:

  ```toml
  [project.entry-points."personal_claude_assistant.features"]
  hello = "hello_feature:Hello"
  ```

  A plugin that fails to import is logged and skipped.
- **Tests / embedding:** `features_registry.register(Hello())`.

Test a feature with a tiny fake registered the way `tests/test_features.py` and the boot variant in
`tests/test_app_boot.py` do. Never use real network in tests.
