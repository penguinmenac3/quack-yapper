# Quack Yapper Voice Call Implementation Plan

## Purpose

Rebuild Quack Yapper into a voice-first agent application with two modes sharing one real-time transcription pipeline:

- **Dictation mode:** continuously transcribe until the user explicitly stops, then insert the text at the previous cursor.
- **Conversation mode:** continuously transcribe, detect user turns, invoke a local foreground agent, stream its response to the UI and text-to-speech, and support interruption.

The full product direction is described in `VOICE-CALL-CONCEPT.md`. This plan orders implementation so that every phase produces a runnable, testable capability and later features do not block validation of the core voice loop.

## Development Strategy

- Perform implementation in the Quack Yapper repository.
- Create a new worktree and feature branch before changing code. (done by user)
- Keep the existing worktree usable until the replacement application covers the required dictation workflow.
- Backward compatibility with the current Quack Yapper architecture, configuration, or internal APIs is not required.
- Reuse proven code and behavior where useful, but replace the current top-level state machine.
- Do not add compatibility layers solely to preserve the old design.
- Keep Quack Norris independently usable. Make only minor, generally useful adaptations or fixes there when the local-agent integration proves they are necessary.
- Support Windows and Linux throughout development and verification.
- Use the newest practical Python version supported by the required native dependencies on both platforms; a high minimum version is acceptable.
- Keep dependencies reasonably lean to limit installation size, installation time, and startup time.

## Target Architecture

```text
Quack Yapper application
├── Desktop UI
│   ├── mode and call controls
│   ├── microphone selection
│   ├── waveform and status
│   ├── live user transcript
│   └── streamed agent response
│
├── Setup selection
│   ├── CPU and GPU trial
│   ├── model-size benchmark
│   └── selected model and device in application config
│
├── Shared speech input
│   ├── continuous audio capture
│   ├── voice activity detection
│   ├── speech segmentation
│   ├── bounded memory queue with lossless disk spillover
│   ├── transcription queue
│   └── append-only stable text stream
│
├── Dictation controller
│   └── explicit stop → finalize → insert
│
├── Long-lived call pipeline
│   ├── input actor → transcript events
│   ├── agent actor → streamed response events
│   ├── TTS actor → sentence audio events
│   ├── playback actor → audible-history acknowledgements
│   ├── abortable single-producer/single-consumer queues
│   └── speech barrier for actions
│
├── Delegation
│   ├── ACP worker sessions
│   ├── one supervisor per task
│   └── pending foreground updates
│
└── Later surfaces
    ├── notifications
    ├── HTML artifacts
    └── shared whiteboard
```

The desktop UI observes and sends lifecycle commands; it does not coordinate call behavior. Application-lifetime actors await queue events while idle. Call start and end are events within that runtime, and Pocket TTS runs directly inside the TTS actor.

## Replaceable Streaming Interfaces

Core service interfaces use framework-neutral Python types and asynchronous iterators. They do not expose PySide6, sounddevice, faster-whisper, Quack Norris, or a TTS provider.

```text
AudioFrame stream → StreamingTranscriber → stable string stream
string stream → StreamingSpeechSynthesizer → AudioFrame stream → AudioPlayer
```

Transcription emits non-empty, append-only stable strings in order. Concatenating them produces the exact transcript without implicit separators. Tentative hypotheses and overlap reconciliation remain internal. Normal audio-stream completion flushes final text; task cancellation may stop without flushing.

The speech synthesizer owns phrase segmentation because useful boundaries depend on the selected engine. It consumes arbitrary append-only text chunks, buffers as needed, and emits audio while input continues. Normal text-stream completion flushes remaining speech. Playback remains separate so synthesis and output-device implementations can be replaced independently.

Concrete implementations are selected in one application composition location and receive typed implementation-specific configuration. Shared interfaces contain only portable options. Setup writes the selected transcription model and `cpu` or `cuda` into the existing application configuration.

## Shared State Model

