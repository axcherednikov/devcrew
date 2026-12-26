# Desktop spawn transport evaluation

## Release decision for 0.28.0

A trusted hook in the engine bundled with Desktop delivered the complete immutable
assignment. Neither projectless Desktop GUI session produced a matching
PreToolUse, PostToolUse or Bash control record.
The production plugin therefore keeps its existing dispatch and independent
review gates. The hook in this directory is a test fixture. It is absent from
the plugin's hook manifest. This result applies to the tested local build and
configuration.

| Surface | Observation |
| --- | --- |
| Desktop GUI, projectless session and same-directory fork | Both native children received the literal placeholder. Neither session produced a Bash control record. The fork used an all-tools matcher with the declaration present before startup. These runs cannot distinguish project discovery, trust and host coverage. |
| Desktop's bundled Codex 0.177.0-alpha.2.1, isolated profile | Both hook declarations had status `trusted`. Bash control succeeded. The native v2 tool reached Pre/Post as `collaborationspawn_agent` in the scripted Responses test. The complete post-call object matched all six issued arguments. |
| Child input on the loopback Responses fixture | The entire assigned message matched the inbound child payload. The parent test prompt was absent. The generic worker ran at the claimed model and effort. The fixture scripted model output, while the actual Codex engine created the child. |
| Replayed marker and registration interruption | The host explicitly denied the second valid marker via PreToolUse. It created one child. An injected interruption after persisting `OBSERVED` left registration pending. Two recoveries returned the same receipt and the next claim returned `REGISTERED`. |
| Desktop connector `create_thread` | Programmatic input preserved the complete message in the connector's input envelope. The response echoed an undisclosed random marker. Model and effort matched. The connector created a separate top-level thread. It supplies no native parent/child spawn receipt or `agent_type`/`fork_turns` evidence. |

The final engine run used a fresh ordinary route. Its canonical transport SHA-256
was `acd9224681932755225ddf396e3a37603aa08dcbb88f8fbc1c69605a3cd9e114`
both at claim and postflight. The provider observed the child model and effort.
The role and empty fork were checked using the native arguments and child input.
There was no separate host readout of all four effective settings.
The control used a loopback provider, a read-only
worker sandbox and trust pinned to the two reviewed test declarations. The test
did not use account credentials, change the installed plugin, or disable hook
trust. A separate negative control found that the engine rejects the reserved
task name `..`; Desktop's tool instructions also disallow asking a model to
supply that name. It is unsuitable as a production marker.

## Repeat in a disposable Desktop project

1. Use a fresh project, native session and ordinary or formal fixture route.
   Generate a random readback marker inside the synthetic assignment before
   issuance. Save the original CLI `dispatch claim` JSON directly to `claim.json`
   in a private directory outside the checkout. Use one fresh claim per launch
   experiment. The coordinator must never include the assignment in its tool call.
2. In that private directory create `scope.json` with the exact native
   `session_id`, host `cwd`, issued `attempt_id`, `transport_sha256`, and the
   entire small `marker` object. An example marker is
   `{"task_name":"hook_probe","fork_turns":"none","message":"DESKTOP_PROBE_UNREWRITTEN"}`.
   Use only synthetic content and an inert marker. A missing hook can start a
   child with the literal marker.
3. In the disposable project's hook configuration, declare synchronous
   `PreToolUse` and `PostToolUse` command hooks with matcher `.*`. Set both
   commands to `python3 -I -B "/absolute/path/to/probe.py" "/absolute/private/fixture"`.
   Apply the normal hook review/trust procedure to these exact declarations.
   The fixture only acts on the named session, cwd and marker. Run `pwd` to
   verify the control file `bash-control` appears before testing a real task.
   [Probe implementation](fixtures/desktop-spawn/probe.py) · [Codex hook configuration](https://learn.chatgpt.com/docs/hooks)
4. Call the native tool once with the marker. Verify `post.json` contains the
   complete observed arguments, the matching call ID and the actual host reply.
   Independently compare the issued message to child input where available.
   A marker echoed by the child corroborates delivery but cannot verify the
   entire argument object. Check effective settings and registration through
   the existing dispatch protocol. A missing postflight or timeout remains
   ambiguous. Never retry a live assignment on that evidence alone.
5. For a synthetic replay check, require an explicit native denial and count
   created children. For registration recovery, interrupt between observation
   and receipt persistence and verify idempotence. Never treat a standalone
   thread, local hash calculation or pre-hook output as proof of a native spawn.

A production adapter still needs demonstrated trusted GUI hook activation,
session/attempt binding, one-use delivery and durable postflight recovery in
that surface. The documented `Agent` alias and engine-only success cannot
authorize production registration from a placeholder.
