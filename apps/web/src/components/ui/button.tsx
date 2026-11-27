import React from "react";

interface ButtonProps extends React.ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: "primary" | "secondary" | "danger" | "ghost";
  size?: "sm" | "md" | "lg";
}

export const Button: React.FC<ButtonProps> = ({
  children,
  variant = "primary",
  size = "md",
  className = "",
  disabled,
  ...props
}) => {
  const base =
    "inline-flex items-center justify-center font-medium rounded-lg transition-colors duration-150 focus:outline-none focus-visible:ring-2 focus-visible:ring-cf-accent/55 focus-visible:ring-offset-2 focus-visible:ring-offset-cf-bg disabled:opacity-45 disabled:pointer-events-none disabled:cursor-not-allowed";

  const variants = {
    primary:
      "bg-cf-accent hover:bg-cf-accent/90 active:bg-cf-accent/80 text-cf-accent-ink font-semibold shadow-sm",
    secondary:
      "bg-cf-raised hover:bg-cf-raised-hover text-cf-text border border-cf-border",
    danger:
      "bg-cf-error/15 hover:bg-cf-error/25 text-cf-error border border-cf-error/35 focus-visible:ring-cf-error/50",
    ghost:
      "bg-transparent hover:bg-cf-raised/80 text-cf-muted hover:text-cf-text",
  };

  const sizes = {
    sm: "px-2.5 py-1.5 text-xs gap-1.5",
    md: "px-3.5 py-2 text-sm gap-2",
    lg: "px-5 py-2.5 text-sm font-semibold gap-2",
  };

  return (
    <button
      className={`${base} ${variants[variant]} ${sizes[size]} ${className}`}
      disabled={disabled}
      {...props}
    >
      {children}
    </button>
  );
};