The system needs independent but coordinated state dimensions rather than one mutually exclusive UI state.

```text
Application mode:  idle | dictation | call
Microphone:        stopped | capturing
Transcription:     idle | processing | finalizing
Foreground agent: idle | thinking | streaming | acting
Speech output:     idle | synthesizing | playing
Call:              inactive | listening | responding
```

This permits necessary overlap, such as capturing the next audio segment while transcribing the previous one, or synthesizing the next phrase while playing the current phrase.

## Phase 0: Worktree and Baseline

### Goal

Create an isolated implementation workspace and establish the behavior of the current application before replacing it.

### Work

1. Create a feature branch and worktree from the desired Quack Yapper revision.
2. Run the current application and record the minimal workflow that must remain available until replacement:
   - global hotkey;
   - microphone selection;
   - record speech;
   - transcribe locally;
   - insert at the previous cursor.
3. Identify existing test and lint commands. Add project guidance only if it is currently absent and the commands are verified.
4. Decide which existing modules can be adapted and which should be replaced.
5. Do not change Quack Norris during this phase.

### Acceptance criteria

- The old worktree still runs the current Quack Yapper application.
- The new worktree has a clean baseline and verified development commands.
- The replacement work can proceed without preserving old internal APIs.

## Phase 1: Incremental Transcription

### Goal

Transcribe speech while the user is speaking and insert stable text directly at the active cursor. Dictation mode remains explicitly terminated by the user.

### Architecture

```text
Audio callback
    ↓
Bounded audio queue or rolling buffer
    ↓
Voice activity detector
    ↓
Speech chunker with overlap
    ↓
Single transcription queue
    ↓
Internal transcript reconciliation
    ↓
Append-only stable text stream
```

### Work

#### Hardware setup and calibration

- Add an explicit `quack-yapper setup` command that can also be offered on first launch.
- List valid capture devices and let the user select the microphone used for the benchmark.
- Show a 30-second reading passage with explicit start and stop cues.
- Try GPU execution first and retain CPU as a fallback.
- Keep NVIDIA CUDA runtime packages opt-in through `uv sync --extra cuda`; CPU installations remain lean.
- Benchmark practical Whisper model sizes on each available device.
- Select the best model that transcribes faster than real time with enough headroom for capture, UI, and later call processing.
- Write only the selected model name and `cpu` or `cuda` into the existing `[whisper]` application configuration; do not create a separate hardware profile.
- Allow manual reruns when hardware or drivers change or the saved choice no longer loads.
- Show each candidate transcript and a prefix-aware word accuracy score for information only.
- Keep the benchmark audio and pass threshold replaceable until measurements establish reliable defaults.

#### Audio capture

- Adapt the current `sounddevice` recorder to emit or enqueue bounded audio frames instead of retaining the complete recording as its only output.
- Preserve microphone enumeration, selection, and amplitude reporting where practical.
- Keep the audio callback non-blocking and the in-memory queue bounded.
- Do not intentionally drop captured audio. Spill excess backlog losslessly to temporary disk storage and surface an explicit fatal error if capture cannot be preserved.
- Retain enough recent audio for overlapping chunk boundaries and finalization.

#### Voice activity and segmentation

- Select a local VAD implementation after a small comparison focused on latency, installation cost, CPU use, and Windows reliability.
- Detect speech start, speech continuation, short pauses, and sufficiently long silence.
- Produce transcription chunks on useful pauses or maximum segment duration.
- Include configurable overlap between adjacent chunks.
- Keep endpoint detection separate from chunk creation: dictation uses chunks but ignores automatic turn completion.

#### Incremental transcription

- Replace one-worker-per-complete-recording behavior with a long-lived transcription worker or actor.
- Reuse one loaded Whisper model.
- Serialize decoding initially; the user speaking the next segment provides pipeline overlap.
- Support final flushing when dictation stops.
- Measure before considering multiple concurrent decoders.

#### Transcript assembly

