import "./globals.css";
import type { Metadata, Viewport } from "next";
import { Header } from "@/components/layout/header";
import { PwaRegister } from "@/components/layout/PwaRegister";
import { StudioProvider } from "@/components/providers/StudioProvider";

export const metadata: Metadata = {
  title: "ClipCat AI — Local-First Video Shorts Studio",
  description:
    "Autonomous AI clip discovery, active speaker reframing, captions, and multi-platform export.",
  manifest: "/manifest.webmanifest",
  appleWebApp: {
    capable: true,
    statusBarStyle: "black-translucent",
    title: "ClipCat",
  },
  icons: {
    icon: [
      { url: "/icon-192.png", sizes: "192x192", type: "image/png" },
      { url: "/icon-512.png", sizes: "512x512", type: "image/png" },
    ],
    apple: "/icon-192.png",
  },
};

export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
  viewportFit: "cover",
  themeColor: "#080C0E",
};

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html lang="en" className="dark" suppressHydrationWarning>
      <head>
        <link rel="preconnect" href="https://fonts.googleapis.com" />
        <link rel="preconnect" href="https://fonts.gstatic.com" crossOrigin="anonymous" />
        <link
          href="https://fonts.googleapis.com/css2?family=JetBrains+Mono:wght@400;500;600&family=Plus+Jakarta+Sans:wght@400;500;600;700;800&display=swap"
          rel="stylesheet"
        />
        <script
          dangerouslySetInnerHTML={{
            __html:
              "(function(){try{var m=document.cookie.match(/(?:^|; )clipcat-theme=([^;]+)/);var t=(m&&decodeURIComponent(m[1]))||localStorage.getItem('clipcat-theme')||localStorage.getItem('clipforge-theme');if(t==='light'||t==='dark'){document.documentElement.classList.toggle('dark',t==='dark');}}catch(e){}})();",
          }}
        />
      </head>
      <body className="bg-cf-bg text-cf-text min-h-screen flex flex-col antialiased selection:bg-cf-accent/30 selection:text-cf-text transition-colors duration-150">
        <StudioProvider>
          <PwaRegister />
          <Header />
          <main className="flex-1 max-w-[1440px] w-full mx-auto px-3 sm:px-6 lg:px-8 py-4 sm:py-7 pb-[calc(5.25rem+env(safe-area-inset-bottom))] md:pb-7 min-w-0">
            {children}
          </main>
        </StudioProvider>
      </body>
    </html>
  );
}
