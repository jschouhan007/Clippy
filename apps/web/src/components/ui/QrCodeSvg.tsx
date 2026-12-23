"use client";

import React, { useEffect, useState } from "react";
import QRCode from "qrcode";

export const QrCodeSvg: React.FC<{
  value: string;
  size?: number;
  className?: string;
}> = ({ value, size = 148, className = "" }) => {
  const [svgMarkup, setSvgMarkup] = useState<string>("");

  useEffect(() => {
    let active = true;
    if (!value) {
      setSvgMarkup("");
      return;
    }
    QRCode.toString(value, {
      type: "svg",
      width: size,
      margin: 1,
      errorCorrectionLevel: "M",
      color: {
        dark: "#0A0D0E",
        light: "#F4F7F5",
      },
    })
      .then((svg) => {
        if (active) setSvgMarkup(svg);
      })
      .catch(() => {
        if (active) setSvgMarkup("");
      });
    return () => {
      active = false;
    };
  }, [value, size]);

  if (!svgMarkup) return null;

  return (
    <div
      className={`inline-flex items-center justify-center rounded-xl bg-[#F4F7F5] p-1.5 border border-cf-border shadow-md ${className}`}
      style={{ width: size + 12, height: size + 12 }}
      dangerouslySetInnerHTML={{ __html: svgMarkup }}
      aria-label="Scannable QR code"
    />
  );
};
