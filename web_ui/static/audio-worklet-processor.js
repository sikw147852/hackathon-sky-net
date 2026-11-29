// AudioWorklet processors for 16 kHz PCM16 capture and jitter-free playback with smooth barge-in fade-out.
// Runs in AudioWorkletGlobalScope (no DOM APIs).

const TARGET_SAMPLE_RATE = 16000;
const CAPTURE_FRAME_SAMPLES = 320; // 20 ms at 16 kHz (640 bytes PCM16)
const RING_CAPACITY_SAMPLES = TARGET_SAMPLE_RATE * 30; // 30 seconds @ 16 kHz
const PREBUFFER_SAMPLES = 1600; // 100 ms jitter pre-buffer

class Pcm16CaptureProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    this._muted = false;
    this._step = sampleRate / TARGET_SAMPLE_RATE;
    this._srcCursor = 0;
    this._prevSample = 0;
    this._hasPrev = false;

    this._frame = new Float32Array(CAPTURE_FRAME_SAMPLES);
    this._framePos = 0;
    this._mutedSampleCounter = 0;

    this.port.onmessage = (ev) => {
      const msg = ev.data;
      if (!msg || typeof msg !== "object") return;
      if (msg.type === "setMuted") {
        this._muted = Boolean(msg.muted);
        if (this._muted) {
          this._framePos = 0;
        }
      }
    };
  }

  _emitFrame() {
    const out = new Int16Array(CAPTURE_FRAME_SAMPLES);
    let sumSq = 0;
    let peak = 0;
    for (let i = 0; i < CAPTURE_FRAME_SAMPLES; i++) {
      let s = this._frame[i];
      if (s > 1) s = 1;
      else if (s < -1) s = -1;
      const abs = s < 0 ? -s : s;
      if (abs > peak) peak = abs;
      sumSq += s * s;
      out[i] = s < 0 ? Math.round(s * 32768) : Math.round(s * 32767);
    }
    const rms = Math.sqrt(sumSq / CAPTURE_FRAME_SAMPLES);
    this.port.postMessage(
      { type: "frame", pcm16: out.buffer, rms, peak },
      [out.buffer]
    );
    this._framePos = 0;
  }

  process(inputs) {
    const input = inputs[0];
    if (!input || input.length === 0 || !input[0] || input[0].length === 0) {
      return true;
    }
    const ch = input[0];
    const len = ch.length;

    if (this._muted) {
      this._prevSample = ch[len - 1];
      this._hasPrev = true;
      this._srcCursor = 0;
      this._mutedSampleCounter += len;
      if (this._mutedSampleCounter >= Math.round(sampleRate * 0.04)) {
        this._mutedSampleCounter = 0;
        this.port.postMessage({ type: "level", rms: 0 });
      }
      return true;
    }

    if (!this._hasPrev) {
      this._prevSample = ch[0];
      this._hasPrev = true;
    }

    // Anti-aliased decimation / linear interpolation from native AudioContext sampleRate -> 16,000 Hz
    if (sampleRate === TARGET_SAMPLE_RATE) {
      for (let i = 0; i < len; i++) {
        this._frame[this._framePos++] = ch[i];
        if (this._framePos === CAPTURE_FRAME_SAMPLES) {
          this._emitFrame();
        }
      }
      this._prevSample = ch[len - 1];
      return true;
    }

    let pos = this._srcCursor;
    const decimateSpan = this._step > 1.25 ? Math.max(2, Math.floor(this._step)) : 1;
    while (pos < len) {
      let val;
      if (pos < 0) {
        const frac = pos + 1; // pos in [-1, 0)
        val = this._prevSample * (1 - frac) + ch[0] * frac;
      } else if (decimateSpan > 1) {
        const center = Math.floor(pos);
        const start = Math.max(0, center - Math.floor(decimateSpan / 2));
        const end = Math.min(len - 1, start + decimateSpan - 1);
        let acc = 0;
        let cnt = 0;
        for (let j = start; j <= end; j++) {
          acc += ch[j];
          cnt++;
        }
        val = cnt > 0 ? acc / cnt : ch[center];
      } else {
        const idx = Math.floor(pos);
        const frac = pos - idx;
        const s0 = ch[idx];
        const s1 = idx + 1 < len ? ch[idx + 1] : s0;
        val = s0 + (s1 - s0) * frac;
      }
      this._frame[this._framePos++] = val;
      if (this._framePos === CAPTURE_FRAME_SAMPLES) {
        this._emitFrame();
      }
      pos += this._step;
    }
    this._srcCursor = pos - len;
    this._prevSample = ch[len - 1];
    return true;
  }
}

