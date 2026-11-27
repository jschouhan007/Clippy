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
      className={`w-full bg-cf-deep border border-cf-border/70 rounded-full h-2 overflow-hidden ${className}`}
    >
      <div
        className="bg-cf-accent h-full rounded-full transition-all duration-300"
        style={{ width: `${percentage}%` }}
      />
    </div>
  );
};