- Maintain tentative hypotheses and overlap reconciliation entirely inside the transcriber.
- Reconcile overlapping chunk output without duplicating words.
- Emit only non-empty, append-only text that will never be revised.
- Define emitted strings so exact concatenation produces the transcript without implicit separators.
- On normal input completion, finalize the remaining tentative text before ending the output stream.
- Stream stable strings to consumers rather than mutating a text widget from worker code.

#### UI

- Use a compact icon-and-waveform visualization that observes controller and service state.
- Hide the overlay when no call or dictation is active; keep a static robot tray icon for configuration.
- Use a headset icon for dictation, a microphone while the foreground agent listens, and a robot while it thinks or speaks.
- Keep the waveform roughly square: blue for user speech, paused gray during silence or thinking, and green for synthesized speech.
- Show no transcript or assistant text in the overlay.
- Insert stable dictation text directly at the active cursor and insert the final tail after stopping.

#### Diagnostics

Record timestamps for:

- audio segment start and end;
- chunk queued;
- transcription started and completed;
- transcript update displayed;
- finalization requested and completed.

Do not log captured audio or transcript content by default.

### Acceptance criteria

- A user can dictate continuously for at least two minutes.
- Text appears before the user stops speaking.
- Stopping requires only the final tail to be processed, not the complete recording.
- Pauses do not end dictation.
- Overlapping chunks do not routinely duplicate or omit words.
- The finalized text can be inserted at the previous cursor.
- Microphone capture remains responsive while transcription runs.
- Setup writes a working model and device into the existing configuration instead of repeating trials during normal launch.
- Temporary transcription backlog catches up without losing captured audio.
- The milestone is manually verified on Windows and Linux.

### Tests

- Unit tests for overlap reconciliation and append-only stable text emission.
- Unit tests for segment-boundary behavior using synthetic voice/silence events.
- Setup tests with fake backend probes and benchmark results.
- Queue and disk-spillover tests that verify audio ordering and cleanup.
- A deterministic test with prerecorded or generated audio if the repository can contain a suitable non-sensitive fixture.
- Manual latency checks using long dictation on Windows and Linux, covering CPU and available GPU execution.

## Phase 2: Conversation Mode and Local Foreground Agent

### Goal

Add calls and automatic turn finalization. Feed finalized turns to a foreground agent running directly on the Quack Norris core and display streamed responses.

### Work

#### Mode separation

- Add explicit Dictation and Call entry points, preferably separate hotkeys during development.
- Dictation remains user-terminated.
- A call remains active across multiple automatically detected user turns until explicitly ended.

#### Call lifecycle

Implement:

```text
inactive
→ call started
→ listening
→ user turn finalized
→ foreground agent responding
→ listening
→ call ended
```

- Play distinct start and end sounds.
- Persist call-boundary events in the conversation.
- Ending a call stops audio interaction but preserves the conversation.

#### Endpoint detection

- Add a configurable longer-silence threshold used only in conversation mode.
- Start conservatively to reduce accidental responses.
- Keep the endpoint policy independent from VAD and transcript chunking.
- Finalize the transcription tail before invoking the agent.

#### Foreground agent

- Add Quack Norris as a dependency or local development dependency using the normal package mechanism.
- Invoke `quack_norris.core.agent(...)` directly, not through ACP.
- Let Quack Yapper own history, callbacks, instructions, and context policy.
- Start with no action tools or with inert test tools only.
- Give the foreground agent concise, voice-oriented instructions.
- Stream `TextOutput` into the UI as it arrives.
- Preserve one continuous conversation across calls.

#### Context persistence

- Persist conversation history safely using temporary-file replacement or another atomic strategy.
- Reuse Quack Norris context summarization and checkpoints.
- Do not implement sophisticated historical retrieval yet, but do not choose a format that makes later recall impossible.

### Acceptance criteria

