# Quack Yapper Voice Call Concept

## Vision

Quack Yapper becomes a voice-native environment for an ongoing relationship with a capable agent. The user can start a call, speak naturally, interrupt the agent, end the call when life intervenes, and resume the same continuous conversation later. Speech is transcribed while the user talks, agent output is spoken while it is generated, and substantial work is delegated to isolated background agents. Voice is the primary interaction mode; visual artifacts and, later, a shared whiteboard appear only when something is better seen, reviewed, or drawn. The same real-time transcription pipeline also supports a lightweight dictation mode that stops before the agent stage and inserts the transcript into another application.

## Main Rule

> The foreground agent owns the relationship and continuous conversation. It may speculate with speech, but never with side effects. Worker agents produce work, facts, artifacts, questions, and permission requests. A dedicated, isolated supervisor for each task decides what deserves escalation to the foreground agent.

## Quack Yapper in Action

> A user is outside with a phone in their pocket and a Bluetooth headset in one ear. They have an idea about a race condition in Quack Norris and start a call. Initially this happens through a desktop hotkey or an explicit Call button; wake-word support is a later enhancement.
>
> A familiar sound confirms that Quack Yapper is listening. As the user explains the idea, their speech is captured and transcribed continuously. Short pauses let the transcription pipeline stabilize earlier words. A longer pause indicates a possible end of the turn, and the foreground agent begins responding.
>
> The response appears in the UI as it is generated. As soon as the first natural phrase is ready, text-to-speech begins playing it while the remaining response is still being generated. If the user continues speaking, the current sentence finishes, queued speech is cleared, and the next user turn is prefixed with `(interrupting)` when playback had already begun.
>
> The user asks Quack Yapper to investigate the idea. The foreground agent says, "I will ask Devin to test that approach." Only after this preamble has audibly played and the user has had a chance to interrupt does Quack Yapper invoke its delegation tool. The tool quickly starts a background ACP session and attaches a dedicated supervisor. Implementation details remain outside the foreground conversation.
>
> During the discussion, Quack Yapper mentions an important email. When the user asks to see its title image, Quack Yapper delegates creation of an HTML artifact and sends a notification. The user opens the artifact, reviews it, and dictates a response. Another worker prepares the draft while its retries and technical details remain isolated from the main conversation.
>
> A neighbour approaches and the user says, "I will call you back." Quack Yapper stops, confirms that the call is ending, and plays the sound indicating that it is no longer listening. The call ends, but the conversation and delegated work continue.
>
> Devin later requests permission to deploy a test version to the integration environment. Its dedicated supervisor handles ordinary ACP events deterministically and invokes an LLM only because user interaction is required. It gathers a concise explanation, appends a sanitized pending update, and sends a notification.
>
> The user starts another call and asks what happened. The foreground agent resumes the same conversation, receives the pending update, and explains the request. The user interrupts once they have heard enough and grants explicit approval. The approval is forwarded only to the requesting task, which continues in the background.
>
> Later, the discussion needs a diagram. The user uploads a photograph of a paper sketch. Eventually they open a shared whiteboard on a tablet, draw freehand, and discuss it with Quack Yapper. The agent can add and manipulate lines, boxes, and text. Before substantial agent edits, the board is versioned so the user can restore the previous state.

## Product Boundary

Quack Yapper owns the interaction product. Quack Norris remains a reusable agent core and ACP agent.

```text
Quack Yapper
├── desktop voice and dictation UI
├── call lifecycle
├── streaming speech pipeline
├── continuous conversation
├── local foreground agent
├── delegated-task supervision
├── notifications
└── artifact workspace

Quack Norris
├── reusable model/tool loop
├── context management
├── LLM providers
└── ACP agent implementation
```

The foreground conversation does not run through ACP. Quack Yapper invokes the Quack Norris core agent loop directly with application-owned history, instructions, tools, callbacks, and context policy. ACP is used only for delegated workers such as Devin or specialized Quack Norris sessions.

