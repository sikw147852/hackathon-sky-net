import React, { useId } from "react";
import { useCurrentFrame, useVideoConfig } from "remotion";

export type OrbMode = "voice" | "success" | "calm_warn" | "idle";

interface LiveSilkOrbProps {
  size: number;
  mode?: OrbMode;
  audioEnergy?: number;
  speaker?: "agent" | "client" | "idle";
  style?: React.CSSProperties;
}

const PALETTES: Record<
  OrbMode,
  {
    rim: string;
    glow: string;
    mid: [string, string];
    front: [string, string];
    speed: number;
    amp: number;
  }
> = {
  voice: {
    rim: "rgba(56, 118, 184, 0.36)",
    glow: "rgba(2, 132, 199, 0.16)",
    mid: ["#0284c7", "#6366f1"],
    front: ["#0369a1", "#4f46e5"],
    speed: 0.042,
    amp: 1.0,
  },
  success: {
    rim: "rgba(15, 118, 110, 0.36)",
    glow: "rgba(16, 185, 129, 0.16)",
    mid: ["#0f766e", "#0284c7"],
    front: ["#0d9488", "#0369a1"],
    speed: 0.03,
    amp: 0.86,
  },
  calm_warn: {
    rim: "rgba(180, 83, 9, 0.34)",
    glow: "rgba(245, 158, 11, 0.15)",
    mid: ["#d97706", "#6366f1"],
    front: ["#b45309", "#4f46e5"],
    speed: 0.028,
    amp: 0.72,
  },
  idle: {
    rim: "rgba(71, 85, 105, 0.24)",
    glow: "rgba(148, 163, 184, 0.10)",
    mid: ["#64748b", "#94a3b8"],
    front: ["#334155", "#64748b"],
    speed: 0.02,
    amp: 0.52,
  },
};

function buildRibbonPath(
  cx: number,
  cy: number,
  R: number,
  t: number,
  cfg: {
    phase: number;
    freqA: number;
    freqB: number;
    ampTop: number;
    ampBot: number;
    thickness: number;
  }
): string {
  const steps = 48;
  const topPts: [number, number][] = [];
  const botPts: [number, number][] = [];

  for (let i = 0; i <= steps; i++) {
    const u = (i / steps) * 2 - 1;
    const x = cx + u * (R + 6);
    const envelope = 0.22 + 0.78 * Math.pow(Math.cos(u * Math.PI * 0.48), 0.75);
    const yCenter =
      Math.sin(u * cfg.freqA + t * 1.15 + cfg.phase) * cfg.ampTop * envelope +
      Math.cos(u * cfg.freqB - t * 0.85 + cfg.phase * 1.6) * cfg.ampBot * envelope;
    const halfThick =
      cfg.thickness *
      (0.35 + 0.65 * Math.pow(Math.cos(u * Math.PI * 0.46), 1.1)) *
      (0.75 + 0.25 * Math.sin(u * 2.6 + t * 1.4 + cfg.phase));

    topPts.push([x, cy + yCenter - halfThick]);
    botPts.push([x, cy + yCenter + halfThick]);
  }

  const parts: string[] = [`M ${topPts[0][0].toFixed(1)} ${topPts[0][1].toFixed(1)}`];
  for (let i = 1; i < topPts.length; i++) {
    parts.push(`L ${topPts[i][0].toFixed(1)} ${topPts[i][1].toFixed(1)}`);
  }
  for (let i = botPts.length - 1; i >= 0; i--) {
    parts.push(`L ${botPts[i][0].toFixed(1)} ${botPts[i][1].toFixed(1)}`);
  }
  parts.push("Z");
  return parts.join(" ");
}

