"use client";

import clsx from "clsx";
import type { ReactNode } from "react";

interface BentoCardProps {
  children: ReactNode;
  className?: string;
  tone?: "white" | "mist" | "lavender" | "sand" | "plain";
  padding?: string;
}

export function BentoCard({
  children,
  className,
  tone = "white",
  padding = "p-6",
}: BentoCardProps) {
  const toneClass =
    tone === "mist"
      ? "bg-mist/75 border-ink/[0.06]"
      : tone === "lavender"
      ? "bg-lavender/45 border-lavenderInk/[0.10]"
      : tone === "sand"
      ? "bg-sand/65 border-sandInk/[0.10]"
      : tone === "plain"
      ? "bg-transparent border-transparent shadow-none"
      : "bg-white border-ink/[0.07] shadow-soft";

  return (
    <div
      className={clsx(
        "relative rounded-2xl border transition-shadow duration-200",
        toneClass,
        padding,
        className
      )}
    >
      {children}
    </div>
  );
}
