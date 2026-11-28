// Web Audio API wrapper around AudioWorklet 16 kHz PCM16 capture/playback, barge-in VAD, and waveform canvas.

export class VoiceAudioEngine {
  constructor(handlers = {}) {
    this.handlers = handlers;
    this.ctx = null;
    this.captureNode = null;
    this.playbackNode = null;
    this.micSource = null;
    this.silentSink = null;
    this.micStream = null;

    this.started = false;
    this.micAvailable = false;
    this.muted = false;
    this.isPlaying = false;
    this.micRms = 0;
    this.playbackRms = 0;
    this.sentFrames = 0;

    this._playbackStartMs = 0;
    this._bargeInCooldownUntil = 0;
    this._discardInboundUntil = 0;
    this._speechFrameStreak = 0;
  }

  async start() {
    if (this.started) {
      if (this.ctx && this.ctx.state === "suspended") {
        await this.ctx.resume();
      }
      return { micAvailable: this.micAvailable, sampleRate: this.ctx?.sampleRate || 16000 };
    }

    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    if (!AudioCtx) {
      this._emitStatus({ audioSupported: false, micAvailable: false, reason: "Web Audio API недоступен" });
      return { micAvailable: false, sampleRate: 16000 };
    }

    // Use hardware-native AudioContext sample rate; AudioWorklet handles clean resampling to/from 16 kHz.
    this.ctx = new AudioCtx();

    if (this.ctx.state === "suspended") {
      await this.ctx.resume();
    }

    await this.ctx.audioWorklet.addModule("/static/audio-worklet-processor.js");

    this.playbackNode = new AudioWorkletNode(this.ctx, "pcm16-playback-processor", {
      numberOfInputs: 0,
      numberOfOutputs: 1,
      outputChannelCount: [1],
    });
    this.playbackNode.connect(this.ctx.destination);
    this.playbackNode.port.onmessage = (ev) => {
      const msg = ev.data;
      if (!msg || typeof msg !== "object") return;
      if (msg.type === "playback_state") {
        this.isPlaying = Boolean(msg.playing);
        if (this.isPlaying) {
          this._playbackStartMs = performance.now();
        } else {
          this.playbackRms = 0;
        }
        this.handlers.onPlaybackState?.(this.isPlaying, Boolean(msg.flushed));
      } else if (msg.type === "level") {
        this.playbackRms = msg.rms || 0;
        this.handlers.onLevel?.({
          micRms: this.micRms,
          playbackRms: this.playbackRms,
          playing: this.isPlaying,
        });
      }
    };

    // Request microphone with graceful text-mode fallback if blocked or absent
    if (navigator.mediaDevices && typeof navigator.mediaDevices.getUserMedia === "function") {
      try {
        this.micStream = await navigator.mediaDevices.getUserMedia({
          audio: {
            channelCount: 1,
            echoCancellation: true,
            noiseSuppression: true,
            autoGainControl: false,
          },
          video: false,
        });
        this.micSource = this.ctx.createMediaStreamSource(this.micStream);
        this.captureNode = new AudioWorkletNode(this.ctx, "pcm16-capture-processor", {
          numberOfInputs: 1,
          numberOfOutputs: 1,
          channelCount: 1,
        });
        this.silentSink = this.ctx.createGain();
        this.silentSink.gain.value = 0;

        this.micSource.connect(this.captureNode);
        this.captureNode.connect(this.silentSink);
        this.silentSink.connect(this.ctx.destination);

        this.captureNode.port.onmessage = (ev) => {
          const msg = ev.data;
          if (!msg || typeof msg !== "object") return;
          if (msg.type === "level") {
            this.micRms = 0;
            this.handlers.onLevel?.({ micRms: 0, playbackRms: this.playbackRms, playing: this.isPlaying });
            return;
          }
          if (msg.type === "frame") {
            this.micRms = msg.rms || 0;
            this.handlers.onLevel?.({
              micRms: this.micRms,
              playbackRms: this.playbackRms,
              playing: this.isPlaying,
            });

            if (!this.muted) {
              this.sentFrames++;
              this.handlers.onMicFrame?.(msg.pcm16, this.micRms, msg.peak || 0);
              this._checkVoiceBargeIn(this.micRms);
            }
          }
        };

        this.micAvailable = true;
        this._emitStatus({ audioSupported: true, micAvailable: true, sampleRate: this.ctx.sampleRate });
      } catch (err) {
        this.micAvailable = false;
        const reason = err?.name === "NotAllowedError" ? "Нет доступа к микрофону" : "Микрофон не найден";
        this._emitStatus({ audioSupported: true, micAvailable: false, reason });
      }
    } else {
      this.micAvailable = false;
      this._emitStatus({ audioSupported: true, micAvailable: false, reason: "Текстовый режим (нет getUserMedia)" });
    }

    this.started = true;
    return { micAvailable: this.micAvailable, sampleRate: this.ctx.sampleRate };
  }

  _checkVoiceBargeIn(rms) {
    const now = performance.now();
    if (!this.isPlaying || this.muted) {
      this._speechFrameStreak = 0;
      return;
    }
    if (now - this._playbackStartMs < 350 || now < this._bargeInCooldownUntil) {
      return;
    }
    if (rms > 0.045) {
      this._speechFrameStreak++;
      if (this._speechFrameStreak >= 13) {
        this._speechFrameStreak = 0;
        this._bargeInCooldownUntil = now + 900;
        this.flushPlayback(40, 900);
        this.handlers.onVoiceBargeIn?.();
      }
    } else {
      this._speechFrameStreak = Math.max(0, this._speechFrameStreak - 1);
    }
  }

