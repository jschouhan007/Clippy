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
      className={`bg-cf-panel/90 backdrop-blur-md border border-cf-border/85 rounded-2xl p-4 sm:p-5 shadow-[0_1px_0_0_rgba(255,255,255,0.045)_inset,0_10px_28px_-18px_rgba(0,0,0,0.55)] ${
        hover
          ? "hover:border-cf-accent/55 hover:bg-cf-raised/45 hover:-translate-y-0.5 hover:shadow-[0_1px_0_0_rgba(193,251,121,0.12)_inset,0_14px_32px_-14px_rgba(0,0,0,0.65)] transition-all duration-200 ease-out cursor-pointer"
          : "transition-colors duration-150"
      } ${className}`}
      {...props}
    >
      {children}
    </div>
  );
};