export const LiveSilkOrb: React.FC<LiveSilkOrbProps> = ({
  size,
  mode = "voice",
  audioEnergy = 0,
  speaker = "idle",
  style,
}) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const uid = useId().replace(/:/g, "_");

  const pal = PALETTES[mode] || PALETTES.voice;
  const clampedAudio = Math.max(0, Math.min(1, audioEnergy));
  const t = 1.45 + (frame / Math.max(1, fps)) * pal.speed * 60 + clampedAudio * 0.35;
  const energy = pal.amp + clampedAudio * 0.96;

  // Normalized internal coordinate system 488x488 matching #orbCanvas in index.html
  const vb = 488;
  const cx = 244;
  const cy = 244;
  const R = 220;

  const clientRingScale =
    speaker === "client" ? 1 + clampedAudio * 0.045 : 1 + clampedAudio * 0.025;

  const backPath = buildRibbonPath(cx, cy, R, t, {
    phase: 0.3,
    freqA: 2.3,
    freqB: 3.4,
    ampTop: 42 * energy,
    ampBot: 20 * energy,
    thickness: 68 * (0.85 + energy * 0.25),
  });
  const midPath = buildRibbonPath(cx, cy, R, t, {
    phase: 2.2,
    freqA: 2.8,
    freqB: 4.1,
    ampTop: 34 * energy,
    ampBot: 16 * energy,
    thickness: 44 * (0.8 + energy * 0.22),
  });
  const frontPath = buildRibbonPath(cx, cy, R, t, {
    phase: 0.0,
    freqA: 2.5,
    freqB: 3.7,
    ampTop: 40 * energy,
    ampBot: 18 * energy,
    thickness: 34 * (0.75 + energy * 0.25),
  });
  const corePath = buildRibbonPath(cx, cy, R, t, {
    phase: 0.08,
    freqA: 2.5,
    freqB: 3.7,
    ampTop: 40 * energy,
    ampBot: 18 * energy,
    thickness: 12 + clampedAudio * 5,
  });

  return (
    <div
      style={{
        width: size,
        height: size,
        position: "relative",
        borderRadius: "50%",
        transform: `scale(${clientRingScale})`,
        ...style,
      }}
    >
      {/* Outer responsive soft aura */}
      <div
        style={{
          position: "absolute",
          inset: -size * 0.18,
          borderRadius: "50%",
          background: `radial-gradient(circle, ${pal.glow} 0%, transparent 68%)`,
          opacity: 0.65 + clampedAudio * 0.35,
          pointerEvents: "none",
        }}
      />

      <svg
        width={size}
        height={size}
        viewBox={`0 0 ${vb} ${vb}`}
        style={{ display: "block", overflow: "visible" }}
      >
        <defs>
          <clipPath id={`clip_${uid}`}>
            <circle cx={cx} cy={cy} r={R} />
          </clipPath>

          <radialGradient id={`bg_${uid}`} cx="50%" cy="32%" r="68%">
            <stop offset="0%" stopColor="#ffffff" />
            <stop offset="58%" stopColor="#f0f5fc" />
            <stop offset="100%" stopColor="#dbe6f5" />
          </radialGradient>

          <linearGradient id={`mid_${uid}`} x1="0%" y1="30%" x2="100%" y2="70%">
            <stop offset="0%" stopColor={pal.mid[0]} />
            <stop offset="50%" stopColor={pal.mid[1]} />
            <stop offset="100%" stopColor={pal.mid[0]} />
          </linearGradient>

          <linearGradient id={`front_${uid}`} x1="0%" y1="30%" x2="100%" y2="70%">
            <stop offset="0%" stopColor={pal.front[0]} />
            <stop offset="50%" stopColor={pal.front[1]} />
            <stop offset="100%" stopColor={pal.front[0]} />
          </linearGradient>

          <linearGradient id={`core_${uid}`} x1="0%" y1="50%" x2="100%" y2="50%">
            <stop offset="0%" stopColor="#ffffff" />
            <stop offset="55%" stopColor={pal.front[0]} />
            <stop offset="100%" stopColor="#ffffff" />
          </linearGradient>

          <radialGradient id={`innerRim_${uid}`} cx="50%" cy="50%" r="50%">
            <stop offset="72%" stopColor="rgba(0,0,0,0)" />
            <stop offset="86%" stopColor="rgba(0,0,0,0)" />
            <stop offset="100%" stopColor="rgba(15, 23, 42, 0.085)" />
          </radialGradient>

          <filter id={`blurBack_${uid}`} x="-20%" y="-20%" width="140%" height="140%">
            <feGaussianBlur stdDeviation="20" />
          </filter>
          <filter id={`blurMid_${uid}`} x="-20%" y="-20%" width="140%" height="140%">
            <feGaussianBlur stdDeviation="11" />
          </filter>
          <filter id={`blurFront_${uid}`} x="-20%" y="-20%" width="140%" height="140%">
            <feGaussianBlur stdDeviation="6" />
          </filter>
        </defs>

        <g clipPath={`url(#clip_${uid})`}>
          <circle cx={cx} cy={cy} r={R} fill={`url(#bg_${uid})`} />

          <path
            d={backPath}
            fill={`url(#mid_${uid})`}
            opacity={0.2}
            filter={`url(#blurBack_${uid})`}
          />
          <path
            d={midPath}
            fill={`url(#mid_${uid})`}
            opacity={0.32}
            filter={`url(#blurMid_${uid})`}
          />
          <path
            d={frontPath}
            fill={`url(#front_${uid})`}
            opacity={0.5}
            filter={`url(#blurFront_${uid})`}
          />
          <path d={corePath} fill={`url(#core_${uid})`} opacity={0.72} />

          <circle cx={cx} cy={cy} r={R} fill={`url(#innerRim_${uid})`} />
        </g>

        <circle
          cx={cx}
          cy={cy}
          r={R}
          fill="none"
          stroke={pal.rim}
          strokeWidth={2.4 + clampedAudio * 1.1}
        />
      </svg>
    </div>
  );
};
