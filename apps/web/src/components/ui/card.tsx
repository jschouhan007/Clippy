import React from "react";

interface CardProps extends React.HTMLAttributes<HTMLDivElement> {
  hover?: boolean;
}

export const Card: React.FC<CardProps> = ({
  children,
  className = "",
  hover,
  ...props
}) => {
  return (
    <div
      className={`bg-cf-panel/95 backdrop-blur-sm border border-cf-border/90 rounded-2xl p-4 sm:p-5 shadow-[0_1px_0_0_rgba(255,255,255,0.03)_inset,0_8px_24px_-16px_rgba(0,0,0,0.45)] ${
        hover
          ? "hover:border-cf-accent/50 hover:bg-cf-raised/40 hover:-translate-y-0.5 hover:shadow-[0_12px_28px_-14px_rgba(0,0,0,0.6)] transition-all duration-200 ease-out cursor-pointer"
          : "transition-colors duration-150"
      } ${className}`}
      {...props}
    >
      {children}
    </div>
  );
};
