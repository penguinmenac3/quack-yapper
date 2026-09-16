# Quack Yapper Voice Call Handoff Notes

## Purpose

This file gives the next implementation agent context that does not belong in the product concept or implementation plan.

Source repository inspected during design:

```text
C:\Users\fuersmi\Code\Quack-Norris\quack-yapper
```

## User Intent

- Implement the voice-call product in Quack Yapper, not Quack Norris.
- It is acceptable to break and replace the current Quack Yapper architecture completely.
- The current Quack Yapper application must remain usable during development, so implementation should begin in a separate worktree and feature branch.
- Quack Norris should remain stable and independently usable. Only minor, generally useful adaptations or bug fixes should be considered there.
- Do not preserve old Quack Yapper behavior or APIs merely for compatibility.
- The user currently values Quack Yapper primarily for transcription and insertion. AI Enhance and screenshot enhancement are not important to the initial replacement.
- Dictation should remain available as a mode of the new application rather than as a separate long-term product.
- Windows and Linux are both supported desktop platforms from the beginning.
- The desktop UI may be replaced completely. It visualizes application state and transcript activity; it does not coordinate the application.
- Python may require a recent version, but native dependency support on both platforms takes precedence over selecting the newest release numerically.
- Dependencies may include native components when justified, but startup time, installation time, and distribution size should remain reasonably lean.

## Critical Conceptual Decisions

### Foreground agent is local, not ACP

The foreground conversational agent belongs to Quack Yapper and directly invokes the reusable Quack Norris core agent loop. Do not create an ACP session for the main voice conversation.

ACP is used for delegated workers such as Devin. This avoids making the voice loop depend on ACP prompt and cancellation semantics and gives Quack Yapper direct control over streaming output, history, tools, interruption, and TTS.

### One continuous conversation

There is one conversation per user. Calls are temporary voice connections within it, not separate sessions or threads. Ending a call suspends voice interaction but does not reset history or stop background tasks.

### Calls use application-lifetime actors

Input, foreground-agent, TTS, and playback actors run until application shutdown and block on queues while idle. Call start and end are queue events rather than actor lifecycle boundaries. Each queue has one producer and one consumer. Its abort slot bypasses data capacity, optionally clears pending data, and can be awaited without consuming ordinary events. Playback finishes its current sentence after a brief interruption, but stops it when overlapping user speech lasts 1.5 seconds. Only completed `SentencePlayed` acknowledgements enter assistant history. Interrupting segments are deferred until the playback boundary, combined into one user message, and represented by one `(interrupting)` prefix.

### Dictation and calls share transcription

The primary shared subsystem is:

```text
audio capture → VAD/chunking → incremental Whisper → transcript assembly
```

Dictation explicitly stops and inserts the transcript. Conversation mode uses an aggressive configurable silence endpoint, currently 450 ms, to finalize each user turn and invoke the local foreground agent.

### Transcription must be pipelined

The current behavior of recording a full take and only then running Whisper is too slow for conversation. A real example took roughly half a minute to transcribe after a long dictated turn. Most transcription must happen while the user is still speaking.

Parallelism means overlapping pipeline stages, not automatically running many Whisper decoders. Begin with one persistent model and serialized decoding while audio capture continues.

### Setup calibrates transcription to the device

Add an explicit `quack-yapper setup` entry point. It should try GPU and CPU execution, benchmark practical Whisper model sizes, and write the selected model and `cpu` or `cuda` into the existing `WhisperConfig`.

The selected combination must sustain real-time transcription with enough headroom for the rest of the application. Benchmark evidence and compute details remain internal to setup. NVIDIA runtime packages are an opt-in `cuda` dependency extra so CPU installations remain lean. Do not create a separate hardware profile. A load failure asks the user to rerun setup.

### Captured audio is not intentionally dropped

Keep the audio callback non-blocking and the in-memory queue bounded, but do not silently discard old or new audio when transcription falls behind. Spill backlog losslessly to temporary disk storage and surface a visible fatal error if capture cannot be preserved. Setup should normally prevent sustained backlog by choosing a sufficiently fast model.

### Interruption enables aggressive endpointing

Once interruption works, conversation endpoint timing can be aggressive. If Quack Yapper mistakenly begins responding during a thoughtful pause, the user can continue speaking and interrupt it, as in a human conversation.

Only assistant sentences that completed playback are retained. If playback had started, the next user message is prefixed with `(interrupting)`. A speculative response cancelled before first PCM remains invisible.

### Speech may speculate; actions may not

The foreground agent follows:

```text
speak intent → execute tool → report result
```

The user must actually hear the preamble before an action tool executes. Generated text alone is insufficient because the model may generate faster than TTS playback. Implement a speech barrier between spoken intent and tool execution.