- A user can start and end a call explicitly.
- Multiple detected user turns occur within the same call.
- A later call resumes the same conversation.
- A two-minute user turn does not incur complete-turn transcription after the user stops.
- Foreground-agent text appears incrementally in the UI.
- No ACP session is used for the foreground conversation.

### Tests

- Call lifecycle state tests.
- Endpoint-policy tests independent of real audio.
- Foreground-agent callback integration tests with a fake streamed model.
- Persistence and reload tests across two calls.

## Phase 3: Streaming Text-to-Speech

### Goal

Begin speaking the foreground response before the model has generated the complete message.

### Work

- Use Pocket TTS 2.1 through its direct Python API and optional `tts` dependency extra.
- Pin CPU-only PyTorch, preload the quantized English model and selected built-in voice at application startup, and use `michael` as the provisional default.
- Keep TTS behind a small application-owned interface that consumes an append-only string stream and emits an audio-frame stream.
- Keep phrase segmentation inside each speech-synthesizer implementation so buffering matches the selected engine.
- Flush on engine-appropriate natural boundaries or maximum waits.
- Keep audio playback behind a separate interface and add synthesis and playback queues.
- Synthesize a later phrase while an earlier phrase is playing.
- Preserve one assistant message in conversation history regardless of the number of spoken chunks.
- Expose synthesis and playback state in the UI for diagnosis.

### Acceptance criteria

- Speech begins before a normal multi-sentence response finishes generating.
- Phrase boundaries sound understandable and do not omit or duplicate text.
- The UI and spoken output represent the same assistant response.
- TTS errors do not corrupt conversation history or crash the call.

### Tests

- Phrase-segmentation unit tests for punctuation, abbreviations, and maximum waits.
- Queue-ordering and cancellation tests with fake TTS output.
- Manual latency and intelligibility checks.

## Phase 4: Interruption and Speech Barrier

### Goal

Allow the user to stop Quack Yapper naturally and ensure no action executes before its spoken preamble has been heard.

### Work

#### Automatic voice interruption

- Reserve `Ctrl+Shift+A` exclusively for ending the call; require no interruption hotkey.
- Start every call with a fixed persisted greeting and use its playback as an echo-calibration reference.
- Keep microphone capture running during thinking and playback while withholding audio from transcription until user speech is detected.
- Smooth the learned playback-to-microphone echo transfer and require 2x the predicted echo level for interruption.
- Use 40% of the rolling 20-second accepted-speech peak to activate and 20% to sustain detection.
- Finish the current audible sentence for brief interruptions, but force-stop it when the user speaks over playback for 1.5 seconds; always clear queued future speech and cancel remaining model generation.
- Preserve a short microphone pre-roll so the interrupting utterance becomes the next user turn without losing its first words.
- Preserve only completed audible assistant sentences and prefix an audible interrupting user turn with `(interrupting)`.

#### Speech barrier

- Track which generated text has actually completed playback.
- Hold action tool execution until the preceding preamble passes the audible playback boundary.
- Cancel queued tools if the user interrupts before that boundary.
- Require a non-empty, concise preamble for action tools.

#### Cooperative cancellation boundaries

Apply state-specific behavior:

| State | Behavior |
|---|---|
| Model text or thinking | Cancel immediately |
| Tool queued behind speech barrier | Cancel before execution |
| Short atomic handoff | Let it reach a valid state, then stop the foreground turn |
| Detached task | Continue under its supervisor |
| Consequential action | Require explicit user approval |

Foreground tools must be fast and transactional. Long-running work must detach into supervised tasks.

### Acceptance criteria

- Sustained user speech lets the current sentence finish, then prevents all queued future speech.
- The partial assistant response is validly represented in history.
- Automatic speech interruption rejects calibrated speaker echo and works with both headset and speaker setups.
- No queued action executes when the user interrupts before hearing its preamble.
- An interrupted call can continue with another user turn.

### Tests

- Cancellation during model streaming.
- Cancellation with queued and playing TTS chunks.
- Speech-barrier ordering with fake playback acknowledgements.
- Cancellation immediately before and after the action boundary.

