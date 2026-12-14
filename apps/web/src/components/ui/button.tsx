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
    "inline-flex items-center justify-center font-medium rounded-xl transition-all duration-150 ease-out active:scale-[0.98] focus:outline-none focus-visible:ring-2 focus-visible:ring-cf-accent/55 focus-visible:ring-offset-2 focus-visible:ring-offset-cf-bg disabled:opacity-45 disabled:pointer-events-none disabled:cursor-not-allowed select-none";

  const variants = {
    primary:
      "bg-cf-accent hover:bg-cf-accent/90 active:bg-cf-accent/85 text-cf-accent-ink font-semibold shadow-[0_1px_0_0_rgba(255,255,255,0.28)_inset,0_6px_18px_-6px_rgb(var(--cf-accent)/0.55)] hover:shadow-[0_1px_0_0_rgba(255,255,255,0.32)_inset,0_8px_24px_-6px_rgb(var(--cf-accent)/0.65)]",
    secondary:
      "bg-cf-raised/90 hover:bg-cf-raised-hover text-cf-text border border-cf-border/90 hover:border-cf-accent/40 shadow-sm",
    danger:
      "bg-cf-error/15 hover:bg-cf-error/25 text-cf-error border border-cf-error/35 focus-visible:ring-cf-error/50",
    ghost:
      "bg-transparent hover:bg-cf-raised/75 text-cf-muted hover:text-cf-text",
  };

  const sizes = {
    sm: "px-3 py-1.5 text-xs gap-1.5",
    md: "px-4 py-2 text-sm gap-2",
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