### Foreground tools must return quickly

A delegation tool should create and persist a task, start/connect an ACP session, attach a supervisor, and return a handle. It should not run the background task to completion. This keeps foreground cancellation manageable.

### One supervisor per task

Do not create one global LLM supervisor. Each delegated task has an isolated supervisor with minimum context. Routine ACP events use deterministic workflow. A supervisor LLM is invoked only for meaningful completion, permission requests, actionable errors, or questions that plausibly require user interaction.

Supervisors produce sanitized updates. The host concatenates the updates for injection into the foreground agent at a turn boundary; supervisor contexts are never merged.

## Current Quack Yapper Architecture

Quack Yapper is currently a PySide6 desktop overlay for system-wide dictation.

### Current dependencies

From `pyproject.toml`:

- PySide6
- sounddevice
- numpy
- faster-whisper
- httpx
- mss
- pynput
- boto3
- qtawesome

Do not assume all remain necessary. In particular, AI Enhance provider dependencies may become unnecessary if that feature is removed.

### Current application flow

```text
global hotkey
→ show overlay and start recording
→ record complete take in memory
→ stop and write temporary WAV
→ run faster-whisper in QThread
→ show editable transcript
→ optionally enhance with an LLM and screenshot
→ copy and paste at previous cursor
```

### Relevant files

```text
quack_yapper/app.py
    QApplication, model preload, overlay, global hotkey, tray

quack_yapper/audio.py
    sounddevice InputStream, microphone enumeration, amplitude,
    complete-take frame accumulation, temporary WAV output

quack_yapper/transcribe.py
    cached faster-whisper model, preload worker, one-shot QThread decoding

quack_yapper/overlay/window.py
    top-level orchestration and mutually exclusive UI states

quack_yapper/overlay/edit_view.py
    waveform, microphone picker controls, text editor, status widgets

quack_yapper/hotkey.py
    global hotkey bridge

quack_yapper/insert.py
    clipboard and simulated paste

quack_yapper/ai_enhance.py
quack_yapper/llm_adapter.py
quack_yapper/screenshot.py
    current optional enhancement path; not initial replacement scope
```

### Useful existing pieces

Likely reusable or adaptable:

- microphone enumeration and persisted selection;
- `sounddevice` input callback;
- amplitude reporting;
- waveform widget concept;
- faster-whisper model download and caching;
- global hotkey and system tray;
- clipboard insertion behavior;
- PySide6 as the first desktop diagnostic UI.

### Architecture to replace

The current overlay uses exclusive states similar to:

```text
EDITING → RECORDING → TRANSCRIBING → EDITING
```

The new application requires overlapping states:

```text
capturing + transcribing
streaming model + synthesizing + playing
capturing for interruption + playing response
```

Do not keep `OverlayWindow` as the owner of every operation. Introduce application-level controllers/services and let the UI observe state and emit user actions.

### Replacement UI direction

The replacement is a compact, transient visualization overlay:

- no call or dictation: overlay hidden; static robot tray icon remains for configuration;
- overlay: no text, only a mode/status icon and roughly square waveform;
- dictation: headset icon and blue user waveform;
- call listening: microphone icon and blue user waveform;
- thinking: robot icon with the previous user waveform paused in gray;
- speaking: robot icon with synthesized speech rendered as a green waveform.

The UI must not become the owner of audio, transcription, agent, or call state.

## Current Quack Norris Capabilities

The Quack Norris repository was inspected at:

```text
C:\Users\fuersmi\Code\Quack-Norris\quack-norris
```

### Reusable core

`quack_norris.core.agent(...)` is an asynchronous, stateless agent loop. Its caller supplies:

- model;
- system prompt;
- exact tools;
- mutable conversation history;
- permission callback;
- streamed output callback;
- optional context policy;
- optional skills.

This is the intended foreground integration point.

### Streamed output

The core emits typed output including:

- `TextOutput`
- `ThinkingOutput`
- `ToolCallOutput`
- `ToolResultOutput`
- `MessageEnd`
- checkpoint and error outputs

Use `TextOutput` for both live UI text and TTS phrase assembly.

### Existing cancellation behavior

During model streaming, Quack Norris may internally mark cancelled output with `---interrupted---`. Quack Yapper does not persist new markers and strips legacy markers from the conversation view sent back to the LLM.

During tool execution, current cancellation marks the current and remaining tool calls as interrupted and returns. It does not let an arbitrary long-running tool finish in the background. Avoid depending on a change to this behavior initially by keeping foreground tools short and detaching background work quickly.

### Existing action order

