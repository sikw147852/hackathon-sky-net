import React from "react";
import { Easing, interpolate, useCurrentFrame } from "remotion";

export interface CursorKeyframe {
  frame: number;
  x: number;
  y: number;
  visible?: boolean;
  click?: boolean;
}

interface AnimatedCursorProps {
  keyframes: CursorKeyframe[];
}

export const AnimatedCursor: React.FC<AnimatedCursorProps> = ({ keyframes }) => {
  const frame = useCurrentFrame();
  if (!keyframes || keyframes.length === 0) return null;

  let prev = keyframes[0];
  let next = keyframes[keyframes.length - 1];

  for (let i = 0; i < keyframes.length - 1; i++) {
    if (frame >= keyframes[i].frame && frame <= keyframes[i + 1].frame) {
      prev = keyframes[i];
      next = keyframes[i + 1];
      break;
    }
  }
  if (frame < keyframes[0].frame) {
    prev = keyframes[0];
    next = keyframes[0];
  } else if (frame > keyframes[keyframes.length - 1].frame) {
    prev = keyframes[keyframes.length - 1];
    next = keyframes[keyframes.length - 1];
  }

  const isVisible = prev.visible !== false || next.visible !== false;
  if (!isVisible) return null;

  const span = Math.max(1, next.frame - prev.frame);
  const progress =
    prev.frame === next.frame
      ? 1
      : interpolate(frame, [prev.frame, next.frame], [0, 1], {
          extrapolateLeft: "clamp",
          extrapolateRight: "clamp",
          easing: Easing.bezier(0.22, 1, 0.36, 1),
        });

  const x = prev.x + (next.x - prev.x) * progress;
  const y = prev.y + (next.y - prev.y) * progress;

  // Fade out smoothly if transitioning to hidden
  const opacity =
    prev.visible === false && next.visible === true
      ? progress
      : prev.visible === true && next.visible === false
      ? 1 - progress
      : 1;

  // Find most recent click within 24 frames
  let clickScale = 1;
  let rippleProgress = -1;
  for (const kf of keyframes) {
    if (kf.click && frame >= kf.frame && frame <= kf.frame + 24) {
      const dt = frame - kf.frame;
      rippleProgress = dt / 24;
      if (dt < 8) {
        clickScale = interpolate(dt, [0, 4, 8], [1, 0.82, 1], {
          extrapolateLeft: "clamp",
          extrapolateRight: "clamp",
        });
      }
      break;
    }
  }

  if (opacity <= 0.01) return null;

  return (
    <div
      style={{
        position: "absolute",
        left: x,
        top: y,
        opacity,
        pointerEvents: "none",
        zIndex: 50,
      }}
    >
      {rippleProgress >= 0 && (
        <div
          style={{
            position: "absolute",
            left: -24,
            top: -24,
            width: 48,
            height: 48,
            borderRadius: "50%",
            border: "2.5px solid rgba(2, 132, 199, 0.85)",
            backgroundColor: "rgba(2, 132, 199, 0.16)",
            transform: `scale(${0.25 + rippleProgress * 1.45})`,
            opacity: 1 - rippleProgress,
          }}
        />
      )}

      <svg
        width="30"
        height="34"
        viewBox="0 0 28 32"
        style={{
          transform: `scale(${clickScale}) translate(-2px, -2px)`,
          transformOrigin: "2px 2px",
          filter: "drop-shadow(0 4px 10px rgba(15, 23, 42, 0.28))",
        }}
      >
        <path
          d="M4.5 2.5L4.5 25.5L10.3 19.8L14.4 28.4L17.8 26.8L13.7 18.2L22 18.2L4.5 2.5Z"
          fill="#0f172a"
          stroke="#ffffff"
          strokeWidth="2.1"
          strokeLinejoin="round"
        />
      </svg>
    </div>
  );
};
