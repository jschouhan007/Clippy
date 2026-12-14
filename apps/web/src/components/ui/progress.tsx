import React from "react";

interface ProgressProps {
  value: number;
  max?: number;
  className?: string;
}

export const Progress: React.FC<ProgressProps> = ({
  value,
  max = 100,
  className = "",
}) => {
  const percentage = Math.min(
    100,
    Math.max(0, max === 1 ? value * 100 : (value / max) * 100)
  );

  return (
    <div
      className={`w-full bg-cf-deep/90 border border-cf-border/80 rounded-full h-2.5 overflow-hidden p-[1px] ${className}`}
    >
      <div
        className="bg-gradient-to-r from-cf-accent via-cf-accent-bright to-emerald-400 h-full rounded-full transition-all duration-300 ease-out shadow-[0_0_12px_rgb(var(--cf-accent)/0.55)]"
        style={{ width: `${percentage}%` }}
      />
    </div>
  );
};