## Phase 5: Aggressive Endpointing

### Goal

Reduce perceived response latency by starting the foreground response after shorter pauses, relying on robust interruption when the user continues.

### Work

- Make conversation endpoint timing configurable.
- Record endpoint, interruption, and false-start timings without transcript content.
- Experiment with progressively shorter silence thresholds.
- Consider linguistic completeness only if silence-based behavior remains unsatisfactory.
- Do not add a separate speculative session system unless measurement shows it is necessary.

### Acceptance criteria

- Quack Yapper responds promptly to ordinary turns.
- A user who pauses and continues can interrupt without losing the conversational thread.
- Premature responses cannot pass the speech barrier and create speculative side effects.

## Phase 6: Delegation Through ACP

### Goal

Let the local foreground agent delegate substantial work to background ACP sessions without polluting the conversation with worker details.

### Work

#### Foreground tools

Add minimal tools:

```text
delegate_task
inspect_task
```

`delegate_task` must:

1. persist the task intent;
2. start or connect to an ACP worker session;
3. attach a dedicated supervisor;
4. return a durable task handle quickly.

It must not wait for the delegated job to finish.

#### ACP task lifecycle

- Persist enough metadata to reconnect after Quack Yapper restarts.
- Keep worker transcripts in their ACP sessions.
- Pass only task-relevant context and artifacts.
- Do not expose unrelated conversation or other task contexts.

#### Per-task supervisors

- Create one supervisor per task or worker session.
- Process routine events through deterministic workflow rules.
- Invoke a supervisor LLM only for meaningful completion, permission requests, actionable errors, or unresolved worker questions.
- Restrict the supervisor to its task context.
- Produce compact, sanitized pending updates.

#### Foreground update injection

- Concatenate relevant supervisor updates without merging supervisor contexts.
- Inject updates as typed system information at foreground turn boundaries.
- Never present worker output as a synthetic user message.
- If no call is active, persist the update for a later notification.

### Acceptance criteria

- The foreground agent announces delegation before the task starts.
- Interruption before the speech barrier prevents delegation.
- A started task continues after the foreground call ends.
- Quack Yapper can restart and reconnect to the active task.
- Supervisors cannot access unrelated task contexts.
- Worker completion or permission requests appear as concise foreground updates.

### Tests

- ACP worker lifecycle with a fake ACP agent.
- Restart and reconnect behavior.
- Per-task context isolation.
- Deterministic event classification.
- Permission escalation and result delivery.

## Phase 7: Notifications and HTML Artifacts

### Goal

Let background work request attention and present flexible visual information without requiring an active call.

### Work

#### Artifact storage

- Store each artifact in its own directory with a manifest.
- Track ID, title, origin, type, creation time, modification time, read state, and expiry.
- List artifacts by last modification.
- Allow user and agent deletion.
- Expire artifacts after seven days without modification.

#### HTML artifacts

- Add delegated artifact creation and update tools.
- Keep HTML one-way initially; user responses return through voice.
- Render generated HTML in a sandboxed iframe or isolated origin.
- Deny access to application credentials, parent APIs, Quack Yapper tools, arbitrary navigation, popups, and unrestricted network calls.
- Validate uploaded filenames, types, and sizes at the boundary.

#### User uploads

- Accept photos and documents.
- Preserve original files and create a safe display representation.
- Make extracted content available only to the intended foreground or delegated task.

#### Notifications

- Generate notifications for permission decisions, meaningful completion, actionable errors, and requested artifacts.
- Keep notification content concise and point to the relevant artifact or call action.
- Do not recreate the full conversation in notifications.

### Acceptance criteria

- A background task can create an artifact and notify the user while no call is active.
- The workspace displays unread artifacts in modification order.
- Generated HTML cannot access Quack Yapper application state or credentials.
- Uploaded files are validated and isolated.
- Expiry and deletion remove artifacts without affecting unrelated conversation history.

