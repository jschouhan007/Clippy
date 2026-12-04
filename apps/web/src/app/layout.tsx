import "./globals.css";
import type { Metadata } from "next";
import { Header } from "@/components/layout/header";
import { StudioProvider } from "@/components/providers/StudioProvider";

export const metadata: Metadata = {
  title: "ClipCat AI — Local-First Video Shorts Studio",
  description:
    "Autonomous AI clip discovery, active speaker reframing, captions, and multi-platform export.",
};

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html lang="en" className="dark" suppressHydrationWarning>
      <head>
        <script
          dangerouslySetInnerHTML={{
            __html:
              "(function(){try{var m=document.cookie.match(/(?:^|; )clipcat-theme=([^;]+)/);var t=(m&&decodeURIComponent(m[1]))||localStorage.getItem('clipcat-theme')||localStorage.getItem('clipforge-theme');if(t==='light'||t==='dark'){document.documentElement.classList.toggle('dark',t==='dark');}}catch(e){}})();",
          }}
        />
      </head>
      <body className="bg-cf-bg text-cf-text min-h-screen flex flex-col antialiased selection:bg-cf-accent/30 selection:text-cf-text transition-colors duration-150">
        <StudioProvider>
          <Header />
          <main className="flex-1 max-w-[1380px] w-full mx-auto px-4 sm:px-6 lg:px-8 py-6">
            {children}
          </main>
        </StudioProvider>
      </body>
    </html>
  );
}
