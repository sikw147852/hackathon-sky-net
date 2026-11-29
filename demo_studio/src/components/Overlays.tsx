import React from "react";
import { Easing, interpolate, spring, useCurrentFrame, useVideoConfig } from "remotion";
import { LiveSilkOrb } from "./LiveSilkOrb";

export interface CalloutSpec {
  text: string;
  tone?: "accent" | "success" | "warn";
  corner?: "top-left" | "top-right";
}

export interface BeatSubtitleSpec {
  startFrame: number;
  endFrame: number;
  who: "agent" | "client";
  subtitle: string;
  callout?: CalloutSpec | null;
}

interface OverlaysProps {
  introEndFrame: number;
  outroStartFrame: number;
  beats: BeatSubtitleSpec[];
}

const FONT_DISPLAY =
  '"SF Pro Display", -apple-system, BlinkMacSystemFont, "Helvetica Neue", Helvetica, Arial, sans-serif';
const FONT_TEXT =
  '"SF Pro Text", -apple-system, BlinkMacSystemFont, "Helvetica Neue", Helvetica, Arial, sans-serif';

export const Overlays: React.FC<OverlaysProps> = ({
  introEndFrame,
  outroStartFrame,
  beats,
}) => {
  const frame = useCurrentFrame();
  const { fps, durationInFrames } = useVideoConfig();

  // ── 1. Intro Keynote Title Card ───────────────────────────────────────
  const introVisible = frame < introEndFrame + 18;
  const introFadeOut = interpolate(
    frame,
    [Math.max(0, introEndFrame - 16), introEndFrame + 14],
    [1, 0],
    { extrapolateLeft: "clamp", extrapolateRight: "clamp", easing: Easing.bezier(0.22, 1, 0.36, 1) }
  );
  const introScale = spring({
    frame,
    fps,
    config: { damping: 18, stiffness: 120, mass: 0.9 },
  });

  // ── 2. Outro Clean Apple Porcelain Card (STRICT: NO metric chips) ───────
  const outroVisible = frame >= outroStartFrame - 18;
  const outroOpacity = interpolate(
    frame,
    [outroStartFrame - 16, outroStartFrame + 16],
    [0, 1],
    { extrapolateLeft: "clamp", extrapolateRight: "clamp", easing: Easing.bezier(0.22, 1, 0.36, 1) }
  );
  const outroSpring = spring({
    frame: Math.max(0, frame - (outroStartFrame - 12)),
    fps,
    config: { damping: 18, stiffness: 110, mass: 0.95 },
  });
  const outroEndFade = interpolate(
    frame,
    [durationInFrames - 10, durationInFrames],
    [1, 1],
    { extrapolateLeft: "clamp", extrapolateRight: "clamp" }
  );

  // ── 3. Active Beat for Subtitle & Feature Callout ───────────────────────
  const activeBeat =
    beats.find((b) => frame >= b.startFrame && frame <= b.endFrame + 8) || null;
  const inDemoStage = frame >= introEndFrame - 6 && frame < outroStartFrame - 4;

  // Group consecutive beats sharing the same callout text so pills don't flicker
  const calloutText = activeBeat?.callout?.text || "";
  const calloutTone = activeBeat?.callout?.tone || "accent";
  const calloutCorner = activeBeat?.callout?.corner || "top-right";

  let calloutSpanStart = activeBeat?.startFrame ?? frame;
  let calloutSpanEnd = activeBeat?.endFrame ?? frame;
  if (activeBeat && calloutText) {
    const idx = beats.indexOf(activeBeat);
    for (let i = idx - 1; i >= 0; i--) {
      if (beats[i].callout?.text === calloutText) {
        calloutSpanStart = beats[i].startFrame;
      } else {
        break;
      }
    }
    for (let i = idx + 1; i < beats.length; i++) {
      if (beats[i].callout?.text === calloutText) {
        calloutSpanEnd = beats[i].endFrame;
      } else {
        break;
      }
    }
  }

  const calloutOpacity =
    inDemoStage && calloutText
      ? Math.min(
          interpolate(frame, [calloutSpanStart, calloutSpanStart + 14], [0, 1], {
            extrapolateLeft: "clamp",
            extrapolateRight: "clamp",
          }),
          interpolate(frame, [calloutSpanEnd - 10, calloutSpanEnd + 6], [1, 0], {
            extrapolateLeft: "clamp",
            extrapolateRight: "clamp",
          })
        )
      : 0;

  const calloutY =
    calloutOpacity > 0
      ? interpolate(
          frame,
          [calloutSpanStart, calloutSpanStart + 16],
          [-10, 0],
          { extrapolateLeft: "clamp", extrapolateRight: "clamp", easing: Easing.bezier(0.22, 1, 0.36, 1) }
        )
      : -10;

  const toneColors = {
    accent: { dot: "#0284c7", bg: "rgba(255, 255, 255, 0.9)", border: "rgba(2, 132, 199, 0.24)" },
    success: { dot: "#16a34a", bg: "rgba(255, 255, 255, 0.92)", border: "rgba(22, 163, 74, 0.28)" },
    warn: { dot: "#d97706", bg: "rgba(255, 255, 255, 0.92)", border: "rgba(217, 119, 6, 0.28)" },
  }[calloutTone];

  const subOpacity =
    inDemoStage && activeBeat
      ? Math.min(
          interpolate(frame, [activeBeat.startFrame, activeBeat.startFrame + 10], [0, 1], {
            extrapolateLeft: "clamp",
            extrapolateRight: "clamp",
          }),
          interpolate(frame, [activeBeat.endFrame - 4, activeBeat.endFrame + 8], [1, 0], {
            extrapolateLeft: "clamp",
            extrapolateRight: "clamp",
          })
        )
      : 0;

  return (
    <div
      style={{
        position: "absolute",
        inset: 0,
        pointerEvents: "none",
        zIndex: 60,
      }}
    >
      {/* Floating Glass Feature Callout */}
      {calloutOpacity > 0.01 && (
        <div
          style={{
            position: "absolute",
            top: 26,
            ...(calloutCorner === "top-left" ? { left: 34 } : { right: 34 }),
            opacity: calloutOpacity,
            transform: `translateY(${calloutY}px)`,
            display: "inline-flex",
            alignItems: "center",
            gap: 11,
            padding: "11px 20px",
            borderRadius: 999,
            background: toneColors.bg,
            border: `1px solid ${toneColors.border}`,
            boxShadow: "0 14px 36px -8px rgba(15, 23, 42, 0.14), 0 1px 0 rgba(255,255,255,0.9) inset",
            backdropFilter: "blur(20px)",
            WebkitBackdropFilter: "blur(20px)",
          }}
        >
          <span
            style={{
              width: 10,
              height: 10,
              borderRadius: "50%",
              backgroundColor: toneColors.dot,
              boxShadow: `0 0 0 4px ${toneColors.border}`,
              flexShrink: 0,
            }}
          />
          <span
            style={{
              fontFamily: FONT_DISPLAY,
              fontSize: 19,
              fontWeight: 600,
              letterSpacing: "-0.015em",
              color: "#0f172a",
              whiteSpace: "nowrap",
            }}
          >
            {calloutText}
          </span>
        </div>
      )}

      {/* Sleek Bottom Subtitles Pill */}
      {subOpacity > 0.01 && activeBeat && (
        <div
          style={{
            position: "absolute",
            left: "50%",
            bottom: 24,
            transform: "translateX(-50%)",
            maxWidth: 1260,
            opacity: subOpacity,
            display: "inline-flex",
            alignItems: "center",
            gap: 14,
            padding: "12px 24px",
            borderRadius: 20,
            background: "rgba(255, 255, 255, 0.9)",
            border: "1px solid rgba(15, 23, 42, 0.1)",
            boxShadow: "0 18px 44px -10px rgba(15, 23, 42, 0.16), 0 1px 0 rgba(255,255,255,0.95) inset",
            backdropFilter: "blur(22px)",
            WebkitBackdropFilter: "blur(22px)",
          }}
        >
          <span
            style={{
              display: "inline-flex",
              alignItems: "center",
              gap: 7,
              padding: "4px 11px",
              borderRadius: 999,
              background:
                activeBeat.who === "client"
                  ? "rgba(2, 132, 199, 0.11)"
                  : "rgba(79, 70, 229, 0.1)",
              color: activeBeat.who === "client" ? "#0369a1" : "#4338ca",
              fontFamily: FONT_DISPLAY,
              fontSize: 15,
              fontWeight: 700,
              letterSpacing: "-0.01em",
              flexShrink: 0,
            }}
          >
            <span
              style={{
                width: 7,
                height: 7,
                borderRadius: "50%",
                backgroundColor: activeBeat.who === "client" ? "#0284c7" : "#4f46e5",
              }}
            />
            {activeBeat.who === "client" ? "Клиент" : "SkyNet Оператор"}
          </span>

          <span
            style={{
              fontFamily: FONT_TEXT,
              fontSize: 21,
              fontWeight: 500,
              lineHeight: 1.32,
              color: "#0f172a",
              letterSpacing: "-0.01em",
            }}
          >
            {activeBeat.subtitle}
          </span>
        </div>
      )}

      {/* Intro Overlay */}
      {introVisible && introFadeOut > 0.01 && (
        <div
          style={{
            position: "absolute",
            inset: 0,
            opacity: introFadeOut,
            background:
              "radial-gradient(ellipse 75% 60% at 50% 42%, rgba(255, 255, 255, 0.88), rgba(238, 243, 250, 0.96))",
            backdropFilter: "blur(18px)",
            WebkitBackdropFilter: "blur(18px)",
            display: "flex",
            flexDirection: "column",
            alignItems: "center",
            justifyContent: "center",
            gap: 20,
          }}
        >
          <div
            style={{
              transform: `scale(${0.86 + introScale * 0.14})`,
              display: "flex",
              flexDirection: "column",
              alignItems: "center",
              gap: 18,
            }}
          >
            <LiveSilkOrb size={136} mode="voice" audioEnergy={0.28} />

            <div
              style={{
                fontFamily: FONT_DISPLAY,
                fontSize: 16,
                fontWeight: 700,
                letterSpacing: "0.18em",
                textTransform: "uppercase",
                color: "#0369a1",
              }}
            >
              Claudex × SkyNet Signal
            </div>

            <div
              style={{
                fontFamily: FONT_DISPLAY,
                fontSize: 64,
                fontWeight: 700,
                letterSpacing: "-0.03em",
                lineHeight: 1.05,
                color: "#0f172a",
              }}
            >
              SkyNet Оператор
            </div>

            <div
              style={{
                fontFamily: FONT_TEXT,
                fontSize: 25,
                fontWeight: 450,
                color: "#475569",
                letterSpacing: "-0.01em",
              }}
            >
              От живого звонка до готовой заявки SKY или проверки CHK
            </div>
          </div>
        </div>
      )}

      {/* Outro Clean Porcelain Packshot (Orb + Claudex x SkyNet Оператор ONLY, NO metric chips) */}
      {outroVisible && outroOpacity > 0.01 && (
        <div
          style={{
            position: "absolute",
            inset: 0,
            opacity: outroOpacity * outroEndFade,
            background:
              "radial-gradient(ellipse 74% 62% at 50% 44%, rgba(255, 255, 255, 0.9), rgba(238, 243, 250, 0.97))",
            backdropFilter: "blur(20px)",
            WebkitBackdropFilter: "blur(20px)",
            display: "flex",
            flexDirection: "column",
            alignItems: "center",
            justifyContent: "center",
          }}
        >
          <div
            style={{
              transform: `scale(${0.92 + outroSpring * 0.08}) translateY(${(1 - outroSpring) * 18}px)`,
              display: "flex",
              flexDirection: "column",
              alignItems: "center",
              gap: 24,
            }}
          >
            <LiveSilkOrb
              size={188}
              mode="voice"
              audioEnergy={0.26 + Math.sin(frame * 0.08) * 0.08}
            />

            <div
              style={{
                fontFamily: FONT_DISPLAY,
                fontSize: 62,
                fontWeight: 700,
                letterSpacing: "-0.032em",
                lineHeight: 1.05,
                background: "linear-gradient(135deg, #0f172a 0%, #0369a1 58%, #0d9488 100%)",
                WebkitBackgroundClip: "text",
                WebkitTextFillColor: "transparent",
              }}
            >
              Claudex × SkyNet Оператор
            </div>

            <div
              style={{
                fontFamily: FONT_TEXT,
                fontSize: 24,
                fontWeight: 500,
                color: "#475569",
                letterSpacing: "-0.01em",
              }}
            >
              Голосовой ИИ-консультант
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