The core consumes the model stream, emits text and tool call requests, appends the assistant message, and then executes tool calls. After tool results are appended, it invokes the model again for the follow-up response.

This supports "speak, act, report," but it does not ensure the generated preamble has finished TTS playback before tool execution. The speech barrier belongs in the Quack Yapper host or in a small generally useful hook if later evidence shows the core needs one.

### ACP persistence

Quack Norris ACP sessions already persist metadata, history, and replayable updates. Delegated Quack Norris workers should use that rather than duplicating their full transcripts in Quack Yapper.

## Suggested First Code Investigation

Before implementing Phase 1, the next agent should:

1. Create the worktree and branch requested by the user.
2. Check Quack Yapper git status and recent history.
3. Run the application in the new worktree and verify the current dictation path.
4. Identify or establish test and lint commands.
5. Trace audio callbacks through `OverlayWindow` and `TranscribeWorker`.
6. Research a minimal VAD choice compatible with the current Python and Windows stack.
7. Prototype chunk boundaries and incremental transcript reconciliation independently of the UI.
8. Write tests for transcript overlap and revision before replacing the application coordinator.

Do not begin with TTS, ACP delegation, artifacts, or wake words. The first measurable goal is delayed-live transcription with fast finalization.

## Design Questions Deliberately Left Open

These need evidence or user feedback rather than assumptions:

### VAD implementation

Choose after comparing local latency, dependency weight, CPU use, Windows installation, and reliability. Keep VAD behind a narrow boundary so it can be replaced.

### Whisper incremental strategy

Faster-whisper is not inherently a complete streaming protocol. The implementation may use pause-based overlapping chunks, bounded-duration chunks, or another incremental approach. Validate transcript quality and tail latency with real speech before fixing the algorithm.

### Stable-only transcript interface

Tentative hypotheses remain private to the transcriber. Consumers receive an asynchronous stream of non-empty, append-only stable strings whose exact concatenation forms the transcript. This deliberately trades token-live tentative display for a much smaller replaceable interface.

### Endpoint timing

Conversation turn completion currently uses 450 ms of silence and remains separate from dictation chunking. If speech resumes before any assistant sentence is heard, no assistant interruption record is written and consecutive user records are merged into one logical message.

### Text-to-speech engine

Pocket TTS 2.1 is the active implementation, loaded directly in the long-lived call runtime with quantized CPU inference. The optional `tts` extra pins CPU-only PyTorch on every platform. The TTS actor owns sentence buffering, awaits in-process synthesis, and sends PCM frames through the size-one audio queue to the separate sounddevice playback actor. English built-in voices are selectable; `michael` is the provisional default.

### Echo and automatic barge-in

`Ctrl+Shift+A` always ends the call. Interruption is triggered only by user speech. Each call starts with a fixed persisted assistant greeting while microphone input calibrates a smoothed playback-to-echo transfer. Later detection combines a 2x predicted-echo margin with hysteresis at 40% of the rolling 20-second accepted-speech peak to activate and 20% to sustain. Microphone audio captured during greeting calibration is excluded from the next user turn; a short pre-roll preserves genuine interruption onsets.

### Persistence format

Files are the current direction, not an immutable requirement. Use atomic writes and append-only events. Introduce a database only when concurrency, querying, or reliability creates a measured need.

### Recall implementation

The concept requires durable history plus summarization and eventual recall. Exact search/indexing is deferred until the continuous conversation and persistence work.

### Product name

The design currently treats the rebuilt product as Quack Yapper, but the final name is not fixed. Do not let naming block implementation.

### Artifact and whiteboard delivery

The PWA and scratchpad integration are later phases. Do not choose a web stack or collaboration protocol during the speech-pipeline work.

## Security and Privacy Reminders

- Treat microphone audio, transcripts, uploads, worker output, and generated HTML as sensitive or untrusted input.
- Do not log audio or transcript content by default.
- Do not send screenshots or uploads automatically.
- Never place credentials in configuration committed to the repository, logs, artifacts, URLs, or prompts.
- Keep supervisor contexts isolated by task.
- Validate artifact identifiers and uploaded filenames before using them in paths.
- Sandbox agent-generated HTML with no access to application credentials or privileged APIs.
- Ensure speculative or interrupted speech cannot execute an action before the speech barrier.
- Preserve explicit user approval for consequential actions.

## Documentation Relationship

- `VOICE-CALL-CONCEPT.md` defines the desired product behavior and architecture.
- `PLAN.md` defines implementation order, milestones, and acceptance criteria.
- `NOTES.md` records repository observations, rationale, open questions, and handoff context.

If implementation discoveries invalidate an architectural assumption, update the relevant document rather than silently diverging from it.