  _emitStatus(info) {
    this.handlers.onStatus?.(info);
  }

  openInboundAudioGate() {
    this._discardInboundUntil = 0;
  }

  enqueuePcm16(arrayBuffer) {
    if (!this.playbackNode || !(arrayBuffer instanceof ArrayBuffer) || arrayBuffer.byteLength < 2) {
      return false;
    }
    if (performance.now() < this._discardInboundUntil) {
      return false;
    }
    const copy = arrayBuffer.slice(0);
    this.playbackNode.port.postMessage({ type: "push", pcm16: copy }, [copy]);
    return true;
  }

  flushPlayback(fadeMs = 40, discardWindowMs = 900) {
    this._discardInboundUntil = performance.now() + discardWindowMs;
    this.isPlaying = false;
    this.playbackRms = 0;
    if (this.playbackNode) {
      this.playbackNode.port.postMessage({ type: "flush", fadeMs });
    }
  }

  setMuted(muted) {
    this.muted = Boolean(muted);
    this._speechFrameStreak = 0;
    if (this.muted) this.micRms = 0;
    if (this.captureNode) {
      this.captureNode.port.postMessage({ type: "setMuted", muted: this.muted });
    }
  }

  async stop() {
    this.started = false;
    this.isPlaying = false;
    this.micAvailable = false;
    this.micRms = 0;
    this.playbackRms = 0;
    this._speechFrameStreak = 0;

    if (this.micStream) {
      for (const track of this.micStream.getTracks()) {
        try {
          track.stop();
        } catch {}
      }
      this.micStream = null;
    }
    try {
      this.micSource?.disconnect();
      this.captureNode?.disconnect();
      this.silentSink?.disconnect();
      this.playbackNode?.disconnect();
    } catch {}
    this.micSource = null;
    this.captureNode = null;
    this.silentSink = null;
    this.playbackNode = null;

    if (this.ctx) {
      try {
        await this.ctx.close();
      } catch {}
      this.ctx = null;
    }
  }
}

export class VoiceWaveCanvas {
  constructor(canvas) {
    this.canvas = canvas;
    this.ctx = canvas ? canvas.getContext("2d") : null;
    this.mode = "idle";
    this.micLevel = 0;
    this.playbackLevel = 0;
    this._raf = null;
    this._phase = 0;
    this._bars = new Float32Array(28);
  }

  setMode(mode) {
    this.mode = mode || "idle";
  }

  setLevels(micRms, playbackRms) {
    this.micLevel = Math.min(1, (micRms || 0) * 6.5);
    this.playbackLevel = Math.min(1, (playbackRms || 0) * 5.0);
  }

  start() {
    if (!this.canvas || !this.ctx || this._raf) return;
    const draw = () => {
      this._raf = requestAnimationFrame(draw);
      this._render();
    };
    this._raf = requestAnimationFrame(draw);
  }

  stop() {
    if (this._raf) {
      cancelAnimationFrame(this._raf);
      this._raf = null;
    }
  }

  _render() {
    const canvas = this.canvas;
    const ctx = this.ctx;
    if (!canvas || !ctx) return;

    const rect = canvas.getBoundingClientRect();
    const w = Math.max(120, Math.round(rect.width));
    const h = Math.max(34, Math.round(rect.height));
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    if (canvas.width !== w * dpr || canvas.height !== h * dpr) {
      canvas.width = w * dpr;
      canvas.height = h * dpr;
    }

    ctx.save();
    ctx.scale(dpr, dpr);
    ctx.clearRect(0, 0, w, h);

    this._phase += this.mode === "speaking" ? 0.16 : this.mode === "thinking" ? 0.12 : 0.08;

    let color = "#94A3B8";
    let energy = 0.06;
    if (this.mode === "speaking") {
      color = "#5BBB24";
      energy = Math.max(0.28, this.playbackLevel);
    } else if (this.mode === "listening") {
      color = "#0F9ED5";
      energy = Math.max(0.14, this.micLevel);
    } else if (this.mode === "thinking") {
      color = "#E97132";
      energy = 0.34;
    } else if (this.mode === "interrupted") {
      color = "#DC2626";
      energy = 0.45;
    } else if (this.mode === "connecting") {
      color = "#0F9ED5";
      energy = 0.2;
    }

    const count = this._bars.length;
    const gap = 3;
    const barW = Math.max(2, (w - gap * (count - 1)) / count);
    const midY = h / 2;

    ctx.fillStyle = color;
    for (let i = 0; i < count; i++) {
      const centerDist = Math.abs(i - (count - 1) / 2) / ((count - 1) / 2);
      const envelope = 1 - centerDist * 0.55;
      const wave =
        0.5 +
        0.5 * Math.sin(this._phase * (this.mode === "thinking" ? 1.4 : 1) + i * 0.52) *
          Math.cos(this._phase * 0.55 - i * 0.25);

      const target =
        this.mode === "idle" || this.mode === "dropped"
          ? 0.09 + 0.03 * Math.sin(this._phase * 0.4 + i * 0.4)
          : Math.min(1, (0.12 + energy * 0.88 * (0.45 + 0.55 * wave)) * envelope);

      this._bars[i] += (target - this._bars[i]) * 0.32;
      const barH = Math.max(4, this._bars[i] * (h - 6));
      const x = i * (barW + gap);
      const y = midY - barH / 2;
      const radius = Math.min(barW / 2, barH / 2, 3);

      ctx.beginPath();
      if (typeof ctx.roundRect === "function") {
        ctx.roundRect(x, y, barW, barH, radius);
      } else {
        ctx.rect(x, y, barW, barH);
      }
      ctx.fill();
    }

    ctx.restore();
  }
}
