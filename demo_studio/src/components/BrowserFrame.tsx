import React from "react";
import { Img, staticFile } from "remotion";
import { AnimatedCursor, CursorKeyframe } from "./AnimatedCursor";
import { LiveSilkOrb, OrbMode } from "./LiveSilkOrb";

export interface UiBox {
  x: number;
  y: number;
  w: number;
  h: number;
}

export interface HighlightSpec {
  box: UiBox;
  tone: "accent" | "success" | "warn";
  opacity: number;
}

interface BrowserFrameProps {
  viewportWidth: number;
  viewportHeight: number;
  image: string;
  prevImage?: string | null;
  crossfade?: number; // 0..1
  pageScrollY?: number;
  showOrb?: boolean;
  orbBox?: UiBox | null;
  orbMode?: OrbMode;
  audioEnergy?: number;
  speaker?: "agent" | "client" | "idle";
  highlight?: HighlightSpec | null;
  cursorKeyframes?: CursorKeyframe[];
}

export const BrowserFrame: React.FC<BrowserFrameProps> = ({
  viewportWidth,
  viewportHeight,
  image,
  prevImage,
  crossfade = 1,
  pageScrollY = 0,
  showOrb = false,
  orbBox = null,
  orbMode = "voice",
  audioEnergy = 0,
  speaker = "idle",
  highlight = null,
  cursorKeyframes = [],
}) => {
  const chromeHeight = 44;

  const highlightStyles = highlight
    ? {
        accent: {
          border: "2px solid rgba(2, 132, 199, 0.55)",
          shadow: "0 0 0 6px rgba(2, 132, 199, 0.12), 0 18px 40px -12px rgba(2, 132, 199, 0.25)",
        },
        success: {
          border: "2px solid rgba(22, 163, 74, 0.58)",
          shadow: "0 0 0 6px rgba(22, 163, 74, 0.13), 0 18px 40px -12px rgba(22, 163, 74, 0.26)",
        },
        warn: {
          border: "2px solid rgba(217, 119, 6, 0.58)",
          shadow: "0 0 0 6px rgba(217, 119, 6, 0.13), 0 18px 40px -12px rgba(217, 119, 6, 0.24)",
        },
      }[highlight.tone]
    : null;

  return (
    <div
      style={{
        width: viewportWidth,
        height: viewportHeight + chromeHeight,
        borderRadius: 22,
        backgroundColor: "#ffffff",
        border: "1px solid rgba(15, 23, 42, 0.11)",
        boxShadow: [
          "0 44px 110px -24px rgba(15, 23, 42, 0.22)",
          "0 18px 42px -12px rgba(15, 23, 42, 0.10)",
          "0 0 0 1px rgba(255, 255, 255, 0.85) inset",
        ].join(", "),
        overflow: "hidden",
        display: "flex",
        flexDirection: "column",
        position: "relative",
      }}
    >
      {/* macOS Light-Glass Browser Top Bar */}
      <div
        style={{
          height: chromeHeight,
          flexShrink: 0,
          background: "linear-gradient(180deg, rgba(255,255,255,0.96) 0%, rgba(246,249,253,0.94) 100%)",
          borderBottom: "1px solid rgba(15, 23, 42, 0.08)",
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          padding: "0 18px",
          position: "relative",
        }}
      >
        <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
          <span style={{ width: 12, height: 12, borderRadius: "50%", backgroundColor: "#ff5f57", border: "1px solid rgba(0,0,0,0.08)" }} />
          <span style={{ width: 12, height: 12, borderRadius: "50%", backgroundColor: "#febc2e", border: "1px solid rgba(0,0,0,0.08)" }} />
          <span style={{ width: 12, height: 12, borderRadius: "50%", backgroundColor: "#28c840", border: "1px solid rgba(0,0,0,0.08)" }} />
        </div>

        {/* Frosted Address Pill */}
        <div
          style={{
            position: "absolute",
            left: "50%",
            transform: "translateX(-50%)",
            display: "inline-flex",
            alignItems: "center",
            gap: 8,
            padding: "5px 18px",
            borderRadius: 999,
            backgroundColor: "rgba(15, 23, 42, 0.045)",
            border: "1px solid rgba(15, 23, 42, 0.06)",
            fontFamily:
              '"SF Pro Text", -apple-system, BlinkMacSystemFont, "Helvetica Neue", sans-serif',
            fontSize: 13,
            fontWeight: 500,
            color: "#334155",
            letterSpacing: "-0.005em",
          }}
        >
          <span
            style={{
              width: 7,
              height: 7,
              borderRadius: "50%",
              backgroundColor: "#16a34a",
              boxShadow: "0 0 0 3px rgba(22, 163, 74, 0.16)",
            }}
          />
          <span>skynet-ai.claudex.ru · SkyNet Оператор</span>
        </div>

        <div
          style={{
            fontFamily:
              '"SF Mono", ui-monospace, Menlo, Monaco, Consolas, monospace',
            fontSize: 11,
            fontWeight: 600,
            color: "#64748b",
          }}
        >
          16 kHz PCM · AI Voice
        </div>
      </div>

      {/* Browser Viewport Stage (1440 x 900) */}
      <div
        style={{
          width: viewportWidth,
          height: viewportHeight,
          position: "relative",
          overflow: "hidden",
          backgroundColor: "#f3f6fb",
        }}
      >
        {/* Scrollable Inner Document Layer */}
        <div
          style={{
            position: "relative",
            width: viewportWidth,
            transform: `translate3d(0, ${-pageScrollY}px, 0)`,
            willChange: "transform",
          }}
        >
          {prevImage && crossfade < 0.999 && (
            <Img
              src={staticFile(prevImage)}
              style={{
                position: "absolute",
                top: 0,
                left: 0,
                width: viewportWidth,
                height: "auto",
                display: "block",
              }}
            />
          )}

          <Img
            src={staticFile(image)}
            style={{
              position: "relative",
              width: viewportWidth,
              height: "auto",
              display: "block",
              opacity: prevImage ? crossfade : 1,
            }}
          />

          {/* Dynamic Card Spotlight Ring */}
          {highlight && highlightStyles && highlight.opacity > 0.01 && (
            <div
              style={{
                position: "absolute",
                left: highlight.box.x - 2,
                top: highlight.box.y - 2,
                width: highlight.box.w + 4,
                height: highlight.box.h + 4,
                borderRadius: 26,
                border: highlightStyles.border,
                boxShadow: highlightStyles.shadow,
                opacity: highlight.opacity,
                pointerEvents: "none",
              }}
            />
          )}

          {/* Pixel-locked animated Glass Silk-Wave Voice Orb over #orbCanvas */}
          {showOrb && orbBox && (
            <div
              style={{
                position: "absolute",
                left: orbBox.x - 1,
                top: orbBox.y - 1,
                width: orbBox.w + 2,
                height: orbBox.h + 2,
                borderRadius: "50%",
                backgroundColor: "#fbfdff",
                boxShadow: "0 0 8px 4px #fbfdff",
                display: "flex",
                alignItems: "center",
                justifyContent: "center",
                pointerEvents: "none",
              }}
            >
              <LiveSilkOrb
                size={orbBox.w}
                mode={orbMode}
                audioEnergy={audioEnergy}
                speaker={speaker}
              />
            </div>
          )}
        </div>

        {/* Viewport-level Synthetic Cursor */}
        <AnimatedCursor keyframes={cursorKeyframes} />
      </div>
    </div>
  );
};