Quack Norris remains independently usable and should require at most small, generally useful adaptations or fixes. Product-specific audio, call, UI, notification, and artifact concerns belong in Quack Yapper.

Backward compatibility with the current Quack Yapper application is not required. Development should happen in a separate worktree so the current application remains usable until its replacement is ready. The replacement supports both Windows and Linux.

## One Conversation Across Calls

Each user has one continuous conversation. Calls are temporary periods during which that conversation has an active voice channel.

```text
One user
└── One continuous conversation
    ├── Call
    ├── Interruption between calls
    ├── Call
    └── Call ...
```

Ending a call stops active listening and releases the user's attention. It does not discard context, create another conversation, or stop delegated work.

```text
[CALL_STARTED]
User: I was thinking about the race condition ...
Assistant: I will ask Devin to test that approach.
[CALL_ENDED reason="neighbour arrived"]

[BACKGROUND_UPDATE]
The delegated investigation requests deployment approval.

[CALL_STARTED]
User: I am back. What happened?
```

The first version starts and ends calls through a global hotkey or UI control. A separate hotkey starts dictation mode. A desktop wake word, phone Call action, and eventually a phone wake word may be added progressively.

Audio cues form a privacy contract:

- a start sound means a call is active and Quack Yapper is listening;
- an end sound means the call ended and listening stopped;
- an optional cue means a user turn was accepted.

## Desktop Visualization

The desktop UI is a visualization of application state, not the coordinator of application behavior. It is hidden when neither a call nor dictation is active, while a tray icon remains available whenever Quack Yapper runs.

The compact overlay contains only a status icon and a roughly square waveform. Dictation uses a headset icon with a blue user waveform. Calls use a microphone while listening and a robot while thinking or speaking. The thinking waveform pauses in gray; synthesized speech drives it in green. No transcript or assistant text is shown. The tray icon is always a robot and exists only as the configuration entry point.

![Desktop visualization sketch](UI-CONCEPT.png)

## Infinite Conversation, Finite Context

Every foreground-agent invocation receives a finite working view:

```text
Stable identity and instructions
+ long-term user and relationship summary
+ rolling conversation summary
+ recent exact turns
+ recalled historical details
+ pending task updates
+ currently viewed artifacts
```

Memory becomes less detailed with age:

```text
Recent exact turns
       ↓
Detailed summaries
       ↓
Coarse historical summaries
       ↓
Retrievable durable history
```

Quack Norris context management can summarize old history and remove low-value tool details. A recall tool should search durable history when an exact fact is no longer in active context. Summarization controls working memory but must not destroy history that is expected to remain recallable.

## Shared Real-Time Speech Pipeline

Dictation and conversation modes share one input pipeline:

```text
Microphone
    ↓
Continuous audio capture
    ↓
Voice activity detection and chunking
    ↓
Incremental transcription and internal reconciliation
    ↓
Append-only stable text stream
    ├── Dictation: explicit stop → finalize → insert
    └── Conversation: end of turn → foreground agent
```

Audio is transcribed while the user is still speaking. After a long monologue, only the final audio tail should remain. Target latency is therefore:

```text
end-of-turn detection
+ final transcription tail
+ LLM time to first token
+ first speakable TTS phrase
```

Short pauses create transcription boundaries; a longer pause may finalize a conversation turn. Adjacent chunks overlap slightly to avoid splitting words. The transcriber keeps tentative hypotheses and overlap reconciliation internal and emits only non-empty, append-only strings that will never be revised. Exact concatenation of emitted strings produces the transcript without implicit separators.

One transcription queue should initially serialize Whisper decoding. The useful parallelism is that the user speaks the next segment while Whisper transcribes the previous one. Multiple decoder workers should be added only if measurement proves beneficial. Normal audio-input completion flushes the final stable text and ends the stream; cancellation may stop without flushing.

Captured audio is not intentionally dropped when transcription falls behind. A bounded memory queue spills backlog losslessly to temporary disk storage, preserving callback responsiveness without risking unbounded memory growth. If audio can no longer be preserved, the application fails visibly rather than continuing with a silently incomplete transcript.

