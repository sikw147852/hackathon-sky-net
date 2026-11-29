import React from "react";
import {
  AbsoluteFill,
  Audio,
  Easing,
  Sequence,
  interpolate,
  staticFile,
  useCurrentFrame,
} from "remotion";
import { BrowserFrame, HighlightSpec, UiBox } from "./components/BrowserFrame";
import { OrbMode } from "./components/LiveSilkOrb";
import { Overlays } from "./components/Overlays";
import { PorcelainBackdrop } from "./components/PorcelainBackdrop";
import { VirtualCamera } from "./components/VirtualCamera";
import timelineData from "./generated/timeline.json";

interface Beat {
  act: number;
  id: string;
  who: "agent" | "client";
  subtitle: string;
  image: string;
  orbBox?: UiBox;
  audioFile: string;
  startFrame: number;
  endFrame: number;
  envelope: number[];
  focus: string;
  callout: { text: string; tone?: "accent" | "success" | "warn"; corner?: "top-left" | "top-right" } | null;
  orbMode: OrbMode;
  highlight: string | null;
}

interface ScrollKeyframe {
  frame: number;
  scrollY: number;
}

function evalScroll(keyframes: ScrollKeyframe[], frame: number): number {
  if (!keyframes || keyframes.length === 0) return 0;
  if (frame <= keyframes[0].frame) return keyframes[0].scrollY;
  if (frame >= keyframes[keyframes.length - 1].frame) {
    return keyframes[keyframes.length - 1].scrollY;
  }
  for (let i = 0; i < keyframes.length - 1; i++) {
    const a = keyframes[i];
    const b = keyframes[i + 1];
    if (frame >= a.frame && frame <= b.frame) {
      const span = Math.max(1, b.frame - a.frame);
      // Fast snap if keyframe distance is <= 6 frames (e.g. act/view cut)
      if (span <= 6) {
        return frame >= b.frame ? b.scrollY : a.scrollY;
      }
      const p = interpolate(frame, [a.frame, b.frame], [0, 1], {
        extrapolateLeft: "clamp",
        extrapolateRight: "clamp",
        easing: Easing.bezier(0.22, 1, 0.36, 1),
      });
      return a.scrollY + (b.scrollY - a.scrollY) * p;
    }
  }
  return 0;
}

