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
      className={`bg-cf-panel border border-cf-border rounded-xl p-4 sm:p-5 ${
        hover
          ? "hover:border-cf-accent/45 hover:bg-cf-raised/35 transition-colors duration-150 cursor-pointer"
          : ""
      } ${className}`}
      {...props}
    >
      {children}
    </div>
  );
};
