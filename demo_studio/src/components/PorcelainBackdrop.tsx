import React from "react";
import { AbsoluteFill, interpolate, useCurrentFrame, useVideoConfig } from "remotion";

export const PorcelainBackdrop: React.FC = () => {
  const frame = useCurrentFrame();
  const { durationInFrames } = useVideoConfig();

  const drift = Math.sin((frame / Math.max(1, durationInFrames)) * Math.PI * 2);
  const drift2 = Math.cos((frame / Math.max(1, durationInFrames)) * Math.PI * 2);
  const pulse = interpolate(drift, [-1, 1], [0.92, 1.08]);

  return (
    <AbsoluteFill
      style={{
        backgroundColor: "#eef3fa",
        backgroundImage: [
          "radial-gradient(ellipse 80% 56% at 18% 8%, rgba(2, 132, 199, 0.12), transparent 62%)",
          "radial-gradient(ellipse 68% 52% at 84% 12%, rgba(16, 185, 129, 0.085), transparent 58%)",
          "radial-gradient(ellipse 70% 50% at 52% 94%, rgba(99, 102, 241, 0.075), transparent 60%)",
          "linear-gradient(180deg, #f7fafe 0%, #eef3fa 52%, #e6edf7 100%)",
        ].join(", "),
        overflow: "hidden",
      }}
    >
      {/* Subtle drifting SkyNet sky-blue bloom */}
      <div
        style={{
          position: "absolute",
          left: `${12 + drift * 4}%`,
          top: `${-10 + drift2 * 3}%`,
          width: 980,
          height: 620,
          borderRadius: "50%",
          background:
            "radial-gradient(circle, rgba(56, 189, 248, 0.16) 0%, rgba(2, 132, 199, 0.04) 48%, transparent 72%)",
          transform: `scale(${pulse})`,
          filter: "blur(36px)",
          pointerEvents: "none",
        }}
      />

      {/* Subtle emerald confirmation aura */}
      <div
        style={{
          position: "absolute",
          right: `${-6 + drift2 * 4}%`,
          bottom: `${-12 - drift * 3}%`,
          width: 840,
          height: 540,
          borderRadius: "50%",
          background:
            "radial-gradient(circle, rgba(16, 185, 129, 0.12) 0%, rgba(56, 189, 248, 0.03) 52%, transparent 74%)",
          transform: `scale(${2 - pulse})`,
          filter: "blur(40px)",
          pointerEvents: "none",
        }}
      />

      {/* Ultra-light architectural hairline dot matrix */}
      <div
        style={{
          position: "absolute",
          inset: 0,
          backgroundImage:
            "radial-gradient(rgba(15, 23, 42, 0.055) 1px, transparent 1px)",
          backgroundSize: "28px 28px",
          maskImage:
            "radial-gradient(ellipse 82% 76% at 50% 50%, rgba(0,0,0,0.45) 0%, transparent 100%)",
          WebkitMaskImage:
            "radial-gradient(ellipse 82% 76% at 50% 50%, rgba(0,0,0,0.45) 0%, transparent 100%)",
          pointerEvents: "none",
        }}
      />
    </AbsoluteFill>
  );
};