### Hardware Setup

`quack-yapper setup` tries GPU and CPU execution and benchmarks practical Whisper model sizes. It writes only the best real-time-capable model and `cpu` or `cuda` device into the existing application configuration; compute type and benchmark details remain internal.

Normal launches load that model and device directly. No separate hardware profile exists. If the saved choice no longer works after a hardware or driver change, the user reruns setup. Exact benchmark material and pass thresholds are established from cross-platform measurements.

### Dictation Mode

```text
Start dictation
→ listen and transcribe continuously
→ insert stable text at the active cursor
→ user explicitly stops
→ finalize and insert the remaining audio tail
```

Silence never ends dictation. AI Enhance and screenshot enhancement are not initial requirements and may be removed unless a future need justifies them.

### Conversation Mode

```text
Start call
→ listen and transcribe continuously
→ short configurable silence finalizes user turn
→ run foreground agent
→ display and speak streamed response
→ listen for next user turn
→ explicitly end call
```

After interruption is reliable, the silence threshold can become more aggressive. Occasional premature responses are acceptable if the agent stops naturally when the user continues.

## Foreground Agent

Quack Yapper embeds a local foreground agent powered by the Quack Norris core. It owns the continuous conversation, voice-oriented behavior, artifact references, delegation, supervisor updates, and informed approval discussions.

Its initial tools are deliberately small:

```text
delegate_task
inspect_task
```

Later tools may include:

```text
create_artifact
update_artifact
inspect_artifact
recall_conversation
```

Detailed work and artifact generation should normally be delegated so retries, syntax errors, and tool chatter remain outside the main conversation.

### Speak, Act, Report

Actions follow three stages:

```text
1. Speak: briefly explain the intended action
2. Act: emit and execute the tool call
3. Report: explain the result or next state
```

The instructions require a spoken preamble before action tools, and the host enforces this at runtime.

### Speech Barrier

Generated text may not yet have been spoken. Action tools therefore wait until the preceding preamble has audibly played:

```text
Action requested
       ↓
Wait for preceding speech to finish
       ├── user interrupted → cancel queued action
       └── no interruption → execute action
```

This is not a confirmation dialog for every action. It ensures the user had a real opportunity to interrupt.

> Quack Yapper may speculate with speech. It must not speculate with side effects.

## Streaming Response and Interruption

Agent text streams to both the UI and a speech segmenter:

```text
Agent tokens
    ├── live text
    └── string stream → speech synthesizer → audio-frame stream → playback
```

Each speech-synthesizer implementation owns its phrase segmentation because useful buffering and boundaries depend on the engine. It consumes append-only text while generation continues and emits audio frames as soon as it has speakable output. Playback remains a separate replaceable component. A later phrase can be synthesized while an earlier phrase is playing.

The active implementation loads Pocket TTS directly with quantized CPU inference and a preloaded selectable English voice. The TTS actor synthesizes one sentence at a time into PCM frames, while the separate playback actor acknowledges only sentences that finish playing.

Every call begins with a fixed assistant greeting. Its playback provides a repeatable reference for smoothing the speaker-to-microphone echo transfer, and the greeting is stored after the call boundary in continuous history.

When the user interrupts:

```text
Sustained user speech exceeds rolling-volume and 2x echo thresholds
        ├── finish the sentence briefly, or stop it after 1.5s overlap
        ├── cancel remaining model generation
        ├── preserve only completed audible sentences
        ├── prefix the next user turn with (interrupting)
        └── use buffered speech as that next user turn
```

Cancellation depends on the current boundary:

| State | Behavior |
|---|---|
| Model text or thinking | Cancel invisibly before playback; otherwise preserve heard sentences |
| Tool waiting behind speech barrier | Cancel before execution |
| Short atomic handoff | Let it reach a valid state, then stop the turn |
| Detached background task | Continue under its supervisor |
| Consequential action | Require explicit approval |

Foreground tools should be short and transactional. `delegate_task`, for example, persists the request, starts an ACP session, attaches its supervisor, and returns a handle. It does not wait for the work to complete.