## Phase 8: Shared Whiteboard

### Goal

Add a bidirectional, versioned visual workspace after the core voice, delegation, notification, and artifact loops are reliable.

### Work

- Evaluate extending the existing scratchpad and `.spf.svg` format.
- Support stable `Stroke`, `Line`, `Box`, and `Text` objects.
- Give the agent a rendered image for visual understanding and structured objects for precise editing.
- Show honest agent-attention indicators tied to a board version or region actually sent to the agent.
- Require permission before substantial agent modification.
- Snapshot the board before agent edits and support rollback.
- Avoid real-time collaborative infrastructure until simultaneous editing is a demonstrated need.

### Acceptance criteria

- Human handwriting and structured objects coexist.
- The agent can refer to and modify specific objects.
- Every substantial agent edit can be rolled back.
- A phone-created or uploaded sketch can lead into a tablet whiteboard session.

## Phase 9: Additional Clients and Wake Words

### Goal

Expand access after the desktop experience is proven.

Possible additions:

- desktop wake-word detection;
- explicit phone Call action;
- phone notifications and artifact access;
- native phone audio client where background microphone and Bluetooth requirements demand it;
- phone wake word only if platform capabilities make it reliable and privacy expectations are clear.

A PWA is suitable for the artifact workspace but should not be assumed sufficient for background microphone access, Bluetooth routing, or wake-word detection.

## Persistence Direction

Start with files unless measured needs require a database:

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

Requirements:

- atomic replacement for mutable JSON state;
- append-only task event history;
- validated IDs before constructing paths;
- no secrets in artifacts, logs, or conversation exports;
- explicit retention distinction between temporary artifacts and recallable conversation history.

## Cross-Cutting Quality Requirements

### Latency

Measure timestamps for each pipeline boundary. Optimize measured bottlenecks, not assumed ones.

Primary measures:

- speech chunk end to transcript update;
- user endpoint to finalized transcript;
- finalized transcript to first model token;
- first model token to first audible phrase;
- interruption request to silence;
- spoken preamble completion to action start.

### Privacy

- Do not log audio or transcript content by default.
- Do not send screenshots, uploads, or microphone data to another service without the configured and expected action.
- Provide unambiguous listening-state cues.
- Keep task contexts isolated.

### Security

- Treat transcripts, worker output, uploads, and generated HTML as untrusted input.
- Validate data at component boundaries.
- Keep agent-generated HTML sandboxed.
- Prevent speculative or interrupted output from triggering side effects.
- Require explicit human approval for consequential actions.
- Never put credentials in files, prompts, logs, URLs, or artifacts.

### Reliability

- Keep the audio callback non-blocking.
- Bound in-memory queues and spill audio backlog losslessly to temporary disk storage rather than dropping it.
- Fail visibly if audio cannot be preserved; never continue after silent audio loss.
- Recover validly from transcription, model, TTS, ACP, and playback failures.
- Persist detached tasks before reporting that they started.
- Restore conversation and active task state after restart.

### Testing

Prefer deterministic unit tests around policies and state transitions, fake model/TTS/ACP streams for integration tests, and targeted manual tests for audio quality and latency. Hardware-dependent behavior should expose calibration and configuration rather than rely on one fixed threshold.

## Explicitly Deferred

The following are not prerequisites for the first useful release:

- wake words;
- mobile voice client;
- speculative side-effecting tool execution;
- global supervisor agent;
- database or message broker;
- interactive HTML return values;
- shared whiteboard;
- simultaneous multi-user editing;
- sophisticated semantic recall before basic persistence works.

## First Milestone

The first milestone is deliberately narrow:

> Quack Yapper transcribes a long dictation incrementally, shows the text while the user speaks, finalizes only the remaining tail when explicitly stopped, and inserts the result at the previous cursor.

This milestone replaces the existing batch-transcription bottleneck and creates the shared foundation for every later voice-call feature.
