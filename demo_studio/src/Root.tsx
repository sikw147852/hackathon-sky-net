import React from "react";
import { Composition } from "remotion";
import { SkyNetDemo } from "./SkyNetDemo";
import timelineData from "./generated/timeline.json";

export const RemotionRoot: React.FC = () => {
  return (
    <Composition
      id="SkyNetDemo"
      component={SkyNetDemo}
      durationInFrames={timelineData.durationInFrames}
      fps={timelineData.fps}
      width={timelineData.width}
      height={timelineData.height}
    />
  );
};