`Ctrl+Shift+A` always ends the call. Interruption is voice-driven and requires no separate control.

Once interruption and the speech barrier work, speculative responsiveness is largely an endpoint configuration. A shorter silence timeout starts the foreground response sooner. If the user was only pausing, they interrupt the partial response and continue.

## Delegated Workers and Supervisors

Workers are ACP sessions. They receive only the relevant objective, conversation summary, artifacts, working location, constraints, permissions, and completion expectations. They own their detailed transcripts and cannot speak through the user's headset or modify the main conversation.

Every task has its own supervisor context; there is no global LLM supervisor with access to all workers. This limits cross-task leakage and prompt injection.

A supervisor is primarily deterministic:

```text
ACP event
   ↓
Validate and classify
   ├── routine progress → record or ignore
   ├── status/reconnect → handle deterministically
   └── user interaction expected
             ↓
       supervisor LLM
             ↓
       sanitized escalation
```

An LLM is used only when interpretation or user interaction is plausibly required: meaningful completion, permission request, actionable error, or worker question.

Each supervisor produces an isolated update. The host concatenates relevant updates and injects them as typed system information at foreground turn boundaries. They are never synthetic user messages. Background events do not interrupt agent speech.

When no call is active, a supervisor may create a notification that asks the user to start a call. During a call, new updates wait until the next turn boundary or an event-only turn after the current response.

## Artifact Workspace

The workspace can initially be a PWA whose home screen lists artifacts by last modification with read and unread state. The user or Quack Yapper may delete artifacts; artifacts expire after seven days without modification.

The workspace supports taking a photo or uploading a document so the user can provide visual or precise information.

### HTML Artifacts

HTML is the flexible one-way format from agent to user. It can represent an image, email draft, diff, report, diagram, forecast, deployment summary, or small read-only application.

```text
Agent → HTML artifact → User views and discusses by voice
```

HTML initially returns no structured values. Agent-generated HTML is untrusted and must run in a sandboxed iframe or isolated origin without access to credentials, parent APIs, Quack Yapper tools, arbitrary navigation, or unrestricted network calls.

### Whiteboard Artifacts

The later whiteboard is bidirectional:

```text
Agent ↔ Whiteboard ↔ Human
```

A minimal board supports stable `Stroke`, `Line`, `Box`, and `Text` objects. The agent receives a rendered image for understanding and object data for precise edits. The system snapshots the board before substantial agent changes. The existing scratchpad project and `.spf.svg` format may provide the foundation.

## Persistence

The first version can remain file-based:

```text
data/
├── conversation.json
├── artifacts/
│   └── <artifact-id>/
│       ├── manifest.json
│       └── index.html or board.spf.svg
├── events.jsonl
└── sessions.json
```

The conversation state stores history, summaries, call boundaries, recallable detail, and artifact references. Events are append-only JSON Lines. The session registry stores enough information to reconnect to ACP workers and their supervisors; worker transcripts remain in their ACP sessions.

## Architectural Principles

1. **One product:** Quack Yapper owns dictation, voice calls, artifacts, and supervision.
2. **One conversation:** calls interrupt and resume one lifelong relationship.
3. **Voice first:** ordinary interaction requires no screen.
4. **Pipeline everything:** transcription overlaps speech; TTS overlaps generation.
5. **Speculative speech, committed actions:** premature talking can be interrupted; side effects cannot.
6. **Audible intent before action:** tools wait behind a speech barrier.
7. **Foreground coherence:** only the local foreground agent speaks for the relationship.
8. **Task isolation:** every delegated task has a minimum-context supervisor.
9. **Deterministic before generative:** workflows handle routine events; LLMs interpret exceptional states.
10. **Artifacts over UI proliferation:** sandboxed HTML is the universal one-way visual surface.
11. **Explicit collaboration:** the whiteboard is a versioned, bidirectional surface.
12. **Simple persistence first:** files and existing ACP sessions are sufficient until measured needs demand more infrastructure.
