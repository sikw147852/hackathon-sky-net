import React from "react";
import { Easing, interpolate, useCurrentFrame, useVideoConfig } from "remotion";

export interface CameraKeyframe {
  frame: number;
  zoom: number;
  focusX: number; // normalized 0..1 inside browser content area (width 1440)
  focusY: number; // normalized 0..1 inside visible 900px viewport
  rotateX: number; // deg
  rotateY: number; // deg
}

interface VirtualCameraProps {
  keyframes: CameraKeyframe[];
  contentWidth: number;
  contentHeight: number;
  children: React.ReactNode;
}

export const VirtualCamera: React.FC<VirtualCameraProps> = ({
  keyframes,
  contentWidth,
  contentHeight,
  children,
}) => {
  const frame = useCurrentFrame();
  const { durationInFrames } = useVideoConfig();

  if (!keyframes || keyframes.length === 0) {
    return <>{children}</>;
  }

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

  const t =
    prev.frame === next.frame
      ? 1
      : interpolate(frame, [prev.frame, next.frame], [0, 1], {
          extrapolateLeft: "clamp",
          extrapolateRight: "clamp",
          easing: Easing.bezier(0.22, 1, 0.36, 1),
        });

  const zoom = prev.zoom + (next.zoom - prev.zoom) * t;
  const focusX = prev.focusX + (next.focusX - prev.focusX) * t;
  const focusY = prev.focusY + (next.focusY - prev.focusY) * t;
  const rotX = prev.rotateX + (next.rotateX - prev.rotateX) * t;
  const rotY = prev.rotateY + (next.rotateY - prev.rotateY) * t;

  // Gentle organic camera float (keeps 3D glass feeling alive)
  const breathAngle = (frame / Math.max(1, durationInFrames)) * Math.PI * 6;
  const microRotX = Math.sin(breathAngle) * 0.22;
  const microRotY = Math.cos(breathAngle * 0.85) * 0.26;

  // Offset from window center (0.5, 0.5) scaled cleanly into 1920x1080 stage
  const tx = (0.5 - focusX) * contentWidth;
  const ty = (0.5 - focusY) * contentHeight;

  return (
    <div
      style={{
        width: "100%",
        height: "100%",
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
        perspective: 1850,
        perspectiveOrigin: "50% 50%",
      }}
    >
      <div
        style={{
          transformStyle: "preserve-3d",
          transform: [
            `scale(${zoom.toFixed(4)})`,
            `rotateX(${(rotX + microRotX).toFixed(3)}deg)`,
            `rotateY(${(rotY + microRotY).toFixed(3)}deg)`,
            `translate3d(${tx.toFixed(2)}px, ${ty.toFixed(2)}px, 0px)`,
          ].join(" "),
          willChange: "transform",
        }}
      >
        {children}
      </div>
    </div>
  );
};