class Pcm16PlaybackProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    this._ring = new Float32Array(RING_CAPACITY_SAMPLES);
    this._readIdx = 0;
    this._writeIdx = 0;
    this._queued = 0;

    this._playing = false;
    this._ratio = TARGET_SAMPLE_RATE / sampleRate;
    this._fracPhase = 0;
    this._curSample = 0;
    this._nextSample = 0;
    this._hasSamplePair = false;

    this._fadeInTotal = Math.max(1, Math.round(sampleRate * 0.005));
    this._fadeInLeft = 0;

    this._flushingFadeTotal = 0;
    this._flushingFadeLeft = 0;
    this._lastOutputSample = 0;
    this._drainTailLeft = 0;
    this._drainTailTotal = Math.max(1, Math.round(sampleRate * 0.004));

    this._levelSumSq = 0;
    this._levelCount = 0;
    this._levelEmitInterval = Math.max(128, Math.round(sampleRate * 0.03));
    this._hasPendingByte = false;
    this._pendingByte = 0;

    this.port.onmessage = (ev) => {
      const msg = ev.data;
      if (!msg || typeof msg !== "object") return;
      if (msg.type === "push" && msg.pcm16 instanceof ArrayBuffer) {
        this._pushPcm16(msg.pcm16);
      } else if (msg.type === "flush") {
        const fadeMs = typeof msg.fadeMs === "number" ? msg.fadeMs : 40;
        this._flush(fadeMs);
      }
    };
  }

  _pushPcm16(buffer) {
    const raw = new Uint8Array(buffer);
    if (raw.length === 0) return;

    let bytes = raw;
    if (this._hasPendingByte) {
      bytes = new Uint8Array(raw.length + 1);
      bytes[0] = this._pendingByte;
      bytes.set(raw, 1);
      this._hasPendingByte = false;
    }
    if ((bytes.length & 1) === 1) {
      this._pendingByte = bytes[bytes.length - 1];
      this._hasPendingByte = true;
    }

    const evenBytes = bytes.length & ~1;
    if (evenBytes <= 0) return;
    const view = new DataView(bytes.buffer, bytes.byteOffset, evenBytes);
    const n = evenBytes / 2;

    // Cancel pending flush fade if a fresh utterance is pushed right after
    if (this._flushingFadeLeft > 0 && this._queued === 0) {
      this._flushingFadeLeft = 0;
    }

    if (this._queued + n > RING_CAPACITY_SAMPLES) {
      const overflow = this._queued + n - RING_CAPACITY_SAMPLES;
      this._readIdx = (this._readIdx + overflow) % RING_CAPACITY_SAMPLES;
      this._queued -= overflow;
    }

    for (let i = 0; i < n; i++) {
      this._ring[this._writeIdx] = view.getInt16(i * 2, true) / 32768.0;
      this._writeIdx = (this._writeIdx + 1) % RING_CAPACITY_SAMPLES;
    }
    this._queued += n;
  }

  _popInputSample() {
    if (this._queued <= 0) return null;
    const s = this._ring[this._readIdx];
    this._readIdx = (this._readIdx + 1) % RING_CAPACITY_SAMPLES;
    this._queued--;
    return s;
  }

  _flush(fadeMs) {
    const fadeSamples = Math.max(1, Math.round((sampleRate * Math.max(5, fadeMs)) / 1000));
    if (this._playing || Math.abs(this._lastOutputSample) > 0.0005) {
      this._flushingFadeTotal = fadeSamples;
      this._flushingFadeLeft = fadeSamples;
    } else {
      this._flushingFadeLeft = 0;
    }
    this._readIdx = 0;
    this._writeIdx = 0;
    this._queued = 0;
    this._fracPhase = 0;
    this._hasSamplePair = false;
    this._fadeInLeft = 0;
    this._hasPendingByte = false;
    if (this._playing) {
      this._playing = false;
      this.port.postMessage({ type: "playback_state", playing: false, flushed: true });
    }
  }

  _nextInterpolatedSample() {
    if (!this._hasSamplePair) {
      const s0 = this._popInputSample();
      if (s0 === null) return null;
      const s1 = this._popInputSample();
      this._curSample = s0;
      this._nextSample = s1 === null ? s0 : s1;
      this._fracPhase = 0;
      this._hasSamplePair = true;
    }

    while (this._fracPhase >= 1) {
      this._fracPhase -= 1;
      this._curSample = this._nextSample;
      const next = this._popInputSample();
      if (next === null) {
        // Hold last value briefly if depleted; caller will handle natural drain
        this._hasSamplePair = false;
        return null;
      }
      this._nextSample = next;
    }

    const out = this._curSample + (this._nextSample - this._curSample) * this._fracPhase;
    this._fracPhase += this._ratio;
    return out;
  }

  process(_inputs, outputs) {
    const output = outputs[0];
    if (!output || output.length === 0) return true;
    const out0 = output[0];
    const blockLen = out0.length;

    if (!this._playing && this._flushingFadeLeft <= 0 && this._queued >= PREBUFFER_SAMPLES) {
      this._playing = true;
      this._fadeInLeft = this._fadeInTotal;
      this._drainTailLeft = 0;
      this.port.postMessage({ type: "playback_state", playing: true, flushed: false });
    }

    for (let i = 0; i < blockLen; i++) {
      let sample = 0;

      if (this._flushingFadeLeft > 0) {
        const gain = this._flushingFadeLeft / this._flushingFadeTotal;
        sample = this._lastOutputSample * gain;
        this._flushingFadeLeft--;
        if (this._flushingFadeLeft === 0) {
          this._lastOutputSample = 0;
        }
      } else if (this._playing) {
        const interp = this._nextInterpolatedSample();
        if (interp !== null) {
          sample = interp;
          if (this._fadeInLeft > 0) {
            const g = 1 - this._fadeInLeft / this._fadeInTotal;
            sample *= g;
            this._fadeInLeft--;
          }
          this._lastOutputSample = sample;
        } else {
          // Buffer drained naturally: ramp smoothly to zero to avoid DC click
          this._playing = false;
          this._hasSamplePair = false;
          this._fracPhase = 0;
          if (Math.abs(this._lastOutputSample) > 0.0004) {
            this._drainTailLeft = this._drainTailTotal;
            sample = this._lastOutputSample;
          } else {
            this._lastOutputSample = 0;
          }
          this.port.postMessage({ type: "playback_state", playing: false, flushed: false });
        }
      } else if (this._drainTailLeft > 0) {
        const gain = this._drainTailLeft / this._drainTailTotal;
        sample = this._lastOutputSample * gain;
        this._drainTailLeft--;
        if (this._drainTailLeft === 0) {
          this._lastOutputSample = 0;
        }
      }

      out0[i] = sample;
      for (let ch = 1; ch < output.length; ch++) {
        output[ch][i] = sample;
      }

      this._levelSumSq += sample * sample;
      this._levelCount++;
      if (this._levelCount >= this._levelEmitInterval) {
        const rms = Math.sqrt(this._levelSumSq / this._levelCount);
        this._levelSumSq = 0;
        this._levelCount = 0;
        this.port.postMessage({ type: "level", rms, playing: this._playing });
      }
    }

    return true;
  }
}

registerProcessor("pcm16-capture-processor", Pcm16CaptureProcessor);
registerProcessor("pcm16-playback-processor", Pcm16PlaybackProcessor);