export const SkyNetDemo: React.FC = () => {
  const frame = useCurrentFrame();
  const beats = timelineData.beats as Beat[];
  const introEndFrame = timelineData.introEndFrame;
  const callClickFrame = timelineData.callClickFrame;
  const outroStartFrame = timelineData.outroStartFrame;
  const viewport = timelineData.viewport;
  const boxes = timelineData.boxes as {
    act1: Record<string, UiBox>;
    act2: Record<string, UiBox>;
  };

  // Determine current & previous visual beat
  let currentBeatIdx = -1;
  for (let i = 0; i < beats.length; i++) {
    if (frame >= beats[i].startFrame - 6) {
      currentBeatIdx = i;
    }
  }

  const showIdle = frame < callClickFrame + 8;
  const currentBeat = currentBeatIdx >= 0 ? beats[currentBeatIdx] : null;
  const prevBeat = currentBeatIdx > 0 ? beats[currentBeatIdx - 1] : null;

  let activeImage = timelineData.idleImage;
  let prevImage: string | null = null;
  let crossfade = 1;

  if (!showIdle && currentBeat) {
    activeImage = currentBeat.image;
    const isSameAct = prevBeat && prevBeat.act === currentBeat.act;
    const switchFrame = currentBeatIdx === 0 ? callClickFrame + 8 : currentBeat.startFrame - 6;
    const prevImgCandidate =
      currentBeatIdx === 0
        ? timelineData.idleImage
        : isSameAct && prevBeat
        ? prevBeat.image
        : null;

    if (prevImgCandidate && prevImgCandidate !== activeImage && frame < switchFrame + 10) {
      prevImage = prevImgCandidate;
      crossfade = interpolate(frame, [switchFrame, switchFrame + 10], [0, 1], {
        extrapolateLeft: "clamp",
        extrapolateRight: "clamp",
      });
    }
  }

  // Active speech energy for LiveSilkOrb
  const speakingBeat = beats.find((b) => frame >= b.startFrame && frame <= b.endFrame) || null;
  let audioEnergy = 0.08;
  let speaker: "agent" | "client" | "idle" = "idle";
  if (speakingBeat) {
    const localIdx = Math.max(0, Math.min(speakingBeat.envelope.length - 1, frame - speakingBeat.startFrame));
    audioEnergy = speakingBeat.envelope[localIdx] ?? 0.15;
    speaker = speakingBeat.who;
  }

  const activeAct = currentBeat?.act ?? 1;
  const activeBoxes = activeAct === 2 ? boxes.act2 : boxes.act1;
  const showOrbInBrowser = activeAct !== 3 && !showIdle;
  let orbBox: UiBox | null = showOrbInBrowser
    ? currentBeat?.orbBox || activeBoxes.orbCanvas
    : null;
  if (
    showOrbInBrowser &&
    orbBox &&
    prevImage &&
    prevBeat?.orbBox &&
    crossfade < 0.999 &&
    prevBeat.orbBox.y !== orbBox.y
  ) {
    orbBox = {
      ...orbBox,
      y: prevBeat.orbBox.y + (orbBox.y - prevBeat.orbBox.y) * crossfade,
    };
  }

  // Determine Orb mode (turns emerald when SKY ticket locks, amber on Act 2 CHK reset)
  let orbMode: OrbMode = "voice";
  if (currentBeat?.orbMode) {
    orbMode = currentBeat.orbMode;
  }

  // Card highlight glow
  let highlight: HighlightSpec | null = null;
  if (!showIdle && currentBeat?.highlight && activeBoxes[currentBeat.highlight]) {
    const hBox = activeBoxes[currentBeat.highlight];
    const hStart = currentBeat.startFrame + 6;
    const hEnd = currentBeat.endFrame + 12;
    const hOp = Math.min(
      interpolate(frame, [hStart, hStart + 14], [0, 1], {
        extrapolateLeft: "clamp",
        extrapolateRight: "clamp",
      }),
      interpolate(frame, [hEnd - 12, hEnd], [1, 0], {
        extrapolateLeft: "clamp",
        extrapolateRight: "clamp",
      })
    );
    const tone =
      currentBeat.orbMode === "success"
        ? "success"
        : currentBeat.orbMode === "calm_warn"
        ? "warn"
        : "accent";
    highlight = { box: hBox, tone, opacity: hOp * 0.92 };
  }

  const pageScrollY = evalScroll(timelineData.pageScrollKeyframes as ScrollKeyframe[], frame);

  // Subtle dip between Act 1 -> Act 2 and Act 2 -> Act 3
  const act2Beat = beats.find((b) => b.act === 2);
  const act3Beat = beats.find((b) => b.act === 3);
  let stageFade = 1;
  if (act2Beat) {
    const cut = act2Beat.startFrame - 8;
    if (Math.abs(frame - cut) < 10) {
      stageFade = interpolate(Math.abs(frame - cut), [0, 10], [0.25, 1], {
        extrapolateLeft: "clamp",
        extrapolateRight: "clamp",
      });
    }
  }
  if (act3Beat) {
    const cut3 = act3Beat.startFrame - 6;
    if (Math.abs(frame - cut3) < 8) {
      stageFade = Math.min(
        stageFade,
        interpolate(Math.abs(frame - cut3), [0, 8], [0.45, 1], {
          extrapolateLeft: "clamp",
          extrapolateRight: "clamp",
        })
      );
    }
  }

  return (
    <AbsoluteFill>
      <PorcelainBackdrop />

      {/* Virtual 3D Camera + Browser Window */}
      <AbsoluteFill style={{ opacity: stageFade }}>
        <VirtualCamera
          keyframes={timelineData.cameraKeyframes}
          contentWidth={viewport.width}
          contentHeight={viewport.height}
        >
          <BrowserFrame
            viewportWidth={viewport.width}
            viewportHeight={viewport.height}
            image={activeImage}
            prevImage={prevImage}
            crossfade={crossfade}
            pageScrollY={pageScrollY}
            showOrb={showOrbInBrowser}
            orbBox={orbBox}
            orbMode={orbMode}
            audioEnergy={audioEnergy}
            speaker={speaker}
            highlight={highlight}
            cursorKeyframes={timelineData.cursorKeyframes}
          />
        </VirtualCamera>
      </AbsoluteFill>

      {/* Intro, Floating Feature Callouts, Subtitles & Clean Outro */}
      <Overlays
        introEndFrame={introEndFrame}
        outroStartFrame={outroStartFrame}
        beats={beats.map((b) => ({
          startFrame: b.startFrame,
          endFrame: b.endFrame,
          who: b.who,
          subtitle: b.subtitle,
          callout: b.callout,
        }))}
      />

      {/* Ambient Sound Bed (automatically ducked under voiceover) */}
      <Audio
        src={staticFile(timelineData.ambientAudio)}
        volume={(f) => {
          const isSpeaking = beats.some(
            (b) => f >= b.startFrame - 8 && f <= b.endFrame + 8
          );
          return isSpeaking ? 0.065 : 0.14;
        }}
      />

      {/* ElevenLabs Voice Clips */}
      {beats.map((b) => (
        <Sequence key={b.id} from={b.startFrame} durationInFrames={Math.max(1, b.endFrame - b.startFrame + 6)}>
          <Audio src={staticFile(b.audioFile)} volume={1.0} />
        </Sequence>
      ))}

      {/* Subtle Micro-SFX */}
      {timelineData.sfxEvents.map((ev, idx) => (
        <Sequence key={`sfx_${idx}_${ev.frame}`} from={Math.max(0, ev.frame)} durationInFrames={60}>
          <Audio src={staticFile(ev.file)} volume={ev.volume} />
        </Sequence>
      ))}
    </AbsoluteFill>
  );
};
