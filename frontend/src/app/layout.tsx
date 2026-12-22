import type { Metadata } from "next";
import { Inter, JetBrains_Mono } from "next/font/google";
import "./globals.css";
import { AppShell } from "@/components/AppShell";

const inter = Inter({
  subsets: ["latin"],
  weight: ["400", "500", "600", "700"],
  variable: "--font-sans",
  display: "swap",
});

const jetbrains = JetBrains_Mono({
  subsets: ["latin"],
  weight: ["400", "500", "600"],
  variable: "--font-mono",
  display: "swap",
});

export const metadata: Metadata = {
  icons: { icon: "/mark.svg" },
  title: "BloomLite — Market Intelligence Terminal",
  description:
    "Source-linked global market & geopolitical intelligence across India, US, Middle East crisis propagation, bellwether shocks, IPOs, F&O & self-learning signals.",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en" className={`${inter.variable} ${jetbrains.variable} dark`}>
      <body className="font-sans bg-[#0a0b0d] min-h-screen text-[#eceef1]">
        <AppShell>{children}</AppShell>
      </body>
    </html>
  );
}
