import type { Metadata } from "next";
import { Instrument_Sans } from "next/font/google";
import "./globals.css";
import TopNav from "../components/TopNav";

const ui = Instrument_Sans({ subsets: ["latin"], variable: "--font-ui", display: "swap" });

export const metadata: Metadata = { title: "ClipForge", description: "Turn a description and photos into a finished video." };

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en" className={ui.variable}>
      <body>
        <div className="shell">
          <TopNav />
          <main className="page">{children}</main>
        </div>
      </body>
    </html>
  );
}
